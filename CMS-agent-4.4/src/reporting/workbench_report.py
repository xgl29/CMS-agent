"""工作台预览、定稿大图与 Word 共用的报告结构和图表配置。"""
from pathlib import Path
import math
import re

import numpy as np
from matplotlib import pyplot as plt
from matplotlib.ticker import MaxNLocator
from PIL import Image

from core.physical_evidence_v43 import AXIAL_RULE, GOVERNANCE_CATEGORY, template_notes
from engine_versions import VISUAL_ENGINES, PHYSICAL_EVIDENCE_ENGINES, POLICY_ENGINES
from font_theme import AXIS_STYLES, configure_cms_report_theme
from format_timebase_audit_operator import audit_triaxial_bundle
from snapshot_sentinel_operator import load_cms_trend_excel

from chart_review import label_peaks, record, review_page
from report_features_v40 import V40_PANELS, feature_sections, render_v40_panels

MODES = {
    "FULL_TRIAXIAL": "温振＋完整三轴波形",
    "PARTIAL_WAVEFORM": "温振＋部分波形",
    "WAVEFORM_ONLY": "仅波形",
    "TREND_ONLY": "仅温振趋势",
}
PANEL_TITLES = {
    "panel_A": "温振趋势与推断工况",
    "panel_B": "分频带加速度有效值",
    "panel_C1": "低频速度谱",
    "panel_C2": "高频加速度谱",
    "panel_C_lf_accel": "低频加速度谱",
    **V40_PANELS,
}
TIERS = {"PRIMARY_CANDIDATE": "首要可能", "SECONDARY_CANDIDATE": "次要可能", "WATCH_ITEM": "跟踪观察"}
MAINTENANCE = {
    "online": "在线复核动作", "shutdown": "计划停机维保措施",
    "spares": "备件与工具", "redlines": "防过度维修红线", "retest": "同工况复测闭环",
}
REVIEW = {"confirmed": "确认无误", "amended": "人工修订后确认", "pending": "待现场补证"}
STATES = {
    "OFF": "停机", "COLD_RAMP": "冷机启升", "WARMING": "热爬坡",
    "THERMAL_STEADY": "热平衡稳态", "COOLING": "停机冷却",
    "STOPPED": "停机", "COLD_START": "冷机启动", "WARMUP_TRANSIENT": "热爬坡",
    "COOLDOWN": "冷却", "UNKNOWN": "无法判定",
    "off_stable": "停机", "cold_start_ramp": "冷机启升", "running_steady": "热平衡稳态",
    "shutdown_cooling": "停机冷却", "gap_unknown": "间隔缺失",
}


def format_value(value, digits=2):
    if value is None or isinstance(value, float) and not math.isfinite(value):
        return "未测"
    if isinstance(value, (int, float)):
        return f"{value:.{digits}f}"
    return str(value)


def report_mode_for(pipeline, mode=None):
    value = mode or ("executive" if pipeline.get("engine_version") in POLICY_ENGINES else "full_audit")
    if value not in {"executive", "full_audit"}:
        raise ValueError("报告模式须为 executive 或 full_audit。")
    return value


def readable_text(value):
    text = "" if value is None else str(value)
    text = re.sub(r"\[(?:WATCH|CRITICAL|WARN|WARNING|INFO|BLOCK)\]\s*", "", text, flags=re.I)
    text = text.replace("峰度", "峭度")
    text = re.sub(r"[。；]{2,}", "。", text)
    text = re.sub(r"(?i)\bvel_([avh])\b", lambda m: f"{m[1].upper()} 轴速度", text)
    text = re.sub(r"算子\s*0?5", "跨测点幅值比复核", text)
    text = re.sub(r"(?i)\bworkorders\.py\b", "工单记录", text)
    return re.sub(r"(?i)\b[\w-]+\.py\b", "程序记录", text)


def chart_title(pipeline, key):
    if pipeline.get("engine_version") in VISUAL_ENGINES:
        if key == "panel_H_orders":
            return "低频速度频谱与三轴 1X–5X 对比"
        if key == "panel_G_modulation":
            return "高频全景加速度谱与调制边带"
    if pipeline.get("engine_version") == "4.2.1" and key == "panel_H_orders":
        return "低频速度阶次谱与三轴 1X–5X 对比"
    return PANEL_TITLES[key]


def reviewed_maintenance(actions, *, original_shutdown=()):
    from maintenance_kb_engine import deduplicate_actions, safe_online_actions, safe_shutdown_actions

    revised = dict(actions)
    planned = [re.sub(r"^候选经独立复核并得到现场许可后，按本机厂家规程[：:]\s*", "", item)
               for item in actions.get("shutdown", [])]
    shutdown = safe_shutdown_actions(planned)
    online = safe_online_actions(actions.get("online", []), shutdown_actions=[*shutdown, *original_shutdown])
    revised["online"], revised["shutdown"], revised["retest"] = deduplicate_actions(
        online, shutdown, actions.get("retest", []))
    return revised


def _v421_candidate_rows(conclusion, diagnostic, *, current=False):
    bundle = diagnostic.get("visual_evidence_bundle", {})
    low, middle, high = (bundle.get(key, {}) for key in ("chart_1", "chart_2", "chart_3"))
    mid_route = bundle.get("midband", {}).get("candidate_route") or {}
    pair_ids = {pair.get(key) for pair in diagnostic.get("competing_pairs", [])
                for key in ("primary_hypothesis", "competing_hypothesis")}
    rules = diagnostic.get("rule_hits", [])
    rows = []
    candidates = conclusion.ranked_possibilities
    if current:
        candidates = [candidate for candidate in candidates if candidate.get("category") != GOVERNANCE_CATEGORY]
    for rank, candidate in enumerate(candidates[:4], 1):
        hid = candidate.get("hypothesis_id") or ""
        score = candidate.get("mechanism_record", {}).get("v40_ranking", {})
        weak = (candidate.get("tier") == "WATCH_ITEM" or score.get("observation_only") or
                score.get("first_candidate_blocked"))
        grade = ("弱线索观察" if weak else "首要矛盾" if rank == 1 and hid not in pair_ids else "竞争假说")
        if current:
            grade = ("竞争假说" if hid in pair_ids else
                     {"PRIMARY_CANDIDATE": "首要候选", "SECONDARY_CANDIDATE": "次要候选",
                      "WATCH_ITEM": "观察线索"}.get(candidate.get("tier"), "待复核"))
        relevant = [row for row in rules if hid in row.get("candidate_hypothesis_ids", ())]
        facts = next((row["evidence_summary"] for row in relevant if row["rule_id"] == AXIAL_RULE), "")
        if not facts:
            facts = next((row["evidence_summary"] for row in relevant
                          if row["rule_id"].startswith(("R13_", "R8_", "R10_"))), "")
        if hid == "HYP_UNBALANCE_1X":
            low_facts = bundle.get("low_frequency", {})
            radial_share = low_facts.get("radial_energy_share")
            if current and radial_share is not None and low_facts.get("reference_hz"):
                facts = (f"参考转频 {low_facts['reference_hz']:.2f} Hz，径向 1X 约占低频能量的 "
                         f"{radial_share:.0%}。核对转子及支撑响应。")
            else:
                details = [f"{row['axis']} 轴 {row['shaft_order']:.3f}X，{row['disposition']}"
                           for row in low_facts.get("secondary_lines", [])]
                facts = " ".join(filter(None, (low.get("reading") or facts, "；".join(details) + "。" if details else "")))
        elif hid in pair_ids or hid.startswith("HYP_BEARING_"):
            envelope = bundle.get("envelope", {})
            fundamental = envelope.get("fundamental_hz")
            if current and hid in pair_ids and fundamental:
                facts = f"图 3 显示 {fundamental:.2f} Hz 包络谐波族，结合滑行记录及轴承几何鉴别。"
            else:
                facts = high.get("reading") or facts
        elif hid in mid_route.get("candidate_hypothesis_ids", ()):
            selected = bundle["midband"].get("selected_peak")
            facts = (f"图 2 显示 {selected['axis']} 轴 {selected['frequency_hz']:.2f} Hz 主峰和边带。核对同窗运行记录。"
                     if current and selected else middle.get("reading") or facts)
        elif hid == "HYP_VFD_PWM_EM_HARMONIC":
            facts = "高频能量和包络提示可能有电源调制。激励来源需结合转速、电频及同步跨点数据鉴别。"
        evidence = candidate.get("measured_evidence") or []
        rows.append([f"#{rank}", candidate.get("hypothesis_name_zh") or "待复核机理", grade,
                     facts or (evidence[0] if evidence else "需补采独立证据。")])
    return rows


def _v421_sections(conclusion, pipeline):
    from maintenance_kb_engine import SHUTDOWN_LOTO_NOTICE
    from operating_decision import operating_decision

    decision = pipeline.get("operating_decision") or operating_decision(pipeline)
    evidence = pipeline.get("joint_trend_spectrum_evidence", {})
    risk = evidence.get("risk_assessment", {})
    diagnostic = pipeline.get("diagnostic_v40", {})
    current = pipeline.get("engine_version") in VISUAL_ENGINES
    coverage = evidence.get("window_split", {}).get("high_value_coverage", {})
    label = risk.get("risk_display_label", risk.get("risk_tier", "待核"))
    if decision.get("severity") == "紧急":
        label = decision["status"]
    validity = risk.get("r0", {})
    waveform_rms = validity.get("valid_waveform_rms_by_axis", {})
    monitor = decision["basis"]
    if waveform_rms:
        axis = max(waveform_rms, key=waveform_rms.get)
        monitor = f"有效波形最高为 {axis} 轴 {waveform_rms[axis]:.2f} mm/s。"
        trend_rms = validity.get("valid_steady_trend_rms_by_axis", {})
        if trend_rms and max(trend_rms.values()) > waveform_rms[axis]:
            trend_axis = max(trend_rms, key=trend_rms.get)
            monitor += f"有效稳态趋势最高为 {trend_axis} 轴 {trend_rms[trend_axis]:.2f} mm/s。"
        monitor += (
                   f"设备族高风险与紧急核查筛查线为 {risk['velocity_high_alert_mm_s']:g} 和 "
                   f"{risk['velocity_critical_floor_mm_s']:g} mm/s。")
    coverage_label = coverage.get("label") or decision.get("coverage") or "待现场核对"
    if coverage.get("amplitude_ratio") is not None:
        coverage_label += f"。{coverage['axis']} 轴幅值覆盖 {coverage['amplitude_ratio']:.1%}。"
    sections = [("诊断结论与处置", [f"{label}。{decision['action']}"], ["核对项", "本次记录"], [
        ["设备及测点", f"{conclusion.equipment_name} / {conclusion.point_name}"],
        ["监测依据", monitor],
        ["温度", risk.get("temperature_label") or "温度未测"],
        ["工况覆盖", coverage_label],
        ["停机依据", decision["trip_basis"]],
    ])]
    if current:
        inference = pipeline["fault_hypothesis_inference"]
        notes = template_notes(inference)
        if inference.get("matched_template_id") is not None:
            notes.insert(0, f"{inference['matched_template_id']} 号设备模板（{inference['matched_equipment_name']}）。")
        if notes:
            sections[0][3].append(["模板复验", " ".join(notes)])
        if conclusion.asset_id and conclusion.asset_id != "UNKNOWN":
            sections[0][3][0][1] += f"（{conclusion.asset_id}）"
    review = conclusion.review
    # Preserve the current source path and measurements even when an engineer edits the headline.
    if review.get("reviewer") and conclusion.headline_conclusion and not conclusion.headline_conclusion.startswith("监测发现异常"):
        sections[0][1].append(conclusion.headline_conclusion)
    wave = diagnostic.get("waveform_metrics", {})
    orders = diagnostic.get("low_frequency_orders", {}).get("axis_orders", {})
    if wave:
        stats = [[label, *[format_value(wave.get(axis, {}).get(key), 3) for axis in "VAH"]]
                 for label, key in (("全窗速度 RMS (mm/s)", "velocity_rms_10_1000_mm_s"),
                                    ("全频加速度 RMS (m/s²)", "acceleration_rms_m_s2"), ("全窗峭度", "kurtosis"))]
        stats.append(["低频 1X 能量占比", *[f"{ratio:.1%}" if (ratio := orders.get(axis, {}).get("one_x_energy_share")) is not None
                                            else "未测" for axis in "VAH"]])
        sections.append(("三轴定量速览", [], ["指标", "V 轴", "A 轴", "H 轴"], stats))
    else:
        sections.append(("温振定量速览", [], ["指标", "本次记录"], [
            ["稳态速度中位 (mm/s)", format_value(risk.get("steady_velocity_mm_s"))],
            ["温度", risk.get("temperature_label") or "温度未测"],
        ]))
    if pipeline.get("engine_version")=="4.4":
        sections[0][3][1][1]=monitor+" "+" ".join(pipeline["observations"][:-1] if pipeline["visual_evidence_bundle"]["trend_event"].get("delay_s") is not None else pipeline["observations"])
    candidates = _v421_candidate_rows(conclusion, diagnostic, current=current)
    paragraphs = [] if candidates else ["本次候选证据不足。"]
    chain = diagnostic.get("chain_evidence")
    if chain:
        paragraphs.append(chain["message"])
    sections.append(("候选机理与证据", paragraphs, ["顺位", "排查机理", "分级", "主要依据"] if candidates else [], candidates))
    maintenance = reviewed_maintenance(conclusion.edited_maintenance)
    measures = [[MAINTENANCE[key], action] for key, limit in (("online", 5), ("shutdown", 4), ("retest", 2), ("redlines", 2))
                for action in maintenance.get(key, [])[:limit]]
    sections.append(("分级维保建议", [SHUTDOWN_LOTO_NOTICE] if maintenance.get("shutdown") else [],
                     ["阶段", "措施"] if measures else [], measures))
    sections.append(("人工复核签注", [review.get("notes", "")], ["复核人", "复核状态", "确认时间"],
                     [[review.get("reviewer", ""), REVIEW.get(review.get("status"), "待复核"), review.get("confirmed_at", "")]]))
    return sections


def _short(text, limit):
    text = readable_text(text).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _executive_sections(conclusion, pipeline):
    from operating_decision import operating_decision, decision_line
    from maintenance_kb_engine import deduplicate_actions

    decision = pipeline.get("operating_decision") or operating_decision(pipeline)
    first = decision_line(decision)
    diagnostic = pipeline.get("diagnostic_v40", {})
    summary = [
        ("设备及测点", f"{conclusion.equipment_name} / {conclusion.point_name}"),
        ("监测依据", decision["basis"]), ("停机依据", decision["trip_basis"]),
        ("数据覆盖", decision.get("coverage") or "待现场核对"),
    ]
    detail = conclusion.headline_conclusion.removeprefix(first).strip().removeprefix(decision["basis"]).lstrip("。 \n")
    sections = [("诊断结论与处置", [first, _short(detail, 115)],
                 ["核对项", "本次记录"], [[key, _short(value, 135)] for key, value in summary])]
    wave, refined = (diagnostic.get(key, {}) for key in ("waveform_metrics", "refined_metrics"))
    orders = diagnostic.get("low_frequency_orders", {}).get("axis_orders", {})
    if wave:
        fields = (
            ("全窗速度 RMS (mm/s)", "velocity_rms_10_1000_mm_s"),
            ("全频加速度 RMS (m/s²)", "acceleration_rms_m_s2"),
            ("全窗峰度", "kurtosis"),
        )
        stats = [[label, *[format_value(wave.get(axis, {}).get(key), 3) for axis in "VAH"]] for label, key in fields]
        vel_key = "velocity_rms_10_1000_mm_s"
        distinct = any(refined.get(axis, {}).get(vel_key) is not None
                       and not math.isclose(refined[axis][vel_key], wave[axis][vel_key], abs_tol=.001)
                       for axis in wave)
        if distinct:
            stats.insert(1, ["精细窗速度 RMS (mm/s)", *[format_value(refined.get(a, {}).get(vel_key), 3) for a in "VAH"]])
        stats.append(["低频 1X 能量占比", *[f"{ratio:.1%}" if (ratio := orders.get(a, {}).get("one_x_energy_share")) is not None
                                             else "未测" for a in "VAH"]])
        sections.append(("三轴定量速览", [], ["指标", "V 轴", "A 轴", "H 轴"], stats))
    else:
        steady = pipeline.get("snapshot_sentinel", {}).get("steady_summary", {})
        sections.append(("温振定量速览", [], ["指标", "本次记录"], [
            ["稳态速度中位 (mm/s)", format_value(steady.get("vel_p50_mm_s"))],
            ["净温升 (°C)", format_value(steady.get("net_temp_rise_c"))],
        ]))
    rows = []
    for candidate in conclusion.ranked_possibilities[:4]:
        record = candidate.get("mechanism_record", {})
        evidence = candidate.get("measured_evidence", [])
        detail = "；".join(map(str, evidence[:2])) or record.get("physical_mechanism") or "待现场复核"
        rows.append([_short(candidate.get("hypothesis_name_zh"), 58),
                     _short(candidate.get("mechanism_support_level"), 26), _short(detail, 92)])
    highlights = [row["evidence_summary"] for row in diagnostic.get("rule_hits", [])
                  if row["rule_id"] == "R12_MIDHIGH_COMPONENT_ROUTE"]
    if diagnostic.get("chain_evidence"):
        highlights.append(diagnostic["chain_evidence"]["message"])
    highlights.extend(row["message"] for row in diagnostic.get("trend_context", []) if row.get("warning_code"))
    sections.append(("候选机理与证据", [_short(s, 145) for s in highlights[:2]] or ([] if rows else ["本次候选证据不足。"]),
                     ["排查机理", "支持情况", "主要依据"] if rows else [], rows))
    review = conclusion.review
    sections.append(("人工复核签注", [_short(review.get("notes"), 160)], ["复核人", "复核状态", "确认时间"],
                     [[review.get("reviewer", ""), REVIEW.get(review.get("status"), "待复核"), review.get("confirmed_at", "")]]))
    actions = conclusion.edited_maintenance
    online, shutdown, retest = deduplicate_actions(actions.get("online", []), actions.get("shutdown", []),
                                                   actions.get("retest", []))
    limited = {"online": online[:5], "shutdown": shutdown[:4], "retest": retest[:2],
               "redlines": list(dict.fromkeys(actions.get("redlines", [])))[:2]}
    measures = [[MAINTENANCE[key], _short(action, 108 if key == "redlines" else 86)]
                for key, items in limited.items() for action in items]
    sections.append(("分级维保建议", [] if measures else ["按复核结论确定措施。"],
                     ["阶段", "措施"] if measures else [], measures))
    return sections


def report_sections(conclusion, pipeline, report_mode=None):
    mode = report_mode_for(pipeline, report_mode)
    if pipeline.get("engine_version") in PHYSICAL_EVIDENCE_ENGINES:
        if mode == "executive" or pipeline.get("engine_version")=="4.4":
            sections = _v421_sections(conclusion, pipeline)
        else:
            from dataclasses import replace
            safe = replace(conclusion, edited_maintenance=reviewed_maintenance(conclusion.edited_maintenance))
            sections = _full_report_sections(safe, pipeline)
    else:
        sections = _executive_sections(conclusion, pipeline) if mode == "executive" else _full_report_sections(conclusion, pipeline)
    return [(readable_text(title), [readable_text(line) for line in lines if line], headers,
             [[readable_text(value) for value in row] for row in rows]) for title, lines, headers, rows in sections]


def _full_report_sections(conclusion, pipeline):
    """以可编辑正文、指标单元格和复核签注组成两种格式的同一内容。"""
    unified = conclusion.unified_diagnosis
    metrics = conclusion.triaxial_key_metrics
    mode = pipeline.get("input_mode")
    tri = pipeline.get("triaxial_bundle_audit", {})
    trend = pipeline.get("snapshot_sentinel", {})
    ref = unified.get("reference_line", {})
    from operating_decision import operating_decision, decision_line
    decision = pipeline.get("operating_decision") or operating_decision(pipeline)
    first_line = decision_line(decision)
    detail = conclusion.headline_conclusion.removeprefix(first_line).strip()
    readout = [
        first_line, decision["trip_basis"], decision["basis"],
        f"设备编码：{conclusion.asset_id}　设备：{conclusion.equipment_name}　测点：{conclusion.point_name}",
        f"输入模式：{MODES.get(mode, '联合诊断')}　振动筛查分级：{unified.get('severity_short', '未定级')}",
        detail,
        conclusion.capture_context_summary,
        *pipeline.get("degraded_capabilities", []),
    ]
    if ref:
        readout.append(
            f"速度参考线：{ref.get('value_mm_s')} mm/s｜{ref.get('source', '')}｜"
            f"{ref.get('applicable_machine', '')}｜{ref.get('measurement_condition', '')}"
        )
    v40_analysis = pipeline.get("diagnostic_v40")
    if v40_analysis:
        readout.extend(row["message"] for row in v40_analysis.get("trend_context", []) if row["warning_code"])
    sections = [("诊断结论与工况", [line for line in readout if line], [], [])]
    sections.extend(feature_sections(v40_analysis, conclusion.maintenance_plan.get("decisive_test_cards", [])))

    if trend:
        steady = trend.get("steady_summary", {})
        directions = trend.get("triaxial_diagnosis", {})
        inc = trend.get("inclination_diagnosis", {})
        stats = [
            ("有效快照", trend.get("valid_snapshots", 0), "点"),
            ("稳态样本", steady.get("steady_points", 0), "点"),
            ("稳态时长", steady.get("steady_span_hours"), "h"),
            ("稳态速度 P50", steady.get("vel_p50_mm_s"), "mm/s"),
            ("稳态速度 P75", steady.get("vel_p75_mm_s"), "mm/s"),
            ("稳态高频加速度 P50", steady.get("hf_acc_p50_m_s2"), "m/s²"),
            ("稳态温度 P50", steady.get("temp_p50_c"), "°C"),
            ("趋势速度 A/径向", directions.get("axial_to_radial_ratio"), ""),
            ("趋势速度 V/H", directions.get("v_to_h_ratio"), ""),
            ("趋势高频加速度 A/径向", directions.get("hf_axial_to_radial_ratio"), ""),
            ("趋势高频加速度 V/H", directions.get("hf_v_to_h_ratio"), ""),
        ]
        lines = [trend.get("quadrant_label_zh", ""), directions.get("direction_clue", "")]
        lines.append("工况计数：" + "、".join(f"{STATES.get(k, k)} {v}" for k, v in trend.get("state_counts", {}).items()))
        if inc.get("has_inclination_data"):
            lines.append("倾角复核：疑似传感器松动" if inc.get("sensor_looseness_risk") else "已有倾角记录，当前未见松动风险跳变。")
        else:
            lines.append("倾角未测。")
        sections.append(("温振统计与方向线索", [line for line in lines if line], ["指标", "测值", "单位"],
                         [[label, format_value(value), unit] for label, value, unit in stats]))
    if tri:
        axis_audits = tri.get("axis_audits", {})
        names = [axis for axis in "VAH" if axis in axis_audits]
        lf = metrics.get("triaxial_lf_acceleration", {}).get("per_axis", {})
        stats = [
            ["采样率 (Hz)", *[format_value(axis_audits[a].get("recommended_fs_hz")) for a in names]],
            ["样本数", *[str(axis_audits[a].get("n_samples", "未测")) for a in names]],
            ["加速度 RMS (m/s²)", *[format_value(metrics.get("axis_acc_rms_m_s2", {}).get(a)) for a in names]],
            ["速度 RMS (mm/s)", *[format_value(metrics.get("axis_vel_rms_mm_s", {}).get(a), 3) for a in names]],
            ["低频加速度 RMS (m/s²)", *[format_value(lf.get(a, {}).get("lf_acc_rms_m_s2")) for a in names]],
        ]
        notes = [
            f"波形方向比核验：A/径向 {format_value(tri.get('direction_ratio_a'))}，V/H {format_value(tri.get('direction_ratio_vh'))}。",
            *tri.get("issues", []),
        ]
        notes.extend(f"{hit['rule_id']} · {hit['evidence_summary']}"
                     for hit in pipeline.get("multiband_joint_rules", {}).get("rule_hits", []))
        sections.append(("波形指标与规则证据", notes, ["指标", *[f"{a} 轴" for a in names]], stats))
        sections.append(("盲轴承筛查", [conclusion.bearing_screening_verdict], [], []))
    events = unified.get("joint_events", [])
    if events:
        event_lines = []
        for event in events:
            event_lines.extend(str(event[key]) for key in (
                "event_and_time", "trend_and_baseline_change", "paired_waveform_and_dt",
                "spectral_feature_and_axis", "judgment_and_retest_condition",
            ) if event.get(key))
        sections.append(("事件级证据及复测条件", event_lines, [], []))

    candidate_lines = []
    for rank, candidate in enumerate(conclusion.ranked_possibilities, 1):
        mech = candidate.get("mechanism_record", {})
        candidate_lines.append(
            f"{rank:02d}　{candidate.get('hypothesis_name_zh', '')} ｜ {TIERS.get(candidate.get('tier'), '跟踪观察')}"
            f" ｜ {candidate.get('mechanism_support_level', '人工判定')}"
        )
        candidate_lines.extend(f"依据：{line}" for line in candidate.get("measured_evidence", []))
        for key, label in [
            ("applicable_scope", "适用范围"), ("physical_mechanism", "机理及传递路径"),
            ("competing_explanations", "竞争解释"), ("discrimination_criteria", "判别复核动作"),
            ("priority_change_criteria", "优先级变更判据"),
        ]:
            value = mech.get(key)
            if value:
                candidate_lines.append(f"{label}：" + ("、".join(map(str, value)) if isinstance(value, list) else str(value)))
        ranking = mech.get("v40_ranking")
        if ranking:
            candidate_lines.append(f"证据分 {ranking['evidence_score']}，特征调整 {ranking['feature_adjustment']}，"
                                   f"反证扣分 {ranking['counter_penalty']}。")
        for key in ("supporting_evidence", "counter_evidence", "missing_or_unmeasured"):
            for item in mech.get(key, []):
                candidate_lines.append(f"{item.get('status', '未测')} · {item.get('expectation', '')}：{item.get('detail', '')}")
    sections.append(("候选机理与证据", candidate_lines or ["当前未保留候选机理。"], [], []))
    maintenance_rows = []
    for key, title in MAINTENANCE.items():
        actions = conclusion.edited_maintenance.get(key, [])
        maintenance_rows.extend([[title, str(i), action] for i, action in enumerate(actions, 1)]
                                or [[title, "—", "未列出。"]])
    sections.append(("分级维保建议", [], ["措施分组", "序号", "措施与执行要求"], maintenance_rows))
    supplements = [s.get("description") or s.get("item_text") or s.get("text") or "" for s in conclusion.supplement_checklist]
    sections.append(("待补证清单", [s for s in supplements if s] or ["未列出。"], [], []))
    review = conclusion.review
    sections.append(("人工复核签注", [f"复核备注：{review['notes']}"] if review.get("notes") else [],
                     ["复核人", "复核状态", "确认时间"],
                     [[review.get("reviewer", ""), REVIEW.get(review.get("status"), "待复核"), review.get("confirmed_at", "")]]))
    return sections


def _finish_panel(fig, directory, key, paths):
    path = directory / f"{key}.png"
    fig.tight_layout(pad=1.5)
    fig.savefig(path, dpi=154, facecolor="white", bbox_inches="tight")
    plt.close(fig)
    paths[key] = path


def render_panels(pipeline, axis_sources, snapshot_source, directory, options=None):
    configure_cms_report_theme()
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    enabled = lambda key: options is None or options.get(key, {}).get("included", True)
    paths = {}
    revised = pipeline.get("engine_version") in PHYSICAL_EVIDENCE_ENGINES
    current = pipeline.get("engine_version") in VISUAL_ENGINES
    if snapshot_source is not None and enabled("panel_A"):
        points = load_cms_trend_excel(snapshot_source)[0] if isinstance(snapshot_source, (str, Path)) else list(snapshot_source)
        series = [
            ("振动速度 (mm/s)", "vel"), ("高频加速度 (m/s²)", "hf_acc"),
            ("温度 (°C)", "temp"), ("倾角 (°)", "inc"),
        ]
        series = [(label, attr) for label, attr in series if any(
            getattr(point, name) is not None for point in points
            for name in (["temp_c"] if attr == "temp" else [f"{attr}_{axis.lower()}" for axis in "VAH"])
        )]
        if series:
            heights = None
            if revised:
                heights = []
                for _, attr in series:
                    weight = {"vel": 1.75, "temp": 1.25, "hf_acc": 1.35}.get(attr, 1.15)
                    if attr == "inc":
                        groups = [[getattr(point, f"inc_{axis.lower()}") for point in points] for axis in "VAH"]
                        values = [[x for x in group if x is not None and math.isfinite(x)] for group in groups]
                        if all(max(group) - min(group) <= .15 for group in values if group):
                            weight = .48 if current else .8
                    heights.append(weight)
            size = (10.4, 1.27 * len(series) + .65) if current else (9.0, 1.65 * len(series) + .7)
            fig, axes = plt.subplots(len(series), 1, figsize=size, sharex=True, squeeze=False,
                                    gridspec_kw={"height_ratios": heights} if heights else None)
            x = np.arange(len(points))
            sentinel = pipeline.get("snapshot_sentinel", {})
            states = sentinel.get("point_states", [])
            from diagnosis_report_visualizer import STATE_STYLE_MAP, _contiguous_state_spans
            for axis, (label, attr) in zip(axes[:, 0], series):
                if len(states) == len(points):
                    shown = set()
                    for first, last, state in _contiguous_state_spans(states):
                        color, alpha, name = STATE_STYLE_MAP.get(state, ("#F0F4F8", .45, state))
                        legend = name if state not in shown and attr == series[0][1] else None
                        axis.axvspan(first - .5, last + .5, color=color, alpha=alpha, label=legend)
                        shown.add(state)
                specs = [("temp_c", "#BE3F4F", "温度")] if attr == "temp" else [
                    (f"{attr}_{key.lower()}", AXIS_STYLES[key]["color"], f"{key} 轴") for key in "VAH"
                ]
                for column, color, name in specs:
                    values = np.asarray([getattr(point, column) for point in points], dtype=float)
                    if np.isfinite(values).any():
                        axis.plot(x, values, color=color, lw=1.15, label=name)
                ref = pipeline.get("joint_trend_spectrum_evidence", {}).get("reference_line", {})
                if attr == "vel" and ref.get("value_mm_s"):
                    axis.axhline(ref["value_mm_s"], color="#BE3F4F", lw=1, ls="--", label="配置参考线")
                alignment = pipeline.get("waveform_snapshot_alignment") or {}
                if alignment.get("matched"):
                    axis.axvline(alignment["snapshot_index"], color="#495372", ls=":", lw=1, label="波形匹配点")
                if current and attr == "hf_acc":
                    spikes = sentinel.get("intermittent", {}).get("isolated_hf_spikes", [])
                    if spikes:
                        axis.scatter([row["index"] for row in spikes], [row["hf_acc_rms_m_s2"] for row in spikes],
                                     s=24, marker="D", color="#952b30", label="孤立高频尖峰", zorder=5)
                axis.set_ylabel(label, fontsize=10 if current else 9)
                axis.grid(alpha=.22)
                axis.yaxis.set_major_locator(MaxNLocator(4))
                if revised:
                    axis.legend(loc="lower left", bbox_to_anchor=(0, 1.02), fontsize=8 if current else 7,
                                ncol=7 if current else 5, frameon=False, borderaxespad=0)
                else:
                    axis.legend(loc="upper left", fontsize=7, ncol=5, framealpha=.85)
            ticks = np.unique(np.linspace(0, len(points) - 1, min(6, len(points)), dtype=int))
            axes[-1, 0].set_xticks(ticks, [points[i].timestamp.replace("T", " ")[5:16] for i in ticks], fontsize=8)
            steady = sentinel.get("steady_summary", {})
            trend_reading = "横坐标按快照顺序排列。先确认波形采集时刻是否覆盖趋势高值段，再判断两者能否对应。"
            facts = pipeline.get("visual_evidence_bundle", {}).get("chart_4")
            if facts:
                record(pipeline, "panel_A", facts["headers"], facts["rows"], facts["reading"], capture=facts["capture"])
            elif revised:
                joint = pipeline.get("joint_trend_spectrum_evidence", {})
                risk = joint.get("risk_assessment", {})
                coverage = joint.get("window_split", {}).get("high_value_coverage", {})
                trend_reading = (f"稳态快照占比 {steady.get('steady_points', 0) / len(points):.1%}，"
                                 f"稳态速度中位 {format_value(steady.get('vel_p50_mm_s'))} mm/s。"
                                 f"{risk.get('temperature_label') or '温度未测'}。"
                                 f"{coverage.get('label') or '抓拍工况待核'}。")
                diagnostic = pipeline.get("diagnostic_v40") or {}
                if diagnostic.get("visual_evidence_bundle") is not None:
                    diagnostic["visual_evidence_bundle"]["chart_4"] = {"reading": trend_reading, "coverage": coverage}
            if not facts:
                record(pipeline, "panel_A", ["快照数", "稳态样本", "稳态速度中位 mm/s", "稳态温度中位 °C"],
                       [[str(len(points)), str(steady.get("steady_points", 0)), format_value(steady.get("vel_p50_mm_s")), format_value(steady.get("temp_p50_c"))]],
                       trend_reading)
            _finish_panel(fig, directory, "panel_A", paths)
    if not axis_sources:
        return paths

    audit, waves = audit_triaxial_bundle(axis_sources, acceleration_si=True)
    spectra = {}
    for axis, wave in waves.items():
        ac = wave - np.mean(wave)
        fs = audit.axis_audits[axis].recommended_fs_hz
        f = np.fft.rfftfreq(len(ac), d=1 / fs)
        win = np.hanning(len(ac))
        acc = np.abs(np.fft.rfft(ac * win)) * 2 / win.sum()
        vel = np.divide(acc * 1000, 2 * np.pi * f, out=np.zeros_like(acc), where=f >= 10)
        rms = np.abs(np.fft.rfft(ac)) ** 2 / len(ac) ** 2
        rms[1:] *= 2
        if len(ac) % 2 == 0:
            rms[-1] /= 2
        spectra[axis] = (f, acc, vel, rms)
    ordered = [a for a in "VAH" if a in spectra]
    if enabled("panel_B"):
        bands = [(0.5, None, "全频"), (10, 1000, "10–1000 Hz"), (1000, 3000, "1–3 kHz"),
                 (3000, 5000, "3–5 kHz"), (5000, 10000, "5–10 kHz")]
        fig, ax = plt.subplots(figsize=(8, 3.2))
        xx = np.arange(len(bands))
        width = .72 / len(ordered)
        band_rows = []
        for i, axis in enumerate(ordered):
            values = [axis]
            f, _, _, energy = spectra[axis]
            for j, (lo, hi, _) in enumerate(bands):
                pos = j + (i - (len(ordered) - 1) / 2) * width
                if f[-1] <= lo or hi is not None and f[-1] < hi:
                    values.append("未覆盖")
                    ax.text(pos, 0, "未覆盖", rotation=90, va="bottom", ha="center", fontsize=7)
                    continue
                mask = (f >= lo) & (f <= (hi or f[-1]))
                value = np.sqrt(energy[mask].sum())
                values.append(f"{value:.2f}")
                ax.bar(pos, value, width=.9 * width, color=AXIS_STYLES[axis]["color"], label=axis if j == 0 else None)
                ax.annotate(f"{value:.2f}", (pos, value), xytext=(0, 3), textcoords="offset points", ha="center", fontsize=7)
            band_rows.append(values)
        record(pipeline, "panel_B", ["轴", *[b[2] for b in bands]], band_rows, "柱高表示加速度有效值（m/s²）。在同一轴比较各频带，可定位振动集中的频段。")
        ax.margins(y=.25)
        ax.set_xticks(xx, [b[2] for b in bands])
        ax.set_ylabel("加速度 RMS (m/s²)")
        ax.grid(axis="y", alpha=.20)
        ax.legend(frameon=False)
        _finish_panel(fig, directory, "panel_B", paths)

    for key, lo, hi, column, label in [
        ("panel_C1", 10, 400, 2, "速度单边峰值 (mm/s)"),
        ("panel_C_lf_accel", 10, 1000, 1, "加速度单边峰值 (m/s²)"),
        ("panel_C2", 1000, 5500, 1, "加速度单边峰值 (m/s²)"),
    ]:
        if not enabled(key):
            continue
        lines = []
        for axis in ordered:
            spec = spectra[axis]
            f = spec[0]
            use = (f >= lo) & (f <= hi)
            if use.sum() > 1:
                lines.append((axis, f[use], spec[column][use]))
        if not lines:
            continue
        fig, ax = plt.subplots(figsize=(8, 3.0))
        peaks = []
        from diagnosis_report_visualizer import _find_top_peaks
        for axis, fq, amp in lines:
            ax.plot(fq, amp, color=AXIS_STYLES[axis]["color"], lw=1, label=f"{axis} 轴")
            peaks.extend((value, frequency, axis) for value, frequency in _find_top_peaks(
                fq, amp, lo, min(hi, float(fq[-1])), n_top=3, min_sep_hz=(hi - lo) / 18))
        unit = "mm/s" if column == 2 else "m/s²"
        table = []
        reading = "当前频带内没有检出可标注的局部峰。"
        if peaks:
            lead = max(peaks)[2]
            pair = sorted(sorted((p for p in peaks if p[2] == lead), reverse=True)[:2], key=lambda p: p[1])
            markers = []
            for i, (value, freq, axis) in enumerate(pair, 1):
                tag = f"P{i}"
                table.append([tag, axis, f"{freq:.2f}", f"{value:.3f}"])
                markers.append((freq, value, f"{tag} · {axis} 轴 {freq:.2f} Hz", AXIS_STYLES[axis]["color"]))
            label_peaks(ax, markers)
            reading = f"{lead} 轴在显示频带内出现最强峰。"
            if len(pair) == 2:
                ax.set_title("显示频带内的突出谱峰", fontsize=11, loc="left")
                reading += "两处谱峰用于定位读数。周期调制按已识别的载频和对应边带复核。"
        record(pipeline, key, ["标记", "轴", "频率 Hz", f"峰值 {unit}"], table, reading)
        ax.set_xlim(lo, min(hi, max(float(f[-1]) for _, f, _ in lines)))
        ax.margins(y=.24)
        ax.set_xlabel("频率 (Hz)")
        ax.set_ylabel(label)
        ax.grid(alpha=.20)
        ax.legend(frameon=False)
        _finish_panel(fig, directory, key, paths)
    paths.update(render_v40_panels(pipeline.get("diagnostic_v40"), directory, enabled, pipeline))
    return paths


def panel_entries(paths, options, report_mode="full_audit", pipeline=None):
    current = (pipeline or {}).get("engine_version") in VISUAL_ENGINES
    priority = (["panel_H_orders", "panel_G_modulation", "panel_K_chain", "panel_E_envelope", "panel_A",
                 "panel_D_stationarity", "panel_C1", "panel_J_broadband"] if report_mode == "executive"
                else ["panel_G_modulation", "panel_E_envelope", "panel_H_orders"])
    default_titles = {key: chart_title(pipeline or {}, key) for key in paths}
    reviewed = [key for key, option in (options or {}).items() if key in paths and option.get("included", True)
                and (option.get("note") or option.get("title", default_titles[key]) != default_titles[key])]
    if current:
        priority = ["panel_H_orders", "panel_G_modulation", "panel_E_envelope", "panel_A"]
        if report_mode == "executive":
            paths = {key: paths[key] for key in dict.fromkeys([*priority, *reviewed]) if key in paths}
    elif report_mode == "executive":
        priority = [*reviewed, *priority]
    count = 0
    for key in dict.fromkeys([*(k for k in priority if k in paths), *paths]):
        path = paths[key]
        option = (options or {}).get(key, {})
        if option.get("included", True):
            yield key, path, readable_text(option.get("title", default_titles[key])), readable_text(option.get("note", ""))
            count += 1
            if not current and report_mode == "executive" and count == 4:
                break


def render_workbench_summary(output, conclusion, pipeline, paths, options, report_mode=None):
    from diagnosis_report_visualizer import _wrap_cjk
    output = Path(output)
    mode = report_mode_for(pipeline, report_mode)
    sections = report_sections(conclusion, pipeline, mode)
    entries = list(panel_entries(paths, options, mode, pipeline))
    # 连续分页按行布局，用户长文本和候选全量保留。
    rows = []
    for title, lines, headers, table in sections:
        rows.append((title, True))
        rows.extend((line, False) for entry in lines for line in _wrap_cjk(entry, 93))
        if headers:
            rows.append(("　｜　".join(headers), True))
            rows.extend((line, False) for row in table for line in _wrap_cjk("　｜　".join(row), 93))
        rows.append(("", False))
    configure_cms_report_theme()
    page_count = len(entries) + math.ceil(len(rows)/39)
    out_paths = []
    def save_page(fig):
        i = len(out_paths) + 1
        path = output if i == 1 else output.with_name(f"{output.stem}_p{i}{output.suffix}")
        fig.text(.95, .18/fig.get_figheight(), f"{i} / {page_count}", ha="right", fontsize=9, color="#30506D")
        fig.savefig(path, dpi=150, facecolor=fig.get_facecolor())
        plt.close(fig)
        out_paths.append(path)
    for key, path, title, note in entries:
        evidence = pipeline.get("chart_review", {}).get(key, {})
        save_page(review_page(path, title, evidence, note, conclusion, pipeline))
    for start in range(0, len(rows), 39):
        chunk = rows[start:start + 39]
        fig = plt.figure(figsize=(15, max(3.2, 1.35 + .245 * len(chunk))), facecolor="#F1F6FC")
        size = fig.get_figheight()
        fig.text(.05, 1 - .39/size, "CMS-agent · 诊断与维保记录", fontsize=20, color="#173753", weight="bold")
        for i, (line, title) in enumerate(chunk):
            fig.text(.05, 1 - (1.02 + i * .245)/size, line, fontsize=11 if title else 10,
                     weight="bold" if title else "normal", color="#175580" if title else "#193953")
        save_page(fig)
    conclusion.chart_path = str(output)
    conclusion.continuation_chart_paths = [str(path) for path in out_paths[1:]]
    return output
