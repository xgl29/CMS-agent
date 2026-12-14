"""Universal Tapered Roller Bearing (TRB / 2TS) Kinematic Order Calculator.

Computes characteristic fault orders (FTF, BPFO, BPFI, BSF, 2xBSF) for any
tapered roller bearing given its envelope dimensions (d, D, T), roller count Z,
and contact angle alpha. Supports exact drawing overrides for pitch diameter Dp
and mean roller diameter Dw, or falls back to physically bounded geometric
estimation with explicit provenance tagging.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional


def compute_trb_orders(bearing_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Calculate kinematic orders per shaft revolution (X) for one TRB row."""
    bearing_id = str(bearing_cfg.get("bearing_id", "unknown"))
    label = str(bearing_cfg.get("label", bearing_id))
    d_mm = float(bearing_cfg["bore_d_mm"])
    D_mm = float(bearing_cfg["outer_D_mm"])
    T_mm = float(bearing_cfg.get("width_T_mm", 0.0))
    alpha_deg = float(bearing_cfg.get("contact_angle_deg", 20.0))
    Z_raw = bearing_cfg.get("roller_count_Z")

    radial_section_mm = (D_mm - d_mm) / 2.0
    if not (all(math.isfinite(value) for value in (d_mm, D_mm, T_mm, alpha_deg))
            and d_mm > 0 and radial_section_mm > 0 and T_mm > 0 and 0 < alpha_deg < 90):
        raise ValueError(f"{bearing_id} 的轴承外形尺寸或接触角无效。")

    dp_raw = bearing_cfg.get("pitch_diameter_mm")
    if dp_raw is not None:
        Dp = float(dp_raw)
        dp_source = "exact_drawing"
    else:
        Dp = 0.5 * (d_mm + D_mm)
        dp_source = "estimated_midpoint"
    if not d_mm < Dp < D_mm:
        raise ValueError(f"{bearing_id} 的节径须在内径与外径之间。")

    if Z_raw is None:
        return {
            "bearing_id": bearing_id,
            "label": label,
            "bore_d_mm": d_mm,
            "outer_D_mm": D_mm,
            "width_T_mm": T_mm,
            "contact_angle_deg": alpha_deg,
            "roller_count_Z": None,
            "pitch_diameter_mm": round(Dp, 2),
            "roller_diameter_mm": None,
            "geometry_source": "incomplete_missing_Z",
            "orders": None,
            "note": "缺少滚子数 Z，暂无法锁定精确特征阶次；空间定位、底噪趋势与波阵面滤除仍正常工作。",
        }

    Z = int(Z_raw)
    if Z < 4 or Z != Z_raw:
        raise ValueError(f"{bearing_id} 的滚子数须为至少 4 的整数。")

    dw_raw = bearing_cfg.get("roller_diameter_mm")
    if dw_raw is not None:
        Dw = float(dw_raw)
        dw_source = "exact_drawing"
    else:
        # Bounded physical estimate for large-bore wind TRBs:
        # constrained by both radial section height (~45%) and circumferential pitch (~78% fill)
        circ_pitch = math.pi * Dp / Z
        Dw = min(0.45 * radial_section_mm, 0.78 * circ_pitch)
        dw_source = "estimated_from_envelope"

    cos_a = math.cos(math.radians(alpha_deg))
    gamma = (Dw / Dp) * cos_a
    if not (0.0 < Dw <= radial_section_mm and 0.0 < gamma < 0.5):
        raise ValueError(f"Unphysical geometry ratio gamma={gamma:.4f} for {bearing_id}")

    ftf = 0.5 * (1.0 - gamma)
    bpfo = 0.5 * Z * (1.0 - gamma)
    bpfi = 0.5 * Z * (1.0 + gamma)
    bsf = (Dp / (2.0 * Dw)) * (1.0 - gamma * gamma)
    bsf_2x = 2.0 * bsf

    source_tag = (
        "exact_drawing"
        if (dp_source == "exact_drawing" and dw_source == "exact_drawing")
        else "estimated_from_envelope"
    )

    return {
        "bearing_id": bearing_id,
        "label": label,
        "bore_d_mm": d_mm,
        "outer_D_mm": D_mm,
        "width_T_mm": T_mm,
        "contact_angle_deg": alpha_deg,
        "roller_count_Z": Z,
        "pitch_diameter_mm": round(Dp, 2),
        "roller_diameter_mm": round(Dw, 2),
        "gamma": round(gamma, 5),
        "geometry_source": source_tag,
        "orders": {
            "FTF": round(ftf, 4),
            "BPFO": round(bpfo, 4),
            "BPFI": round(bpfi, 4),
            "BSF": round(bsf, 4),
            "2xBSF": round(bsf_2x, 4),
        },
        "note": (
            "基于精确图纸参数计算"
            if source_tag == "exact_drawing"
            else "节径/滚子均径基于外廓尺寸与滚子数估算，L2 精诊建议核对轴承厂图纸参数"
        ),
    }


def compute_all_bearings_kinematics(profile: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Compute kinematic orders for every bearing row defined in a 2TS/2TRB profile."""
    result: Dict[str, Dict[str, Any]] = {}
    for b_cfg in profile.get("bearings", []):
        info = compute_trb_orders(b_cfg)
        result[info["bearing_id"]] = info
    return result
