"""Specialized Signal Processing Operators for Ultra-Low-Speed 2TS Wind Main Bearings.

Implements:
  1. R0 low-speed revolution & sampling audit (ensures >= 5 revolutions at 5–17 rpm)
  2. Multi-channel synchronous wavefront / stress-release masking using the 8-ch array
  3. Computed Order Tracking (COT) angular resampling under variable speed
  4. Adaptive HF bandpass selection (Spectral Kurtosis / sub-band kurtosis)
  5. Angular-domain Squared Envelope Order Spectrum (SES) & Cyclostationary Coherence (CSC)
  6. Low-frequency axial/radial 1X & 3P (blade pass) extraction for preload-loss checks
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import numpy as np
from scipy import integrate, signal


def audit_low_speed_window(
    signals: Dict[str, np.ndarray],
    fs_hz: float,
    rpm_series: Optional[np.ndarray],
    mean_rpm: Optional[float],
    min_revolutions: float = 5.0,
    measured_revolutions: Optional[float] = None,
) -> Dict[str, Any]:
    """R0 gate: verify channel lengths, NaN/clipping, and shaft revolution coverage."""
    if not signals:
        return {"passed": False, "reason": "未提供任何振动通道数据", "revolutions": 0.0}

    if not np.isfinite(fs_hz) or fs_hz <= 0:
        return {"passed": False, "reason": "采样率须为正的有限数值。"}
    lengths = {ch: int(len(arr)) for ch, arr in signals.items()}
    n_samples = min(lengths.values())
    if n_samples < 32 or len(set(lengths.values())) > 1:
        return {"passed": False, "reason": "波形须在同一采样窗内且长度相同，每通道至少 32 点。",
                "channel_samples": lengths}
    duration_s = (n_samples - 1) / float(fs_hz)

    if measured_revolutions is not None:
        eff_rpm = measured_revolutions * 60 / duration_s
        rpm_min, rpm_max = float(np.min(rpm_series)), float(np.max(rpm_series))
        revolutions = measured_revolutions
    elif rpm_series is not None:
        rpm_arr = np.asarray(rpm_series, dtype=float)
        if rpm_arr.ndim != 1 or len(rpm_arr) < 2 or not np.isfinite(rpm_arr).all() or np.any(rpm_arr <= 0):
            return {"passed": False, "reason": "转速序列须有至少两个有限正值，且覆盖采样窗。"}
        eff_rpm = float(np.nanmean(rpm_arr))
        rpm_min = float(np.nanmin(rpm_arr))
        rpm_max = float(np.nanmax(rpm_arr))
        revolutions = float(integrate.trapezoid(rpm_arr / 60.0, dx=duration_s / (len(rpm_arr) - 1)))
    elif mean_rpm is not None and np.isfinite(mean_rpm) and mean_rpm > 0:
        eff_rpm = float(mean_rpm)
        rpm_min = eff_rpm
        rpm_max = eff_rpm
        revolutions = (eff_rpm / 60.0) * duration_s
    else:
        return {
            "passed": False,
            "reason": "缺少主轴转速(RPM)或键相信号，无法执行角域重采样",
            "duration_s": round(duration_s, 2),
            "revolutions": 0.0,
        }

    bad_channels = [
        ch for ch, arr in signals.items()
        if np.any(~np.isfinite(arr)) or float(np.std(arr)) < 1e-12
    ]
    rev_ok = revolutions >= min_revolutions
    passed = (len(bad_channels) == 0) and rev_ok

    warnings: List[str] = []
    if not rev_ok:
        warnings.append(
            f"当前采样时长 {duration_s:.1f}s 仅覆盖 {revolutions:.2f} 整转，低于超低速主轴承最低要求 ({min_revolutions:.1f} 转)，阶次分辨率受限。"
        )
    if bad_channels:
        warnings.append(f"异常/死值通道：{', '.join(bad_channels)}")

    return {
        "passed": passed,
        "reason": "准入通过。" if passed else " ".join(warnings),
        "duration_s": round(duration_s, 2),
        "fs_hz": float(fs_hz),
        "n_samples": n_samples,
        "channel_count": len(signals),
        "mean_rpm": round(eff_rpm, 3),
        "rpm_range": [round(rpm_min, 3), round(rpm_max, 3)],
        "revolutions": round(revolutions, 2),
        "min_revolutions_required": float(min_revolutions),
        "bad_channels": bad_channels,
        "warnings": warnings,
    }


def bandpass_filter(x: np.ndarray, fs_hz: float, low_hz: float, high_hz: float, order: int = 4) -> np.ndarray:
    """Zero-phase Butterworth bandpass filter with Nyquist safety clamping."""
    nyq = 0.5 * fs_hz
    lo = max(1.0, min(low_hz, nyq * 0.90))
    hi = min(high_hz, nyq * 0.95)
    if hi <= lo + 1.0:
        return x.copy()
    sos = signal.butter(order, [lo / nyq, hi / nyq], btype="bandpass", output="sos")
    return signal.sosfiltfilt(sos, x)


def detect_and_mask_wavefronts(
    signals: Dict[str, np.ndarray],
    fs_hz: float,
    channel_topology: List[Dict[str, Any]],
    hf_band: Tuple[float, float] = (1000.0, 8000.0),
    sync_window_ms: float = 2.0,
    min_channel_ratio: float = 0.75,
    spike_sigma: float = 5.0,
    load_zone_dominance_ratio: float = 1.45,
) -> Tuple[Dict[str, np.ndarray], Dict[str, Any]]:
    """Detect and suppress multi-channel coincident broadband stress-release wavefronts.

    Physics:
      - Stress-release / yaw-brake / pitch-impulse wavefronts propagate across the
        housing within sub-millisecond to ~2 ms arrival windows, exciting >=75% of
        all 8 channels simultaneously WITHOUT strong load-zone attenuation gradient.
      - True bearing roller/race impacts remain localized to the load zone (7 o'clock)
        of a single bearing row and do not trigger uniform full-array spikes.
    """
    ch_names = list(signals.keys())
    n = min(len(signals[c]) for c in ch_names)
    topo_map = {item["channel_id"]: item for item in channel_topology}

    hf_envs: Dict[str, np.ndarray] = {}
    spike_flags: Dict[str, np.ndarray] = {}
    win_samples = max(1, int(round(sync_window_ms * 1e-3 * fs_hz)))

    for ch in ch_names:
        x = np.asarray(signals[ch][:n], dtype=float)
        x_hf = bandpass_filter(x, fs_hz, hf_band[0], hf_band[1])
        env = np.abs(signal.hilbert(x_hf))
        hf_envs[ch] = env
        med = float(np.median(env))
        mad = float(np.median(np.abs(env - med))) * 1.4826 + 1e-12
        z_env = (env - med) / mad
        # Dilate spike mask by sync_window_ms to allow acoustic propagation lag
        raw_spike = (z_env > spike_sigma).astype(float)
        kernel = np.ones(2 * win_samples + 1, dtype=float)
        dilated = np.convolve(raw_spike, kernel, mode="same") > 0.5
        spike_flags[ch] = dilated

    coincident_ratio = np.mean(np.stack([spike_flags[c] for c in ch_names], axis=0), axis=0)
    candidate_mask = coincident_ratio >= min_channel_ratio

    # Distinguish true uniform wavefronts from localized load-zone faults
    load_chs = [c for c in ch_names if topo_map.get(c, {}).get("is_load_zone", False)]
    non_load_chs = [c for c in ch_names if not topo_map.get(c, {}).get("is_load_zone", False)]

    final_wavefront_mask = np.zeros(n, dtype=bool)
    event_count = 0

    # Find contiguous segments in candidate_mask
    padded = np.concatenate([[False], candidate_mask, [False]])
    starts = np.where(~padded[:-1] & padded[1:])[0]
    ends = np.where(padded[:-1] & ~padded[1:])[0]

    for s, e in zip(starts, ends):
        if load_chs and non_load_chs:
            lz_peak = max(float(np.max(hf_envs[c][s:e])) for c in load_chs)
            nlz_peak = max(float(np.max(hf_envs[c][s:e])) for c in non_load_chs) + 1e-12
            # If load-zone peak strongly dominates non-load-zone, preserve it as bearing impact
            if (lz_peak / nlz_peak) >= (load_zone_dominance_ratio * 1.35):
                continue
        pad_s = max(0, s - win_samples)
        pad_e = min(n, e + win_samples)
        final_wavefront_mask[pad_s:pad_e] = True
        event_count += 1

    # Replace masked wavefront segments with local median-scaled background smoothly
    cleaned: Dict[str, np.ndarray] = {}
    masked_fraction = float(np.mean(final_wavefront_mask))
    for ch in ch_names:
        x = np.asarray(signals[ch][:n], dtype=float).copy()
        if np.any(final_wavefront_mask):
            bg_val = float(np.median(x[~final_wavefront_mask])) if np.any(~final_wavefront_mask) else 0.0
            x[final_wavefront_mask] = bg_val
        cleaned[ch] = x

    stats = {
        "wavefront_event_count": event_count,
        "masked_sample_pct": round(masked_fraction * 100.0, 3),
        "sync_window_ms": sync_window_ms,
        "min_channel_ratio": min_channel_ratio,
        "mask_indices": np.where(final_wavefront_mask)[0][:200].tolist(),
    }
    return cleaned, stats


def build_shaft_phase(
    n_samples: int,
    fs_hz: float,
    rpm_series: Optional[np.ndarray],
    mean_rpm: Optional[float],
) -> np.ndarray:
    """Integrate instantaneous shaft speed into cumulative shaft angle (in revolutions)."""
    if rpm_series is not None and len(rpm_series) >= 2:
        rpm_interp = np.interp(
            np.linspace(0.0, 1.0, n_samples),
            np.linspace(0.0, 1.0, len(rpm_series)),
            np.asarray(rpm_series, dtype=float),
        )
    else:
        rpm_interp = np.full(n_samples, float(mean_rpm or 10.0), dtype=float)
    dt = 1.0 / float(fs_hz)
    rev_cumulative = np.cumsum(rpm_interp / 60.0) * dt
    rev_cumulative -= rev_cumulative[0]
    return rev_cumulative


def computed_order_tracking(
    x: np.ndarray,
    rev_cumulative: np.ndarray,
    points_per_rev: int = 2048,
) -> Tuple[np.ndarray, float]:
    """Resample time-domain signal onto uniform angular grid (points_per_rev samples/rev)."""
    total_revs = float(rev_cumulative[-1] - rev_cumulative[0])
    n_angle = max(points_per_rev, int(np.floor(total_revs * points_per_rev)))
    theta_grid = np.linspace(rev_cumulative[0], rev_cumulative[-1], n_angle, endpoint=False)
    x_ang = np.interp(theta_grid, rev_cumulative, x)
    return x_ang, total_revs


def select_adaptive_hf_band(
    x: np.ndarray,
    fs_hz: float,
    search_band: Tuple[float, float] = (1000.0, 8000.0),
    n_subbands: int = 4,
) -> Tuple[Tuple[float, float], float]:
    """Select the HF sub-band maximizing excess kurtosis * SNR proxy (Kurtogram-lite)."""
    nyq = 0.5 * fs_hz
    lo_all = max(500.0, min(search_band[0], nyq * 0.75))
    hi_all = min(search_band[1], nyq * 0.92)
    edges = np.linspace(lo_all, hi_all, n_subbands + 1)

    best_band = (float(edges[0]), float(edges[1]))
    best_score = -1.0
    best_kurt = 3.0

    for i in range(n_subbands):
        b_lo, b_hi = float(edges[i]), float(edges[i + 1])
        if b_hi - b_lo < 200.0:
            continue
        xf = bandpass_filter(x, fs_hz, b_lo, b_hi)
        std = float(np.std(xf)) + 1e-12
        kurt = float(np.mean(((xf - np.mean(xf)) / std) ** 4))
        # Favor bands with both elevated kurtosis and meaningful HF energy
        score = max(0.0, kurt - 2.5) * np.log1p(std * 10.0) + 0.1 * std
        if score > best_score:
            best_score = score
            best_band = (b_lo, b_hi)
            best_kurt = kurt

    return best_band, round(best_kurt, 2)


def compute_angular_envelope_and_csc(
    x: np.ndarray,
    fs_hz: float,
    rev_cumulative: np.ndarray,
    hf_band: Tuple[float, float],
    points_per_rev: int = 2048,
    max_order: float = 120.0,
) -> Dict[str, Any]:
    """Compute angular Squared Envelope Order Spectrum (SES) and CSC-like periodicity."""
    x_hf = bandpass_filter(x, fs_hz, hf_band[0], hf_band[1])
    env_t = np.abs(signal.hilbert(x_hf))
    hf_rms = float(np.sqrt(np.mean(x_hf ** 2)))
    hf_floor = float(np.percentile(env_t, 25))
    std_hf = float(np.std(x_hf)) + 1e-12
    local_kurt = float(np.mean(((x_hf - np.mean(x_hf)) / std_hf) ** 4))

    # Resample envelope to uniform shaft angle grid
    env_ang, total_revs = computed_order_tracking(env_t, rev_cumulative, points_per_rev)
    env_zero = env_ang - np.mean(env_ang)
    n_ang = len(env_zero)

    win = np.hanning(n_ang)
    spec = np.abs(np.fft.rfft(env_zero * win)) * (2.0 / (np.sum(win) + 1e-12))
    orders = np.fft.rfftfreq(n_ang, d=1.0 / points_per_rev)

    valid = (orders >= 0.2) & (orders <= max_order)
    orders_v = orders[valid]
    spec_v = spec[valid]

    # Cyclostationary coherence proxy: normalized local SNR in order domain
    med_floor = float(np.median(spec_v)) + 1e-12
    mad_floor = float(np.median(np.abs(spec_v - med_floor))) * 1.4826 + 1e-12
    csc_proxy = np.clip((spec_v - med_floor) / (spec_v + 3.0 * mad_floor), 0.0, 1.0)

    # Angular autocorrelation for periodicity check
    ac_full = signal.correlate(env_zero, env_zero, mode="full")[n_ang - 1:]
    ac_norm = ac_full / (ac_full[0] + 1e-12)
    # Ignore lag near 0 (< 0.015 rev)
    min_lag = max(10, int(0.015 * points_per_rev))
    max_lag = min(len(ac_norm), int(1.5 * points_per_rev))
    ac_peak = float(np.max(ac_norm[min_lag:max_lag])) if max_lag > min_lag else 0.0

    return {
        "hf_band_hz": [round(hf_band[0], 1), round(hf_band[1], 1)],
        "hf_rms": round(hf_rms, 4),
        "hf_floor": round(hf_floor, 4),
        "local_kurtosis": round(local_kurt, 2),
        "ac_periodicity_peak": round(ac_peak, 3),
        "orders": orders_v,
        "envelope_order_amp": spec_v,
        "csc_coherence": csc_proxy,
        "total_revs": round(total_revs, 2),
    }


def extract_low_freq_order_amplitudes(
    x: np.ndarray,
    rev_cumulative: np.ndarray,
    target_orders: Tuple[float, ...] = (1.0, 3.0),
    points_per_rev: int = 256,
    tol_order: float = 0.15,
) -> Dict[str, float]:
    """Extract low-frequency 1X and 3P (blade-pass) angular amplitudes for preload-loss check."""
    x_ang, _ = computed_order_tracking(x - np.mean(x), rev_cumulative, points_per_rev)
    n_ang = len(x_ang)
    win = np.hanning(n_ang)
    spec = np.abs(np.fft.rfft(x_ang * win)) * (2.0 / (np.sum(win) + 1e-12))
    orders = np.fft.rfftfreq(n_ang, d=1.0 / points_per_rev)

    out: Dict[str, float] = {}
    for ord_val in target_orders:
        mask = np.abs(orders - ord_val) <= tol_order
        amp = float(np.max(spec[mask])) if np.any(mask) else 0.0
        out[f"{ord_val:g}X"] = round(amp, 4)
    return out
