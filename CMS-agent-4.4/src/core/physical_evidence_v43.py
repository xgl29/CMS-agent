"""V4.3 guards and shared facts for the physical diagnosis."""

import numpy as np


AXIAL_RULE = "R13_AXIAL_1X_DOMINANCE"
SIDEBAND_RULE = "R12_SHAFT_SPACED_SIDEBANDS"
AXIAL_HYPOTHESIS = "HYP_MISALIGNMENT"
AXIAL_LABEL = "轴向 1X 主导（对中、安装面偏斜或端面跳动）"
GOVERNANCE_CATEGORY = "模板与数据治理"
NONPERIODIC_NOTE = "高频包络呈宽带平稳噪声，未检出显著周期冲击。"


def spectrum_series(spectra, shaft):
    """Keep broad Hz views from the same spectra used for orders and modulation."""
    low_limit = min(1000., max(300., 8 * (shaft or 0)))

    def retain_max(freq, values, start, end):
        indexes = np.flatnonzero((freq >= start) & (freq <= end))
        if len(indexes) > 4000:
            indexes = np.array([group[np.argmax(values[group])] for group in np.array_split(indexes, 4000)])
        return {"frequency_hz": freq[indexes].tolist(), "amplitude": values[indexes].tolist()}

    low, high = {}, {}
    high_limit = min(10_000., max(frequency[-1] for frequency, _ in spectra.values()))
    for axis, (frequency, acceleration) in spectra.items():
        velocity = np.divide(1000 * acceleration, 2 * np.pi * frequency, out=np.zeros_like(acceleration),
                             where=frequency > 0)
        # Exclude the zero bin and the unstable response of the integration at sub-resolution bins.
        low[axis] = retain_max(frequency, velocity, max(.5, 8 * frequency[1]), low_limit)
        high[axis] = retain_max(frequency, acceleration, 0., high_limit)
    return {"low_hz_limit": low_limit, "high_hz_limit": float(high_limit), "low_velocity": low, "acceleration": high}


def harmonic_lines(low, threshold):
    lead = low["one_x_direction"]
    reference = low["one_x_peak_mm_s"].get(lead)
    if not reference:
        return []
    return [{"axis": axis, "order": order, "ratio_to_primary_1x": peak["peak_mm_s"] / reference, **peak}
            for axis, details in low["axes"].items() for order in (2, 3)
            if (peak := details["orders"].get(str(order))) and peak["peak_mm_s"] >= threshold * reference]


def axial_dominance(low, analysis, policy, component, thresholds):
    if (not analysis["joint_comparable"] or not set("AVH") <= set(analysis["physical_valid_axes"])
            or not analysis.get("shaft_cycles") or min(analysis["shaft_cycles"].values()) < 4):
        return None
    role = component["component_role"]
    if role in {"structure", "recip"} or ("recip" in policy.scope_tags and role not in {"motor", "bearing", "coupling"}):
        return None
    ratio = low.get("axial_to_radial_1x")
    axial = low["axes"]["A"]
    speed = axial["velocity_rms_mm_s"]
    if (ratio is None or ratio < thresholds.axial_primary_ratio or speed < policy.velocity_high_alert_mm_s
            or not low["reference_hz"] or low["reference_hz"] < 10):
        return None
    # A strong higher-order line alone cannot make 1X the explanation for a safety-level RMS.
    one_x = low["one_x_peak_mm_s"]["A"]
    if one_x / np.sqrt(2.) < max(policy.vel_bands_mm_s[-1], .60 * speed):
        return None
    harmonics = [{"order": order, **peak, "ratio_to_axial_1x": peak["peak_mm_s"] / one_x}
                 for order in (2, 3) if (peak := axial["orders"].get(str(order)))
                 and peak["peak_mm_s"] >= thresholds.significant_harmonic_ratio * one_x]
    return {"reference_hz": low["reference_hz"], "axial_to_radial_1x": ratio,
            "axial_velocity_rms_mm_s": speed, "axial_harmonics": harmonics,
            "stable_subwindow": analysis["steady_segment_qualified"]}


def shaft_sideband_pair(peak, shaft, *, max_error=.05, min_snr_db=8.):
    if not shaft or len(peak["sidebands"]) != 2 or peak["snr_db"] < 12:
        return False
    offsets = sorted(side["offset_hz"] for side in peak["sidebands"])
    return (offsets[0] < 0 < offsets[1]
            and all(abs(abs(offset) / shaft - 1) <= max_error for offset in offsets)
            and all(side.get("snr_db", 0) >= min_snr_db for side in peak["sidebands"]))


def template_notes(inference):
    flags = set(inference.get("template_risk_flags", []))
    notes = []
    if "single_motor_incomplete_template" in flags:
        notes.append("补齐被驱动部件类型、实际传动拓扑与负载侧测点。")
    if "field_template_borrowing_risk" in flags:
        notes.append("存在台账借用模板的可能，核对本机实物构型和点位映射。")
    if inference.get("match_mode") in {"fallback_generic", "fuzzy_substring"}:
        notes.append("本次使用通用或近似映射，需核对设备台账中的标准模板。")
    return notes
