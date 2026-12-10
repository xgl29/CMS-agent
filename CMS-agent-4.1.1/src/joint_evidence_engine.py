"""
趋势与频谱联合证据引擎 (Joint Trend-Spectrum Evidence Engine — v3.6)

对应《CMS诊断程序_Agent迭代任务书》第二节核心要求：
1. 可追踪证据记录 (`EvidenceRecord`)：每条记录含设备、部件、测点、方向、时间/时间窗、时区、特征名、数值、单位、统计量、频带、来源组、质量标志及谱元数据；
2. 物理窗口拆分 (`split_trend_windows`)：拆分同工况基线窗、波形所在窗、报警/峰值窗，计算三轴速度与高频加速度中位数、波动范围、变化量和持续时间，并分析温度水平、变化速率与热滞后；
3. 同口径比对与同源核验：明确速度全带 RMS、单峰峰值、谱带能量占比(均方量/Parseval)定义；核对 v = 1000*a/(2*pi*f) 标度一致性并绑定同一 `source_group`，防止重复计分；
4. 事件级联合结论表 (`JointEventRecord`)：支持 4 类覆盖状态（同工况已覆盖 / 有波形但工况或数值冲突 / 事件时段无波形 / 输入不可比），为每个关键事件生成 6 列标准联合结论表；
5. 风险级别、故障支持程度、数据覆盖三分离，且参考线显式携带来源、适用机组与测量条件（缺项时保留“配置参考线”身份）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np


COVERAGE_LABELS_ZH = {
    "TIME_UNVERIFIED": "波形采集时刻未核实",
    "COVERED_SAME_REGIME": "同工况已覆盖",
    "WAVEFORM_REGIME_OR_VALUE_CONFLICT": "有波形但工况或数值冲突",
    "NO_WAVEFORM_IN_EVENT_WINDOW": "事件时段无波形",
    "INPUT_NOT_COMPARABLE": "输入不可比",
}


@dataclass
class SpectralMetadata:
    fs_hz: float
    n_samples: int
    window_fn: str = "Hanning"
    df_hz: float = 0.0
    amplitude_scale: str = "单边峰值(Peak) / 有效值(RMS)"
    calc_version: str = "CMS-V3.6"


@dataclass
class EvidenceRecord:
    """可追踪证据记录（趋势、波形、谱特征统一契约）。"""
    evidence_id: str
    asset_id: str
    component: str
    point_name: str
    axis: str                              # "A" | "V" | "H" | "Triaxial" | "Temp"
    time_or_window: str
    timezone: str
    feature_name: str
    value: Optional[float]
    unit: str
    statistic: str                         # "RMS" | "Peak" | "Median" | "Range" | "SharePct" | "Kurtosis" | "Slope"
    band_hz: str
    source_group: str                      # 同源波形特征共享同一 source_group，避免重复加分
    source_type: str                       # "waveform_32k" | "trend_10min" | "metadata"
    quality_flag: str = "VALID"            # "VALID" | "ESTIMATED_REGIME" | "UNCOMPARABLE" | "LOW_QUALITY" | "MISSING"
    note: str = ""
    spectral_meta: Optional[SpectralMetadata] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class JointEventRecord:
    """事件级趋势-频谱联合结论表条目（对应任务书第二节 6 列表）。"""
    event_id: str
    event_and_time: str
    trend_and_baseline_change: str
    paired_waveform_and_dt: str
    spectral_feature_and_axis: str
    coverage_status: str                   # 4 种标准枚举
    coverage_status_zh: str
    consistency_and_evidence_ids: str
    judgment_and_retest_condition: str
    joint_sentence: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReferenceLineMeta:
    """振动参考线元数据（禁止无来源的模糊参考线）。"""
    value_mm_s: float = 2.8
    source: str = "软件初始配置值；核对厂家设定、标准版本、联接形式、功率与支撑后方可作为本机区界"
    applicable_machine: str = "未提供本机额定功率与支撑类别（保留配置参考线身份）"
    measurement_condition: str = "10–1000 Hz 宽带速度有效值 RMS（稳态工况）"
    is_site_calibrated: bool = False

    def short_label(self) -> str:
        if self.is_site_calibrated:
            return f"现场参考线 {self.value_mm_s:.1f} mm/s ({self.source})"
        return f"配置参考线 {self.value_mm_s:.1f} mm/s"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _parse_ts_sec(ts: str) -> Optional[float]:
    try:
        s = str(ts).strip().replace("Z", "+00:00").replace("/", "-")
        return datetime.fromisoformat(s).timestamp()
    except Exception:
        return None


def _axis_stats(arr: Sequence[Optional[float]]) -> Dict[str, Optional[float]]:
    vals = [float(v) for v in arr if v is not None and np.isfinite(v)]
    if not vals:
        return {"count": 0, "median": None, "min": None, "max": None, "p25": None, "p75": None}
    a = np.array(vals, dtype=float)
    return {
        "count": len(vals),
        "median": round(float(np.median(a)), 3),
        "min": round(float(np.min(a)), 3),
        "max": round(float(np.max(a)), 3),
        "p25": round(float(np.percentile(a, 25)), 3),
        "p75": round(float(np.percentile(a, 75)), 3),
    }


def split_trend_physical_windows(
    snapshots: Sequence[Any],
    point_states: Sequence[str],
    alignment: Optional[Dict[str, Any]] = None,
    *,
    vel_alarm_threshold: float = 2.8,
    window_half_pts: int = 3,
    min_pts_for_lag: int = 12,
) -> Dict[str, Any]:
    """
    将整段趋势拆分为有物理意义的窗口：
    - same_regime_baseline（同工况基线窗）
    - waveform_window（波形所在窗口）
    - peak_or_alarm_window（峰值/报警窗口）
    并评估温度水平、变化速率与可观察热滞后。
    """
    n = len(snapshots)
    if n == 0:
        return {
            "has_trend": False,
            "regime_inference_mode": "no_trend_data",
            "regime_note": "无趋势数据，无法拆分物理窗口。",
            "windows": {},
            "temperature_analysis": {"status": "无温度数据"},
        }

    states = list(point_states) if len(point_states) == n else ["running_steady"] * n
    ts_secs = [_parse_ts_sec(getattr(s, "timestamp", "")) for s in snapshots]

    def _summarize_indices(idxs: List[int], label: str) -> Dict[str, Any]:
        if not idxs:
            return {"label": label, "count": 0}
        sub = [snapshots[i] for i in idxs]
        t_valid = [ts_secs[i] for i in idxs if ts_secs[i] is not None]
        dur_min = round((max(t_valid) - min(t_valid)) / 60.0, 1) if len(t_valid) >= 2 else 0.0
        return {
            "label": label,
            "count": len(idxs),
            "start_time": getattr(sub[0], "timestamp", ""),
            "end_time": getattr(sub[-1], "timestamp", ""),
            "duration_min": dur_min,
            "vel_mm_s": {
                "A": _axis_stats([getattr(s, "vel_a", None) for s in sub]),
                "V": _axis_stats([getattr(s, "vel_v", None) for s in sub]),
                "H": _axis_stats([getattr(s, "vel_h", None) for s in sub]),
            },
            "hf_acc_m_s2": {
                "A": _axis_stats([getattr(s, "hf_acc_a", None) for s in sub]),
                "V": _axis_stats([getattr(s, "hf_acc_v", None) for s in sub]),
                "H": _axis_stats([getattr(s, "hf_acc_h", None) for s in sub]),
            },
            "temp_c": _axis_stats([getattr(s, "temp_c", None) for s in sub]),
        }

    # 1. 同工况基线窗（优先取波形所在工况；若无匹配则取 running_steady）
    target_state = (alignment or {}).get("point_state") if (alignment and alignment.get("matched")) else "running_steady"
    base_idxs = [i for i, st in enumerate(states) if st == target_state]
    if not base_idxs:
        base_idxs = list(range(n))
    baseline_win = _summarize_indices(base_idxs, f"同工况基线窗({target_state})")

    # 2. 波形所在窗口（对齐点前后 ±window_half_pts 且同工况）
    wave_win: Dict[str, Any] = {"label": "波形所在窗口", "count": 0}
    if alignment and alignment.get("matched") and alignment.get("snapshot_index") is not None:
        wi = int(alignment["snapshot_index"])
        w_idxs = [
            i for i in range(max(0, wi - window_half_pts), min(n, wi + window_half_pts + 1))
            if states[i] == states[wi]
        ]
        wave_win = _summarize_indices(w_idxs, f"波形所在窗口(#{wi} 附近同工况)")
        wave_win["anchor_index"] = wi
        wave_win["anchor_timestamp"] = getattr(snapshots[wi], "timestamp", "")

    # 3. 峰值/报警窗口
    vel_max_arr = []
    for s in snapshots:
        vals = [v for v in (getattr(s, "vel_a", None), getattr(s, "vel_v", None), getattr(s, "vel_h", None)) if v is not None and np.isfinite(v)]
        vel_max_arr.append(max(vals) if vals else -1.0)
    peak_i = int(np.argmax(vel_max_arr)) if vel_max_arr else 0
    alarm_idxs = [i for i, v in enumerate(vel_max_arr) if v >= vel_alarm_threshold]
    if alarm_idxs:
        peak_win = _summarize_indices(alarm_idxs, f"超参考线报警窗口(>={vel_alarm_threshold:.1f} mm/s)")
        peak_win["is_alarm_exceeded"] = True
    else:
        p_idxs = [i for i in range(max(0, peak_i - 1), min(n, peak_i + 2))]
        peak_win = _summarize_indices(p_idxs, "趋势最大速度峰值窗口")
        peak_win["is_alarm_exceeded"] = False
    peak_win["peak_index"] = peak_i
    peak_win["peak_timestamp"] = getattr(snapshots[peak_i], "timestamp", "")
    peak_win["peak_values_mm_s"] = {
        "A": getattr(snapshots[peak_i], "vel_a", None),
        "V": getattr(snapshots[peak_i], "vel_v", None),
        "H": getattr(snapshots[peak_i], "vel_h", None),
    }
    peak_win["peak_state"] = states[peak_i]

    prior_idxs = [i for i in range(peak_i) if states[i] == states[peak_i]
                  and ts_secs[i] is not None and ts_secs[peak_i] is not None and ts_secs[i] < ts_secs[peak_i]]
    event_baseline = _summarize_indices(prior_idxs, f"峰前同状态基线({states[peak_i]})")
    peak_win["prior_baseline"] = event_baseline
    # 相对基线变化量（峰值点 vs 同工况基线中位数）
    delta_vs_base: Dict[str, Optional[float]] = {}
    for ax in ("A", "V", "H"):
        pv = peak_win["peak_values_mm_s"].get(ax)
        bm = event_baseline.get("vel_mm_s", {}).get(ax, {}).get("median")
        delta_vs_base[ax] = round(float(pv) - float(bm), 3) if (pv is not None and bm is not None) else None
    peak_win["delta_vs_baseline_mm_s"] = delta_vs_base

    # 4. 温度水平、变化速率与可观察热滞后
    temps = [getattr(s, "temp_c", None) for s in snapshots]
    valid_tv = [(ts_secs[i], float(temps[i]), vel_max_arr[i]) for i in range(n)
                if ts_secs[i] is not None and temps[i] is not None and np.isfinite(temps[i]) and vel_max_arr[i] >= 0]
    if len(valid_tv) >= 3:
        t_arr = np.array([x[0] for x in valid_tv], dtype=float)
        temp_arr = np.array([x[1] for x in valid_tv], dtype=float)
        v_arr = np.array([x[2] for x in valid_tv], dtype=float)
        span_h = max((t_arr[-1] - t_arr[0]) / 3600.0, 1e-6)
        temp_span = float(np.max(temp_arr) - np.min(temp_arr))
        rate_c_per_h = float((temp_arr[-1] - temp_arr[0]) / span_h)
        if len(valid_tv) >= min_pts_for_lag and temp_span >= 3.0 and float(np.std(v_arr)) > 0.05:
            best_lag = 0
            best_corr = 0.0
            for lag in range(0, min(6, len(valid_tv) // 3)):
                if lag == 0:
                    c = float(np.corrcoef(v_arr, temp_arr)[0, 1])
                else:
                    c = float(np.corrcoef(v_arr[:-lag], temp_arr[lag:])[0, 1])
                if np.isfinite(c) and abs(c) > abs(best_corr):
                    best_corr = c
                    best_lag = lag
            lag_note = (
                f"可观察热滞后约 {best_lag * 10} 分钟（温振滞后相关系数 r={best_corr:.2f}）"
                if abs(best_corr) >= 0.45 else
                f"当前窗口温变幅度 {temp_span:.1f}°C，未观察到显著热滞后耦合（最大 |r|={abs(best_corr):.2f}）"
            )
        else:
            lag_note = (
                f"当前窗口温度波动 {temp_span:.1f}°C（有效点 {len(valid_tv)} 个），采样跨度或温变幅度不足，无法判断热滞后关系"
            )
        temp_analysis = {
            "median_c": round(float(np.median(temp_arr)), 2),
            "min_c": round(float(np.min(temp_arr)), 2),
            "max_c": round(float(np.max(temp_arr)), 2),
            "rate_c_per_hour": round(rate_c_per_h, 3),
            "thermal_lag_assessment": lag_note,
        }
    else:
        temp_analysis = {
            "median_c": None,
            "rate_c_per_hour": None,
            "thermal_lag_assessment": "有效温度点不足 3 个，无法判断温度速率与热滞后关系",
        }

    return {
        "has_trend": True,
        "regime_inference_mode": "estimated_from_temp_vib",
        "regime_note": "仅输入温振快照（缺 PLC 转速/负荷/电流遥测），工况分段为基于温振特征的推定结果。",
        "windows": {
            "same_regime_baseline": baseline_win,
            "waveform_window": wave_win,
            "peak_or_alarm_window": peak_win,
        },
        "temperature_analysis": temp_analysis,
    }


def build_joint_trend_spectrum_evidence(
    pipeline_result: Dict[str, Any],
    snapshots: Optional[Sequence[Any]] = None,
    *,
    asset_id: str = "UNKNOWN",
    component: str = "主驱动机组",
    point_name: str = "监测测点",
    timezone: str = "Asia/Shanghai",
    reference_line: Optional[ReferenceLineMeta] = None,
    asset_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    构建 V3.6 可追踪证据表、口径说明、同源校验、事件级趋势-频谱联合结论表，
    以及分离的风险级别 / 故障支持程度 / 数据覆盖状态。
    """
    def _d(obj: Any) -> Dict[str, Any]:
        if obj is None:
            return {}
        return obj.to_dict() if hasattr(obj, "to_dict") else dict(obj)

    tri = _d(pipeline_result.get("triaxial_bundle_audit"))
    jnt = _d(pipeline_result.get("multiband_joint_rules"))
    snt = _d(pipeline_result.get("snapshot_sentinel"))
    aln = _d(pipeline_result.get("waveform_snapshot_alignment"))
    lf_acc = _d(pipeline_result.get("triaxial_lf_acceleration"))
    l2b = _d(pipeline_result.get("layer2_blind_bearing_screening"))
    per_ax_jnt = pipeline_result.get("per_axis_multiband_rules", {}) or {}

    ref = reference_line or ReferenceLineMeta()
    meta = dict(asset_metadata or {})
    fs_hz = float(jnt.get("fs_hz") or 25600.0)
    n_samples = int(tri.get("axis_audits", {}).get(tri.get("primary_axis", "V"), {}).get("n_samples", 32768))
    df_hz = round(fs_hz / max(n_samples, 1), 4)
    spec_meta = SpectralMetadata(
        fs_hz=round(fs_hz, 2),
        n_samples=n_samples,
        window_fn="Hanning（谱峰）/ 矩形窗 Parseval（频带 RMS）",
        df_hz=df_hz,
        amplitude_scale="速度谱与加速度谱为单边峰值(Peak)；频带指标为有效值(RMS)",
        calc_version="CMS-V3.6",
    )

    wave_ts = aln.get("waveform_timestamp") or aln.get("timestamp") or "32K短窗抓拍(未提供采集时钟)"
    wave_source_group = f"SRC_WAVE_{asset_id}_{str(wave_ts).replace(' ', '_').replace(':', '')}"
    trend_source_group = f"SRC_TREND_{asset_id}"

    evidence_records: List[EvidenceRecord] = []
    ev_seq = 1

    def _add_ev(**kwargs) -> str:
        nonlocal ev_seq
        eid = f"EV-{ev_seq:03d}"
        ev_seq += 1
        evidence_records.append(EvidenceRecord(evidence_id=eid, **kwargs))
        return eid

    # 1. 记录三轴波形速度全带 RMS 与全频加速度 RMS（同源绑定）
    vel_map = tri.get("axis_vel_rms_mm_s", {}) or {}
    acc_map = tri.get("axis_acc_rms_m_s2", {}) or {}
    wave_vel_eids: Dict[str, str] = {}
    for ax in ("A", "V", "H"):
        if ax in vel_map:
            wave_vel_eids[ax] = _add_ev(
                asset_id=asset_id, component=component, point_name=point_name, axis=ax,
                time_or_window=str(wave_ts), timezone=timezone,
                feature_name="速度全带有效值", value=round(float(vel_map[ax]), 3), unit="mm/s",
                statistic="RMS", band_hz="10–1000 Hz",
                source_group=wave_source_group, source_type="waveform_32k",
                quality_flag="VALID" if not tri.get("duplicate_channels_detected") else "LOW_QUALITY",
                note="由同源三轴加速度波形频域积分计算，与加速度谱同源。",
                spectral_meta=spec_meta,
            )
        if ax in acc_map:
            _add_ev(
                asset_id=asset_id, component=component, point_name=point_name, axis=ax,
                time_or_window=str(wave_ts), timezone=timezone,
                feature_name="全频加速度有效值", value=round(float(acc_map[ax]), 3), unit="m/s²",
                statistic="RMS", band_hz=f"去均值全窗，最高 {fs_hz/2000:.2f} kHz",
                source_group=wave_source_group, source_type="waveform_32k",
                quality_flag="VALID" if not tri.get("duplicate_channels_detected") else "LOW_QUALITY",
                note="全频加速度 RMS 与厂家趋势“高频加速度”滤波器带宽可能不同，未获厂家频带定义前暂停定量偏差判定。",
                spectral_meta=spec_meta,
            )

    # 2. 记录低频主导峰及同源 v = 1000*a/(2*pi*f) 标度交叉验证
    top_lfa = (lf_acc.get("global_top_peaks") or [{}])[0]
    dom_peak_hz = float(top_lfa.get("freq_hz") or jnt.get("band_lf", {}).get("dominant_peak_hz") or 0.0)
    dom_peak_ax = str(top_lfa.get("dominant_axis") or max(vel_map, key=vel_map.get, default="A"))
    dom_acc_pk = float(top_lfa.get("acc_peak_m_s2") or 0.0)
    dom_vel_pk_calc = (1000.0 * dom_acc_pk / (2.0 * math.pi * dom_peak_hz)) if (dom_peak_hz > 0 and dom_acc_pk > 0) else 0.0

    # 从对应轴的 multiband_joint_rules 获取该轴速度峰值/占比（兼容 lf_band / band_lf / R1 规则指标）
    ax_jnt = _d(per_ax_jnt.get(dom_peak_ax)) or jnt
    ax_lf = ax_jnt.get("lf_band") or ax_jnt.get("band_lf") or {}
    dom_vel_rms_contrib = float(ax_lf.get("dominant_peak_amp") or 0.0)
    dom_vel_share_pct = float(ax_lf.get("extra", {}).get("dom_vel_energy_share_pct") or 0.0)
    if dom_vel_rms_contrib == 0.0 or dom_vel_share_pct == 0.0:
        for _rh in ax_jnt.get("rule_hits", []):
            if _rh.get("rule_id") == "R1_LF_DOMINANT_VELOCITY":
                _tm = _rh.get("triggered_metrics", {})
                if dom_vel_share_pct == 0.0:
                    dom_vel_share_pct = float(_tm.get("share_pct") or 0.0)
                if dom_vel_rms_contrib == 0.0 and _tm.get("vel_rms") and dom_vel_share_pct > 0:
                    dom_vel_rms_contrib = round(float(_tm["vel_rms"]) * math.sqrt(dom_vel_share_pct / 100.0), 2)

    band = pipeline_result.get("peak_velocity_band")
    if band:
        band_text = f"{band['low_hz']:.2f}–{band['high_hz']:.2f} Hz 窄带速度 RMS {band['rms_mm_s']:.3f} mm/s，占总速度均方 {band['share_pct']:.1f}%"
    else:
        band_text = "该轴此峰的窄带速度积分未算"
    peak_eid = _add_ev(
        asset_id=asset_id, component=component, point_name=point_name, axis=dom_peak_ax,
        time_or_window=str(wave_ts), timezone=timezone,
        feature_name="低频窄带主峰（同源加速度/速度标度核对）",
        value=round(dom_peak_hz, 2), unit="Hz",
        statistic="Peak", band_hz="10–1000 Hz",
        source_group=wave_source_group, source_type="waveform_32k",
        quality_flag="VALID",
        note=(
            f"{dom_peak_ax}轴主峰 {dom_peak_hz:.2f} Hz：加速度单边峰值 {dom_acc_pk:.2f} m/s²，"
            f"按同窗等标度正弦换算 v=1000a/(2πf)={dom_vel_pk_calc:.2f} mm/s（{band_text}）。速度峰与加速度峰同源，仅作标度交叉核对，不作两项独立证据。"
        ),
        spectral_meta=spec_meta,
    )

    # 3. 物理窗口拆分与事件级联合结论表
    snaps_list = list(snapshots) if snapshots else []
    pt_states = snt.get("point_states", []) if snt else []
    win_split = split_trend_physical_windows(
        snaps_list, pt_states, aln, vel_alarm_threshold=ref.value_mm_s
    )

    events: List[JointEventRecord] = []
    mf_hf_band = meta.get("manufacturer_hf_band_hz")
    comparable_hf_note = (
        f"厂家高频加速度频带={mf_hf_band[0]}–{mf_hf_band[1]} Hz"
        if mf_hf_band else "缺少厂家高频加速度滤波频带定义（仅可比对方向趋势，暂停高频加速度定量偏差判定）"
    )

    if win_split.get("has_trend"):
        wins = win_split["windows"]
        base_w = wins["same_regime_baseline"]
        peak_w = wins["peak_or_alarm_window"]
        wave_w = wins["waveform_window"]

        # 记录趋势峰值点证据
        p_ts = peak_w.get("peak_timestamp", "")
        p_vals = peak_w.get("peak_values_mm_s", {})
        p_ax = max(("A", "V", "H"), key=lambda k: p_vals.get(k) if p_vals.get(k) is not None else -1.0)
        p_val = p_vals.get(p_ax)
        base_med = peak_w["prior_baseline"].get("vel_mm_s", {}).get(p_ax, {}).get("median")
        p_delta = peak_w.get("delta_vs_baseline_mm_s", {}).get(p_ax)

        peak_trend_eid = _add_ev(
            asset_id=asset_id, component=component, point_name=point_name, axis=p_ax,
            time_or_window=str(p_ts), timezone=timezone,
            feature_name="趋势最大速度快照", value=round(float(p_val), 3) if p_val is not None else None,
            unit="mm/s", statistic="RMS(10min快照)", band_hz="10–1000 Hz(待核对仪表带宽)",
            source_group=trend_source_group, source_type="trend_10min",
            quality_flag="ESTIMATED_REGIME",
            note=f"同工况基线中位数={base_med} mm/s，变化量={p_delta:+.3f} mm/s" if (base_med is not None and p_delta is not None) else "",
        )

        # 判断峰值事件是否有波形覆盖
        aln_idx = aln.get("snapshot_index") if aln.get("matched") else None
        peak_idx = peak_w.get("peak_index")
        aln_ts = aln.get("timestamp", "")
        dt_peak_wave_min: Optional[float] = None
        if p_ts and aln_ts:
            t1, t2 = _parse_ts_sec(p_ts), _parse_ts_sec(aln_ts)
            if t1 is not None and t2 is not None:
                dt_peak_wave_min = abs(t2 - t1) / 60.0

        tol_min = float(aln.get("allowed_tolerance_min", 15.0))
        peak_covered = (
            aln.get("matched", False)
            and (
                (dt_peak_wave_min is not None and dt_peak_wave_min <= tol_min)
                or (aln_idx is not None and peak_idx is not None and aln_idx == peak_idx)
            )
        )

        # 事件 1：趋势峰值/报警事件（如 13:39）
        if not peak_covered:
            p_status = "NO_WAVEFORM_IN_EVENT_WINDOW"
            dt_desc = f"无配对波形（最近可用波形位于 {aln_ts}，相距 {dt_peak_wave_min:.0f} 分钟 > 允许容差 {tol_min:.0f} 分钟）" if (aln_ts and dt_peak_wave_min is not None) else "该峰值时刻无可用波形"
            p_reason = (
                f"事件时段无波形覆盖（{peak_trend_eid}）；禁止将 {aln_ts or '其他时刻'} 的稳态波形特征外推归因于 {p_ts} 峰值时刻。"
            )
            p_judge = (
                f"仅可确认趋势 {p_ax}轴瞬时峰值 {p_val:.2f} mm/s（相对基线 {p_delta:+.2f} mm/s，"
                f"{'超过' if (p_val or 0) >= ref.value_mm_s else '未越'}{ref.short_label()}）；需在下次同工况峰值触发时补采同步三轴波形。"
                if (p_val is not None and p_delta is not None) else "需补采峰值时刻同步三轴波形。"
            )
            p_sent = (
                f"{p_ts} 趋势 {p_ax}轴速度达 {p_val:.2f} mm/s（相对同工况基线中位 {base_med:.2f} mm/s 变化 {p_delta:+.2f} mm/s），"
                f"但该时刻无配对波形（最近波形在 {aln_ts or '无'}），因此状态为【事件时段无波形】，不将其他时刻频谱归因于本峰值，建议配置超限自动抓波复核。"
                if (p_val is not None and base_med is not None and p_delta is not None) else p_judge
            )
            if aln.get("match_method") == "value_similarity_candidates":
                p_status = "TIME_UNVERIFIED"
                dt_desc = "波形没有绝对时间，无法计算与此事件的时间差"
                p_reason = "趋势峰值已测；此事件的波形覆盖状态未知。"
                p_sent = f"{p_ts} 为趋势峰值时刻；波形归属待补证。{p_judge}"
            events.append(JointEventRecord(
                event_id="EVT-01",
                event_and_time=f"趋势速度峰值事件（{p_ts}，{peak_w.get('peak_state', '推定工况')}）",
                trend_and_baseline_change=(
                    f"{p_ax}轴 {p_val:.2f} mm/s（A={p_vals.get('A')}, V={p_vals.get('V')}, H={p_vals.get('H')} mm/s）；"
                    f"同工况基线中位 {base_med:.2f} mm/s，变化 {p_delta:+.2f} mm/s"
                    if (p_val is not None and base_med is not None and p_delta is not None) else "数据不全"
                ),
                paired_waveform_and_dt=dt_desc,
                spectral_feature_and_axis="缺少可归属于该事件的频谱",
                coverage_status=p_status,
                coverage_status_zh=COVERAGE_LABELS_ZH[p_status],
                consistency_and_evidence_ids=p_reason,
                judgment_and_retest_condition=p_judge,
                joint_sentence=p_sent,
            ))

        # 事件 2：波形配对复验窗口（如 15:49）
        if aln.get("matched"):
            snap_v = aln.get("snapshot_vel_mm_s", {})
            wave_v = aln.get("waveform_vel_mm_s", {})
            # 同口径同方向速度差检查
            max_rel_vel_diff = 0.0
            comp_parts = []
            for ax in ("A", "V", "H"):
                sv, wv = snap_v.get(ax), wave_v.get(ax)
                if sv is not None and wv is not None and sv > 0.1:
                    rel = abs(wv - sv) / sv * 100.0
                    max_rel_vel_diff = max(max_rel_vel_diff, rel)
                    comp_parts.append(f"{ax}轴:趋势{sv:.2f}/波形{wv:.2f} mm/s")
            cross_regime = bool(aln.get("cross_regime_conflict", False))
            if tri.get("duplicate_channels_detected"):
                w_status = "INPUT_NOT_COMPARABLE"
                w_reason = f"三轴通道存在同源重复，输入不可比（{peak_eid}）。"
            elif cross_regime or max_rel_vel_diff > 20.0:
                w_status = "WAVEFORM_REGIME_OR_VALUE_CONFLICT"
                w_reason = (
                    f"波形与趋势同口径速度最大偏差 {max_rel_vel_diff:.1f}% 或存在跨启停/工况冲突"
                    f"（{peak_eid}, {wave_vel_eids.get(dom_peak_ax, '')}）；{comparable_hf_note}。"
                )
            else:
                w_status = "COVERED_SAME_REGIME"
                w_reason = (
                    f"同工况（{aln.get('point_state_zh')}）下趋势与波形 10–1000 Hz 速度口径一致（最大轴偏差 {max_rel_vel_diff:.1f}%，"
                    f"{'；'.join(comp_parts)}；证据 {peak_eid}、{wave_vel_eids.get(dom_peak_ax, '')}）；{comparable_hf_note}。"
                )

            match_method = aln.get("match_method", "value_similarity_fallback")
            dt_sec = aln.get("time_diff_sec")
            if match_method.startswith("timestamp") and dt_sec is not None:
                pair_desc = f"时间戳匹配快照 #{aln_idx}（{aln_ts}，时间差 {dt_sec:.0f}s，允许容差 {tol_min:.0f}min）"
            else:
                pair_desc = (
                    f"按数值相似度辅助匹配至快照 #{aln_idx}（{aln_ts}，指标平均偏差 {aln.get('mean_relative_diff_pct', 0):.2f}%；"
                    f"注意：仅作数值辅助匹配，不代表时钟同步精度）"
                )

            w_dom_v = wave_v.get(dom_peak_ax, 0.0)
            w_judge = (
                f"本窗可确认 {dom_peak_ax}轴存在 {dom_peak_hz:.1f} Hz 窄带响应（速度 RMS={w_dom_v:.2f} mm/s，"
                f"{'超过' if w_dom_v >= ref.value_mm_s else '未越'}{ref.short_label()}），但单次波形仅代表本窗口，"
                f"根因须结合实测转速、传动部件台账及多测点同频对比复核。"
            )
            w_sent = (
                f"{aln_ts}（{aln.get('point_state_zh')}，机温 {aln.get('temp_c')}°C）配对波形与趋势同口径速度相符"
                f"（{dom_peak_ax}轴 {w_dom_v:.2f} mm/s），检出 {dom_peak_ax}轴 {dom_peak_hz:.1f} Hz 窄带主峰（加速度峰值 {dom_acc_pk:.2f} m/s²），"
                f"当前状态【{COVERAGE_LABELS_ZH[w_status]}】，可确认窄带响应存在但根因待多点与转速复核。"
            )
            events.append(JointEventRecord(
                event_id=f"EVT-{len(events)+1:02d}",
                event_and_time=f"例行复验波形配对窗口（{aln_ts}，{aln.get('point_state_zh')}）",
                trend_and_baseline_change=(
                    f"快照 #{aln_idx}：A={snap_v.get('A')}, V={snap_v.get('V')}, H={snap_v.get('H')} mm/s，"
                    f"机温 {aln.get('temp_c')}°C（同工况基线 A中位={base_w.get('vel_mm_s', {}).get('A', {}).get('median')} mm/s）"
                ),
                paired_waveform_and_dt=pair_desc,
                spectral_feature_and_axis=(
                    f"{dom_peak_ax}轴主峰 {dom_peak_hz:.1f} Hz（加速度峰值 {dom_acc_pk:.2f} m/s²，"
                    f"换算速度峰值 {dom_vel_pk_calc:.2f} mm/s，{band_text}）"
                ),
                coverage_status=w_status,
                coverage_status_zh=COVERAGE_LABELS_ZH[w_status],
                consistency_and_evidence_ids=w_reason,
                judgment_and_retest_condition=w_judge,
                joint_sentence=w_sent,
            ))
        else:
            w_status = "WAVEFORM_REGIME_OR_VALUE_CONFLICT" if aln.get("cross_regime_conflict") else "NO_WAVEFORM_IN_EVENT_WINDOW"
            if aln.get("match_method") == "value_similarity_candidates":
                w_status = "TIME_UNVERIFIED"
            events.append(JointEventRecord(
                event_id=f"EVT-{len(events)+1:02d}",
                event_and_time=f"独立波形抓拍（{wave_ts}）",
                trend_and_baseline_change="波形与趋势未能完成有效同工况对齐（" + str(aln.get("reason", "未匹配")) + "）",
                paired_waveform_and_dt=str(aln.get("reason", "未对齐")),
                spectral_feature_and_axis=f"{dom_peak_ax}轴主峰 {dom_peak_hz:.1f} Hz（{dom_acc_pk:.2f} m/s²）",
                coverage_status=w_status,
                coverage_status_zh=COVERAGE_LABELS_ZH[w_status],
                consistency_and_evidence_ids=f"未完成趋势-波形同工况配对（{peak_eid}），禁止跨时段归因。",
                judgment_and_retest_condition="核对双方时钟与采集工况后重新补采配对波形。",
                joint_sentence=f"波形（{wave_ts}）与趋势未完成同工况配对，状态【{COVERAGE_LABELS_ZH[w_status]}】，仅独立记录 {dom_peak_ax}轴 {dom_peak_hz:.1f} Hz 谱峰。",
            ))
    else:
        # 无趋势数据时的独立波形事件
        w_status = "INPUT_NOT_COMPARABLE" if tri.get("duplicate_channels_detected") else "COVERED_SAME_REGIME"
        events.append(JointEventRecord(
            event_id="EVT-01",
            event_and_time=f"独立三轴波形抓拍（{wave_ts}，无历史趋势表）",
            trend_and_baseline_change="未提供 10 分钟趋势数据，无法计算相对基线变化与持续时间",
            paired_waveform_and_dt="仅单次三轴波形输入",
            spectral_feature_and_axis=f"{dom_peak_ax}轴主峰 {dom_peak_hz:.1f} Hz（加速度峰值 {dom_acc_pk:.2f} m/s²，速度 RMS={vel_map.get(dom_peak_ax, 0):.2f} mm/s）",
            coverage_status=w_status,
            coverage_status_zh=COVERAGE_LABELS_ZH[w_status],
            consistency_and_evidence_ids=f"单次波形仅代表抓拍瞬间（{peak_eid}），不得推断持续性或趋势变化。",
            judgment_and_retest_condition="接入同测点 10 分钟温振趋势与同工况历史基线后复核。",
            joint_sentence=f"本次仅输入单次三轴波形（{dom_peak_ax}轴 {vel_map.get(dom_peak_ax, 0):.2f} mm/s，主峰 {dom_peak_hz:.1f} Hz），无趋势覆盖，禁止推断趋势持续或加剧。",
        ))

    # 4. 三分离输出：风险级别 / 故障支持程度 / 数据覆盖
    max_vel_wave = max((float(v) for v in vel_map.values()), default=0.0)
    max_vel_trend = 0.0
    if win_split.get("has_trend"):
        pv = win_split["windows"]["peak_or_alarm_window"].get("peak_values_mm_s", {})
        max_vel_trend = max((float(v) for v in pv.values() if v is not None), default=0.0)
    eval_vel = max(max_vel_wave, max_vel_trend)
    has_imp = bool(l2b.get("has_periodic_impact", False))

    if eval_vel >= ref.value_mm_s and (eval_vel >= 1.6*ref.value_mm_s or has_imp):
        risk_tier = "高度关注"
        risk_statement = f"速度（峰值 {eval_vel:.2f} mm/s）已超过{ref.short_label()}，存在较高运行风险"
    elif eval_vel >= ref.value_mm_s or has_imp:
        risk_tier = "中度关注"
        risk_statement = (f"速度峰值 {eval_vel:.2f} mm/s 达到{ref.short_label()}，需近期复核" if eval_vel >= ref.value_mm_s
                          else f"速度峰值 {eval_vel:.2f} mm/s 低于{ref.short_label()}；包络周期性触发跟踪，来源待核验")
    elif eval_vel >= 1.5:
        risk_tier = "轻度关注"
        risk_statement = f"速度未越{ref.short_label()}（趋势峰值 {max_vel_trend:.2f} / 波形主轴 {max_vel_wave:.2f} mm/s），但存在需要跟踪的 {dom_peak_ax}轴窄带响应（{dom_peak_hz:.1f} Hz）" if max_vel_trend > 0 else f"速度未越{ref.short_label()}（波形主轴 {max_vel_wave:.2f} mm/s），存在需要跟踪的 {dom_peak_ax}轴窄带响应（{dom_peak_hz:.1f} Hz）"
    else:
        risk_tier = "常规跟踪"
        risk_statement = f"速度处于较低水平（{eval_vel:.2f} mm/s < {ref.value_mm_s:.1f} mm/s），未越{ref.short_label()}"

    cov_statuses = [e.coverage_status for e in events]
    if "INPUT_NOT_COMPARABLE" in cov_statuses:
        overall_cov = "输入不可比（存在通道重复或量纲/频带不匹配）"
    elif "WAVEFORM_REGIME_OR_VALUE_CONFLICT" in cov_statuses:
        overall_cov = "有波形但工况或数值存在冲突（需核对时钟与工况）"
    elif "TIME_UNVERIFIED" in cov_statuses:
        overall_cov = "波形采集时刻未核实，趋势峰值覆盖未知"
    elif "NO_WAVEFORM_IN_EVENT_WINDOW" in cov_statuses and "COVERED_SAME_REGIME" in cov_statuses:
        overall_cov = "局部覆盖（复验稳态窗同工况已覆盖，但趋势峰值时刻无波形）"
    elif "NO_WAVEFORM_IN_EVENT_WINDOW" in cov_statuses:
        overall_cov = "事件时段无波形覆盖"
    else:
        overall_cov = "同工况已覆盖（仅代表当前配对窗口）"

    # 频率来源核验（实测转速 & 叶片数）
    measured_rpm = meta.get("measured_rpm")
    blade_count = meta.get("blade_count")
    freq_source_check: Dict[str, Any] = {
        "dominant_peak_hz": round(dom_peak_hz, 2),
        "dominant_axis": dom_peak_ax,
        "df_hz": df_hz,
        "measured_rpm": measured_rpm,
        "blade_count": blade_count,
        "status": "来源未明（缺实测转速或叶片数）",
        "detail": "",
    }
    if measured_rpm is not None and measured_rpm > 0:
        fr_hz = float(measured_rpm) / 60.0
        tol_1x = max(1.5 * df_hz, 0.02 * fr_hz)
        freq_source_check["shaft_1x_hz"] = round(fr_hz, 3)
        if blade_count is not None and int(blade_count) > 0:
            bpf_hz = int(blade_count) * fr_hz
            tol_bpf = max(2.0 * df_hz, 0.025 * bpf_hz)
            freq_source_check["bpf_hz"] = round(bpf_hz, 2)
            # 检查 1x BPF 或 2x BPF
            if abs(dom_peak_hz - bpf_hz) <= tol_bpf:
                freq_source_check["status"] = "吻合 1×叶频 (BPF) 激励候选"
                freq_source_check["detail"] = f"主峰 {dom_peak_hz:.2f} Hz 落入 1×BPF={bpf_hz:.2f}±{tol_bpf:.2f} Hz 容差内，支持水力/气动叶频激励；是否存在结构放大仍需跨工况或多点幅相验证。"
            elif abs(dom_peak_hz - 2.0 * bpf_hz) <= 1.5 * tol_bpf:
                freq_source_check["status"] = "吻合 2×叶频 (2×BPF) 激励候选"
                freq_source_check["detail"] = f"主峰 {dom_peak_hz:.2f} Hz 落入 2×BPF={2*bpf_hz:.2f}±{1.5*tol_bpf:.2f} Hz 容差内，支持叶频倍频水力激励；结构共振放大需另行多点验证。"
            elif abs(dom_peak_hz - fr_hz) <= tol_1x:
                freq_source_check["status"] = "吻合 1×转频"
                freq_source_check["detail"] = f"主峰 {dom_peak_hz:.2f} Hz 与实测转频 1X={fr_hz:.2f} Hz 吻合。"
            else:
                freq_source_check["status"] = "非 1×转频亦非 1×/2×叶频"
                freq_source_check["detail"] = f"主峰 {dom_peak_hz:.2f} Hz 与实测 1X={fr_hz:.2f} Hz、BPF={bpf_hz:.2f} Hz 均不吻合，需排查其他阶次、电磁谐波或外部激励。"
        else:
            freq_source_check["status"] = "有实测转速但缺叶片数（无法核验叶频 BPF）"
            freq_source_check["detail"] = f"实测转频 1X={fr_hz:.2f} Hz，主峰 {dom_peak_hz:.2f} Hz 约为 {dom_peak_hz/fr_hz:.2f}×转频；补录叶轮叶片数后可核验是否等于叶频。"
    else:
        freq_source_check["detail"] = (
            f"缺失实测转速与叶片数台账，保留 {dom_peak_ax}轴 {dom_peak_hz:.1f} Hz 窄带主峰为“激励来源未明”（不代填额定转速）。"
        )

    routing=pipeline_result.get("component_routing")
    if routing and ("fluid" not in routing["scope_tags"] or "screw" in routing["scope_tags"]):
        freq_source_check["status"]="由对应轴和传动台账核验主峰来源"
        freq_source_check["bpf_hz"]=None
        freq_source_check["detail"]=routing["scope_note"]+" 需对照："+"；".join(routing["required_priors"])
    return {
        "evidence_records": [e.to_dict() for e in evidence_records],
        "spectral_metadata": asdict(spec_meta),
        "window_split": win_split,
        "joint_events": [e.to_dict() for e in events],
        "reference_line": ref.to_dict(),
        "risk_assessment": {
            "risk_tier": risk_tier,
            "risk_statement": risk_statement,
            "data_coverage_summary": overall_cov,
            "fault_support_summary": "故障根因待验证（需以可区分复测证据升级）",
        },
        "frequency_source_check": freq_source_check,
        "metric_definitions": {
            "velocity_fullband_rms": "10–1000 Hz 频域积分速度有效值 RMS (mm/s)，由同源加速度波形经 1/(2πf) 积分并按 Parseval 均方和开方得到。",
            "single_peak_amplitude": "Hanning 窗单边谱峰峰值 (Peak，单位 mm/s 或 m/s²)；同窗同频正弦分量满足 v = 1000·a/(2πf)，仅用于标度核对，不重复计为两项独立证据。",
            "band_energy_share": "按加速度均方量（RMS²）计算各频段占全频总均方能量（0.5 Hz–Nyquist）的百分比，分母为全频加速度总均方值。",
            "hf_trend_vs_waveform_acc": comparable_hf_note,
        },
    }
