"""把 V4.0 特征映射为有适用边界的证据、竞争假设和补采动作。"""
import math
from datetime import datetime

import numpy as np
from scipy import signal

from core.physical_evidence_v43 import AXIAL_HYPOTHESIS, AXIAL_RULE, SIDEBAND_RULE, axial_dominance, harmonic_lines
from engine_versions import VISUAL_ENGINES, PHYSICAL_EVIDENCE_ENGINES, POLICY_ENGINES
from family_policy import resolve_family_policy
from v40_equipment import BASE_BEARING, VERIFIED_OUTER, EDM, VFD, component_context

TROUGH_WARNING = "LOW_SPEED_TROUGH_BIAS_WARNING"
FLUCTUATION_WARNING = "TREND_FLUCTUATION_RECHECK"
LOW_SECONDARY = "R10_NONSYNCHRONOUS_SHAFT_CANDIDATE"
MIDBAND_ROUTE = "R12_MIDHIGH_COMPONENT_ROUTE"
ONE_X_DOMINANT = "R11_RADIAL_1X_ENERGY_DOMINANT"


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
    try:
        stamps = [datetime.fromisoformat(p.timestamp.replace("Z", "+00:00").replace("/", "-")).timestamp()
                  for p in snaps]
    except (ValueError, AttributeError):
        return None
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


def trend_context(snaps, wave_rms, alignment, asset, *, expanded=False, states=None):
    """幅值谷值与采集时间分开报告。转速状态从独立工况信息确认。"""
    requested_axis = asset.get("observed_trend_axis")
    axes = list("VAH") if expanded else [requested_axis] if requested_axis in ("V", "A", "H") else list(wave_rms)
    rows = []
    for axis in axes:
        if not expanded and axis not in wave_rms:
            continue
        vals = np.array([getattr(snap, f"vel_{axis.lower()}") for snap in snaps], dtype=float)
        valid = np.isfinite(vals) & (vals > .25)
        if states is not None and len(states) == len(vals):
            valid &= np.asarray(states) == "running_steady"
        active = vals[valid]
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
        rms = wave_rms.get(axis)
        peak_value = float(active.max()) if len(active) else hi
        peak_ratio = peak_value / rms if peak_value is not None and rms is not None and rms > 0 else None
        percentile_ratio = float(hi / lo) if lo is not None and hi is not None and 0 < lo < hi and len(active) >= 8 else None
        fluctuation = expanded and ((percentile_ratio or 0.) >= 2. or (peak_ratio or 0.) >= 1.8)
        if not fluctuation and (lo is None or hi is None or not 0 < lo < hi):
            continue
        capture = None
        time_confirmed = False
        if alignment and alignment.get("matched") and str(alignment.get("match_method", "")).startswith("timestamp") and not alignment.get("cross_regime_conflict"):
            index = alignment.get("snapshot_index", -1)
            if 0 <= index < len(vals) and np.isfinite(vals[index]):
                capture = float(vals[index])
                time_confirmed = rms is not None and abs(capture - rms) <= max(.5, .25 * max(rms, capture))
        # 未同步时只说明波形幅值落在历史范围低端。
        near_trough = (
            rms is not None and hi is not None and lo is not None and 0 < lo < hi
            and hi / lo >= 2.5 and abs(rms - lo) <= max(.45 * lo, .15 * (hi - lo))
            and (capture is None or not time_confirmed or capture <= lo + .25 * (hi - lo))
        )
        note = (
            f"{axis} 轴本次 10–1000 Hz 速度 {rms:.2f} mm/s，{source} 约 {lo:.2f} / {hi:.2f} mm/s。"
            + ("时刻和幅值均落在低振段。" if time_confirmed else "当前幅值接近历史低端，采集时刻或转速仍待核实。")
            + "在现场许可和稳定工况下，于趋势高幅值段补采同测点、同口径三轴波形，记录转速和负载。"
        ) if near_trough else ""
        if fluctuation and not near_trough:
            variation = "、".join(filter(None, (f"P90/P10 {percentile_ratio:.2f}" if percentile_ratio else "",
                          f"趋势峰值/波形有效值 {peak_ratio:.2f}" if peak_ratio else "")))
            cycle = f"可重复波动周期约 {period:.1f} 分钟。" if period else "当前周期未能可靠辨识。"
            note = f"{axis} 轴趋势波动显著（{variation}）。{cycle}建议同测点、同口径于高值段补采，记录转速和负载。"
        rows.append({"axis": axis, "wave_rms_mm_s": None if rms is None else float(rms),
                     "trough_mm_s": None if lo is None else float(lo), "peak_mm_s": None if hi is None else float(hi),
                     "source": source, "period_min": period, "paired_time_confirmed": time_confirmed,
                     "p90_p10_ratio": percentile_ratio, "trend_max_to_wave_rms": peak_ratio,
                     "warning_code": TROUGH_WARNING if near_trough else FLUCTUATION_WARNING if fluctuation else None,
                     "message": note})
    return rows


def _rule(rule_id, summary, candidates, weights, **metrics):
    return {"rule_id": rule_id, "evidence_summary": summary, "candidate_hypothesis_ids": candidates,
            "priority_weights": weights, "triggered_metrics": metrics}


def route_midband(analysis, ctx, policy, asset, *, selected=None):
    """对同源谱保留最多三处可区分载频，先匹配部件，再保留缺参限制。"""
    role = ctx["component_role"]
    if role in {"drive_input", "drive_output"}:
        role = "screw" if "screw" in policy.scope_tags else "gear" if "gear" in policy.scope_tags else role
    routes = {
        "motor": ("HYP_MOTOR_AIRGAP_ECCENTRICITY" if asset.get("motor_drive") == "fixed" else
                  "HYP_VFD_PWM_EM_HARMONIC", "电机槽频或电磁调制，需核对槽数、电频及载波"),
        "gear": ("HYP_GEAR_MESH_MODULATION", "齿轮啮合调制，需核对齿数及所在级转速"),
        "screw": ("HYP_SCREW_ROTOR_MESH", "螺杆啮合，需核对转子齿数和加载"),
        "fluid": ("HYP_AERO_STALL_BPF", "叶频或气动调制，需核对叶片数及流量"),
        "bearing": ("HYP_BEARING_OUTER_OR_EDM", "支承频带响应，需核对滚动轴承几何和独立冲击证据"),
        "recip": ("HYP_RECIP_VALVE_IMPACT", "往复工艺或阀事件，需核对同工况基线和曲轴相位"),
    }
    if role not in routes:
        return []
    candidate, focus = routes[role]
    permitted = candidate not in policy.blocked_hypotheses
    if role == "bearing":
        permitted &= bool(ctx["bearing_allowed"] and analysis["blind_bearing"].get("has_periodic_impact"))
    if role == "recip":
        permitted &= bool(asset.get("recip_baseline_confirmed"))
    observed = []
    for peak in ([selected] if selected else analysis["midband_peaks"]):
        pair = len(peak["sidebands"]) == 2
        if not (pair or peak.get("strong_narrow_line")):
            continue
        if any(abs(peak["frequency_hz"] - previous["frequency_hz"]) <= 3.0
               for previous in observed):
            continue
        observed.append(peak)
        if len(observed) == 3:
            break
    if not observed:
        return []
    notes = []
    for peak in observed:
        sidebands = peak["sidebands"]
        details = ("，对称边带 " + " / ".join(f"{r['frequency_hz']:.1f}" for r in sidebands) + " Hz"
                   if len(sidebands) == 2 else "，突出窄线")
        notes.append(f"{peak['axis']} 轴 {peak['frequency_hz']:.1f} Hz{details}")
    peaks = [{k: v for k, v in peak.items() if k != "plot"} for peak in observed]
    return [_rule(MIDBAND_ROUTE, "；".join(notes) + "。候选来源：" + focus + "。",
                  [candidate] if permitted else [], {candidate: 26 if any(len(p["sidebands"]) == 2 for p in observed) else 18}
                  if permitted else {}, component_role=role, peaks=peaks)]


def attach_reasoning(analysis, profile, asset, point_name, wave_rms, snaps, alignment, *, sentinel=None):
    """保留频谱同源性，单窗多域证据始终记为同一来源。"""
    ctx = component_context(profile, asset, point_name)
    analysis["component_routing"] = ctx
    version = analysis.get("engine_version")
    if version=="4.4":
        ctx["belt_source_allowed"]=bool(asset.get("drive_type")=="belt" and asset.get("drive_type_confirmed") is not False
            and ctx["component_role"] in {"belt","drive_input","drive_output","motor"})
    revised = version in PHYSICAL_EVIDENCE_ENGINES
    expanded = version in POLICY_ENGINES
    current = version in VISUAL_ENGINES
    if revised:
        from physical_evidence_v421 import (build_visual_evidence, electrical_competition, envelope_facts,
                                            get_evidence_thresholds, low_frequency_facts, midband_facts)
        thresholds = get_evidence_thresholds(profile, asset)
        policy = resolve_family_policy(profile, asset, ctx, engine_version=version)
    else:
        policy = resolve_family_policy(profile, asset, ctx) if expanded else None
    if policy:
        analysis["family_policy"] = policy.to_dict()
        ctx["bearing_allowed"] &= BASE_BEARING not in policy.blocked_hypotheses
    if current and sentinel and sentinel.inclination_diagnosis.get("sensor_looseness_risk"):
        analysis["physical_valid_axes"] = []
    states = sentinel.point_states if current and sentinel else None
    analysis["trend_context"] = trend_context(snaps, wave_rms, alignment, asset, expanded=expanded, states=states)
    low = analysis["low_frequency_orders"]
    kin = analysis["kinematics"]
    bearing = analysis["blind_bearing"]
    stable = analysis["steady_segment_qualified"]
    signal_basis = analysis["stationarity"]["regime"] in ("STATIONARY", "SPEED_RAMP_DETECTED") and stable
    if analysis.get("shaft_cycles") and min(analysis["shaft_cycles"].values()) < 4:
        signal_basis = False
        ctx["unresolved_shaft_note"]="当前精细窗不足四个轴转周期，请延长同一工况波形后再作阶次归因。"
    if policy and "low_speed" in policy.scope_tags and (low["shaft_frequency_hz"] or 0.) < 10:
        ctx["low_speed_band_note"] = "低于 10 Hz 的转频需要独立长窗复核，10–1000 Hz 速度有效值不含该分量。"
    known_speed = low["shaft_source"] == "MEASURED_RPM"
    shaft = low["shaft_frequency_hz"]
    multi_chain = set(ctx["scope_tags"]) & {"gear", "belt", "multi", "recip", "low_speed", "magnetic"}
    if not known_speed and multi_chain and ctx["component_role"] in {"unspecified", "gear", "structure", "recip"}:
        signal_basis = False
        ctx["unresolved_shaft_note"] = "此传动链有多个可能转轴，补录对应测点轴的实测转速后再进行阶次归因。"

    rules = []
    one_x_share = low.get("one_x_energy_share")
    selected_secondary = None
    if (policy and signal_basis and one_x_share is not None
            and one_x_share >= (thresholds.dominant_radial_energy_ratio if revised else .70)
            and "HYP_UNBALANCE_1X" not in policy.blocked_hypotheses):
        shaft_description = "测得转频" if known_speed else "推定参考转频"
        if not revised:
            shaft_description = "1X 窄带"
        rules.append(_rule(ONE_X_DOMINANT,
                           f"径向低频速度谱约 {one_x_share:.1%} 能量集中于 {shaft:.2f} Hz 的 {shaft_description}。"
                           "优先核对转子不平衡与结构响应，结合转速与跨点复测鉴别。",
                           ["HYP_UNBALANCE_1X"], {"HYP_UNBALANCE_1X": round(38 * policy.velocity_weight)},
                           share=one_x_share, measured_speed=known_speed))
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
        peak = max(low["nonsynchronous_peaks"], key=lambda row: row.get("ratio_to_1x") or 0.) if policy else low["nonsynchronous_peaks"][0]
        ids = ["HYP_EXTERNAL_TRANSMISSION"]
        if ctx["belt_source_allowed"]:
            ids += ["HYP_BELT_SLIP_ECCENTRIC"]
        ratio = peak.get("ratio_to_1x")
        weak = bool(policy and (ratio is None or ratio < policy.lf_secondary_peak_min_ratio))
        note = f"{peak['frequency_hz']:.2f} Hz 约 {peak['order']:.2f}X 在三轴均可见；请核对邻机及从动轴转速。"
        if policy:
            note += ("次峰/1X 幅值比未测。" if ratio is None else f"次峰/1X 幅值比 {ratio:.1%}。")
            if weak:
                note += "幅值证据较弱，列入观察。"
        selected_secondary = {**peak, "observation_only": weak}
        rules.append(_rule(LOW_SECONDARY, note, ids, {id_: 6 if weak else 22 for id_ in ids},
                           **peak, observation_only=weak))

    if revised:
        low_facts = low_frequency_facts(analysis, selected_secondary, thresholds)
        mid_facts = midband_facts(analysis, ctx, selected=next(iter(analysis["midband_peaks"]), None) if current else None)
        if current:
            low_facts["significant_harmonics"] = harmonic_lines(low_facts, thresholds.significant_harmonic_ratio)
            axial = axial_dominance(low_facts, analysis, policy, ctx, thresholds)
            if axial:
                ratio = axial["axial_to_radial_1x"]
                components = "、".join(f"{h['order']}X {h['frequency_hz']:.2f} Hz（占轴向 1X 的 {h['ratio_to_axial_1x']:.0%}）"
                                      for h in axial["axial_harmonics"])
                basis = "按本次全窗筛查，稳态子窗待补测。" if not axial["stable_subwindow"] else ""
                harmonic_note = f"同时检出轴向 {components}。" if components else ""
                rules.append(_rule(AXIAL_RULE,
                    f"A 轴速度 RMS {axial['axial_velocity_rms_mm_s']:.2f} mm/s，"
                    f"{shaft:.2f} Hz 的 1X 轴向峰值为最大径向的 {ratio:.2f} 倍。"
                    + harmonic_note + basis + "复核传动对中、安装面和旋转件端面跳动。",
                    [AXIAL_HYPOTHESIS], {AXIAL_HYPOTHESIS: 65 if components else 54}, **axial))
            chosen = mid_facts["selected_peak"]
            if chosen and chosen.get("shaft_spaced_pair") and chosen["axis"] in analysis["physical_valid_axes"]:
                mid_facts["shaft_spaced_pair"] = True
                frequency = chosen["frequency_hz"]
                order = chosen["shaft_order"]
                gaps = " / ".join(f"{gap:.2f}" for gap in mid_facts["gaps_hz"])
                rules.append(_rule(SIDEBAND_RULE,
                    f"{chosen['axis']} 轴 {frequency:.2f} Hz（{order:.2f}X）附近的双侧边带间距为 {gaps} Hz。"
                    "核对同工况转速、传动齿数、电机槽数或工艺工位节拍。",
                    [], {}, axis=chosen["axis"], frequency_hz=frequency, shaft_order=order,
                    sidebands=chosen["sidebands"], reference_hz=shaft))
        if any(rule["rule_id"] == ONE_X_DOMINANT for rule in rules) and analysis["joint_comparable"]:
            vertical = low_facts["vertical_to_horizontal_1x"]
            axial = low_facts["axial_to_radial_1x"]
            if vertical is not None and vertical >= thresholds.vertical_radial_ratio:
                candidate = "HYP_LOOSENESS_SOFTFOOT"
                alternate = "HYP_STRUCTURAL_RESONANCE"
                rules.append(_rule("R13_1X_VERTICAL_SUPPORT",
                                   f"{shaft:.2f} Hz 的 1X 速度峰值 V/H 为 {vertical:.2f}。"
                                   "垂直支撑刚度、地脚或软脚问题及垂直向共振均待并列复核。",
                                   [candidate, alternate], {candidate: 18, alternate: 14},
                                   shaft_hz=shaft, vertical_to_horizontal_1x=vertical))
            if axial is not None and axial >= thresholds.axial_radial_ratio:
                candidate = "HYP_MISALIGNMENT"
                alternate = "HYP_LOOSENESS_SOFTFOOT"
                rules.append(_rule("R13_1X_AXIAL_DIRECTION",
                                   f"{shaft:.2f} Hz 的 1X 速度峰值 A/最大径向为 {axial:.2f}。"
                                   "不对中、悬臂支承松动及轴向载荷需要独立幅相和工况证据。",
                                   [candidate, alternate], {candidate: 14, alternate: 9},
                                   shaft_hz=shaft, axial_to_radial_1x=axial))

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
    if policy and signal_basis:
        route = route_midband(analysis, ctx, policy, asset,
                              selected=mid_facts["selected_peak"] if revised else None)
        if revised and route:
            mid_facts["candidate_route"] = {key: route[0][key] for key in ("candidate_hypothesis_ids", "evidence_summary")}
        rules.extend(route)

    envfreq = bearing.get("candidate_impact_freq_hz")
    order = envfreq / shaft if envfreq and shaft else None
    derived, bpfo_source = (_bpfo(asset) if not policy or ctx["bearing_allowed"] else
                            (None, "测点轴承形式或部件范围不适用滚动体阶次"))
    exact_match = (
        abs(order - derived) / derived <= .015
        if derived and order and known_speed else None
    )
    near_bearing = order is not None and 3.0 <= order <= 6.5
    stage_b = bearing.get("impact_stage") == "DEVELOPED_DISTRIBUTED_OR_FLUTING"
    decision = ("NOT_APPLICABLE" if policy and not ctx["bearing_allowed"] else "BPFO_MATCH" if exact_match is True
                else "BPFO_MISMATCH" if exact_match is False else "BPFO_UNVERIFIED")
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
    if revised:
        competition = electrical_competition(analysis, asset, ctx, thresholds, signal_basis)
        if competition["active"]:
            electric = VFD if competition["source"] == "vfd" else "HYP_MOTOR_AIRGAP_ECCENTRICITY"
            mechanical = VERIFIED_OUTER if exact_match is True else "HYP_BEARING_SPALLING_ASYNC"
            source = "双倍变频输出电频" if competition["source"] == "vfd" else "双倍电网频率"
            rules.append(_rule(
                "R9_ELECTRIC_2FL_VS_BEARING",
                f"{competition['selected_axis']} 轴 {competition['observed_hz']:.2f} Hz 包络谐波族与{source}"
                f" {competition['reference_hz']:.2f} Hz 匹配，前三阶谐波显著且自相关保持。"
                f"该频率为参考轴的 {competition['shaft_order']:.3f}X，电磁力波或电源调制与滚动轴承局部损伤均需独立鉴别。",
                [electric, mechanical], {electric: 26, mechanical: 26}, **competition))
            analysis["competing_pairs"].append({
                "pair_id": "ELECTRIC_2FL_VS_BEARING", "primary_hypothesis": mechanical,
                "competing_hypothesis": electric, "envelope_order": competition["shaft_order"],
                "bearing_status": decision, "electrical_status": "COMPETING",
                "coupling_mechanism": "频率与相干周期支持电源调制竞争解释，局部损伤仍需轴承几何和独立证据。",
                "centroid_evidence": "本窗包络谱与自相关源自同一通道，不能独立确认来源。",
                "decisive_action_key": "verify_2fl_vs_bearing_coastdown",
            })
            if competition["source"] == "vfd":
                out.update(electric_2fl_hz=competition["reference_hz"], electric_2fl_match=True)
        paired = bool(analysis["competing_pairs"])
        envelope = envelope_facts(analysis, competition, thresholds, pwm_competing=paired)
        if (current and envelope.get("periodicity_gate") == "NO_PERIODIC_IMPACT"
                and envelope["band_kurtosis"] is not None and envelope["band_kurtosis"] < 4.5
                and envelope["selected_axis"] in analysis["physical_valid_axes"]):
            envelope["dynamic_redline"] = "NO_PERIODIC_BEARING_IMPACT"
        analysis["visual_evidence_bundle"] = build_visual_evidence(low_facts, mid_facts, envelope)
    analysis["rule_hits"] = rules
    return analysis
