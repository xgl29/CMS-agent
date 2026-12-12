"""2D (RPM x Power) Operating Regime Binning Baseline for Variable-Speed Wind Turbines.

Eliminates false alarms from gust-driven speed/load swings by comparing current
bearing HF energy/floor metrics strictly against historical healthy samples in
the same (rpm_bin, power_bin) cell, separately for front and rear bearings.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import numpy as np


def _find_bin(value: float, edges: List[float]) -> Tuple[int, str]:
    for i in range(len(edges) - 1):
        if edges[i] <= value < edges[i + 1]:
            return i, f"[{edges[i]:g}, {edges[i + 1]:g})"
    if value < edges[0]:
        return -1, f"<{edges[0]:g}"
    return len(edges) - 1, f"≥{edges[-1]:g}"


def evaluate_regime_deviation(
    current_rpm: float,
    current_power_mw: Optional[float],
    current_metrics: Dict[str, float],
    historical_samples: List[Dict[str, Any]],
    rpm_edges: List[float],
    power_edges: List[float],
    min_bin_samples: int = 5,
) -> Dict[str, Any]:
    """Compute regime-conditioned Z-scores and P95 exceedance for current metrics."""
    power_val = float(current_power_mw) if current_power_mw is not None else 0.0
    rpm_idx, rpm_label = _find_bin(float(current_rpm), rpm_edges)
    pwr_idx, pwr_label = _find_bin(power_val, power_edges)

    matched: List[Dict[str, Any]] = []
    for sample in historical_samples if current_power_mw is not None else ():
        s_rpm = sample.get("rpm")
        s_pwr = sample.get("active_power_mw")
        if s_rpm is None or s_pwr is None:
            continue
        ri, _ = _find_bin(float(s_rpm), rpm_edges)
        pi, _ = _find_bin(float(s_pwr), power_edges)
        if ri == rpm_idx and pi == pwr_idx:
            matched.append(sample)

    bin_status = "calibrated" if len(matched) >= min_bin_samples else "insufficient_history"
    if current_power_mw is None:
        bin_status = "power_unmeasured"
    z_scores: Dict[str, Optional[float]] = {}
    p95_ratios: Dict[str, Optional[float]] = {}

    for key, cur_val in current_metrics.items():
        hist_vals = [float(s[key]) for s in matched if key in s and s[key] is not None]
        if len(hist_vals) >= min_bin_samples:
            arr = np.asarray(hist_vals, dtype=float)
            med = float(np.median(arr))
            mad = float(np.median(np.abs(arr - med))) * 1.4826
            std = max(mad, float(np.std(arr)), 1e-6)
            z_scores[key] = round((float(cur_val) - med) / std, 2)
            p95 = float(np.percentile(arr, 95)) + 1e-9
            p95_ratios[key] = round(float(cur_val) / p95, 2)
        else:
            z_scores[key] = None
            p95_ratios[key] = None

    # Identify light-load / cut-in regime where inner-ring skidding is most likely
    is_light_load_regime = (
        float(current_rpm) <= (rpm_edges[0] + 3.0)
        or (current_power_mw is not None and power_val <= 0.20 * power_edges[-1])
    )

    return {
        "rpm_bin": rpm_label,
        "power_bin_mw": pwr_label if current_power_mw is not None else "未接入功率",
        "matched_history_count": len(matched),
        "bin_status": bin_status,
        "is_light_load_regime": is_light_load_regime,
        "z_scores": z_scores,
        "p95_ratios": p95_ratios,
    }
