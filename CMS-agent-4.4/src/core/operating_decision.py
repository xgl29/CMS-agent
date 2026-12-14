"""将监测异常与现场处置区分，记录处置所依据的测值或保护记录。"""
import math

from engine_versions import PHYSICAL_EVIDENCE_ENGINES

def operating_decision(result, site=None):
    site = site or {}
    mode = site.get("stop_mode") or "unknown"
    source = str(site.get("stop_source") or "").strip()
    if mode not in {"unknown", "trip", "field_stop", "single_window"}:
        raise ValueError("未知的停机判据类型。")
    if mode != "single_window" and (site.get("stop_axis") or site.get("stop_limit") is not None):
        raise ValueError("已录入单窗限值或方向，请选用单窗停机判据，或清除这两项。")
    if mode != "unknown" and not source:
        raise ValueError("请录入本机保护记录或停机规程条款及现场核对信息。")
    joint = result.get("joint_trend_spectrum_evidence", {})
    risk = joint.get("risk_assessment", {})
    tier = risk.get("risk_tier")
    upgraded = result.get("engine_version") in PHYSICAL_EVIDENCE_ENGINES
    r0 = risk.get("r0", {})
    urgent = upgraded and bool(
        risk.get("risk_level") in {"HIGH", "CRITICAL"} or risk.get("unsuppressed_primary_critical_evidence")
    )
    if urgent:
        tier = "高度关注"
    if (not upgraded and tier == "高度关注" and risk.get("site_calibrated") is False
            and not (risk.get("abnormal_temperature_rise") or risk.get("rapid_deterioration"))):
        tier = "中度关注"
    audit = result.get("triaxial_bundle_audit", {})
    waves = result.get("diagnostic_v40", {}).get("waveform_metrics", {})
    trend = result.get("snapshot_sentinel", {})
    problems = audit.get("status") in {"DUPLICATE_CHANNEL_BLOCK", "BLOCK_INVALID", "WARN_CALIBRATED"}
    insufficient = not audit.get("axis_audits") and not trend.get("steady_summary", {}).get("steady_points")
    if upgraded:
        problems = r0.get("status") == "INVALID"
        insufficient = r0.get("status") in {None, "NO_VALID_DATA"}
    coverage = risk.get("data_coverage_summary") or ""
    if problems or insufficient or not tier:
        state, level, code = "异常状态待核实", "待定", "VERIFY_DATA"
        action = "立即核对现场仪表和保护状态，补采有效数据后判定是否停机。"
    elif tier == "高度关注":
        state, level, code = "监测发现异常", "高", "URGENT_REVIEW"
        action = ("立即通知值班负责人现场核查保护、振动和工况，评估降载或停机；达到本机停机条件即按规程停机。"
                  if upgraded else
                  "立即通知值班负责人核查保护、振动和工况，做好停机准备；达到本机停机条件即按规程停机。")
    elif tier == "中度关注":
        state, level, code = "监测发现异常", "中", "PRIORITY_RECHECK"
        action = "本次证据未触发立即停机建议。本班复测同测点，异常持续或加重时安排计划停机检修。"
        if upgraded and risk.get("maintenance_priority") == "PLANNED_MAINTENANCE":
            level = "中偏高"
            action = "本班同工况复测，并结合现场复核安排计划检修。"
    elif tier == "轻度关注":
        state, level, code = "出现待跟踪的异常线索", "轻", "TREND_RECHECK"
        action = "本次证据未触发立即停机建议。加密趋势监测，在同工况复测。"
    elif tier == "常规跟踪":
        state, level, code = "已测项目未见明显异常", "低", "ROUTINE"
        action = "本次监测未提出停机检修建议。按现场巡检周期跟踪。"
    else:
        state, level, code = "异常状态待核实", "待定", "VERIFY_DATA"
        action = "监测分级待核。核对现场保护并补测。"

    basis = risk.get("risk_statement") or "本次监测分级缺少有效依据。"
    trip_basis = "未录入本机经核实的停机条件或保护动作记录。"
    if mode == "trip":
        state, level, code = "现场已确认保护跳停", "紧急", "HOLD_STOP"
        action = "保持停机，按保护动作记录排查；满足现场复机条件并获批准后再启动。"
        trip_basis = "现场确认的保护动作记录：" + source
    elif mode == "field_stop":
        state, level, code = "现场已确认异常达到停机条件", "紧急", "STOP"
        action = "立即按本机规程组织停机检修。"
        trip_basis = "现场确认的停机条件：" + source
    elif mode == "single_window":
        axis, limit = site.get("stop_axis"), site.get("stop_limit")
        if axis not in ("V","A","H") or not isinstance(limit, (int,float)) or not math.isfinite(limit) or limit <= 0:
            raise ValueError("单窗停机判据须指定 V/A/H 轴及正的速度有效值限值。")
        metric = waves.get(axis, {})
        value = metric.get("velocity_rms_10_1000_mm_s")
        valid = (not problems and audit.get("axis_audits",{}).get(axis,{}).get("status") == "PASS"
                 and metric.get("sample_rate_hz",0) >= 2000 and value is not None and math.isfinite(value))
        if upgraded:
            value = r0.get("valid_waveform_rms_by_axis", {}).get(axis)
            valid = isinstance(value, (int, float)) and math.isfinite(value)
        if valid:
            reached = value >= limit
            trip_basis = (f"{axis} 轴本次全窗 10–1000 Hz 速度 RMS {value:.4g} mm/s，"
                          f"停机条件 ≥ {limit:g} mm/s，{'已达到' if reached else '本窗未达到'}。依据：{source}")
            if reached:
                state, level, code = "监测异常已达到本机停机条件", "紧急", "STOP"
                action = "立即通知值班负责人，按已核实的本机规程组织停机检修。"
        else:
            if upgraded and code == "URGENT_REVIEW":
                action += "已录入的单窗停机判据还需取得指定轴向的有效数据核验。"
            else:
                code = "VERIFY_DATA"
                action = "停机判据无法核验。立即核对现场仪表和保护状态，再决定是否停机。"
            trip_basis = f"缺有效的 {axis} 轴同口径全窗速度，或波形质量待核。适用条款：{source}"
    return dict(status=state, severity=level, code=code, action=action, basis=basis,
                trip_basis=trip_basis, coverage=coverage, stop_mode=mode)


def decision_line(d):
    return f"{d['status']}　|　严重程度：{d['severity']}　|　停机处置：{d['action']}"
