"""把 V4.0 特征映射为有适用边界的证据、竞争假设和补采动作。"""
import math
from datetime import datetime

import numpy as np
from scipy import signal

from v40_equipment import BASE_BEARING, VERIFIED_OUTER, EDM, VFD, component_context

TROUGH_WARNING = "LOW_SPEED_TROUGH_BIAS_WARNING"


def _bpfo(asset):
    known = asset.get("bearing_bpfo_order")
    if known is not None and math.isfinite(float(known)) and float(known) > 0:
        return float(known), "用户录入的厂家或台账 BPFO 阶次"
    n, d, pitch = (asset.get(key) for key in ("bearing_elements", "rolling_diameter_mm", "pitch_diameter_mm"))
    angle = asset.get("bearing_contact_angle_deg")
    if n and d and pitch and angle is not None and 0 < d < pitch and 0 <= angle <= 90:
        result = n / 2 * (1 - d / pitch * math.cos(math.radians(angle)))
        return float(result), "由滚动体个数、直径、节圆直径与接触角计算"
    return None, "缺厂家 BPFO 阶次或完整几何"


def _compact(value):
    return "未测" if value is None else f"{value:.2f}"


def _period_from_trend(snaps, vals):
    if len(snaps) < 10:
        return None
    stamps = [datetime.fromisoformat(p.timestamp.replace("Z", "+00:00").replace("/", "-")).timestamp()
              for p in snaps]
    interval = float(np.median(np.diff(stamps))) / 60
    if interval <= 0 or np.any(np.diff(stamps) <= 0):
        return None
    finite = np.isfinite(vals)
    if finite.sum() < .9 * len(vals):
        return None
    y = np.interp(np.arange(len(vals)), np.flatnonzero(finite), vals[finite])
    peaks, _ = signal.find_peaks(y, prominence=.34 * (np.percentile(y, 90) - np.percentile(y, 10)), distance=3)
    if len(peaks) < 4:
        return None
    periods = np.diff(np.asarray(stamps)[peaks]) / 60
    period = float(np.median(periods))
    if period >= 4 * interval and np.median(abs(periods - period)) / period <= .30:
        return period
    return None


def trend_context(snaps, wave_rms, alignment, asset):
    """幅值谷值与采集时间分开报告。转速状态从独立工况信息确认。"""
    requested_axis = asset.get("observed_trend_axis")
    axes = [requested_axis] if requested_axis in ("V", "A", "H") else list(wave_rms)
    rows = []
    for axis in axes:
        if axis not in wave_rms:
            continue
        vals = np.array([getattr(snap, f"vel_{axis.lower()}") for snap in snaps], dtype=float)
        active = vals[np.isfinite(vals) & (vals > .25)]
        lo = hi = None
        period = None
        source = ""
        if len(active) >= 8:
            lo, hi = np.percentile(active, [10, 90])
            period = _period_from_trend(snaps, vals)
            source = "同轴数值趋势 P10 / P90"
        elif requested_axis == axis and asset.get("observed_trough_mm_s") is not None and asset.get("observed_peak_mm_s") is not None:
            lo, hi = asset["observed_trough_mm_s"], asset["observed_peak_mm_s"]
            source = "用户提供的历史趋势峰谷"
        if lo is None or hi is None or not 0 < lo < hi:
            continue
        rms = wave_rms[axis]
        capture = None
        time_confirmed = False
        if alignment and alignment.get("matched") and str(alignment.get("match_method", "")).startswith("timestamp") and not alignment.get("cross_regime_conflict"):
            index = alignment.get("snapshot_index", -1)
            if 0 <= index < len(vals) and np.isfinite(vals[index]):
                capture = float(vals[index])
                time_confirmed = abs(capture - rms) <= max(.5, .25 * max(rms, capture))
        # 未同步时只说明波形幅值落在历史范围低端。
        near_trough = (
            hi / lo >= 2.5 and abs(rms - lo) <= max(.45 * lo, .15 * (hi - lo))
            and (capture is None or not time_confirmed or capture <= lo + .25 * (hi - lo))
        )
        note = (
            f"{axis} 轴本次 10–1000 Hz 速度 {rms:.2f} mm/s，{source} 约 {lo:.2f} / {hi:.2f} mm/s。"
            + ("时刻和幅值均落在低振段。" if time_confirmed else "当前幅值接近历史低端，采集时刻或转速仍待核实。")
            + "在现场许可和稳定工况下，于趋势高幅值段补采同测点、同口径三轴波形，记录转速和负载。"
        ) if near_trough else ""
        rows.append({"axis": axis, "wave_rms_mm_s": float(rms), "trough_mm_s": float(lo), "peak_mm_s": float(hi),
                     "source": source, "period_min": period, "paired_time_confirmed": time_confirmed,
                     "warning_code": TROUGH_WARNING if near_trough else None, "message": note})
    return rows


def _rule(rule_id, summary, candidates, weights, **metrics):
    return {"rule_id": rule_id, "evidence_summary": summary, "candidate_hypothesis_ids": candidates,
            "priority_weights": weights, "triggered_metrics": metrics}


def attach_reasoning(analysis, profile, asset, point_name, wave_rms, snaps, alignment):
    """保留频谱同源性，单窗多域证据始终记为同一来源。"""
    ctx = component_context(profile, asset, point_name)
    analysis["component_routing"] = ctx
    analysis["trend_context"] = trend_context(snaps, wave_rms, alignment, asset)
    low = analysis["low_frequency_orders"]
    kin = analysis["kinematics"]
    bearing = analysis["blind_bearing"]
    stable = analysis["steady_segment_qualified"]
    signal_basis = analysis["stationarity"]["regime"] in ("STATIONARY", "SPEED_RAMP_DETECTED") and stable
    if analysis.get("shaft_cycles") and min(analysis["shaft_cycles"].values()) < 4:
        signal_basis = False
        ctx["unresolved_shaft_note"]="当前精细窗不足四个轴转周期，请延长同一工况波形后再作阶次归因。"
    known_speed = low["shaft_source"] == "MEASURED_RPM"
    shaft = low["shaft_frequency_hz"]
    multi_chain = set(ctx["scope_tags"]) & {"gear", "belt", "multi", "recip", "low_speed", "magnetic"}
    if not known_speed and multi_chain and ctx["component_role"] in {"unspecified", "gear", "structure", "recip"}:
        signal_basis = False
        ctx["unresolved_shaft_note"] = "此传动链有多个可能转轴，补录对应测点轴的实测转速后再进行阶次归因。"

    rules = []
    if (signal_basis and kin["r6_phase_or_2x"] and analysis["joint_comparable"]
            and len(analysis["evaluated_axes"]) == 3 and ctx["component_role"] not in {"structure", "recip", "gear"}):
        rule_id = "R6_MISALIGNMENT_PHASE_OR_2X"
        summary = (f"轴向 2X/1X {_compact(kin['axial_2x_1x_ratio'])}，"
                   f"H–V 1X 相位差 {_compact(kin['phase_hv_deg'])}°，"
                   f"径向定向指数 {_compact(kin['linear_directivity'])}。"
                   "支持复核对中、软脚及约束；尚需两侧相位、键相或热态对中证据。")
        rules.append(_rule(rule_id, summary, ["HYP_MISALIGNMENT"], {"HYP_MISALIGNMENT": 45, "HYP_UNBALANCE_1X": -10},
                           axial_2x_1x_ratio=kin["axial_2x_1x_ratio"], phase_hv_deg=kin["phase_hv_deg"],
                           linear_directivity=kin["linear_directivity"]))
    if signal_basis and low["nonsynchronous_peaks"]:
        peak = low["nonsynchronous_peaks"][0]
        ids = ["HYP_EXTERNAL_TRANSMISSION"]
        if ctx["belt_source_allowed"]:
            ids += ["HYP_BELT_SLIP_ECCENTRIC"]
        rules.append(_rule("R10_NONSYNCHRONOUS_SHAFT_CANDIDATE",
                           f"{peak['frequency_hz']:.2f} Hz 约 {peak['order']:.2f}X 在三轴均可见；请核对邻机及从动轴转速。",
                           ids, {id_: 22 for id_ in ids}, **peak))

    first = next((p for p in analysis["midband_peaks"] if p["coupled"]), None)
    if first and signal_basis:
        positions = [s["frequency_hz"] for s in first["sidebands"]]
        coupled = (f"，约为 {first['envelope_multiplier']} × {first['envelope_frequency_hz']:.2f} Hz"
                   if first["envelope_multiplier"] else "")
        id_ = "HYP_GEAR_MESH_MODULATION" if ctx["gear_source_allowed"] and first["order_source"] == "台账齿数" else None
        rules.append(_rule("R8_CROSSBAND_HARMONIC_MODULATION",
                           f"{first['axis']} 轴 {first['frequency_hz']:.2f} Hz 左右边带 {positions[0]:.2f}/{positions[1]:.2f} Hz"
                           f"{coupled}（{first['shaft_order']:.2f}X）。频率共现及阶次关系需结合传动链验证。",
                           [id_] if id_ else [], {id_: 32} if id_ else {},
                           **{key: value for key, value in first.items() if key != "plot"}))

    envfreq = bearing.get("candidate_impact_freq_hz")
    order = envfreq / shaft if envfreq and shaft else None
    derived, bpfo_source = _bpfo(asset)
    exact_match = (
        abs(order - derived) / derived <= .015
        if derived and order and known_speed else None
    )
    near_bearing = order is not None and 3.0 <= order <= 6.5
    stage_b = bearing.get("impact_stage") == "DEVELOPED_DISTRIBUTED_OR_FLUTING"
    decision = "BPFO_MATCH" if exact_match is True else "BPFO_MISMATCH" if exact_match is False else "BPFO_UNVERIFIED"
    out = {"envelope_order": order, "bpfo_order": derived, "bpfo_source": bpfo_source,
           "bpfo_match": exact_match, "status": decision}
    analysis["bearing_geometry_check"] = out
    if signal_basis and ctx["bearing_allowed"] and stage_b and (near_bearing or exact_match is True):
        # 在没有独立电蚀证据时只保留一条机械分支，避免同一证据挤占前三候选。
        hid = EDM if asset.get("field_edm_confirmed") else VERIFIED_OUTER if exact_match else BASE_BEARING
        rid = "R9_EDM_FIELD_EVIDENCE" if hid == EDM else "R9_BPFO_GEOMETRY_MATCH" if hid == VERIFIED_OUTER else "R9_DEVELOPED_ENVELOPE_PERIODICITY"
        confirmed = exact_match is True or hid == EDM
        votes = [r for r in bearing.get("axis_results",{}).values() if r.get("track_b")]
        broad = [r for r in votes if r.get("tonal_fraction",1) < .20]
        coherent = len(bearing.get("agreement_axes",[])) >= 2 and len(broad) >= 2
        weight = 96 if confirmed else 42 if coherent else 6
        out.update(independent_support=confirmed, broad_agreement=coherent, bearing_rule_weight=weight,
                   attribution="有台账或现场独立证据" if confirmed else "多轴宽带响应，机械与电气待辨" if coherent else "当前仅支持周期调制")
        if exact_match is not False or hid == EDM:
            rules.append(_rule(
                rid, f"{bearing['evidence_summary']} 包络约 {order:.2f}X，{bpfo_source}。",
                [hid], {hid: weight}, envelope_order=order, bpfo_match=exact_match,
                centroid_spread_hz=bearing.get("centroid_spread_hz")))
    else:
        hid = None

    motor_poles = asset.get("motor_poles")
    electrical_freq = asset.get("vfd_output_hz")
    electrical_exact = (
        abs(2. * electrical_freq - envfreq) <= max(.4, .015 * envfreq)
        if electrical_freq and envfreq else None
    )
    near_overlap = bool(order and (3.95 <= order <= 4.25 or (exact_match is True and electrical_exact is True)))
    comp_state = "NOT_APPLICABLE"
    if signal_basis and ctx["electrical_pair_allowed"] and stage_b and near_overlap:
        if motor_poles and motor_poles != 4:
            comp_state = "EXCLUDED_BY_MOTOR_POLES"
        elif electrical_exact is False:
            comp_state = "2FL_MISMATCH"
        else:
            comp_state = "COMPETING"
    out.update(electric_2fl_hz=2 * electrical_freq if electrical_freq else None, electric_2fl_match=electrical_exact,
               motor_poles=motor_poles, electrical_branch=comp_state)
    analysis["competing_pairs"] = []
    if comp_state == "COMPETING" and (hid or exact_match is False):
        rules.append(_rule("R9_4POLE_2FL_COMPETITION",
                           f"约 {order:.2f}X 落入 4 极电机 2fL 与滚道阶次可能重叠区；待核极数、电频、轴承几何和滑行记录。",
                           [VFD], {VFD: 31 if electrical_exact is not True else 44}, envelope_order=order))
        if hid:
            analysis["competing_pairs"].append({
                "pair_id": "BPFO_VS_4POLE_2FL", "primary_hypothesis": hid,
                "competing_hypothesis": VFD, "envelope_order": order,
                "bearing_status": decision, "electrical_status": comp_state,
                "coupling_mechanism": "轴承磨损可能改变动态气隙；变频轴电流可能促成滚道电蚀。两条路径可并存，需独立证据区分。",
                "centroid_evidence": ("多轴所选频带质心分离支持多个结构响应；激励源仍待复测。"
                                      if (bearing.get("centroid_spread_hz") or 0.) > 150 else "质心分离不足以区分激励源。"),
                "decisive_action_key": "verify_bpfo_vs_electric_2fl",
            })
    analysis["rule_hits"] = rules
    return analysis
