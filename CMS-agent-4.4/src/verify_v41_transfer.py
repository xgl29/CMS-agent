"""将同一组三轴合成波形经正式诊断入口逐一送入设备模板，记录适用性和缺参降级。"""
import argparse
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from engine_versions import CURRENT_ENGINE
from fault_hypothesis_engine import FaultHypothesisKB,run_flexible_diagnosis_pipeline


def main(output, *, engine_version="4.2", word_dir=None):
    fs=8192
    t=np.arange(fs)/fs
    profiles=FaultHypothesisKB().profiles
    records=[]
    with TemporaryDirectory() as name:
        paths={}
        for i,axis in enumerate("VAH"):
            # 连续调幅载波，无轴承冲击。三轴幅相不同，输入无绝对时钟。
            envelope=1+.55*np.cos(2*np.pi*68*t)+.26*np.cos(2*np.pi*136*t)+.13*np.cos(2*np.pi*204*t)
            wave=(1+i*.25)*np.sin(2*np.pi*17*t+.4*i)+9*envelope*np.cos(2*np.pi*3200*t+i*.55)
            path=Path(name)/f"wave_8192Hz-{axis}.csv"
            np.savetxt(path,np.c_[t,wave],delimiter=",",fmt="%.9f",header="time_s,acc_m_s2",comments="")
            paths[axis]=path
        for profile in profiles:
            tid=profile["template_id"]
            rendered_case = word_dir is not None and engine_version == CURRENT_ENGINE
            out=run_flexible_diagnosis_pipeline(paths,tid,point_name="电机负载端",
                        asset_metadata={"component_role":"motor"}, include_v40_plot_series=rendered_case,
                        engine_version=engine_version)
            x=out["diagnostic_v40"]; ranked=out["fault_hypothesis_inference"]["ranked_hypotheses"]
            sections=x["detail_sections"]
            assert x["component_routing"]["template_id"]==tid and len(sections)>=8
            assert set(x["refined_metrics"])==set("VAH") and not x["kinematics"]["orbit"]
            assert x["bearing_geometry_check"]["bpfo_match"] is None
            first=next(iter(ranked),{}).get("hypothesis_id")
            assert first not in {"HYP_BEARING_OUTER_OR_EDM","HYP_BEARING_OUTER_RACE","HYP_BEARING_FLUTING_EDM"},(tid,first)
            if engine_version == "4.4":
                assert not any(any(term in h["hypothesis_id"] for term in ("LOOSENESS","BELT","RESONANCE","GEAR_MESH","MULTI_DRIVE","SCREW_ROTOR")) for h in ranked)
                assert out["visual_evidence_bundle"]["facts"] and out["observations"]
            if engine_version == CURRENT_ENGINE:
                assert ranked and [item["rank"] for item in ranked] == list(range(1, len(ranked)+1)), tid
            if word_dir is not None:
                check_word_export(out, tid, word_dir, render_charts=rendered_case)
            records.append([tid,profile["normalized_type"],profile["family"],"/".join(x["component_routing"]["scope_labels"]),len(sections),first or "无", "通过"])
    assert len(records)==len({r[0] for r in records})==122
    output.parent.mkdir(exist_ok=True,parents=True)
    with output.open("w",encoding="utf-8-sig",newline="") as file:
        writer=csv.writer(file);writer.writerow(["模板","设备","族群","部件范围","多域章节","纯调幅对照首候选","验收"]);writer.writerows(records)
    print(f"{len(records)} 类设备完成同一三轴波形端到端合成回归。")


def check_word_export(result, template, word_dir, *, render_charts=False):
    from docx import Document
    from zipfile import ZipFile
    from diagnosis_report_visualizer import build_concise_conclusion_report
    from export_editable_word_report import export_editable_word_report
    from font_theme import configure_cms_report_theme
    from report_features_v40 import render_v40_panels

    conclusion = build_concise_conclusion_report(result)
    plan = conclusion.maintenance_plan
    conclusion.edited_maintenance = {key: plan.get(field, []) for key, field in {
        "online": "consolidated_online_checks", "shutdown": "consolidated_scheduled_actions",
        "redlines": "anti_over_maintenance_redlines", "retest": "consolidated_retest",
    }.items()}
    panels = {}
    if render_charts:
        configure_cms_report_theme()
        directory = word_dir / "charts" / f"{template:03}"
        directory.mkdir(parents=True, exist_ok=True)
        selected = {"panel_H_orders", "panel_G_modulation", "panel_E_envelope"}
        panels = render_v40_panels(result["diagnostic_v40"], directory, lambda key: key in selected, pipeline=result)
        assert {"panel_H_orders", "panel_G_modulation"} <= panels.keys(), template
    path = export_editable_word_report(result, {}, word_dir / f"{template:03}.docx",
                                      prebuilt_conclusion=conclusion, panel_paths=panels)
    with ZipFile(path) as archive:
        assert archive.testzip() is None, template
    doc = Document(path)
    assert len(doc.tables) >= 3 and all(len(table.rows) >= 2 or len(table.columns) == 1 for table in doc.tables), template
    if render_charts:
        assert len(doc.inline_shapes) == len(panels), template
        candidates = next(table for table in doc.tables if table.rows[0].cells[0].text == "顺位")
        assert candidates.rows[1].cells[0].text == "#1", template


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--engine", choices=["4.2", "4.2.1", CURRENT_ENGINE, "4.4"], default="4.2")
    parser.add_argument("--word-dir", type=Path)
    args = parser.parse_args()
    main(args.output, engine_version=args.engine, word_dir=args.word_dir)
