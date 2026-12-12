"""
CMS-agent 三轴振动与温振趋势诊断命令行入口。

特性：
- P0 #1: 多泵房高频加速度 + 速度双特征停机/运行状态机
- P0 #2: 比例容差工频屏蔽 + 带内峭度硬门控（防盲轴承假阳性）
- P2: 启动自动自检并重建缺失的本地知识库（data/topology.json、故障假设库、维保建议库）
- 支持一键输出：四宫格诊断大图 (.png)、可编辑 Word 报告 (.docx)、Markdown 报告 (.md) 与 JSON (.json)
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from kb_bootstrap import ensure_local_kbs
from kb_excel_io import import_fault_kb_from_excel, import_maintenance_kb_from_excel
from diagnosis_report_visualizer import run_end_to_end_diagnosis_and_report
from export_editable_word_report import export_editable_word_report
from engine_versions import CURRENT_ENGINE, SIGNAL_ENGINES


def run_v40(args, axis_sources, metadata):
    from app.services.diagnosis_service import json_ready
    from app.services.kb_manager import KBManager
    from app.services.storage import write_json
    from diagnosis_report_visualizer import build_concise_conclusion_report, render_diagnosis_summary_figure
    from export_editable_word_report import export_standalone_panel_charts
    from fault_hypothesis_engine import run_flexible_diagnosis_pipeline
    from font_theme import configure_cms_report_theme
    from workbench_report import panel_entries, report_mode_for, report_sections

    KBManager(ROOT / "data", ROOT / "design")
    if args.font_dir:
        import os
        os.environ["CMS_FONT_DIR"] = str(Path(args.font_dir).resolve())
        configure_cms_report_theme(font_dir=args.font_dir)
    result = run_flexible_diagnosis_pipeline(
        axis_sources, args.equipment, snapshot_source=args.trend, point_name=args.point,
        waveform_timestamp=args.waveform_ts, asset_metadata=metadata, engine_version=args.engine,
    )
    report_mode = report_mode_for(result, args.report_mode)
    conclusion = build_concise_conclusion_report(result, asset_id=args.asset_id, equipment_display_name=args.name,
                                                 point_name=args.point)
    diagnostic = result.get("diagnostic_v40", {})
    if diagnostic:
        conclusion.bearing_screening_verdict = diagnostic["blind_bearing"].get("evidence_summary", diagnostic["blind_bearing"]["status"])
    plan = conclusion.maintenance_plan
    conclusion.edited_maintenance = {key: plan.get(field, []) for key, field in {
        "online": "consolidated_online_checks", "shutdown": "consolidated_scheduled_actions",
        "spares": "consolidated_spare_parts_and_tools", "redlines": "anti_over_maintenance_redlines",
        "retest": "consolidated_retest",
    }.items()}
    output = Path(args.out_fig)
    panels = export_standalone_panel_charts(result, axis_sources, args.trend, output.with_name(output.stem + "_panels"), conclusion)
    render_diagnosis_summary_figure(result, axis_sources, args.trend, output, prebuilt_conclusion=conclusion,
                                    panel_paths=panels, report_mode=report_mode)
    if args.out_docx:
        export_editable_word_report(result, axis_sources, args.out_docx, snapshot_source=args.trend,
                                    prebuilt_conclusion=conclusion, panel_paths=panels, report_mode=report_mode)
    if args.out_md:
        lines = [f"# CMS-agent V{result['engine_version']} 设备诊断与维保报告", ""]
        import os
        md = Path(args.out_md)
        blocks = report_sections(conclusion, result, report_mode)
        review_blocks = []
        for key, path, title, _ in panel_entries(panels, {}, report_mode, result):
            evidence = result.get("chart_review", {}).get(key, {})
            relative = Path(os.path.relpath(path, md.parent)).as_posix()
            notes = evidence.get("capture", [])
            review_blocks.append((title, [evidence.get("reading",""), "", f"![{title}](<{relative}>)",
                                          *([] if not notes else ["", "**抓拍与趋势峰值**", *notes])],
                                  evidence.get("headers",[]), evidence.get("rows",[])))
        figure_start = 2 if report_mode == "executive" else 1
        for title, text, headers, rows in [*blocks[:figure_start], *review_blocks, *blocks[figure_start:]]:
            lines.extend(["## " + title, "", *text, ""])
            if headers:
                lines += ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
                lines += ["| " + " | ".join(str(item).replace("|", "｜").replace("\n", " ") for item in row) + " |" for row in rows]
                lines.append("")
        md = Path(args.out_md)
        md.parent.mkdir(parents=True, exist_ok=True)
        md.write_text("\n".join(lines), encoding="utf-8")
    if args.out_json:
        write_json(Path(args.out_json), json_ready({"analysis": result, "conclusion": conclusion.to_dict()}))
    return conclusion


def main() -> None:
    parser = argparse.ArgumentParser(description="CMS 三轴振动 + 温振趋势端到端诊断、出图与可编辑 Word 报告生成工具")
    parser.add_argument("--v", required=True, help="V轴（垂直）波形 CSV 路径")
    parser.add_argument("--a", required=True, help="A轴（轴向）波形 CSV 路径")
    parser.add_argument("--h", required=True, help="H轴（水平）波形 CSV 路径")
    parser.add_argument("--trend", default=None, help="10分钟温振趋势 Excel 路径（可选）")
    parser.add_argument("--equipment", default="离心泵", help="设备类型名称或模板编号（如 离心泵 / 74）")
    parser.add_argument("--asset-id", default=None, help="设备编码（留空则自动从温振表提取）")
    parser.add_argument("--name", default=None, help="设备展示名称（留空则使用匹配设备类型）")
    parser.add_argument("--point", default=None, help="测点名称（留空则自动从温振表提取）")
    parser.add_argument("--out-fig", default="reports/diagnosis_visual_summary.png", help="输出四宫格诊断大图路径")
    parser.add_argument("--out-docx", default="reports/diagnosis_editable_report.docx", help="输出可编辑 Word 报告路径")
    parser.add_argument("--out-md", default="reports/diagnosis_conclusion_card.md", help="输出简易结论 Markdown 路径")
    parser.add_argument("--out-json", default="reports/diagnosis_report.json", help="输出结构化 JSON 路径")
    parser.add_argument("--fault-kb-xlsx", default=None, help="可选：运行前从指定 Excel 导入故障假设知识库")
    parser.add_argument("--maint-kb-xlsx", default=None, help="可选：运行前从指定 Excel 导入维保建议知识库")
    parser.add_argument("--waveform-ts", default=None, help="可选：波形可信采集时间戳（如 2026-11-27 15:49:28）")
    parser.add_argument("--rpm", type=float, default=None, help="可选：现场实测转速 (r/min)")
    parser.add_argument("--blades", type=int, default=None, help="可选：叶轮叶片数 Z（用于核验叶频 BPF）")
    parser.add_argument("--font-dir", default=None, help="可选：单位微软雅黑字体目录路径")
    parser.add_argument("--engine", choices=sorted({"3.6", *SIGNAL_ENGINES}), default=CURRENT_ENGINE,
                        help="选择诊断版本，默认为本版引擎")
    parser.add_argument("--report-mode", choices=["executive", "full_audit"], help="选择管理摘要或完整归档")
    parser.add_argument("--mains-freq-hz", type=float, metavar="40–70", help="实录供电工频，默认 50 Hz")
    parser.add_argument("--drive-type", choices=["direct", "belt", "gear", "magnetic", "hydraulic", "chain", "unknown"], help="已核实传动类型")
    parser.add_argument("--chain-rpm", type=float, help="所选链轮实测转速 r/min")
    parser.add_argument("--chain-teeth", type=int, help="所选链轮齿数")
    parser.add_argument("--chain-links", type=int, help="整链链节数")
    parser.add_argument("--chain-stable", action="store_true", help="确认波形采集于链传动稳定负荷阶段")
    parser.add_argument("--recip-baseline-confirmed", action="store_true", help="现场已确认往复事件相对同工况基线新增")
    parser.add_argument("--axes-synchronous", action="store_true", help="V4.1：已确认 H/V 同步与轴向定义")
    parser.add_argument("--component-role", help="V4.1：测点部件编码，例如 motor、bearing、gear")
    parser.add_argument("--motor-poles", type=int, help="V4.1：实录电机极数")
    parser.add_argument("--bearing-bpfo-order", type=float, help="V4.1：已核验的厂家 BPFO 阶次")
    parser.add_argument("--vfd-output-hz", type=float, help="V4.1：同窗变频输出电频")
    parser.add_argument("--bearing-type", choices=["unknown", "rolling", "fluid_film", "none"], default="unknown")

    parser.add_argument("--shaft-xy", help="同步正交位移 CSV（time_s,x_um,y_um）")
    parser.add_argument("--motor-drive",choices=["unknown","fixed","vfd"],default="unknown")
    parser.add_argument("--observed-range",nargs=3,metavar=("AXIS","LOW","HIGH"),help="手读历史图的一轴低/高幅值，单位 mm/s")
    parser.add_argument("--stop-mode", choices=["unknown","trip","field_stop","single_window"], default="unknown",
                        help="停机依据：未核实、现场确认保护已跳停、现场确认规程要求停机、已核实本机单窗速度停机条件")
    parser.add_argument("--stop-source", help="保护事件或规程条款及本次工况核对记录")
    parser.add_argument("--stop-axis", choices=["V","A","H"], help="单窗停机判据适用轴")
    parser.add_argument("--stop-limit", type=float, help="10–1000 Hz 全窗速度 RMS 停机值，单位 mm/s，达到即触发")
    args = parser.parse_args()
    if args.mains_freq_hz is not None and not 40 <= args.mains_freq_hz <= 70:
        parser.error("供电工频须在 40–70 Hz 之间。")
    if args.engine == "3.6" and args.stop_mode != "unknown":
        parser.error("CLI 停机处置判断请使用当前引擎。")

    # P2: 自动自检并重建缺失的本地知识库；若传入自定义 Excel 知识库则先校验导入
    ensure_local_kbs(ROOT)
    if args.fault_kb_xlsx:
        nh, np_ = import_fault_kb_from_excel(args.fault_kb_xlsx)
        print(f"已从 Excel 导入故障假设知识库：{nh} 条机理 + {np_} 类设备画像")
    if args.maint_kb_xlsx:
        ne, nf = import_maintenance_kb_from_excel(args.maint_kb_xlsx)
        print(f"已从 Excel 导入维保建议知识库：{ne} 条维保规程 + {nf} 类族群指南")

    axis_sources = {"V": args.v, "A": args.a, "H": args.h}
    asset_meta = {}
    if args.rpm is not None:
        asset_meta["measured_rpm"] = args.rpm
    if args.blades is not None:
        asset_meta["blade_count"] = args.blades
    if args.engine in SIGNAL_ENGINES:
        asset_meta.update(stop_mode=args.stop_mode, stop_source=args.stop_source, stop_axis=args.stop_axis, stop_limit=args.stop_limit)
        asset_meta.update(asset_id=args.asset_id, axes_synchronous=args.axes_synchronous,
                          component_role=args.component_role, motor_poles=args.motor_poles,
                          bearing_bpfo_order=args.bearing_bpfo_order, vfd_output_hz=args.vfd_output_hz,
                          bearing_type=args.bearing_type)
        asset_meta.update(shaft_xy_file=args.shaft_xy,motor_drive=args.motor_drive)
        asset_meta.update(mains_freq_hz=args.mains_freq_hz, drive_type=args.drive_type)
        asset_meta.update(chain_rpm=args.chain_rpm, chain_teeth=args.chain_teeth, chain_links=args.chain_links,
                          chain_grinding=args.chain_stable, recip_baseline_confirmed=args.recip_baseline_confirmed)
        if args.observed_range:
            axis,lo,hi=args.observed_range
            try:
                lo,hi=float(lo),float(hi)
            except ValueError:
                parser.error("历史幅值需要输入有效数字")
            if axis not in "VAH" or len(axis)!=1 or not 0<lo<hi<float("inf"):
                parser.error("历史幅值需要单轴 V/A/H，且 0 < 低值 < 高值")
            asset_meta.update(observed_trend_axis=axis,observed_trough_mm_s=lo,observed_peak_mm_s=hi)
        conc = run_v40(args, axis_sources, asset_meta)
        print(f"V{args.engine} 诊断完成", conc.headline_conclusion)
        return
    pipe_res, conc = run_end_to_end_diagnosis_and_report(
        axis_sources=axis_sources,
        equipment_query=args.equipment,
        snapshot_source=args.trend,
        asset_id=args.asset_id,
        equipment_display_name=args.name,
        point_name=args.point,
        waveform_timestamp=args.waveform_ts,
        asset_metadata=asset_meta or None,
        font_dir=args.font_dir,
        output_figure_path=args.out_fig,
        output_markdown_path=args.out_md,
        output_json_path=args.out_json,
    )

    if args.out_docx:
        export_editable_word_report(
            pipe_res,
            axis_sources=axis_sources,
            output_docx_path=args.out_docx,
            snapshot_source=args.trend,
            asset_id=args.asset_id,
            equipment_display_name=args.name,
            point_name=args.point,
            overview_figure_path=args.out_fig,
        )

    print("核心诊断结论：", conc.headline_conclusion)
    print("输出诊断大图：", args.out_fig)
    if args.out_docx:
        print("输出可编辑Word：", args.out_docx)
    print("输出Markdown：", args.out_md)


if __name__ == "__main__":
    main()
