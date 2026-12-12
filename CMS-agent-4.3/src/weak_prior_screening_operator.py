"""
Layer 2 (L1 Weak-Prior Screening): 弱先验模糊精诊算子 (Weak-Prior / Blind Waveform Screening — V3.3 Production Module)

专为“工厂暂时仅能提供电机额定转速，缺少实测转速、轴承型号与齿轮齿数”的冷启动阶段设计：
严格坚守 V3 底线：
- 绝不将额定转速冒充实测转速（明确标记 `speed_tier="rated_guided"`，与算子01的 `verified` 严格隔离）；
- 变频电机（VFD）严禁套用额定转速滑差窗，直接拦截降级；
- 绝不伪造任何故障百分比，无轴承型号时绝不硬猜外圈/内圈/滚动体部件定性；
- [v3.2 P0] `blind_bearing_screening` 增加 50Hz 工频整数倍电磁谐波屏蔽 + Layer 1 R3 电磁频带黑名单联动，
  并支持传入 `known_fr_hz` 区分“与转频同步的碰摩/润滑调制”与“非同步滚动轴承剥落冲击”；
- [v3.2 P1] `infer_rated_guided_speed` 增加 `driven_shaft_rpm` 入参；
- [v3.3 P0 新增] `blind_bearing_screening` 支持接收 Layer 1 动态识别的变频非 50Hz 电磁调制频率列表 `em_modulation_freqs_hz`
  （如 2f_e = 67.15 Hz 及其倍频 134.3/201.5 Hz），并新增时域/带内峭度硬门控（`min_impact_kurtosis=2.05`），
  彻底杜绝将低峭度（如 Kurtosis=1.91）平稳变频载波调制误报为滚动轴承局部剥落冲击。
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np
from scipy import signal, stats
from order_energy_operator import samples, spectrum, harmonic_energy
from bearing_envelope_operator import envelope


def _infer_sync_rpm_50hz(nameplate_rpm: float) -> float:
    """根据 50Hz 工频异步电机额定转速推断同步转速 (3000/1500/1000/750/600 r/min)"""
    sync_candidates = [3000.0, 1500.0, 1000.0, 750.0, 600.0, 500.0]
    valid = [s for s in sync_candidates if s >= nameplate_rpm * 0.99]
    if valid:
        return min(valid)
    return nameplate_rpm * 1.02


@dataclass
class RatedGuidedSpeedResult:
    """L1 额定转速滑差窗 / 已知从动轴转频引导候选转频与阶次筛查输出"""
    status: str                                 # "筛查级候选（缺实测转速）" | "已知从动轴转频引导复核" | "待补证"
    speed_tier: str                             # "rated_guided" | "known_driven_shaft_guided" | "unknown"
    is_vfd: bool
    nameplate_rpm: Optional[float]
    inferred_sync_rpm: Optional[float]
    slip_window_hz: List[float]
    candidate_fr_hz: Optional[float]
    harmonic_corroboration_hits: int            # 2X / 3X 谱峰佐证命中数 (0~2)
    order_screening: Dict[str, Any] = field(default_factory=dict)
    evidence_summary: str = ""
    missing_evidence: List[str] = field(default_factory=list)
    audit_trail: List[str] = field(default_factory=list)
    next_check: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def infer_rated_guided_speed(
    vel_wave: Sequence[float],
    fs: float,
    nameplate_rpm: Optional[float],
    velocity_band: Sequence[float],
    *,
    is_vfd: bool = False,
    driven_shaft_rpm: Optional[float] = None,
    unit: str = "mm/s",
    quality: str = "validated",
    direction: str = "V",
) -> RatedGuidedSpeedResult:
    """
    L1 弱先验算子 A：额定转速滑差窗（或已知从动轴转频）引导候选转频与阶次筛查。
    """
    audit: List[str] = []
    missing: List[str] = []
    use_driven_mode = (
        driven_shaft_rpm is not None
        and np.isfinite(driven_shaft_rpm)
        and driven_shaft_rpm > 0
    )

    if unit != "mm/s":
        missing.append(f"速度波形单位须为 'mm/s'，当前为 {unit!r}")
    if quality != "validated":
        missing.append(f"波形质量未通过 ({quality!r})")
    if not use_driven_mode:
        if is_vfd:
            missing.append("变频电机（VFD）实际运行频率可变，严禁使用额定转速滑差窗反推转频")
            audit.append("VFD 门控拦截：变频驱动必须接入变频器频率或实测转速。")
        if nameplate_rpm is None or not np.isfinite(nameplate_rpm) or nameplate_rpm <= 0:
            missing.append("缺少有效的电机铭牌额定转速 nameplate_rpm")

    if missing:
        return RatedGuidedSpeedResult(
            status="待补证",
            speed_tier="unknown",
            is_vfd=is_vfd,
            nameplate_rpm=nameplate_rpm,
            inferred_sync_rpm=None,
            slip_window_hz=[],
            candidate_fr_hz=None,
            harmonic_corroboration_hits=0,
            evidence_summary="L1 额定转速引导未通过门控，不输出候选阶次。",
            missing_evidence=missing,
            audit_trail=audit,
            next_check="补录变频器运行频率或使用激光测速仪/键相实测转速后重试",
        )

    a = samples(vel_wave, fs)
    f, p = spectrum(a, fs)
    df = fs / len(a)

    if use_driven_mode:
        f_driven = float(driven_shaft_rpm) / 60.0
        sync_rpm = None
        win_lo = max(float(velocity_band[0]), f_driven * 0.97)
        win_hi = min(float(velocity_band[1]), f_driven * 1.03)
        audit.append(
            f"已知从动轴转速模式：{driven_shaft_rpm:.1f} r/min ({f_driven:.3f} Hz)，"
            f"采用 ±3% 窄锁定窗 [{win_lo:.2f}, {win_hi:.2f}] Hz（跳过电机极对数同步速推断）。"
        )
    else:
        sync_rpm = _infer_sync_rpm_50hz(float(nameplate_rpm))
        f_rated = float(nameplate_rpm) / 60.0
        f_sync = sync_rpm / 60.0
        win_lo = max(float(velocity_band[0]), f_rated * 0.95)
        win_hi = min(float(velocity_band[1]), f_sync * 1.005)
        audit.append(
            f"工频定速机额定转速 {nameplate_rpm:.1f} r/min（推断同步速 {sync_rpm:.0f} r/min），滑差窗 [{win_lo:.2f}, {win_hi:.2f}] Hz。"
        )

    mask = (f >= win_lo) & (f <= win_hi)
    if not np.any(mask):
        return RatedGuidedSpeedResult(
            status="待补证",
            speed_tier="unknown",
            is_vfd=is_vfd,
            nameplate_rpm=float(nameplate_rpm) if nameplate_rpm is not None else None,
            inferred_sync_rpm=sync_rpm,
            slip_window_hz=[round(win_lo, 3), round(win_hi, 3)],
            candidate_fr_hz=None,
            harmonic_corroboration_hits=0,
            evidence_summary="搜索窗内无有效频点（频带或分辨率不足）。",
            missing_evidence=["有效通带未覆盖目标转速搜索窗"],
            audit_trail=audit,
            next_check="检查速度波形采样率与有效通带配置",
        )

    sub_f = f[mask]
    sub_p = p[mask]
    peak_idx = int(np.argmax(sub_p))
    cand_fr = float(sub_f[peak_idx])
    cand_p = float(sub_p[peak_idx])

    bg_mask = (f >= max(df, win_lo - 10.0)) & (f <= win_hi + 10.0) & (np.abs(f - cand_fr) > max(2 * df, 1.0))
    bg_med = float(np.median(p[bg_mask])) if np.any(bg_mask) else float(np.finfo(float).eps)
    snr_db = float(10.0 * np.log10(max(cand_p, 1e-30) / max(bg_med, 1e-30)))
    audit.append(f"搜索窗内主峰 cand_fr = {cand_fr:.3f} Hz，相对邻域中位数 SNR = {snr_db:.2f} dB。")

    if snr_db < 6.0:
        return RatedGuidedSpeedResult(
            status="待补证",
            speed_tier="unknown",
            is_vfd=is_vfd,
            nameplate_rpm=float(nameplate_rpm) if nameplate_rpm is not None else None,
            inferred_sync_rpm=sync_rpm,
            slip_window_hz=[round(win_lo, 3), round(win_hi, 3)],
            candidate_fr_hz=None,
            harmonic_corroboration_hits=0,
            evidence_summary=f"搜索窗内主峰信噪比不足（{snr_db:.2f} dB < 6 dB），拒绝强行锁定候选转频。",
            missing_evidence=["速度谱在目标转速窗内未见清晰 1X 谱峰"],
            audit_trail=audit,
            next_check="现场确认设备是否确处于稳态运行，并补测实际转速",
        )

    hits = 0
    for mult in (2, 3):
        target = mult * cand_fr
        if target + 5.0 >= fs / 2:
            continue
        loc = np.abs(f - target) <= max(2 * df, 0.015 * target)
        ring = (np.abs(f - target) >= max(4 * df, 0.03 * target)) & (np.abs(f - target) <= max(12 * df, 0.09 * target))
        if np.any(loc) and np.any(ring):
            h_snr = 10.0 * np.log10(max(float(np.max(p[loc])), 1e-30) / max(float(np.median(p[ring])), 1e-30))
            if h_snr >= 6.0:
                hits += 1
    audit.append(f"2X/3X 谐波族佐证命中 {hits}/2 项。")

    ord_res = harmonic_energy(
        vel_wave, fs, cand_fr, velocity_band,
        return_detail=True, direction=direction, unit=unit, quality=quality,
    )
    order_dict = {
        "band_rms_mm_s": ord_res.total_band_rms_mm_s,
        "shares": ord_res.shares,
        "other_share": ord_res.other_share,
        "dominant_non_order_hz": ord_res.dominant_non_order_hz,
    } if ord_res.status == "特征可复核" else {}

    if use_driven_mode:
        status_str = "已知从动轴转频引导复核"
        speed_tier = "known_driven_shaft_guided"
        summary = (
            f"已知从动轴转频引导：在 ±3% 窄窗 [{win_lo:.2f}, {win_hi:.2f}] Hz 内精准锁定从动轴 1X={cand_fr:.2f} Hz"
            f"（2X/3X 佐证 {hits}/2）；带内 1X={order_dict.get('shares', {}).get('1', 0)*100:.1f}%、"
            f"2X={order_dict.get('shares', {}).get('2', 0)*100:.1f}%、非阶次占比={order_dict.get('other_share', 0)*100:.1f}%。"
        )
        miss_list = ["若需定位电机端与从动轴间传动比，建议补充电机铭牌极数/额定转速"]
        next_chk = "结合同测点 H/A 三轴波形与相邻轴承端传递衰减，进一步区分转子不平衡与基础共振"
    else:
        status_str = "筛查级候选（缺实测转速）"
        speed_tier = "rated_guided"
        summary = (
            f"L1 筛查级候选：在工频滑差窗 [{win_lo:.2f}, {win_hi:.2f}] Hz 内锁定候选转频 {cand_fr:.2f} Hz"
            f"（2X/3X 佐证 {hits}/2）；带内候选 1X={order_dict.get('shares', {}).get('1', 0)*100:.1f}%、"
            f"2X={order_dict.get('shares', {}).get('2', 0)*100:.1f}%、非阶次占比={order_dict.get('other_share', 0)*100:.1f}%。"
            "注意：因缺实测转速，该结果仅作 L1 模糊筛查参考，不作为确诊依据。"
        )
        miss_list = ["缺少实测转速（tachometer/encoder/plc_verified），当前为额定转速滑差窗引导的 L1 降级模式"]
        next_chk = "下次现场点检用激光测速仪核实实际轴速，核实后可自动升级为 L2 精确阶次复核"

    return RatedGuidedSpeedResult(
        status=status_str,
        speed_tier=speed_tier,
        is_vfd=is_vfd,
        nameplate_rpm=float(nameplate_rpm) if nameplate_rpm is not None else None,
        inferred_sync_rpm=sync_rpm,
        slip_window_hz=[round(win_lo, 3), round(win_hi, 3)],
        candidate_fr_hz=round(cand_fr, 4),
        harmonic_corroboration_hits=hits,
        order_screening=order_dict,
        evidence_summary=summary,
        missing_evidence=miss_list,
        audit_trail=audit,
        next_check=next_chk,
    )


@dataclass
class BlindBearingScreeningResult:
    """L1 无轴承型号盲包络冲击筛查输出 (v3.3 含变频动态边带屏蔽与峭度硬门控)"""
    status: str                                 # "筛查级候选（无轴承型号盲检）" | "筛查级候选（与转频同步，疑似碰摩/润滑调制）" | "平稳周期调制（已排除轴承冲击，疑似变频电磁或连续啮合）" | "未检出明显周期冲击（无轴承型号）" | "待补证"
    unit: str
    fs_hz: Optional[float]
    n_samples: int
    broadband_rms_m_s2: Optional[float]
    kurtosis: Optional[float]
    crest_factor: Optional[float]
    selected_band_hz: List[float]
    selected_band_rms_m_s2: Optional[float]
    has_periodic_impact: bool
    candidate_impact_freq_hz: Optional[float]
    peak_to_median_db: Optional[float]
    harmonic_hits: List[Dict[str, float]] = field(default_factory=list)
    candidate_bands_evaluated: List[Dict[str, Any]] = field(default_factory=list)
    grid_harmonics_masked: List[Dict[str, Any]] = field(default_factory=list)
    em_excluded_bands_applied: List[List[float]] = field(default_factory=list)
    em_modulation_freqs_masked: List[float] = field(default_factory=list)
    selected_band_kurtosis: Optional[float] = None
    is_sync_with_known_fr: Optional[bool] = None
    evidence_summary: str = ""
    missing_evidence: List[str] = field(default_factory=list)
    audit_trail: List[str] = field(default_factory=list)
    next_check: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _band_overlap_ratio(band: Tuple[float, float], excl: Tuple[float, float]) -> float:
    lo = max(band[0], excl[0])
    hi = min(band[1], excl[1])
    if hi <= lo:
        return 0.0
    return (hi - lo) / max(band[1] - band[0], 1e-9)


def _band_kurtosis(a: np.ndarray, fs: float, lo: float, hi: float) -> float:
    nyq = fs / 2.0
    h_clip = min(hi, nyq * 0.96)
    if lo >= h_clip:
        return 3.0
    sos = signal.butter(4, [lo, h_clip], btype="bandpass", fs=fs, output="sos")
    filt = signal.sosfiltfilt(sos, a)
    return float(stats.kurtosis(filt, fisher=False))


def blind_bearing_screening(
    acc_wave: Sequence[float],
    fs: float,
    *,
    unit: str = "m/s²",
    quality: str = "validated",
    search_freq_range_hz: Tuple[float, float] = (10.0, 400.0),
    snr_threshold_db: float = 12.0,
    grid_hz: float = 50.0,
    exclude_grid_harmonics: bool = True,
    grid_harmonic_tol_hz: float = 1.5,
    em_excluded_bands_hz: Optional[Sequence[Tuple[float, float]]] = None,
    em_modulation_freqs_hz: Optional[Sequence[float]] = None,
    min_impact_kurtosis: float = 2.05,
    known_fr_hz: Optional[float] = None,
) -> BlindBearingScreeningResult:
    """
    L1 弱先验算子 B：无轴承型号盲包络冲击筛查 (v3.3 P0 升级)。
    - 自动屏蔽 k*grid_hz (默认 50/100/150/200/... Hz ± 1.5 Hz) 电磁/PWM 调制谐波；
    - [v3.3 新增] 自动屏蔽 Layer 1 动态检出的变频器非 50Hz 电磁边带频率 `em_modulation_freqs_hz`（如 33.58/67.15/134.3/201.5 Hz）；
    - [v3.3 新增] 增加峭度硬门控（`min_impact_kurtosis=2.05`）：当全频峭度与优选带内峭度均显著低于高斯白噪声（如 Kurtosis=1.91，呈连续正弦载波调制），
      严禁误判为滚动轴承局部剥落冲击。
    """
    audit: List[str] = []
    missing: List[str] = []
    n_pts = len(acc_wave) if hasattr(acc_wave, "__len__") else 0

    if unit != "m/s²":
        missing.append(f"高频加速度波形单位须为 'm/s²'，当前为 {unit!r}")
    if quality != "validated":
        missing.append(f"波形质量未通过 ({quality!r})")
    if fs is None or not np.isfinite(fs) or fs < 2048.0:
        missing.append(f"采样率 fs={fs} Hz 偏低，盲包络高频共振筛查建议 fs >= 2048 Hz")

    if missing:
        return BlindBearingScreeningResult(
            status="待补证",
            unit=unit,
            fs_hz=fs,
            n_samples=n_pts,
            broadband_rms_m_s2=None,
            kurtosis=None,
            crest_factor=None,
            selected_band_hz=[],
            selected_band_rms_m_s2=None,
            has_periodic_impact=False,
            candidate_impact_freq_hz=None,
            peak_to_median_db=None,
            evidence_summary="无轴承型号盲包络门控未通过，未执行高频冲击筛查。",
            missing_evidence=missing,
            audit_trail=audit,
            next_check="提供经校验的 m/s² 高频加速度原始波形（建议 fs >= 8192 Hz）",
        )

    a = samples(acc_wave, fs)
    bb_rms = float(np.sqrt(np.mean(a * a)))
    kurt = float(np.mean((a / bb_rms) ** 4)) if bb_rms > 0 else 0.0
    crest = float(np.max(np.abs(a)) / bb_rms) if bb_rms > 0 else 0.0
    nyq = fs / 2.0
    df = fs / len(a)

    raw_bands = [
        (1000.0, 2200.0),
        (1650.0, 2550.0),
        (2000.0, 4000.0),
        (3000.0, 6000.0),
        (4500.0, 9000.0),
        (6000.0, 11000.0),
    ]
    cand_bands = [(lo, hi) for lo, hi in raw_bands if hi < nyq * 0.94 and (hi - lo) >= 600.0]
    if not cand_bands:
        cand_bands = [(nyq * 0.35, nyq * 0.85)]

    em_excl_list: List[Tuple[float, float]] = [
        (float(b[0]), float(b[1])) for b in (em_excluded_bands_hz or []) if len(b) == 2 and b[1] > b[0]
    ]
    em_mod_list: List[float] = sorted({
        round(float(f), 3) for f in (em_modulation_freqs_hz or []) if f is not None and np.isfinite(f) and float(f) > 5.0
    })

    band_evals: List[Dict[str, Any]] = []
    grid_masked_log: List[Dict[str, Any]] = []
    f_lo_s, f_hi_s = search_freq_range_hz

    clean_best_score = -1e9
    clean_best_info: Dict[str, Any] = {}
    fallback_best_score = -1e9
    fallback_best_info: Dict[str, Any] = {}

    for lo, hi in cand_bands:
        f_env, p_env, _, band_rms = envelope(a, fs, [lo, hi])
        b_kurt = _band_kurtosis(a, fs, lo, hi)
        s_hi = min(f_hi_s, (hi - lo) * 0.75)
        base_mask = (f_env >= max(f_lo_s, 4 * df)) & (f_env <= s_hi)
        if not np.any(base_mask):
            continue

        is_em_excluded = any(_band_overlap_ratio((lo, hi), ex) >= 0.50 for ex in em_excl_list)

        # 构建工频整数倍 + 变频动态电磁调制频率屏蔽掩码
        grid_mask = np.zeros_like(base_mask, dtype=bool)
        if exclude_grid_harmonics:
            if grid_hz > 0:
                max_k = int(s_hi // grid_hz) + 1
                for k in range(1, max_k + 1):
                    tgt_g = k * grid_hz
                    # [v3.3.2 P0] 相对比例容差 (±1.8%) 覆盖传感器采样时钟漂移（防 4f_L 等高次工频倍频逃逸屏蔽）
                    tol_g = max(grid_harmonic_tol_hz, 1.5 * df, 0.018 * tgt_g)
                    grid_mask |= np.abs(f_env - tgt_g) <= tol_g

            for f_em in em_mod_list:
                for k in range(1, int(s_hi // f_em) + 2):
                    tgt_em = k * f_em
                    if tgt_em <= s_hi + 2.0:
                        grid_mask |= np.abs(f_env - tgt_em) <= max(grid_harmonic_tol_hz, 1.8 * df)

            raw_sub_p = p_env[base_mask]
            raw_med = float(np.median(raw_sub_p)) if len(raw_sub_p) > 0 else 1e-30
            masked_idx = np.where(base_mask & grid_mask)[0]
            if len(masked_idx) > 0:
                top_g = masked_idx[int(np.argmax(p_env[masked_idx]))]
                g_snr = float(10.0 * np.log10(max(float(p_env[top_g]), 1e-30) / max(raw_med, 1e-30)))
                if g_snr >= 10.0:
                    grid_masked_log.append({
                        "band_hz": [lo, hi],
                        "masked_freq_hz": round(float(f_env[top_g]), 2),
                        "snr_db": round(g_snr, 2),
                    })

        search_mask = base_mask & (~grid_mask) if exclude_grid_harmonics else base_mask
        if not np.any(search_mask):
            search_mask = base_mask

        sub_f = f_env[search_mask]
        sub_p = p_env[search_mask]
        pk_i = int(np.argmax(sub_p))
        pk_f = float(sub_f[pk_i])
        pk_val = float(sub_p[pk_i])

        w_half = max(2 * df, 0.015 * pk_f)
        ring = (np.abs(f_env - pk_f) >= 2 * w_half) & (np.abs(f_env - pk_f) <= 6 * w_half)
        if exclude_grid_harmonics:
            ring = ring & (~grid_mask)
        bg = float(np.median(p_env[ring])) if np.any(ring) else float(np.median(sub_p))
        snr_db = float(10.0 * np.log10(max(pk_val, 1e-30) / max(bg, 1e-30)))

        hits: List[Dict[str, float]] = []
        for mult in (2, 3):
            tf = mult * pk_f
            if tf + 6 * w_half >= min(nyq, hi - lo):
                continue
            lm = np.abs(f_env - tf) <= max(2 * df, 0.015 * tf)
            if exclude_grid_harmonics:
                lm = lm & (~grid_mask)
            rm = (np.abs(f_env - tf) >= 2 * max(2 * df, 0.015 * tf)) & (np.abs(f_env - tf) <= 6 * max(2 * df, 0.015 * tf))
            if exclude_grid_harmonics:
                rm = rm & (~grid_mask)
            if np.any(lm) and np.any(rm):
                h_db = float(10.0 * np.log10(max(float(np.max(p_env[lm])), 1e-30) / max(float(np.median(p_env[rm])), 1e-30)))
                if h_db >= 8.0:
                    hits.append({"harmonic": mult, "freq_hz": round(tf, 3), "snr_db": round(h_db, 2)})

        score = snr_db + 4.0 * len(hits)
        band_evals.append({
            "band_hz": [lo, hi],
            "band_rms_m_s2": round(band_rms, 4),
            "band_kurtosis": round(b_kurt, 3),
            "peak_freq_hz": round(pk_f, 3),
            "peak_to_median_db": round(snr_db, 2),
            "harmonic_count": len(hits),
            "em_excluded": is_em_excluded,
        })
        info = {
            "band_hz": [lo, hi],
            "band_rms": band_rms,
            "band_kurt": b_kurt,
            "pk_f": pk_f,
            "snr_db": snr_db,
            "hits": hits,
            "em_excluded": is_em_excluded,
        }
        if not is_em_excluded and score > clean_best_score:
            clean_best_score = score
            clean_best_info = info
        if score > fallback_best_score:
            fallback_best_score = score
            fallback_best_info = info

    best_info = clean_best_info if clean_best_info else fallback_best_info
    sel_band_kurt = float(best_info.get("band_kurt", kurt))

    if exclude_grid_harmonics and grid_masked_log:
        em_tag = f"及变频动态调制边带 {em_mod_list} Hz" if em_mod_list else ""
        audit.append(
            f"已屏蔽 {len(grid_masked_log)} 处 {grid_hz:.0f} Hz 整数倍{em_tag}电磁/PWM 包络峰（防止误报为轴承剥落）。"
        )
    if em_excl_list:
        audit.append(
            f"承接 Layer 1 电磁隔离黑名单 {[[round(b[0], 1), round(b[1], 1)] for b in em_excl_list]} Hz，优先选用干净高频带。"
        )
    audit.append(
        f"自动扫描 {len(band_evals)} 个高频共振带，优选频带 {best_info['band_hz']} Hz（带内峭度={sel_band_kurt:.2f}）。"
    )
    audit.append(
        f"时域无量纲冲击指标：宽带 RMS={bb_rms:.4f} m/s²，全频峭度 Kurtosis={kurt:.2f}，峰值因子 CF={crest:.2f}。"
    )

    is_sync_fr: Optional[bool] = None
    if known_fr_hz is not None and np.isfinite(known_fr_hz) and known_fr_hz > 0:
        tol_sync = max(2.0 * df, 1.5)
        is_sync_fr = bool(abs(best_info["pk_f"] - float(known_fr_hz)) <= tol_sync)

    raw_env_periodic = bool(
        best_info["snr_db"] >= snr_threshold_db and (len(best_info["hits"]) >= 1 or best_info["snr_db"] >= 18.0)
    )
    # [v3.3.2 P0] 峭度硬门控升级：轴承局部剥落冲击必须在全频或优选共振带内呈现超峰态 (>= 3.80)，高斯平稳信号 (Kurtosis≈3.0) 不得放行
    band_impact_floor = max(3.8, min_impact_kurtosis)
    kurtosis_gate_passed = bool(sel_band_kurt >= band_impact_floor or kurt >= band_impact_floor)
    has_periodic = bool(raw_env_periodic and kurtosis_gate_passed)

    if raw_env_periodic and not kurtosis_gate_passed:
        status = "平稳连续调制（峭度门控拦截，排除轴承局部剥落冲击）"
        summary = (
            f"优选高频带 {best_info['band_hz']} Hz 包络谱虽存在 {best_info['pk_f']:.2f} Hz 调制峰"
            f"（峰中位比 +{best_info['snr_db']:.2f} dB），但全频峭度仅 {kurt:.2f}、带内峭度仅 {sel_band_kurt:.2f}"
            f"（均低于脉冲冲击门控下限 {band_impact_floor:.2f}，峰值因子 CF={crest:.2f}），属于连续平稳电磁/流体/啮合调制，"
            "已由带内峭度硬门控拦截，排除滚动轴承局部剥落冲击误报。"
        )
        audit.append(
            f"[P0峭度硬拦截] max(全频峭度 {kurt:.2f}, 带内峭度 {sel_band_kurt:.2f}) < {band_impact_floor:.2f}，判定为平稳连续调制而非轴承瞬态冲击。"
        )
        next_check = "无需拆检轴承，重点排查变频器 PWM 载波谐波与主机/齿轮连续啮合激励"
    elif has_periodic and is_sync_fr:
        status = "筛查级候选（与转频同步，疑似碰摩/润滑调制）"
        summary = (
            f"在避开电磁干扰后的优选高频带 {best_info['band_hz']} Hz 包络谱中，检出主峰 {best_info['pk_f']:.2f} Hz"
            f"（峰中位比 +{best_info['snr_db']:.2f} dB），与已知转频 {known_fr_hz:.2f} Hz 严格同步。"
            "该特征指向早期润滑不良或周期性轻微动静碰摩，而非典型的非同步滚动轴承滚道剥落。"
        )
        next_check = "优先排查轴承润滑状态、端盖温升与密封/风罩轻微碰摩；如后续出现非同步特征频簇再按轴承剥落处置"
    elif has_periodic:
        status = "筛查级候选（无轴承型号盲检）"
        summary = (
            f"在优选高频带 {best_info['band_hz']} Hz 包络谱中检出显著非工频周期性冲击："
            f"主冲击频率 {best_info['pk_f']:.2f} Hz（峰中位比 +{best_info['snr_db']:.2f} dB，"
            f"检出 {len(best_info['hits'])} 个等间距倍频谐波），全频峭度 {kurt:.2f}（带内峭度 {sel_band_kurt:.2f}）。"
            "高度疑似滚动轴承局部损伤或润滑不良；因缺少轴承型号，暂不强行区分外圈/内圈/滚动体，也不输出故障概率。"
        )
        next_check = "现场核查润滑、温升并抄录该测点轴承型号与实测转速，补录后自动切入 L2 算子 03 精确定位内外圈"
    else:
        status = "未检出明显周期冲击（无轴承型号）"
        sync_note = (
            f"（注：该频带最高峰 {best_info['pk_f']:.2f} Hz 与已知转频 {known_fr_hz:.2f} Hz 同步，偏向转频同步润滑/轻微碰摩调制而非非同步轴承剥落）"
            if is_sync_fr else ""
        )
        summary = (
            f"在避开 {grid_hz:.0f} Hz 及变频电磁谐波后扫描的 {len(band_evals)} 个高频带中，未检出显著非同步周期性冲击族"
            f"（优选带 {best_info['band_hz']} Hz 最高峰 {best_info['pk_f']:.2f} Hz，峰中位比 +{best_info['snr_db']:.2f} dB，"
            f"全频峭度 {kurt:.2f}，带内峭度 {sel_band_kurt:.2f}）。{sync_note}"
            "单次结果不能据此排除早期微弱点蚀或均匀磨损，建议结合 10 分钟温振趋势持续观察。"
        )
        next_check = "继续保持 Layer 1 10分钟温振哨兵跟踪，若高频 RMS 或净温升抬升再复采"

    return BlindBearingScreeningResult(
        status=status,
        unit=unit,
        fs_hz=fs,
        n_samples=len(a),
        broadband_rms_m_s2=round(bb_rms, 4),
        kurtosis=round(kurt, 3),
        crest_factor=round(crest, 3),
        selected_band_hz=best_info["band_hz"],
        selected_band_rms_m_s2=round(best_info["band_rms"], 4),
        has_periodic_impact=has_periodic,
        candidate_impact_freq_hz=round(best_info["pk_f"], 3),
        peak_to_median_db=round(best_info["snr_db"], 2),
        harmonic_hits=best_info["hits"],
        candidate_bands_evaluated=band_evals,
        grid_harmonics_masked=grid_masked_log,
        em_excluded_bands_applied=[[round(b[0], 1), round(b[1], 1)] for b in em_excl_list],
        em_modulation_freqs_masked=em_mod_list,
        selected_band_kurtosis=round(sel_band_kurt, 3),
        is_sync_with_known_fr=is_sync_fr,
        evidence_summary=summary,
        missing_evidence=["缺少轴承型号与几何特征阶次字典（当前处于 L1 盲检模式）"],
        audit_trail=audit,
        next_check=next_check,
    )


def blind_bearing_screening_v40(axis_waves, axis_rates, *, joint_comparable=True, include_series=True,
                                periodicity_gate=False):
    """V4.0 盲筛入口。V3.6 调用入口继续用于原回归与对照。"""
    from envelope_v40_operator import energy_envelope_screen

    per_axis = {axis: energy_envelope_screen(wave, axis_rates[axis], include_series=include_series,
                                             periodicity_gate=periodicity_gate)
                for axis, wave in axis_waves.items()}
    active = {axis: row for axis, row in per_axis.items() if row["has_periodic_impact"]}
    if not active:
        return {"has_periodic_impact": False, "impact_stage": "NOT_TRIGGERED", "axis_results": per_axis,
                "status": "双轨门控未触发", "candidate_impact_freq_hz": None, "agreement_axes": [],
                "centroid_spread_hz": None, "evidence_summary": "当前短窗未达到轨道 A 或 B 的筛查门槛。"}
    arbitration = lambda row: (row["track_b"], row["track_a"], row["score"])
    anchor = max(active, key=lambda key: arbitration(active[key]))
    reference = active[anchor]["candidate_impact_freq_hz"]
    agreement = [axis for axis, row in active.items()
                 if joint_comparable and abs(row["candidate_impact_freq_hz"] - reference) <= max(1.0, reference * .025)]
    selected = {k: v for k, v in active[anchor].items() if k != "plot"}
    if joint_comparable and len(agreement) >= 2:
        reference = float(np.median([active[axis]["candidate_impact_freq_hz"] for axis in agreement]))
    centers = [active[axis]["spectral_centroid_hz"] for axis in agreement]
    selected.update(axis_results=per_axis, agreement_axes=agreement, representative_axis=anchor,
                    candidate_impact_freq_hz=reference, centroid_spread_hz=float(np.ptp(centers)) if len(centers) >= 2 else None)
    if len(agreement) >= 2:
        selected["evidence_summary"] += f" 同窗一致轴：{' / '.join(agreement)}。"
    return selected
