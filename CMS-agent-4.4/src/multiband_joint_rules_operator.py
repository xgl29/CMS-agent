"""
Layer 1 升级模块：多频段联合诊断规则引擎 (Multiband Joint Rules Operator — v3.3)

设计初衷（源自离心通风机与 2# 低压螺杆式空压机真机实测）：
仅看 10-1000 Hz 总速度报警值会遗漏三类关键隐蔽异常：
1. 中高频（1-5 kHz）聚集大量加速度能量（如 70%~99%），伴随工频 50 Hz 或变频器非 50 Hz（如 2f_e = 67.15 Hz）对称开关载波边带；
2. 中高频（200-5500 Hz）存在跨越 10~20 阶的严格整数倍机械啮合谐波梳（如螺杆阴阳转子啮合 270.59 Hz 族与增速齿轮啮合 422.12 Hz 族，锁相比 39:25）；
3. 超高频（5-10 kHz）虽然总能量占比低，但局部峭度骤升（如 9.46），且包络解调精准锁定与低频主峰同步的碰摩/润滑异常。

[v3.3 核心升级]：
- [P0] R3 新增变频器（VFD）非 50 Hz 动态载波对称边带簇识别（`_detect_vfd_carrier_sidebands`），自动提取变频二倍电频率调制间距 Δf_sb = 2f_e（如 67.15 Hz）并输出 `em_modulation_freqs_hz` 供 Layer 2 盲轴承筛查屏蔽；
- [P0] 新增规则 `R7_HARMONIC_COMB_MESH` 与多阶机械啮合谐波梳提取算子（`_detect_harmonic_combs`），自动识别螺杆转子/齿轮箱多谐波梳及有理数锁相比（如 422.12 / 270.59 = 1.5600 = 39/25）；
- [P1] R6 支持融合 10 分钟温振哨兵的热平衡稳态三轴方向比（`steady_direction_ratio_a`）与冷爬坡温振负相关系数（`ramp_temp_hf_corr`）。
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from fractions import Fraction
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
from scipy import signal, stats


@dataclass
class MultibandThresholds:
    """多频段联合诊断规则可标定阈值。"""
    grid_hz: float = 50.0
    vel_warn_mm_s: float = 4.5          # ISO 20816-3 刚性基础中型工业风机参考关注线
    vel_alarm_mm_s: float = 7.1         # ISO 20816-3 告警参考线
    vel_severe_mm_s: float = 11.2       # 严重烈度参考线
    lf_dom_energy_share_min: float = 0.60
    lf_secondary_vel_min_mm_s: float = 1.5
    hf_energy_share_min: float = 0.40   # 1-5 kHz 加速度能量占比阈值
    hf_grid_env_snr_min: float = 4.0    # 2.5-5 kHz 包络 50Hz 谐波信噪比阈值
    hf_grid_env_min_hits: int = 3       # 至少命中 3 个 50Hz 整数倍峰判定为电磁/PWM特征
    uhf_kurtosis_warn: float = 5.0      # 5-10 kHz 局部峭度告警阈值
    uhf_env_snr_min: float = 5.0        # 5-10 kHz 包络主峰信噪比阈值
    sync_freq_tol_hz: float = 2.0       # 超高频包络主峰与低频主峰同步判定容差
    comb_min_harmonics: int = 5         # R7 机械啮合谐波梳最少命中阶数
    comb_min_rms_m_s2: float = 1.2      # R7 机械啮合谐波梳最小合成有效值 (m/s²)


@dataclass
class BandMetrics:
    """单频段量化特征。"""
    band_name: str
    f_low_hz: float
    f_high_hz: float
    acc_rms_m_s2: float
    acc_energy_share_pct: float
    vel_rms_mm_s: Optional[float]
    band_kurtosis: float
    dominant_peak_hz: float
    dominant_peak_amp: float
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class JointRuleHit:
    """单条联合规则命中记录（全链路可审计）。"""
    rule_id: str
    title: str
    severity: str               # "INFO" | "WATCH" | "WARN" | "CRITICAL"
    evidence_summary: str
    triggered_metrics: Dict[str, Any]
    candidate_hypothesis_ids: List[str]


@dataclass
class MultibandJointResult:
    """多频段联合诊断规则引擎输出契约 (v3.3)。"""
    fs_hz: float
    overall_acc_rms_m_s2: float
    overall_vel_rms_mm_s: float
    overall_kurtosis: float
    severity_level: str         # "NORMAL" | "WATCH" | "WARN" | "CRITICAL"
    bands: List[BandMetrics]
    rule_hits: List[JointRuleHit]
    recommended_hypothesis_ids: List[str]
    escalation_action: str
    sentinel_fusion_note: str
    em_contaminated_bands_hz: List[List[float]] = field(default_factory=list)
    em_modulation_freqs_hz: List[float] = field(default_factory=list)
    harmonic_combs: List[Dict[str, Any]] = field(default_factory=list)
    known_shaft_matches: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _envelope_spectrum(
    amp_ac: np.ndarray,
    fs: float,
    f_lo: float,
    f_hi: float,
) -> Tuple[float, np.ndarray, np.ndarray]:
    """返回带通滤波后的局部峭度及包络频率/幅值谱。"""
    nyq = fs / 2.0
    hi = min(f_hi, nyq * 0.96)
    if f_lo >= hi:
        return 3.0, np.array([]), np.array([])
    sos = signal.butter(4, [f_lo, hi], btype="bandpass", fs=fs, output="sos")
    filt = signal.sosfiltfilt(sos, amp_ac)
    kurt = float(stats.kurtosis(filt, fisher=False))
    env = np.abs(signal.hilbert(filt))
    env_ac = env - np.mean(env)
    n = len(env_ac)
    w = np.hanning(n)
    E = np.fft.rfft(env_ac * w)
    efreqs = np.fft.rfftfreq(n, d=1.0 / fs)
    emag = np.abs(E) * (2.0 / np.sum(w))
    return kurt, efreqs, emag


def _match_known_shaft(
    peak_hz: float,
    known_shaft_freqs: Optional[Dict[str, float]],
    tol_hz: float,
) -> Optional[Dict[str, Any]]:
    if not known_shaft_freqs or peak_hz <= 0:
        return None
    best: Optional[Tuple[float, str, float]] = None
    for name, f_known in known_shaft_freqs.items():
        if f_known is None or not np.isfinite(f_known) or f_known <= 0:
            continue
        err = abs(peak_hz - float(f_known))
        if err <= tol_hz and (best is None or err < best[0]):
            best = (err, str(name), float(f_known))
    if best is None:
        return None
    return {
        "shaft_name": best[1],
        "known_hz": round(best[2], 3),
        "measured_hz": round(peak_hz, 3),
        "error_hz": round(best[0], 3),
    }


def _detect_vfd_carrier_sidebands(
    freqs: np.ndarray,
    mag_a: np.ndarray,
    ef_hf: np.ndarray,
    em_hf: np.ndarray,
    df: float,
    hf_kurt: float,
) -> Optional[Dict[str, Any]]:
    """
    [v3.3 P0 新增] 自动识别 1.5~6.0 kHz 范围内的变频器 PWM 开关载波对称边带簇（支持非 50 Hz 变频运行）。
    例如 YB020802 中 3868.8 / 3935.6 / 4003.3 / 4070.1 / 4136.9 Hz 严格以 Δf = 67.15 Hz (=2f_e) 等间距排列。
    """
    m_search = (freqs >= 1500.0) & (freqs <= min(5500.0, freqs[-1]))
    if not np.any(m_search):
        return None
    s_idx = np.where(m_search)[0]
    dom_i = s_idx[int(np.argmax(mag_a[s_idx]))]
    f_dom_hf = float(freqs[dom_i])
    a_dom_hf = float(mag_a[dom_i])
    if a_dom_hf < 1.5:
        return None

    # 在主载波峰 ±220 Hz 邻域内提取前 4~5 大核心载波/边带谱峰（抑制微弱杂散峰干扰）
    m_win = (freqs >= max(1200.0, f_dom_hf - 220.0)) & (freqs <= min(freqs[-1], f_dom_hf + 220.0))
    w_idx = np.where(m_win)[0]
    min_dist_bins = max(2, int(round(15.0 / df)))
    pks, _ = signal.find_peaks(mag_a[w_idx], distance=min_dist_bins, height=max(1.0, a_dom_hf * 0.02))
    if len(pks) < 3:
        return None

    pk_global = w_idx[pks]
    top_order = np.argsort(mag_a[pk_global])[::-1][:5]
    top_bins = np.sort(pk_global[top_order])
    top_freqs = freqs[top_bins]
    top_amps = mag_a[top_bins]

    # 优先根据主峰与第二、第三强峰的相邻差值确定基本边带间距 Δf
    adj_diffs = np.diff(top_freqs)
    valid_adj = [float(d) for d in adj_diffs if 20.0 <= d <= 130.0]
    if not valid_adj:
        return None

    # 同时结合 2.5-5 kHz 包络谱中 20~130 Hz 范围内的主调制峰进行交叉锁定
    env_dom_spacing = None
    if len(ef_hf) > 0:
        m_e_sub = (ef_hf >= 20.0) & (ef_hf <= 130.0)
        if np.any(m_e_sub):
            sub_idx = np.where(m_e_sub)[0]
            env_dom_spacing = float(ef_hf[sub_idx[int(np.argmax(em_hf[sub_idx]))]])

    if env_dom_spacing is not None:
        matching_adj = [d for d in valid_adj if abs(d - env_dom_spacing) <= max(2.0 * df, 2.0)]
        if matching_adj:
            spacing_hz = float(np.mean(matching_adj))
        else:
            spacing_hz = float(np.median(valid_adj))
    else:
        spacing_hz = float(np.median(valid_adj))

    # 验证在 top_freqs 中至少存在 2 对相邻间隔等于 spacing_hz (±2.0 Hz)
    matched_Steps = sum(1 for d in valid_adj if abs(d - spacing_hz) <= max(2.0 * df, 2.0))
    if matched_Steps < 2:
        return None

    # 在包络谱中验证 spacing_hz 及其 2x/3x 倍频是否显著存在
    env_hits: List[Dict[str, float]] = []
    if len(ef_hf) > 0:
        m_e = (ef_hf >= 10.0) & (ef_hf <= 600.0)
        med_e = float(np.median(em_hf[m_e])) if np.any(m_e) else 1e-12
        for k in (1, 2, 3, 4):
            tgt = k * spacing_hz
            mk = (ef_hf >= tgt - max(2.0, 2.5 * df)) & (ef_hf <= tgt + max(2.0, 2.5 * df))
            if np.any(mk):
                sub_i = np.where(mk)[0]
                p_i = sub_i[int(np.argmax(em_hf[sub_i]))]
                snr = float(em_hf[p_i] / max(med_e, 1e-12))
                if snr >= 4.0:
                    env_hits.append({
                        "harmonic_k": k,
                        "target_hz": round(tgt, 2),
                        "actual_hz": round(float(ef_hf[p_i]), 2),
                        "snr": round(snr, 2),
                    })

    if len(env_hits) < 2 and hf_kurt > 3.8:
        return None

    cluster_lines = [
        {"freq_hz": round(float(f), 2), "peak_m_s2": round(float(a), 3)}
        for f, a in zip(top_freqs, top_amps)
    ]
    inferred_fe_hz = round(spacing_hz / 2.0, 3)
    mod_freqs = sorted({
        round(inferred_fe_hz, 2),
        round(spacing_hz, 2),
        round(2.0 * spacing_hz, 2),
        round(3.0 * spacing_hz, 2),
        round(4.0 * spacing_hz, 2),
    })

    return {
        "dominant_carrier_line_hz": round(f_dom_hf, 2),
        "dominant_carrier_peak_m_s2": round(a_dom_hf, 3),
        "sideband_spacing_hz": round(spacing_hz, 3),
        "inferred_vfd_fe_hz": inferred_fe_hz,
        "cluster_window_hz": [round(max(1000.0, f_dom_hf - 180.0), 1), round(f_dom_hf + 180.0, 1)],
        "cluster_lines": cluster_lines,
        "envelope_modulation_hits": env_hits,
        "em_modulation_freqs_hz": mod_freqs,
    }


def _detect_harmonic_combs(
    freqs: np.ndarray,
    mag_a: np.ndarray,
    df: float,
    grid_hz: float = 50.0,
    vfd_cluster_window: Optional[Sequence[float]] = None,
    em_mod_freqs: Optional[Sequence[float]] = None,
    min_harmonics: int = 5,
    min_comb_rms: float = 1.2,
) -> List[Dict[str, Any]]:
    """
    [v3.3 P0 新增] 自动识别 120~5500 Hz 范围内的多阶机械啮合/转子脉动谐波梳（如螺杆阴阳转子啮合 270.59 Hz 族与齿轮啮合 422.12 Hz 族）。
    要求候选基频必须命中低阶基波（1X 或 2X）且具备连续相邻整数阶（最大公约数 GCD(orders) == 1），彻底杜绝分数分频假梳。
    """
    from math import gcd
    from functools import reduce

    max_f = min(5600.0, float(freqs[-1]))
    m_band = (freqs >= 100.0) & (freqs <= max_f)
    if not np.any(m_band):
        return []

    b_idx = np.where(m_band)[0]
    med_bg = float(np.median(mag_a[b_idx])) + 1e-9
    min_dist = max(2, int(round(8.0 / df)))
    pks, _ = signal.find_peaks(mag_a[b_idx], distance=min_dist, height=max(0.18, med_bg * 3.5))
    if len(pks) < min_harmonics:
        return []

    pk_bins = b_idx[pks]
    pk_freqs = freqs[pk_bins]
    pk_amps = mag_a[pk_bins]

    cand_f0_raw: List[float] = []
    top_order = np.argsort(pk_amps)[::-1][:35]
    for idx in top_order:
        f_p = float(pk_freqs[idx])
        if vfd_cluster_window and vfd_cluster_window[0] <= f_p <= vfd_cluster_window[1]:
            continue
        for div in (1, 2, 3, 4, 6, 8, 10, 12):
            f0 = f_p / div
            if 180.0 <= f0 <= 560.0:
                if abs(f0 / grid_hz - round(f0 / grid_hz)) * grid_hz <= 2.0:
                    continue
                if em_mod_freqs and any(abs(f0 / em - round(f0 / em)) * em <= 2.0 for em in em_mod_freqs if em >= 30.0):
                    continue
                cand_f0_raw.append(f0)

    if not cand_f0_raw:
        return []

    cand_f0_raw.sort()
    merged_f0: List[float] = []
    cur_group: List[float] = [cand_f0_raw[0]]
    for f0 in cand_f0_raw[1:]:
        if abs(f0 - np.mean(cur_group)) <= max(1.0 * df, 0.003 * f0):
            cur_group.append(f0)
        else:
            merged_f0.append(float(np.median(cur_group)))
            cur_group = [f0]
    merged_f0.append(float(np.median(cur_group)))

    raw_combs: List[Dict[str, Any]] = []
    for f0 in merged_f0:
        matched_harmonics: List[Dict[str, Any]] = []
        refined_f0_samples: List[float] = []
        for h in range(1, 21):
            tgt = h * f0
            if tgt > max_f:
                break
            if vfd_cluster_window and (vfd_cluster_window[0] + 15.0) <= tgt <= (vfd_cluster_window[1] - 15.0):
                continue
            tol = max(1.5 * df, 0.0025 * tgt)
            diffs = np.abs(pk_freqs - tgt)
            min_i = int(np.argmin(diffs))
            if diffs[min_i] <= tol:
                f_act = float(pk_freqs[min_i])
                a_act = float(pk_amps[min_i])
                matched_harmonics.append({
                    "order": h,
                    "freq_hz": round(f_act, 2),
                    "peak_m_s2": round(a_act, 3),
                })
                refined_f0_samples.append(f_act / h)

        if len(matched_harmonics) >= min_harmonics:
            orders = [m["order"] for m in matched_harmonics]
            # 1) 必须包含低阶基波 1X 或 2X (且在前 4 阶中至少命中 2 阶)
            low_order_hits = sum(1 for o in orders if o <= 4)
            if (1 not in orders and 2 not in orders) or low_order_hits < 2:
                continue
            # 2) 所有命中阶次的最大公约数必须为 1，且至少存在 2 对连续相邻阶次 (h, h+1)
            orders_gcd = reduce(gcd, orders)
            consec_pairs = sum(1 for i in range(len(orders) - 1) if orders[i + 1] - orders[i] == 1)
            if orders_gcd > 1 or consec_pairs < 2:
                continue

            f0_refined = float(np.median(refined_f0_samples))
            comb_rms = float(np.sqrt(np.sum([(m["peak_m_s2"] ** 2) / 2.0 for m in matched_harmonics])))
            if comb_rms >= min_comb_rms:
                dom_h = max(matched_harmonics, key=lambda item: item["peak_m_s2"])
                odd_hits = sum(1 for m in matched_harmonics if m["order"] % 2 == 1)
                raw_combs.append({
                    "fundamental_hz": round(f0_refined, 3),
                    "harmonic_count": len(matched_harmonics),
                    "odd_harmonic_count": odd_hits,
                    "consecutive_order_pairs": consec_pairs,
                    "comb_rms_m_s2": round(comb_rms, 3),
                    "dominant_harmonic": dom_h,
                    "harmonics": matched_harmonics,
                })

    if not raw_combs:
        return []

    raw_combs.sort(key=lambda c: (c["harmonic_count"] * c["comb_rms_m_s2"]), reverse=True)
    final_combs: List[Dict[str, Any]] = []
    for cand in raw_combs:
        f_c = cand["fundamental_hz"]
        is_dup = False
        for kept in final_combs:
            f_k = kept["fundamental_hz"]
            ratio = max(f_c, f_k) / max(min(f_c, f_k), 1e-9)
            if abs(ratio - 1.0) < 0.02 or abs(ratio - 2.0) < 0.02 or abs(ratio - 1.5) < 0.015 or abs(ratio - 4.0 / 3.0) < 0.015:
                is_dup = True
                break
        if not is_dup:
            final_combs.append(cand)
        if len(final_combs) >= 3:
            break

    final_combs.sort(key=lambda c: c["fundamental_hz"])

    if len(final_combs) >= 2:
        f1 = final_combs[0]["fundamental_hz"]
        f2 = final_combs[1]["fundamental_hz"]
        ratio_21 = f2 / max(f1, 1e-9)
        frac = Fraction(ratio_21).limit_denominator(50)
        frac_err_pct = abs(ratio_21 - float(frac)) / max(ratio_21, 1e-9) * 100.0
        lock_info = {
            "f2_over_f1": round(ratio_21, 5),
            "rational_fraction": f"{frac.numerator}:{frac.denominator}" if frac_err_pct < 0.15 else None,
            "rational_error_pct": round(frac_err_pct, 4),
        }
        for c in final_combs:
            c["dual_comb_lock_ratio"] = lock_info

    return final_combs


def evaluate_multiband_joint_rules(
    acc_samples: np.ndarray,
    fs: float,
    sentinel_quadrant: Optional[str] = None,
    direction_ratio_vh: Optional[float] = None,
    direction_ratio_a: Optional[float] = None,
    known_shaft_freqs: Optional[Dict[str, float]] = None,
    triaxial_audit_status: Optional[str] = None,
    steady_direction_ratio_a: Optional[float] = None,
    ramp_temp_hf_corr: Optional[float] = None,
    config: Optional[MultibandThresholds] = None,
    axis_label: str = "",
    trial: bool = False,
    return_detail: bool = False,
) -> Union[MultibandJointResult, Dict[str, Any]]:
    """
    对校准后的高频加速度波形（单位 m/s²）执行三频段联合诊断规则评估 (v3.3)。
    """
    cfg = config or MultibandThresholds()
    x = np.asarray(acc_samples, dtype=np.float64)
    if x.ndim != 1 or len(x) < 256:
        raise ValueError("输入加速度波形必须为一维数组且长度 >= 256")
    if fs < 4000.0:
        raise ValueError("多频段联合规则要求采样率 fs >= 4000 Hz 以覆盖中高频段")

    amp_ac = x - np.mean(x)
    n = len(amp_ac)
    df = fs / n
    overall_acc_rms = float(np.sqrt(np.mean(amp_ac ** 2)))
    overall_kurt = float(stats.kurtosis(amp_ac, fisher=False))

    Xu = np.fft.rfft(amp_ac)
    freqs = np.fft.rfftfreq(n, d=1.0 / fs)
    pu = (np.abs(Xu) ** 2) / (n ** 2)
    if n > 2:
        pu[1:-1] *= 2.0
        if trial and n%2:
            pu[-1] *= 2.0
    total_acc_var = max(float(np.sum(pu)), 1e-18)

    w = np.hanning(n)
    Xw = np.fft.rfft(amp_ac * w)
    mag_a = np.abs(Xw) * (2.0 / np.sum(w))

    # --- 1. Band-LF: 10 - 1000 Hz ---
    m_lf = (freqs >= 10.0) & (freqs <= 1000.0)
    lf_acc_var = float(np.sum(pu[m_lf]))
    lf_acc_rms = float(np.sqrt(lf_acc_var))
    v_pu = np.zeros_like(pu)
    v_pu[m_lf] = pu[m_lf] * ((1000.0 / (2.0 * np.pi * freqs[m_lf])) ** 2)
    total_vel_var = max(float(np.sum(v_pu)), 1e-18)
    overall_vel_rms = float(np.sqrt(total_vel_var))

    mag_v_rms = np.zeros_like(mag_a)
    mag_v_rms[m_lf] = (1000.0 * mag_a[m_lf] / (2.0 * np.pi * freqs[m_lf])) / np.sqrt(2.0)

    lf_idx = np.where(m_lf)[0]
    pks_lf, _ = signal.find_peaks(mag_v_rms[lf_idx], distance=max(1, int(3.0 / df)))
    if len(pks_lf) > 0:
        ranked_lf = lf_idx[pks_lf[np.argsort(mag_v_rms[lf_idx[pks_lf]])[::-1]]]
        f_dom = float(freqs[ranked_lf[0]])
        v_dom = float(mag_v_rms[ranked_lf[0]])
        a_dom = float(mag_a[ranked_lf[0]])
        m_dom_band = (freqs >= max(10.0, f_dom - 3.0)) & (freqs <= f_dom + 3.0)
        dom_energy_share = float(np.sum(v_pu[m_dom_band]) / total_vel_var)
        f_sec, v_sec = 0.0, 0.0
        for idx_cand in ranked_lf[1:]:
            if abs(float(freqs[idx_cand]) - f_dom) >= 5.0:
                f_sec = float(freqs[idx_cand])
                v_sec = float(mag_v_rms[idx_cand])
                break
    else:
        f_dom, v_dom, a_dom, dom_energy_share = 0.0, 0.0, 0.0, 0.0
        f_sec, v_sec = 0.0, 0.0

    shaft_tol = max(1.5 * df, 1.0)
    dom_shaft_match = _match_known_shaft(f_dom, known_shaft_freqs, shaft_tol)
    sec_shaft_match = _match_known_shaft(f_sec, known_shaft_freqs, shaft_tol)
    known_shaft_matches: Dict[str, Any] = {}
    if dom_shaft_match:
        known_shaft_matches["dominant_peak"] = dom_shaft_match
    if sec_shaft_match:
        known_shaft_matches["secondary_peak"] = sec_shaft_match

    sec_harmonic_hits = 0
    if f_sec >= 10.0:
        for h in (2, 3):
            tgt = h * f_sec
            mh = (freqs >= tgt - 1.5) & (freqs <= tgt + 1.5)
            if np.any(mh) and float(np.max(mag_a[mh])) >= 0.1 * float(mag_a[np.argmin(np.abs(freqs - f_sec))]):
                sec_harmonic_hits += 1

    m_2fl = (freqs >= 2 * cfg.grid_hz - 1.5) & (freqs <= 2 * cfg.grid_hz + 1.5)
    amp_2fl = float(np.max(mag_a[m_2fl])) if np.any(m_2fl) else 0.0

    band_lf = BandMetrics(
        band_name="LF_机械速度段",
        f_low_hz=10.0,
        f_high_hz=1000.0,
        acc_rms_m_s2=round(lf_acc_rms, 4),
        acc_energy_share_pct=round(lf_acc_var / total_acc_var * 100.0, 2),
        vel_rms_mm_s=round(overall_vel_rms, 4),
        band_kurtosis=round(overall_kurt, 3),
        dominant_peak_hz=round(f_dom, 2),
        dominant_peak_amp=round(v_dom, 3),
        extra={
            "dom_vel_energy_share_pct": round(dom_energy_share * 100.0, 2),
            "dom_acc_peak_m_s2": round(a_dom, 3),
            "dom_shaft_match": dom_shaft_match,
            "secondary_peak_hz": round(f_sec, 2),
            "secondary_vel_rms_mm_s": round(v_sec, 3),
            "secondary_harmonic_hits": sec_harmonic_hits,
            "sec_shaft_match": sec_shaft_match,
            "freq_ratio_dom_over_sec": round(f_dom / f_sec, 3) if f_sec > 0 else None,
            "grid_2fl_acc_peak_m_s2": round(amp_2fl, 4),
        },
    )

    # --- 2. Band-HF: 1000 - 5000 Hz ---
    hf_hi = min(5000.0, fs / 2.0)
    m_hf = (freqs >= 1000.0) & (freqs <= hf_hi)
    hf_acc_var = float(np.sum(pu[m_hf]))
    hf_acc_rms = float(np.sqrt(hf_acc_var))
    hf_energy_share = hf_acc_var / total_acc_var
    hf_idx = np.where(m_hf)[0]
    hf_pk = hf_idx[int(np.argmax(mag_a[hf_idx]))] if len(hf_idx) > 0 else 0

    hf_kurt, ef_hf, em_hf = _envelope_spectrum(amp_ac, fs, 2500.0, min(5000.0, fs / 2.0 - 100.0))
    grid_env_hits: List[Dict[str, float]] = []
    if len(ef_hf) > 0:
        m_e = (ef_hf >= 10.0) & (ef_hf <= 600.0)
        med_hf = float(np.median(em_hf[m_e])) if np.any(m_e) else 1e-12
        for k in range(1, 11):
            tgt = k * cfg.grid_hz
            mk = (ef_hf >= tgt - max(2.0, 2.0 * df)) & (ef_hf <= tgt + max(2.0, 2.0 * df))
            if np.any(mk):
                s_idx = np.where(mk)[0]
                p = s_idx[int(np.argmax(em_hf[s_idx]))]
                snr = float(em_hf[p] / max(med_hf, 1e-12))
                if snr >= cfg.hf_grid_env_snr_min and abs(float(ef_hf[p]) - tgt) <= 1.5:
                    grid_env_hits.append({
                        "target_hz": tgt,
                        "actual_hz": round(float(ef_hf[p]), 2),
                        "snr": round(snr, 2),
                    })

    # [v3.3 P0] 检测变频器非 50Hz 载波对称边带簇（如 4 kHz ± k*67.15 Hz）
    vfd_carrier_cluster = _detect_vfd_carrier_sidebands(freqs, mag_a, ef_hf, em_hf, df, hf_kurt)
    em_mod_freqs: List[float] = list(vfd_carrier_cluster["em_modulation_freqs_hz"]) if vfd_carrier_cluster else []
    vfd_win = vfd_carrier_cluster["cluster_window_hz"] if vfd_carrier_cluster else None

    # [v3.3 P0] 检测多阶机械啮合谐波梳（如 270.59 Hz 螺杆转子啮合族与 422.12 Hz 增速齿轮啮合族）
    harmonic_combs = _detect_harmonic_combs(
        freqs, mag_a, df,
        grid_hz=cfg.grid_hz,
        vfd_cluster_window=vfd_win,
        em_mod_freqs=em_mod_freqs,
        min_harmonics=cfg.comb_min_harmonics,
        min_comb_rms=cfg.comb_min_rms_m_s2,
    )

    band_hf = BandMetrics(
        band_name="HF_电磁与共振段",
        f_low_hz=1000.0,
        f_high_hz=round(hf_hi, 1),
        acc_rms_m_s2=round(hf_acc_rms, 4),
        acc_energy_share_pct=round(hf_energy_share * 100.0, 2),
        vel_rms_mm_s=None,
        band_kurtosis=round(hf_kurt, 3),
        dominant_peak_hz=round(float(freqs[hf_pk]), 2),
        dominant_peak_amp=round(float(mag_a[hf_pk]), 3),
        extra={
            "grid_harmonic_env_hits_count": len(grid_env_hits),
            "grid_harmonic_env_hits": grid_env_hits[:6],
            "vfd_carrier_cluster": vfd_carrier_cluster,
            "harmonic_combs": harmonic_combs,
        },
    )

    # --- 3. Band-UHF: 5000 - 10000 Hz ---
    uhf_hi = min(10000.0, fs / 2.0)
    m_uhf = (freqs >= 5000.0) & (freqs <= uhf_hi)
    uhf_acc_var = float(np.sum(pu[m_uhf])) if np.any(m_uhf) else 0.0
    uhf_acc_rms = float(np.sqrt(uhf_acc_var))
    uhf_kurt, ef_uhf, em_uhf = _envelope_spectrum(amp_ac, fs, 5000.0, min(10000.0, fs / 2.0 - 100.0))

    uhf_env_dom_hz, uhf_env_dom_snr = 0.0, 0.0
    if len(ef_uhf) > 0:
        m_ue = (ef_uhf >= 10.0) & (ef_uhf <= 600.0)
        if np.any(m_ue):
            sub_u = np.where(m_ue)[0]
            med_u = float(np.median(em_uhf[sub_u]))
            pk_u = sub_u[int(np.argmax(em_uhf[sub_u]))]
            uhf_env_dom_hz = float(ef_uhf[pk_u])
            uhf_env_dom_snr = float(em_uhf[pk_u] / max(med_u, 1e-12))

    band_uhf = BandMetrics(
        band_name="UHF_冲击与摩擦段",
        f_low_hz=5000.0,
        f_high_hz=round(uhf_hi, 1),
        acc_rms_m_s2=round(uhf_acc_rms, 4),
        acc_energy_share_pct=round(uhf_acc_var / total_acc_var * 100.0, 2),
        vel_rms_mm_s=None,
        band_kurtosis=round(uhf_kurt, 3),
        dominant_peak_hz=round(uhf_env_dom_hz, 2),
        dominant_peak_amp=round(uhf_env_dom_snr, 2),
        extra={
            "uhf_env_dom_hz": round(uhf_env_dom_hz, 2),
            "uhf_env_dom_snr": round(uhf_env_dom_snr, 2),
        },
    )

    # --- 4. 联合规则评估 (R1 ~ R7) ---
    hits: List[JointRuleHit] = []
    rec_hyp_ids: List[str] = []
    em_contaminated_bands: List[List[float]] = []

    def _add_hyps(hids: List[str]) -> None:
        for h in hids:
            if h not in rec_hyp_ids:
                rec_hyp_ids.append(h)

    ax_pfx = f"[{axis_label}轴] " if axis_label else ""
    # R1: 低频单峰主导速度异常（[v3.6 升级] 显式标注方向、口径与单峰窄带能量积分计算来源）
    r1_triggered = (
        (overall_vel_rms >= cfg.vel_warn_mm_s and dom_energy_share >= cfg.lf_dom_energy_share_min)
        or (overall_vel_rms >= 1.5 and dom_energy_share >= 0.55)
    )
    if r1_triggered:
        sev = "CRITICAL" if overall_vel_rms >= cfg.vel_severe_mm_s else (
            "WARN" if overall_vel_rms >= cfg.vel_alarm_mm_s else "WATCH"
        )
        if f_dom >= 100.0 and not dom_shaft_match:
            hyps = ["HYP_AERO_STALL_BPF", "HYP_STRUCTURAL_RESONANCE"]
            r1_title = f"低频高阶单频尖峰主导（{f_dom:.1f} Hz，疑似叶片通过倍频/电磁谐波或结构共振）"
            r1_ev = (
                f"{ax_pfx}10–1000 Hz 速度全带 RMS={overall_vel_rms:.2f} mm/s，窄带主峰 {f_dom:.2f} Hz 谱线积分贡献 "
                f"{v_dom:.2f} mm/s（占该轴 10–1000 Hz 总速度均方能量 {dom_energy_share*100:.1f}%），频点 >= 100 Hz，偏向水力/气动叶片通过频率或其倍频、电磁谐波或结构共振放大（激励来源与结构放大须分开验证）"
            )
        elif dom_shaft_match:
            hyps = ["HYP_UNBALANCE_1X", "HYP_STRUCTURAL_RESONANCE", "HYP_LOOSENESS_SOFTFOOT"]
            r1_title = f"已确认 1X 转频主导型高烈度速度振动（{dom_shaft_match['shaft_name']} 轴）"
            r1_ev = (
                f"{ax_pfx}10–1000 Hz 速度全带 RMS={overall_vel_rms:.2f} mm/s，主峰 {f_dom:.2f} Hz 已与已知转频 "
                f"{dom_shaft_match['shaft_name']}={dom_shaft_match['known_hz']:.3f} Hz 锁定为 1X（偏差 {dom_shaft_match['error_hz']:.2f} Hz），"
                f"单峰贡献 {v_dom:.2f} mm/s（占总速度能量 {dom_energy_share*100:.1f}%）"
            )
        else:
            hyps = ["HYP_UNBALANCE_1X", "HYP_STRUCTURAL_RESONANCE", "HYP_LOOSENESS_SOFTFOOT"]
            r1_title = "低频单峰主导型速度振动异常"
            r1_ev = (
                f"{ax_pfx}10–1000 Hz 速度全带 RMS={overall_vel_rms:.2f} mm/s，主峰 {f_dom:.2f} Hz 谱线积分贡献 "
                f"{v_dom:.2f} mm/s（占总速度能量 {dom_energy_share*100:.1f}%）"
            )
        if trial:
            r1_ev=(f"{ax_pfx}10–1000 Hz 全窗速度 RMS {overall_vel_rms:.2f} mm/s，"
                   f"Hann 单频格 {f_dom:.2f} Hz 折算 RMS {v_dom:.2f} mm/s。"
                   f"另按未加窗谱积分 ±3 Hz，带内 RMS {np.sqrt(dom_energy_share*total_vel_var):.2f} mm/s，"
                   f"占同窗速度均方 {dom_energy_share:.1%}。")
        hits.append(JointRuleHit(
            rule_id="R1_LF_DOMINANT_VELOCITY",
            title=r1_title,
            severity=sev,
            evidence_summary=r1_ev,
            triggered_metrics={
                "axis": axis_label or "未标方向",
                "vel_rms": round(overall_vel_rms, 2),
                "f_dom_hz": round(f_dom, 2),
                "share_pct": round(dom_energy_share * 100, 1),
                "confirmed_1x_match": bool(dom_shaft_match is not None),
                "matched_shaft_name": dom_shaft_match["shaft_name"] if dom_shaft_match else None,
            },
            candidate_hypothesis_ids=hyps,
        ))
        _add_hyps(hyps)

    # R2: 双低频非整数倍并存
    if v_sec >= cfg.lf_secondary_vel_min_mm_s and f_sec > 0 and f_dom > 0:
        ratio = round(f_dom / f_sec, 3)
        if abs(ratio - round(ratio)) > 0.08:
            hyps = ["HYP_BELT_SLIP_ECCENTRIC", "HYP_AERO_STALL_BPF", "HYP_EXTERNAL_TRANSMISSION"]
            if dom_shaft_match or sec_shaft_match:
                dom_tag = f"{dom_shaft_match['shaft_name']} 1X ({f_dom:.2f} Hz)" if dom_shaft_match else f"主峰 {f_dom:.2f} Hz"
                sec_tag = f"{sec_shaft_match['shaft_name']} 1X ({f_sec:.2f} Hz)" if sec_shaft_match else f"次峰 {f_sec:.2f} Hz"
                r2_title = "已确认双轴传动比并存（皮带/双轴传递特征）"
                r2_ev = (
                    f"{dom_tag} ({v_dom:.2f} mm/s) 与 {sec_tag} ({v_sec:.2f} mm/s, 命中 {sec_harmonic_hits} 阶谐波) "
                    f"构成 {ratio:.3f} 增速/传动比，明确指示双轴传动拓扑"
                )
            else:
                r2_title = "双低频非整数倍主导峰并存（疑似皮带/双轴或外部激励）"
                r2_ev = (
                    f"主峰 {f_dom:.2f} Hz ({v_dom:.2f} mm/s) 与次峰 {f_sec:.2f} Hz ({v_sec:.2f} mm/s, "
                    f"命中 {sec_harmonic_hits} 阶谐波) 比值为 {ratio:.3f}，需核对传动比或变频运行频率"
                )
            hits.append(JointRuleHit(
                rule_id="R2_DUAL_LF_NON_INTEGER_PEAKS",
                title=r2_title,
                severity="WARN",
                evidence_summary=r2_ev,
                triggered_metrics={
                    "f_dom_hz": round(f_dom, 2),
                    "f_sec_hz": round(f_sec, 2),
                    "ratio": ratio,
                    "confirmed_dual_shaft": bool(dom_shaft_match or sec_shaft_match),
                },
                candidate_hypothesis_ids=hyps,
            ))
            _add_hyps(hyps)

    # R3: 中高频电磁/PWM载波梳状边带（支持工频 50Hz 整数倍 与 变频器动态 2f_e 载波对称边带簇）
    has_grid_r3 = hf_energy_share >= cfg.hf_energy_share_min and len(grid_env_hits) >= cfg.hf_grid_env_min_hits
    has_vfd_r3 = hf_energy_share >= cfg.hf_energy_share_min and (vfd_carrier_cluster is not None)
    if has_grid_r3 or has_vfd_r3:
        em_contaminated_bands.append([1000.0, round(hf_hi, 1)])
        if vfd_carrier_cluster is not None:
            sb_hz = vfd_carrier_cluster["sideband_spacing_hz"]
            fe_hz = vfd_carrier_cluster["inferred_vfd_fe_hz"]
            is_grid_fe = abs(fe_hz - cfg.grid_hz) <= 1.8
            if is_grid_fe:
                hyps = ["HYP_MOTOR_AIRGAP_ECCENTRICITY", "HYP_VFD_PWM_EM_HARMONIC"]
                r3_title = f"中高频电磁槽谐波伴工频 2f_L={sb_hz:.2f}Hz 对称边带（待核实是否变频驱动）"
                r3_ev = (
                    f"1-5 kHz 聚集 {hf_energy_share*100:.1f}% 加速度能量（主峰 {freqs[hf_pk]:.2f} Hz, 峰值 {mag_a[hf_pk]:.2f} m/s²，"
                    f"带内峭度 {hf_kurt:.2f} 呈平稳正弦调制），检出等间距边带 Δf={sb_hz:.2f} Hz（对应工频 f_L≈{fe_hz:.2f} Hz 含时钟漂移），"
                    "偏向电机电磁槽谐波/气隙偏心；若现场为工频直启电机则无需按变频器调整载波"
                )
            else:
                hyps = ["HYP_VFD_PWM_EM_HARMONIC", "HYP_MOTOR_AIRGAP_ECCENTRICITY"]
                r3_title = f"中高频窄带载波聚集伴变频 2f_e={sb_hz:.2f}Hz 对称调制边带（VFD PWM 开关激励）"
                r3_ev = (
                    f"1-5 kHz 聚集 {hf_energy_share*100:.1f}% 加速度能量（主峰 {freqs[hf_pk]:.2f} Hz, 峰值 {mag_a[hf_pk]:.2f} m/s²，"
                    f"带内峭度 {hf_kurt:.2f} 呈平稳正弦调制），检出等间距对称边带 Δf={sb_hz:.2f} Hz（若该间隔为两倍电频，则推算 f_e≈{fe_hz:.2f} Hz）"
                )
            r3_metrics = {
                "hf_share_pct": round(hf_energy_share * 100, 1),
                "grid_hits": len(grid_env_hits),
                "vfd_sideband_spacing_hz": sb_hz,
                "inferred_vfd_fe_hz": fe_hz,
                "is_grid_50hz_sideband": is_grid_fe,
                "hf_kurtosis": round(hf_kurt, 2),
            }
        else:
            hyps = ["HYP_MOTOR_AIRGAP_ECCENTRICITY", "HYP_VFD_PWM_EM_HARMONIC"]
            r3_title = f"中高频能量聚集伴 {cfg.grid_hz:g}Hz 整数倍调制边带（工频电磁/待核实变频）"
            r3_ev = (
                f"1-5 kHz 聚集 {hf_energy_share*100:.1f}% 加速度能量 (主峰 {freqs[hf_pk]:.1f} Hz)，"
                f"2.5-5 kHz 包络谱精准命中 {len(grid_env_hits)} 个 {cfg.grid_hz:.0f}Hz 整数倍峰"
            )
            r3_metrics = {"hf_share_pct": round(hf_energy_share * 100, 1), "grid_hits": len(grid_env_hits)}
        hits.append(JointRuleHit(
            rule_id="R3_HF_PWM_OR_EM_COMB",
            title=r3_title,
            severity="WARN",
            evidence_summary=r3_ev,
            triggered_metrics=r3_metrics,
            candidate_hypothesis_ids=hyps,
        ))
        _add_hyps(hyps)

    # [v3.3 P0 新增] R7: 中高频多阶机械啮合/脉动谐波梳规则（螺杆转子/齿轮箱啮合）
    if harmonic_combs:
        comb_descs = []
        for idx_c, c in enumerate(harmonic_combs[:3], 1):
            dh = c["dominant_harmonic"]
            comb_descs.append(
                f"谐波梳#{idx_c} 基频 {c['fundamental_hz']:.2f} Hz（命中 {c['harmonic_count']} 阶，合成 RMS={c['comb_rms_m_s2']:.2f} m/s²，"
                f"最强谐波 {dh['order']}X={dh['freq_hz']:.1f} Hz 峰值 {dh['peak_m_s2']:.2f} m/s²）"
            )
        lock_note = ""
        if len(harmonic_combs) >= 2 and harmonic_combs[0].get("dual_comb_lock_ratio"):
            lr = harmonic_combs[0]["dual_comb_lock_ratio"]
            if lr.get("rational_fraction"):
                lock_note = f"；双啮合基频比值 f2/f1={lr['f2_over_f1']:.4f} 接近有理数，实际齿比待核验 {lr['rational_fraction']}"
            else:
                lock_note = f"；双啮合基频比值 f2/f1={lr['f2_over_f1']:.4f}"
        hyps_r7 = ["HYP_SCREW_ROTOR_MESH", "HYP_GEAR_MESH_MODULATION"]
        hits.append(JointRuleHit(
            rule_id="R7_HARMONIC_COMB_MESH",
            title="检出高阶严格整数倍机械啮合/转子脉动谐波梳",
            severity="WARN",
            evidence_summary="；".join(comb_descs) + lock_note,
            triggered_metrics={
                "comb_count": len(harmonic_combs),
                "fundamentals_hz": [c["fundamental_hz"] for c in harmonic_combs],
                "max_comb_rms_m_s2": max(c["comb_rms_m_s2"] for c in harmonic_combs),
            },
            candidate_hypothesis_ids=hyps_r7,
        ))
        _add_hyps(hyps_r7)

    # R4 / R5: 超高频局部高峭度
    if uhf_kurt >= cfg.uhf_kurtosis_warn and uhf_env_dom_snr >= cfg.uhf_env_snr_min:
        is_sync = (f_dom > 0 and abs(uhf_env_dom_hz - f_dom) <= cfg.sync_freq_tol_hz) or (
            f_sec > 0 and abs(uhf_env_dom_hz - f_sec) <= cfg.sync_freq_tol_hz
        )
        if is_sync:
            hyps = ["HYP_BEARING_EARLY_LUBE_RUB", "HYP_LOOSENESS_SOFTFOOT"]
            hits.append(JointRuleHit(
                rule_id="R4_UHF_SYNC_RUB_OR_LUBE",
                title="超高频局部高峭度且与转频主峰同步（早期碰摩/润滑不良）",
                severity="WARN",
                evidence_summary=(
                    f"5-10 kHz 局部峭度={uhf_kurt:.2f}（全频仅 {overall_kurt:.2f}），"
                    f"包络主峰 {uhf_env_dom_hz:.2f} Hz（SNR={uhf_env_dom_snr:.1f}x）与低频主峰同步"
                ),
                triggered_metrics={"uhf_kurt": round(uhf_kurt, 2), "uhf_env_hz": round(uhf_env_dom_hz, 2), "snr": round(uhf_env_dom_snr, 1)},
                candidate_hypothesis_ids=hyps,
            ))
            _add_hyps(hyps)
        else:
            hyps = ["HYP_BEARING_SPALLING_ASYNC"]
            hits.append(JointRuleHit(
                rule_id="R5_UHF_ASYNC_BEARING_IMPACT",
                title="超高频局部高峭度且存在非同步周期冲击（疑似滚动轴承早期缺陷）",
                severity="WARN",
                evidence_summary=(
                    f"5-10 kHz 局部峭度={uhf_kurt:.2f}，包络主峰 {uhf_env_dom_hz:.2f} Hz（SNR={uhf_env_dom_snr:.1f}x）"
                    "非低频主峰同步成分，建议补齐轴承型号进入 L2 精诊"
                ),
                triggered_metrics={"uhf_kurt": round(uhf_kurt, 2), "uhf_env_hz": round(uhf_env_dom_hz, 2), "snr": round(uhf_env_dom_snr, 1)},
                candidate_hypothesis_ids=hyps,
            ))
            _add_hyps(hyps)

    # R6: 与 Layer 1 温振四象限 & 三轴方向比融合（含多轴防呆门控 + 热平衡稳态方向比协同）
    fusion_notes: List[str] = []
    if sentinel_quadrant:
        fusion_notes.append(f"温振象限={sentinel_quadrant}")
        if sentinel_quadrant.startswith("Q1"):
            _add_hyps(["HYP_BEARING_EARLY_LUBE_RUB", "HYP_BEARING_SPALLING_ASYNC"])
        elif sentinel_quadrant.startswith("Q4"):
            _add_hyps(["HYP_COOLING_OR_ELECTRICAL_THERMAL"])

    if ramp_temp_hf_corr is not None and ramp_temp_hf_corr <= -0.60:
        fusion_notes.append(f"冷机热爬坡温-振强负相关(r={ramp_temp_hf_corr:.2f}，高频峰值随升温单调收敛)")

    if triaxial_audit_status == "DUPLICATE_CHANNEL_BLOCK":
        fusion_notes.append("三轴防呆已拦截（DUPLICATE_CHANNEL_BLOCK），已强制阻断 R6 三轴方向比融合以防误报")
    else:
        effective_ratio_a = max(
            [r for r in (direction_ratio_a, steady_direction_ratio_a) if r is not None and np.isfinite(r)],
            default=None,
        )
        if effective_ratio_a is not None and effective_ratio_a >= 0.65:
            if (direction_ratio_a is None or direction_ratio_a < 0.65) and steady_direction_ratio_a is not None:
                snapshot_ratio = "未测" if direction_ratio_a is None else f"{direction_ratio_a:.2f}"
                r6_ev = (
                    f"本次波形轴向比为{snapshot_ratio}；运行趋势 P75 轴向速度比为"
                    f"A/max(V,H)={steady_direction_ratio_a:.2f}>=0.65（热膨胀不对中或加载轴向推力偏大）"
                )
            else:
                r6_ev = f"轴向速度比 A/max(V,H)={effective_ratio_a:.2f}>=0.65（指向轴系角向/综合不对中或轴向推力偏大）"
            fusion_notes.append(r6_ev)
            hits.append(JointRuleHit(
                rule_id="R6_DIRECTION_ANISOTROPY",
                title="三轴速度方向比呈显著轴向主导（热态不对中或轴向推力异常）",
                severity="WATCH",
                evidence_summary=r6_ev,
                triggered_metrics={
                    "waveform_ratio_a": direction_ratio_a,
                    "steady_ratio_a": steady_direction_ratio_a,
                    "effective_ratio_a": round(effective_ratio_a, 3),
                },
                candidate_hypothesis_ids=["HYP_MISALIGNMENT"],
            ))
            _add_hyps(["HYP_MISALIGNMENT"])
        if direction_ratio_vh is not None and direction_ratio_vh >= 2.0:
            fusion_notes.append(f"垂平比 V/H={direction_ratio_vh:.2f}>=2.0(指向垂直松动/底脚刚度)")
            _add_hyps(["HYP_LOOSENESS_SOFTFOOT"])

    sentinel_fusion_note = "；".join(fusion_notes) if fusion_notes else "未传入10分钟宏观象限或有效三轴方向比（当前仅基于单通道波形评估）"

    severities = [h.severity for h in hits]
    if "CRITICAL" in severities:
        overall_sev = "CRITICAL"
        action = "立即升级至二级波形精诊并安排现场降载/停机点检（同步抓全机三轴波形与10分钟温振趋势）"
    elif "WARN" in severities:
        overall_sev = "WARN"
        action = "触发 Layer 2 弱先验/L2 精诊，并按待补证清单核实转速、传动比及相邻测点同步波形"
    elif "WATCH" in severities:
        overall_sev = "WATCH"
        action = "纳入重点跟踪队列，持续观察 10 分钟趋势斜率变化"
    else:
        overall_sev = "NORMAL"
        action = "三频段均未命中异常联合规则，维持常规 10 分钟哨兵巡检"

    res = MultibandJointResult(
        fs_hz=round(fs, 2),
        overall_acc_rms_m_s2=round(overall_acc_rms, 4),
        overall_vel_rms_mm_s=round(overall_vel_rms, 4),
        overall_kurtosis=round(overall_kurt, 3),
        severity_level=overall_sev,
        bands=[band_lf, band_hf, band_uhf],
        rule_hits=hits,
        recommended_hypothesis_ids=rec_hyp_ids,
        escalation_action=action,
        sentinel_fusion_note=sentinel_fusion_note,
        em_contaminated_bands_hz=em_contaminated_bands,
        em_modulation_freqs_hz=em_mod_freqs,
        harmonic_combs=harmonic_combs,
        known_shaft_matches=known_shaft_matches,
    )
    return res.to_dict() if return_detail else res


def analyze_triaxial_lf_acceleration(
    axis_waves: Dict[str, np.ndarray],
    fs_hz: float,
    *,
    axis_rates: Optional[Dict[str, float]] = None,
    f_lo: float = 10.0,
    f_hi: float = 1000.0,
    n_top_peaks: int = 6,
) -> Dict[str, Any]:
    """
    [v3.3.4 新增] 三轴低频加速度 (10–1000 Hz) 联合频谱分析算子。
    弥补低频速度谱因 1/f 积分衰减对 200–1000 Hz 高阶水力/电磁/松动谐波不敏感的盲区，
    输出各轴低频加速度 RMS、占比、有效中心频率 f_eff、三轴方向比及主导峰值清单。
    """
    per_axis: Dict[str, Dict[str, Any]] = {}
    env_spec: Optional[np.ndarray] = None
    freqs_ref: Optional[np.ndarray] = None
    axis_specs: Dict[str, np.ndarray] = {}

    for ax_k, raw_sig in axis_waves.items():
        w = np.asarray(raw_sig, dtype=float)
        w = w - np.mean(w)
        n = len(w)
        if n < 64:
            continue
        freqs = np.fft.rfftfreq(n, d=1.0 / (axis_rates or {}).get(ax_k, fs_hz))
        win = np.hanning(n)
        spec_pk = np.abs(np.fft.rfft(w * win)) * (2.0 / np.sum(win))
        X_rect = np.abs(np.fft.rfft(w)) * (2.0 / n)

        m_all = freqs >= 0.5
        m_lf = (freqs >= f_lo) & (freqs <= min(f_hi, freqs[-1]))
        total_acc_rms = float(np.sqrt(np.sum((X_rect[m_all] ** 2) / 2.0)))
        lf_acc_rms = float(np.sqrt(np.sum((X_rect[m_lf] ** 2) / 2.0)))
        lf_share_pct = (lf_acc_rms ** 2 / max(total_acc_rms ** 2, 1e-12)) * 100.0

        # 同频段速度 RMS 用于计算有效中心频率 f_eff = a_rms / (2*pi*v_rms)
        v_bins = np.zeros_like(X_rect)
        v_bins[m_lf] = X_rect[m_lf] / (2.0 * np.pi * freqs[m_lf]) * 1000.0
        lf_vel_rms = float(np.sqrt(np.sum((v_bins[m_lf] ** 2) / 2.0)))
        f_eff = (lf_acc_rms / max(2.0 * np.pi * (lf_vel_rms * 1e-3), 1e-9)) if lf_vel_rms > 1e-4 else 0.0

        # 局部峰值提取（最小间距 18 Hz）
        idx_lf = np.where(m_lf)[0]
        cands: List[Tuple[float, float]] = []
        for k in idx_lf[1:-1]:
            if spec_pk[k] > spec_pk[k - 1] and spec_pk[k] >= spec_pk[k + 1]:
                cands.append((float(spec_pk[k]), float(freqs[k])))
        cands.sort(reverse=True)
        top_pks: List[Dict[str, float]] = []
        for amp, fq in cands:
            if all(abs(fq - p["freq_hz"]) >= 18.0 for p in top_pks):
                top_pks.append({"freq_hz": round(fq, 2), "acc_peak_m_s2": round(amp, 3)})
            if len(top_pks) >= 5:
                break

        per_axis[ax_k] = {
            "lf_acc_rms_m_s2": round(lf_acc_rms, 4),
            "lf_acc_energy_share_pct": round(lf_share_pct, 2),
            "lf_vel_rms_mm_s": round(lf_vel_rms, 4),
            "effective_freq_hz": round(f_eff, 1),
            "dominant_peak_hz": top_pks[0]["freq_hz"] if top_pks else None,
            "dominant_peak_m_s2": top_pks[0]["acc_peak_m_s2"] if top_pks else None,
            "top_peaks": top_pks,
        }
        axis_specs[ax_k] = spec_pk
        if axis_rates is None:
            freqs_ref = freqs
            env_spec = spec_pk.copy() if env_spec is None else np.maximum(env_spec, spec_pk)

    # 三轴合并主峰（标注主导轴）
    global_peaks: List[Dict[str, Any]] = []
    if axis_rates is not None:
        candidates = [
            (peak["acc_peak_m_s2"], peak["freq_hz"], axis)
            for axis, metrics in per_axis.items() for peak in metrics["top_peaks"]
        ]
        for amp, fq, axis in sorted(candidates, reverse=True):
            if all(abs(fq - peak["freq_hz"]) >= 25 for peak in global_peaks):
                global_peaks.append({"freq_hz": fq, "acc_peak_m_s2": amp, "dominant_axis": axis})
            if len(global_peaks) >= n_top_peaks:
                break
    elif env_spec is not None and freqs_ref is not None:
        m_lf = (freqs_ref >= f_lo) & (freqs_ref <= min(f_hi, freqs_ref[-1]))
        idx_lf = np.where(m_lf)[0]
        cands_g: List[Tuple[float, float, int]] = []
        for k in idx_lf[1:-1]:
            if env_spec[k] > env_spec[k - 1] and env_spec[k] >= env_spec[k + 1]:
                cands_g.append((float(env_spec[k]), float(freqs_ref[k]), int(k)))
        cands_g.sort(reverse=True)
        for amp, fq, kb in cands_g:
            if all(abs(fq - p["freq_hz"]) >= 25.0 for p in global_peaks):
                dom_ax = max(axis_specs.keys(), key=lambda ax: float(axis_specs[ax][kb]))
                global_peaks.append({
                    "freq_hz": round(fq, 2),
                    "acc_peak_m_s2": round(amp, 3),
                    "dominant_axis": dom_ax,
                })
            if len(global_peaks) >= n_top_peaks:
                break

    rms_v = per_axis.get("V", {}).get("lf_acc_rms_m_s2", 0.0)
    rms_a = per_axis.get("A", {}).get("lf_acc_rms_m_s2", 0.0)
    rms_h = per_axis.get("H", {}).get("lf_acc_rms_m_s2", 0.0)
    dom_axis = max(("V", "A", "H"), key=lambda k: per_axis.get(k, {}).get("lf_acc_rms_m_s2", 0.0))
    ratio_a = round(rms_a / max(rms_v, rms_h, 1e-6), 3) if max(rms_v, rms_h) > 0 else None
    ratio_vh = round(rms_v / max(rms_h, 1e-6), 3) if rms_h > 0 else None

    if axis_rates is not None and per_axis:
        dom_axis = max(per_axis, key=lambda axis: per_axis[axis]["lf_acc_rms_m_s2"])
        if not {"V", "A", "H"} <= per_axis.keys():
            ratio_a = ratio_vh = None

    top1 = global_peaks[0] if global_peaks else None
    top1_str = f"主峰 {top1['freq_hz']:.1f} Hz ({top1['dominant_axis']}轴 {top1['acc_peak_m_s2']:.2f} m/s²)" if top1 else "无显著峰值"
    eff_dom = per_axis.get(dom_axis, {}).get("effective_freq_hz", 0.0)
    summary = (
        f"10–1000 Hz 三轴低频加速度 RMS：V={rms_v:.2f} / A={rms_a:.2f} / H={rms_h:.2f} m/s²（{dom_axis}轴主导，"
        f"有效中心频率 f_eff≈{eff_dom:.0f} Hz），{top1_str}。"
    )
    return {
        "band_hz": [f_lo, f_hi],
        "dominant_axis": dom_axis,
        "lf_acc_ratio_a": ratio_a,
        "lf_acc_ratio_vh": ratio_vh,
        "per_axis": per_axis,
        "global_top_peaks": global_peaks,
        "summary_text": summary,
    }


def compute_triaxial_kinematics(*args, **kwargs):
    from kinematics_v40_operator import compute_triaxial_kinematics as measure

    return measure(*args, **kwargs)


def _detect_midband_sidebands_and_coupling(*args, **kwargs):
    from kinematics_v40_operator import detect_midband_sidebands

    return detect_midband_sidebands(*args, **kwargs)
