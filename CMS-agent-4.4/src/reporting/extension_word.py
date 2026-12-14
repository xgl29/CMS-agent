"""Word export for the extension protocol and native comparison."""

from docx import Document
from docx.shared import Inches, Pt

from export_editable_word_report import (
    _add_body, _add_callout_box, _add_figure, _add_header_footer, _add_heading_1, _add_styled_table,
    _apply_word_fonts, _set_run_font, _shade_cell, _tighten_executive_text, W_NAVY,
)


def _value(value, digits=None):
    return "待补录" if value is None else f"{value:.{digits}f}" if digits is not None else str(value)


def export_extension_word(result, equipment_id, manifest, profile, chart_paths, output):
    doc = Document()
    doc.core_properties.title = "外挂设备诊断报告"
    section = doc.sections[0]
    section.left_margin = section.right_margin = Inches(.9)
    section.top_margin = section.bottom_margin = Inches(.7)
    _add_header_footer(doc, "CMS-agent V4.4  风电试验 1.1.0" if result.plugin_version=="1.1.0" else "CMS-agent V4.3  外挂设备诊断工作台")
    title = doc.add_paragraph()
    title.paragraph_format.keep_with_next = True
    title.paragraph_format.space_after = Pt(7)
    _set_run_font(title.add_run("外挂设备诊断报告"), 21, bold=True, color=W_NAVY)
    mode = next((entry["label"] for entry in manifest.get("execution_modes", [])
                 if entry["mode"] == result.mode_used), result.mode_used)
    _add_body(doc, f"{equipment_id}　{manifest.get('display_name', result.plugin_id)}", space_after=4)
    _add_body(doc, f"{mode}　{profile.get('display_name', '')}", space_after=4)
    audit = result.r0_audit
    _add_callout_box(doc, result.risk_level, [result.summary])
    _add_heading_1(doc, "R0 波形准入")
    rows = [["状态", "通过" if audit["passed"] else "待复核"]]
    for key, label, unit in (("fs_hz", "采样率", " Hz"), ("duration_s", "时长", " s"),
                              ("channel_count", "通道数", ""), ("revolutions", "实际覆盖转数", " 转"),
                              ("min_revolutions_required", "最低覆盖转数", " 转"), ("shaft_reference", "轴参考", "")):
        if audit.get(key) is not None:
            value=audit[key]
            if result.plugin_version=="1.1.0" and isinstance(value,float):
                value=f"{value:.4f}".rstrip("0").rstrip(".")
            rows.append([label, f"{value}{unit}"])
    for key, label in (("missing_channels", "缺少的通道"), ("unknown_channels", "未映射的通道")):
        if audit.get(key):
            rows.append([label, "、".join(audit[key])])
    rows.extend(["校验信息", item] for item in audit.get("warnings") or [audit.get("reason")] if item)
    _add_styled_table(doc, ["核查项", "本次结果"], rows, [1.65, 4.85], compact=True)

    if result.hypotheses and result.mode_used != "native_fallback":
        _add_heading_1(doc, "候选机理")
        rows = [[f"#{row.get('rank', index)}", row.get("name", row.get("id", "")), row.get("evidence", "")]
                for index, row in enumerate(result.hypotheses, 1)]
        _add_styled_table(doc, ["顺位", "机理", "证据"], rows, [.62, 1.8, 4.08], compact=True)
    if result.kinematics:
        _add_heading_1(doc, "轴承理论阶次")
        rows = [[row.get("label", key), *[_value((row.get("orders") or {}).get(order), 3)
                                         for order in ("FTF", "BPFO", "BPFI", "2xBSF")],
                 row.get("note", "")] for key, row in result.kinematics.items()]
        _add_styled_table(doc, ["轴承", "FTF", "BPFO", "BPFI", "2×BSF", "口径"], rows,
                          [1.27, .73, .73, .73, .73, 2.31], compact=True, keep_together=True)
    if chart_paths:
        _add_heading_1(doc, "原生测点证据" if result.mode_used == "native_fallback" else "空间定位与角域证据")
        chart_point = (result.native_comparison or {}).get("chart_point")
        if chart_point:
            _add_body(doc, chart_point).paragraph_format.keep_with_next = True
        wf = result.wavefront_stats
        if "wavefront_event_count" in wf:
            coverage = wf.get("coverage_note") or (
                f"检出 {wf['wavefront_event_count']} 次阵列同步事件，掩码占比 {wf['masked_sample_pct']}%。")
            _add_body(doc, coverage).paragraph_format.keep_with_next = True
        regime = result.regime_assessment
        if regime.get("bin_status"):
            label = {"calibrated": "同分箱历史基线已取得", "insufficient_history": "同分箱历史样本不足",
                     "power_unmeasured": "有功功率待补录"}[regime["bin_status"]]
            bin_summary = (f"{label}。转速分箱 {regime['rpm_bin']} rpm，"
                           f"功率分箱 {regime['power_bin_mw']}，匹配历史样本 {regime['matched_history_count']} 条。")
            _add_body(doc, bin_summary).paragraph_format.keep_with_next = True
        for key, chart in chart_paths.items():
            _add_figure(doc, chart, manifest.get("chart_labels", {}).get(key, key), width_in=6.5)

    if result.native_comparison:
        native = result.native_comparison
        _add_heading_1(doc, f"CMS-agent V{native['engine_version']} 原生对照")
        rows = [[point["point_name"], point["risk_level"], point["windows"]] for point in native["points"]]
        _add_body(doc, native["summary"]).paragraph_format.keep_with_next = bool(rows)
        if rows:
            _add_styled_table(doc, ["测点", "风险", "采样口径"], rows, [1.65, .95, 3.9], compact=True)
            for point in native["points"]:
                if point["hypotheses"]:
                    _add_body(doc, f"{point['point_name']}　" + "、".join(
                        row["name"] for row in point["hypotheses"] if row["name"]))
                elif point["decision"]["code"] == "VERIFY_DATA":
                    _add_body(doc, f"{point['point_name']}　{point['summary']}")

    if result.maintenance_plan:
        _add_heading_1(doc, "分级维保与防误换")
        rows = []
        section_rows = []
        for group in result.maintenance_plan.values():
            if not isinstance(group, dict) or not group.get("actions"):
                continue
            section_rows.append(len(rows) + 1)
            rows.append([group["label"]])
            rows.extend([action] for action in group["actions"])
        if rows:
            table = _add_styled_table(doc, ["复核动作"], rows, [6.5], compact=True, bold_first_column=False)
            for index in section_rows:
                cell = table.rows[index].cells[0]
                _shade_cell(cell, "E6EDF3")
                paragraph = cell.paragraphs[0]
                paragraph.paragraph_format.keep_with_next = True
                paragraph.runs[0].bold = True
    _tighten_executive_text(doc)
    _apply_word_fonts(doc)
    doc.save(output)
    return output
