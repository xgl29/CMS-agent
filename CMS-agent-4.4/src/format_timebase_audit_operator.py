"""
Layer 1 前置算子：波形格式、双时基冲突、量纲闭环与多轴同源防呆自检算子
(Format, Timebase & Triaxial Anti-Duplicate Audit Operator — v3.2)

工程背景（源自离心通风机真机 CSV 实测教训）：
1. CMS 网页/后端导出的原始 CSV 可能出现“表头列数与数据行列数不匹配”（如 4 列头 vs 5 列数据）以及“双时间轴冲突”
   （标称 fs=25600 Hz 的 1.28 s 时间轴与真实硬件 1.23 s / 26640.65 Hz 时间轴并存，偏差 4.065%）；
2. 表头缺少物理工程单位时，可借助相邻时刻 CMS 速度报警值（mm/s）做 10-1000 Hz 积分闭环反推量纲（m/s² vs g）；
3. [v3.2 P0 新增] 联合上传 A/H/V 三轴文件时，若 CMS 导出未切换通道导致多文件实为同一单轴副本（MD5 相同或相关系数
   |r| >= 0.999），直接计算方向比会得到伪造的 V/H=1.00、A/max(V,H)=1.00，从而误触发 R6“轴向不对中”。
   新增 `audit_triaxial_bundle` 在入口直接拦截并阻断伪三轴方向比融合。

严格遵循 CMS_Agent_V3 工程红线：
- 不伪造任何故障概率 (%)；
- 所有异常、偏差、锚点对齐误差、通道重复性均量化留痕，支持 return_detail=False/True 双模式。
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
from scipy import signal, stats


@dataclass
class FormatAuditConfig:
    """格式与时基自检算子配置参数。"""
    grid_hz: float = 50.0
    max_fs_drift_pct: float = 1.0          # 标称采样率与时间轴推算采样率允许最大偏差 (%)
    alarm_closure_tol_pct: float = 25.0    # 相邻时刻报警速度与波形积分速度允许最大相对误差 (%)
    clipping_ratio_warn: float = 0.005     # 平顶削波占比告警阈值 (0.5%)
    dc_offset_rms_ratio_warn: float = 0.5  # 直流偏置/AC_RMS 告警阈值
    stationarity_cv_warn_pct: float = 20.0 # 8段分段RMS变异系数非平稳告警阈值 (%)
    vel_band_hz: Tuple[float, float] = (10.0, 1000.0)
    hf_env_band_hz: Tuple[float, float] = (2500.0, 5000.0)
    triaxial_dup_corr_threshold: float = 0.999  # 三轴两两相关系数防呆阈值
    structured_saturation: bool = False   # 以重复连续的极值平台核验削波，区别自然正弦峰


@dataclass
class TimebaseColumnCheck:
    """单个候选时间列的解析与物理锚点评分结果。"""
    col_index: int
    header_name: str
    inferred_unit: str              # "s" or "ms"
    duration_s: float
    inferred_fs_hz: float
    drift_vs_nominal_pct: Optional[float]
    grid_2fl_peak_hz: float         # 2*grid_hz (默认100 Hz) 附近实测峰频率
    grid_2fl_err_hz: float          # 相对 2*grid_hz 的绝对偏差
    hf_grid_harmonic_hits: int      # 高频包络谱命中 grid_hz 整数倍 (50~500Hz) 个数
    hf_grid_mean_err_hz: float      # 命中峰相对 50Hz 整数倍的平均偏差
    anchor_score: float             # 综合物理锚点得分 (越高越可信)


@dataclass
class FormatTimebaseAuditResult:
    """Layer 1 单通道格式与时基自检输出契约。"""
    status: str                     # "PASS" | "WARN_CALIBRATED" | "BLOCK_INVALID"
    source_name: str
    n_samples: int
    header_cols: int
    data_cols: int
    header_mismatch: bool
    unit_in_header: Optional[str]
    unit_missing_in_header: bool
    inferred_unit: str              # "m/s²" | "g" | "mm/s" | "unknown"
    unit_closure_note: str
    nominal_fs_hz: Optional[float]
    recommended_fs_hz: float
    fs_drift_pct: Optional[float]
    timebase_conflict: bool
    selected_time_col: Optional[int]
    amplitude_col: int
    ac_rms: float
    dc_mean: float
    peak_to_peak: float
    kurtosis_pearson: float
    stationarity_cv_pct: float
    vel_rms_if_ms2: float
    vel_rms_if_g: float
    issues: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)
    timebase_checks: List[TimebaseColumnCheck] = field(default_factory=list)
    clipping_suspected: bool = False
    units_confirmed: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TriaxialPairCheck:
    """三轴通道两两同源/相关性校验明细。"""
    axis_1: str
    axis_2: str
    same_file_md5: bool
    max_abs_diff: float
    pearson_abs_r: float
    is_duplicate: bool


@dataclass
class TriaxialBundleAuditResult:
    """Layer 1 多轴联合上传同源防呆与方向比自检输出契约 (v3.2 P0)。"""
    status: str                         # "PASS" | "WARN_CALIBRATED" | "DUPLICATE_CHANNEL_BLOCK" | "BLOCK_INVALID"
    axes_provided: List[str]
    primary_axis: str
    duplicate_channels_detected: bool
    duplicate_pairs: List[str]
    direction_ratios_valid: bool
    direction_ratio_vh: Optional[float] # V / H 速度有效值比（仅当三轴独立有效时计算）
    direction_ratio_a: Optional[float]  # A / max(V, H) 轴向比（仅当三轴独立有效时计算）
    axis_md5: Dict[str, str]
    axis_vel_rms_mm_s: Dict[str, float]
    axis_acc_rms_m_s2: Dict[str, float]
    pair_checks: List[TriaxialPairCheck]
    axis_audits: Dict[str, FormatTimebaseAuditResult]
    issues: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _normalize_axis_key(raw_key: str) -> str:
    k = str(raw_key).strip().upper()
    if k.startswith("A") or "轴向" in k:
        return "A"
    if k.startswith("H") or "水平" in k:
        return "H"
    if k.startswith("V") or "垂直" in k:
        return "V"
    return k


def _extract_nominal_fs_from_name(name: str) -> Optional[float]:
    m = re.search(r"(\d+(?:\.\d+)?)\s*[Hh][Zz]", name or "")
    if m:
        return float(m.group(1))
    m_k = re.search(r"(\d+(?:\.\d+)?)\s*[Kk][Hh][Zz]", name or "")
    if m_k:
        return float(m_k.group(1)) * 1000.0
    return None


def _detect_unit_from_header(headers: Sequence[str]) -> Optional[str]:
    amplitude = headers[-1].strip().lower().replace("²", "2").replace("^", "")
    if re.search(r"(?:^|[^a-z0-9])mg(?:$|[^a-z0-9])", amplitude):
        return "mg"
    if "mm/s2" in amplitude:
        return "mm/s²"
    if "m/s2" in amplitude or "acc_m_s2" in amplitude:
        return "m/s²"
    if "mm/s" in amplitude:
        return "mm/s"
    if re.search(r"(?:^|[^a-z0-9])g(?:$|[^a-z0-9])", amplitude):
        return "g"
    return None


def _compute_vel_rms_from_acc(amp_ac: np.ndarray, fs: float, band: Tuple[float, float]) -> float:
    """按 m/s² 输入在频域积分计算指定频带速度有效值 (mm/s)。"""
    n = len(amp_ac)
    xu = np.fft.rfft(amp_ac)
    freqs = np.fft.rfftfreq(n, d=1.0 / fs)
    pu = (np.abs(xu) ** 2) / (n ** 2)
    if n > 2:
        pu[1:-1] *= 2.0
    mask = (freqs >= band[0]) & (freqs <= min(band[1], fs / 2.0))
    if not np.any(mask):
        return 0.0
    v_pu = pu[mask] * ((1000.0 / (2.0 * np.pi * freqs[mask])) ** 2)
    return float(np.sqrt(np.sum(v_pu)))


def _score_fs_by_grid_anchors(
    amp_ac: np.ndarray,
    fs: float,
    cfg: FormatAuditConfig,
) -> Tuple[float, float, int, float, float]:
    """
    利用工频二倍频 (2*grid_hz, 默认 100 Hz) 与高频包络谱中 50 Hz 整数倍边带间距，
    对候选采样率 fs 进行物理一致性打分。
    """
    n = len(amp_ac)
    df = fs / n
    w = np.hanning(n)
    X = np.fft.rfft(amp_ac * w)
    freqs = np.fft.rfftfreq(n, d=1.0 / fs)
    mag = np.abs(X) * (2.0 / np.sum(w))

    target_2fl = 2.0 * cfg.grid_hz
    m_2fl = (freqs >= target_2fl - 6.0) & (freqs <= target_2fl + 6.0)
    if np.any(m_2fl):
        sub_idx = np.where(m_2fl)[0]
        pk = sub_idx[int(np.argmax(mag[sub_idx]))]
        peak_2fl = float(freqs[pk])
        err_2fl = abs(peak_2fl - target_2fl)
    else:
        peak_2fl = 0.0
        err_2fl = 6.0

    # 高频包络谱检验 50 Hz 整数倍 (50, 100, ..., 500 Hz)
    f_lo, f_hi = cfg.hf_env_band_hz
    hits = 0
    errs: List[float] = []
    if fs / 2.0 > f_hi + 200.0:
        sos = signal.butter(4, [f_lo, f_hi], btype="bandpass", fs=fs, output="sos")
        filt = signal.sosfiltfilt(sos, amp_ac)
        env = np.abs(signal.hilbert(filt))
        env_ac = env - np.mean(env)
        E = np.fft.rfft(env_ac * w)
        efreqs = np.fft.rfftfreq(n, d=1.0 / fs)
        emag = np.abs(E) * (2.0 / np.sum(w))
        m_e = (efreqs >= 10.0) & (efreqs <= 600.0)
        med = float(np.median(emag[m_e])) if np.any(m_e) else 1e-12
        for k in range(1, 11):
            tgt = k * cfg.grid_hz
            mk = (efreqs >= tgt - max(2.5, 2.0 * df)) & (efreqs <= tgt + max(2.5, 2.0 * df))
            if np.any(mk):
                s_idx = np.where(mk)[0]
                p = s_idx[int(np.argmax(emag[s_idx]))]
                snr = float(emag[p] / max(med, 1e-12))
                err_k = abs(float(efreqs[p]) - tgt)
                if snr >= 3.5 and err_k <= max(1.2, 1.5 * df):
                    hits += 1
                    errs.append(err_k)

    mean_hf_err = float(np.mean(errs)) if errs else 5.0
    score = max(0.0, 40.0 - err_2fl * 8.0) + hits * 10.0 - mean_hf_err * 3.0
    return peak_2fl, err_2fl, hits, mean_hf_err, float(round(score, 3))


def audit_waveform_csv(
    csv_source: Union[str, Path, Sequence[str]],
    nominal_fs: Optional[float] = None,
    alarm_velocity_rms_mm_s: Optional[float] = None,
    config: Optional[FormatAuditConfig] = None,
    return_detail: bool = False,
) -> Union[Tuple[FormatTimebaseAuditResult, np.ndarray], Dict[str, Any]]:
    """
    对 CMS 导出的原始波形 CSV 执行 Layer 1 前置“格式 + 时基 + 量纲 + 质量”自检。
    """
    cfg = config or FormatAuditConfig()
    if isinstance(csv_source, (str, Path)):
        src_path = Path(csv_source)
        source_name = src_path.name
        content = src_path.read_bytes()
        try:
            decoded = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            decoded = content.decode("gb18030")
        raw_lines = [ln.strip() for ln in decoded.splitlines() if ln.strip()]
    else:
        source_name = "in_memory_csv"
        raw_lines = [ln.strip() for ln in csv_source if ln.strip()]

    if len(raw_lines) < 32:
        raise ValueError("CSV 数据行数过少（<32行），无法完成波形格式与时基自检")

    headers = [h.strip() for h in raw_lines[0].split(",") if h.strip() != ""]
    header_cols = len(headers)

    rows: List[List[float]] = []
    col_count_set = set()
    bad_rows = 0
    for ln in raw_lines[1:]:
        parts = [p.strip() for p in ln.split(",") if p.strip() != ""]
        if not parts:
            continue
        try:
            vals = [float(x) for x in parts]
            col_count_set.add(len(vals))
            rows.append(vals)
        except ValueError:
            bad_rows += 1

    if not rows or len(col_count_set) != 1:
        raise ValueError(f"CSV 数值行结构异常：列数集合={col_count_set}, 解析失败行数={bad_rows}")

    arr = np.asarray(rows, dtype=np.float64)
    n_samples, data_cols = arr.shape
    amp_col = data_cols - 1
    amp = arr[:, amp_col]

    issues: List[str] = []
    recommendations: List[str] = []

    header_mismatch = (header_cols != data_cols)
    if header_mismatch:
        issues.append(
            f"表头列数({header_cols})与实际数据列数({data_cols})不匹配，存在未命名冗余列"
        )
        recommendations.append(
            "修复 CMS CSV 导出脚本，确保表头与数据列严格一一对应并显式输出真实硬件采样率"
        )

    if bad_rows > 0:
        issues.append(f"存在 {bad_rows} 行无法解析为浮点数的脏数据行")

    if not np.all(np.isfinite(amp)):
        raise ValueError("幅值列包含 NaN 或 Inf 非法数值")

    dc_mean = float(np.mean(amp))
    amp_ac = amp - dc_mean
    ac_rms = float(np.sqrt(np.mean(amp_ac ** 2)))
    if ac_rms <= 1e-12:
        raise ValueError("波形幅值全为零或恒定常数，无有效振动信号")

    peak_to_peak = float(np.max(amp_ac) - np.min(amp_ac))
    kurt = float(stats.kurtosis(amp_ac, fisher=False))

    if abs(dc_mean) / ac_rms > cfg.dc_offset_rms_ratio_warn:
        issues.append(f"直流偏置偏高 (DC={dc_mean:.3f}, AC_RMS={ac_rms:.3f})，需检查传感器偏置或耦合状态")

    if cfg.structured_saturation:
        # 同号极值处至少三个连续样本形成平顶；自然正弦波的近峰样本不计。
        tolerance = max(1e-12, peak_to_peak * 1e-8)
        plateau = np.zeros(n_samples - 2, dtype=bool)
        for rail in (float(amp_ac.min()), float(amp_ac.max())):
            at_rail = np.abs(amp_ac - rail) <= tolerance
            plateau |= at_rail[:-2] & at_rail[1:-1] & at_rail[2:]
        clip_ratio = float(np.count_nonzero(plateau) / n_samples)
    else:
        max_abs = float(np.max(np.abs(amp_ac)))
        clip_ratio = float(np.mean(np.abs(amp_ac) >= 0.999 * max_abs))
    clipping_suspected = clip_ratio > cfg.clipping_ratio_warn
    if clipping_suspected:
        issues.append(f"疑似传感器/ADC平顶削波（极值占比 {clip_ratio*100:.2f}%）")

    segs = np.array_split(amp_ac, 8)
    seg_rms = [float(np.sqrt(np.mean(s ** 2))) for s in segs]
    cv_pct = float(np.std(seg_rms) / max(np.mean(seg_rms), 1e-12) * 100.0)
    if cv_pct > cfg.stationarity_cv_warn_pct:
        issues.append(f"波形非平稳（8段RMS变异系数 {cv_pct:.2f}% > {cfg.stationarity_cv_warn_pct}%），需警惕启停瞬态或冲击")

    nom_fs = nominal_fs if nominal_fs is not None else _extract_nominal_fs_from_name(source_name)

    tb_checks: List[TimebaseColumnCheck] = []
    for c in range(data_cols - 1):
        col_v = arr[:, c]
        diffs = np.diff(col_v)
        if np.all(diffs > 0):
            mean_dt = float(np.mean(diffs))
            if abs(mean_dt - 1.0) < 1e-6 and abs(col_v[0] - round(col_v[0])) < 1e-6:
                continue
            hdr = headers[c] if c < header_cols else f"unnamed_col_{c}"
            if mean_dt < 0.01:
                unit_t = "s"
                dt_s = mean_dt
            else:
                unit_t = "ms"
                dt_s = mean_dt / 1000.0
            fs_c = 1.0 / dt_s
            dur_s = dt_s * n_samples
            drift_pct = ((fs_c - nom_fs) / nom_fs * 100.0) if nom_fs else None
            p2fl, e2fl, hits, herr, score = _score_fs_by_grid_anchors(amp_ac, fs_c, cfg)
            tb_checks.append(
                TimebaseColumnCheck(
                    col_index=c,
                    header_name=hdr,
                    inferred_unit=unit_t,
                    duration_s=round(dur_s, 6),
                    inferred_fs_hz=round(fs_c, 2),
                    drift_vs_nominal_pct=round(drift_pct, 3) if drift_pct is not None else None,
                    grid_2fl_peak_hz=round(p2fl, 2),
                    grid_2fl_err_hz=round(e2fl, 2),
                    hf_grid_harmonic_hits=hits,
                    hf_grid_mean_err_hz=round(herr, 2),
                    anchor_score=score,
                )
            )

    distinct_fs = sorted({round(tc.inferred_fs_hz, 1) for tc in tb_checks})
    timebase_conflict = False
    selected_col: Optional[int] = None
    if tb_checks:
        if len(distinct_fs) >= 2:
            spread_pct = abs(distinct_fs[-1] - distinct_fs[0]) / max(distinct_fs[0], 1e-6) * 100.0
            if spread_pct > cfg.max_fs_drift_pct:
                timebase_conflict = True
        best_tc = max(
            tb_checks,
            key=lambda x: (x.anchor_score, -abs(x.drift_vs_nominal_pct or 0.0)),
        )
        rec_fs = best_tc.inferred_fs_hz
        selected_col = best_tc.col_index
        fs_drift_pct = best_tc.drift_vs_nominal_pct
        if fs_drift_pct is not None and abs(fs_drift_pct) > cfg.max_fs_drift_pct:
            timebase_conflict = True
            issues.append(
                f"检测到时基冲突：标称采样率 {nom_fs:.2f} Hz 与物理锚点最优时间列(第{selected_col}列)推算采样率 "
                f"{rec_fs:.2f} Hz 偏差 {fs_drift_pct:+.3f}%（>±{cfg.max_fs_drift_pct}%）；"
                f"最优时基下 2×工频落在 {best_tc.grid_2fl_peak_hz:.2f} Hz，高频包络命中 {best_tc.hf_grid_harmonic_hits} 个 50Hz 谐波"
            )
            recommendations.append(
                f"本次精诊自动切换至物理自校准采样率 {rec_fs:.2f} Hz；请向采集卡/CMS 厂商核实真实硬件时钟分频比"
            )
    elif nom_fs is not None:
        rec_fs = float(nom_fs)
        fs_drift_pct = 0.0
    else:
        raise ValueError("CSV 中既无有效时间轴列，又未提供标称采样率 nominal_fs")

    unit_in_header = _detect_unit_from_header(headers)
    unit_missing = unit_in_header is None
    vel_if_ms2 = _compute_vel_rms_from_acc(amp_ac, rec_fs, cfg.vel_band_hz)
    vel_if_g = vel_if_ms2 * 9.80665

    if not unit_missing:
        inferred_unit = unit_in_header
        unit_note = f"表头显式声明工程单位: {unit_in_header}"
    else:
        issues.append("CSV 表头未标注工程物理单位（缺失 m/s² / g / mm/s 声明）")
        recommendations.append("在 CMS 导出模板表头强制附加工程单位及传感器灵敏度元数据")
        if alarm_velocity_rms_mm_s is not None and alarm_velocity_rms_mm_s > 0:
            err_ms2 = abs(vel_if_ms2 - alarm_velocity_rms_mm_s) / alarm_velocity_rms_mm_s * 100.0
            err_g = abs(vel_if_g - alarm_velocity_rms_mm_s) / alarm_velocity_rms_mm_s * 100.0
            if err_ms2 <= cfg.alarm_closure_tol_pct and err_ms2 < err_g:
                inferred_unit = "m/s²"
                unit_note = (
                    f"按 m/s² 积分 10-1000Hz 速度 RMS={vel_if_ms2:.2f} mm/s，"
                    f"与报警值 {alarm_velocity_rms_mm_s:.3f} mm/s 偏差仅 {err_ms2:.1f}%，闭环反推量纲为 m/s²"
                )
            elif err_g <= cfg.alarm_closure_tol_pct and err_g < err_ms2:
                inferred_unit = "g"
                unit_note = (
                    f"按 g 积分 10-1000Hz 速度 RMS={vel_if_g:.2f} mm/s，"
                    f"与报警值 {alarm_velocity_rms_mm_s:.3f} mm/s 偏差仅 {err_g:.1f}%，闭环反推量纲为 g"
                )
            else:
                inferred_unit = "unknown"
                unit_note = (
                    f"按 m/s² 积分={vel_if_ms2:.2f} mm/s、按 g 积分={vel_if_g:.2f} mm/s，"
                    f"均与报警值 {alarm_velocity_rms_mm_s:.3f} mm/s 偏差超过 {cfg.alarm_closure_tol_pct}%，无法自动闭环确认量纲"
                )
                issues.append("报警速度值与波形积分速度无法闭环，请核对波形测点/采集时刻是否与报警一致")
        else:
            inferred_unit = "m/s²"
            unit_note = "表头缺单位且未提供相邻报警速度值，暂按 CMS 默认加速度量纲 m/s² 试算（待人工确认）"

    if not issues:
        status = "PASS"
    elif inferred_unit == "unknown":
        status = "BLOCK_INVALID"
    else:
        status = "WARN_CALIBRATED"

    result = FormatTimebaseAuditResult(
        status=status,
        source_name=source_name,
        n_samples=n_samples,
        header_cols=header_cols,
        data_cols=data_cols,
        header_mismatch=header_mismatch,
        unit_in_header=unit_in_header,
        unit_missing_in_header=unit_missing,
        inferred_unit=inferred_unit,
        unit_closure_note=unit_note,
        nominal_fs_hz=round(nom_fs, 2) if nom_fs is not None else None,
        recommended_fs_hz=round(rec_fs, 2),
        fs_drift_pct=round(fs_drift_pct, 3) if fs_drift_pct is not None else None,
        timebase_conflict=timebase_conflict,
        selected_time_col=selected_col,
        amplitude_col=amp_col,
        ac_rms=ac_rms,
        dc_mean=dc_mean,
        peak_to_peak=peak_to_peak,
        kurtosis_pearson=round(kurt, 4),
        stationarity_cv_pct=round(cv_pct, 2),
        vel_rms_if_ms2=vel_if_ms2,
        vel_rms_if_g=vel_if_g,
        issues=issues,
        recommendations=recommendations,
        timebase_checks=tb_checks,
        clipping_suspected=clipping_suspected,
        units_confirmed=not unit_missing or "闭环反推量纲" in unit_note,
    )

    if return_detail:
        return {"audit": result.to_dict(), "amp_ac": amp_ac}
    return result, amp_ac


def _source_md5(src: Union[str, Path, Sequence[str]], amp_ac: np.ndarray) -> str:
    if isinstance(src, (str, Path)):
        return hashlib.md5(Path(src).read_bytes()).hexdigest()
    return hashlib.md5(np.ascontiguousarray(amp_ac, dtype=np.float64).tobytes()).hexdigest()


def audit_triaxial_bundle(
    axis_sources: Dict[str, Union[str, Path, Sequence[str]]],
    nominal_fs: Optional[float] = None,
    alarm_velocity_rms_mm_s: Optional[float] = None,
    config: Optional[FormatAuditConfig] = None,
    return_detail: bool = False,
    *,
    acceleration_si: bool = False,
) -> Union[Tuple[TriaxialBundleAuditResult, Dict[str, np.ndarray]], Dict[str, Any]]:
    """
    [v3.2 P0 新增] Layer 1 多轴联合上传同源/重复防呆自检算子。

    功能：
    1. 逐轴执行 `audit_waveform_csv`（格式、时基、量纲与稳态校验）；
    2. 计算各轴文件 MD5 及两两波形最大绝对差与 Pearson 相关系数 |r|；
    3. 若任意两轴 MD5 相同、最大差 <= 1e-9 或 |r| >= 0.999：
       判定 `DUPLICATE_CHANNEL_BLOCK`，强制置空 `direction_ratio_vh` 与 `direction_ratio_a`
       并阻断 R6 三轴方向比融合，防止假三轴（V/H=1.0, A/max=1.0）误触发“轴向不对中”；
    4. 若多轴真实独立，自动计算可靠的 `V/H` 垂平比与 `A/max(V,H)` 轴向比供 R6 使用。
    """
    if not axis_sources:
        raise ValueError("axis_sources 不能为空，至少需提供一个通道的 CSV 输入")

    cfg = config or FormatAuditConfig()
    norm_sources: Dict[str, Union[str, Path, Sequence[str]]] = {
        _normalize_axis_key(k): v for k, v in axis_sources.items()
    }

    axis_audits: Dict[str, FormatTimebaseAuditResult] = {}
    axis_waves: Dict[str, np.ndarray] = {}
    axis_md5: Dict[str, str] = {}
    axis_vel_rms: Dict[str, float] = {}
    axis_acc_rms: Dict[str, float] = {}

    for ax, src in norm_sources.items():
        aud, amp_ac = audit_waveform_csv(
            src,
            nominal_fs=nominal_fs,
            alarm_velocity_rms_mm_s=alarm_velocity_rms_mm_s,
            config=cfg,
            return_detail=False,
        )
        if acceleration_si:
            if aud.inferred_unit not in {"m/s²", "mm/s²", "g", "mg"}:
                raise ValueError(f"{ax} 轴须提供加速度波形，当前单位为 {aud.inferred_unit}。")
            if aud.inferred_unit != "m/s²":
                scale = {"g": 9.80665, "mg": 0.00980665, "mm/s²": 0.001}[aud.inferred_unit]
                amp_ac = amp_ac * scale
                aud.ac_rms *= scale
                aud.dc_mean *= scale
                aud.peak_to_peak *= scale
                aud.vel_rms_if_ms2 *= scale
                aud.unit_closure_note += "；诊断已转换至 m/s²。"
        axis_audits[ax] = aud
        axis_waves[ax] = amp_ac
        axis_md5[ax] = _source_md5(src, amp_ac)
        axis_vel_rms[ax] = aud.vel_rms_if_ms2
        axis_acc_rms[ax] = aud.ac_rms

    axes = list(norm_sources.keys())
    primary_axis = "V" if "V" in axes else ("H" if "H" in axes else axes[0])

    pair_checks: List[TriaxialPairCheck] = []
    duplicate_pairs: List[str] = []
    issues: List[str] = []
    recommendations: List[str] = []

    for i in range(len(axes)):
        for j in range(i + 1, len(axes)):
            a1, a2 = axes[i], axes[j]
            w1, w2 = axis_waves[a1], axis_waves[a2]
            same_md5 = (axis_md5[a1] == axis_md5[a2])
            min_len = min(len(w1), len(w2))
            max_diff = float(np.max(np.abs(w1[:min_len] - w2[:min_len])))
            corr_mat = np.corrcoef(w1[:min_len], w2[:min_len])
            abs_r = float(abs(corr_mat[0, 1])) if np.isfinite(corr_mat[0, 1]) else 0.0
            is_dup = bool(same_md5 or max_diff <= 1e-9 or abs_r >= cfg.triaxial_dup_corr_threshold)
            pair_checks.append(TriaxialPairCheck(
                axis_1=a1,
                axis_2=a2,
                same_file_md5=same_md5,
                max_abs_diff=round(max_diff, 8),
                pearson_abs_r=round(abs_r, 6),
                is_duplicate=is_dup,
            ))
            if is_dup:
                duplicate_pairs.append(f"{a1}-{a2}")

    dup_detected = len(duplicate_pairs) > 0
    if dup_detected:
        issues.append(
            f"三轴防呆拦截（DUPLICATE_CHANNEL_BLOCK）：检测到同源/重复通道对 {duplicate_pairs}"
            f"（MD5 相同或波形相关系数 |r| >= {cfg.triaxial_dup_corr_threshold}），"
            "已自动阻断 R6 三轴方向比融合以防止误报轴向不对中/松动"
        )
        recommendations.append(
            "请检查 CMS 多轴导出逻辑，分别切换并重新导出真实的独立 A/H/V 三轴波形（确保各轴 MD5 不同）"
        )
        dir_valid = False
        ratio_vh: Optional[float] = None
        ratio_a: Optional[float] = None
        status = "DUPLICATE_CHANNEL_BLOCK"
    else:
        ratio_vh = None
        ratio_a = None
        if "V" in axis_vel_rms and "H" in axis_vel_rms and axis_vel_rms["H"] > 1e-9:
            ratio_vh = round(axis_vel_rms["V"] / axis_vel_rms["H"], 3)
        if "A" in axis_vel_rms and any(ax in axis_vel_rms for ax in ("V", "H")):
            radial_max = max(axis_vel_rms.get("V", 0.0), axis_vel_rms.get("H", 0.0))
            if radial_max > 1e-9:
                ratio_a = round(axis_vel_rms["A"] / radial_max, 3)
        dir_valid = (ratio_vh is not None) or (ratio_a is not None)

        sub_statuses = {aud.status for aud in axis_audits.values()}
        if "BLOCK_INVALID" in sub_statuses:
            status = "BLOCK_INVALID"
        elif "WARN_CALIBRATED" in sub_statuses:
            status = "WARN_CALIBRATED"
        else:
            status = "PASS"

    # 汇总各轴去重告警与建议
    for ax, aud in axis_audits.items():
        for iss in aud.issues:
            tag = f"[{ax}轴] {iss}"
            if tag not in issues:
                issues.append(tag)
        for rec in aud.recommendations:
            if rec not in recommendations:
                recommendations.append(rec)

    bundle_res = TriaxialBundleAuditResult(
        status=status,
        axes_provided=axes,
        primary_axis=primary_axis,
        duplicate_channels_detected=dup_detected,
        duplicate_pairs=duplicate_pairs,
        direction_ratios_valid=dir_valid,
        direction_ratio_vh=ratio_vh,
        direction_ratio_a=ratio_a,
        axis_md5={k: v[:12] for k, v in axis_md5.items()},
        axis_vel_rms_mm_s={k: round(v, 4) for k, v in axis_vel_rms.items()},
        axis_acc_rms_m_s2={k: round(v, 4) for k, v in axis_acc_rms.items()},
        pair_checks=pair_checks,
        axis_audits=axis_audits,
        issues=issues,
        recommendations=recommendations,
    )

    if return_detail:
        return {"triaxial_audit": bundle_res.to_dict(), "axis_waves": axis_waves}
    return bundle_res, axis_waves
