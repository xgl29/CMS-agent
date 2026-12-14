from pathlib import Path

import pytest
from docx import Document
from PIL import Image

from diagnosis_report_visualizer import build_concise_conclusion_report, render_diagnosis_summary_figure
from export_editable_word_report import export_editable_word_report, export_standalone_panel_charts
from fault_hypothesis_engine import run_flexible_diagnosis_pipeline
from test_v36_regression import _build_synthetic_xd010105_1127
from workbench_report import report_sections


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    return _build_synthetic_xd010105_1127(tmp_path_factory.mktemp("synthetic"))


@pytest.mark.parametrize("channels,trend,mode", [
    ("VAH", True, "FULL_TRIAXIAL"),
    ("VA", True, "PARTIAL_WAVEFORM"),
    ("H", False, "WAVEFORM_ONLY"),
    ("", True, "TREND_ONLY"),
])
def test_modes_and_confirmed_outputs(tmp_path, demo, monkeypatch, channels, trend, mode):
    axis = {key: demo["axis_sources"][key] for key in channels}
    snapshots = demo["snapshots"] if trend else None
    result = run_flexible_diagnosis_pipeline(axis, 1, snapshot_source=snapshots, waveform_timestamp=demo["wave_ts"])
    assert result["input_mode"] == mode
    assert result["available_channels"] == {"trend": trend, **{a: a in channels for a in "VAH"}}
    if len(channels) < 3 and channels:
        assert result["triaxial_bundle_audit"]["direction_ratio_a"] is None
        assert not any(hit["rule_id"].startswith("R6") for hit in result["multiband_joint_rules"]["rule_hits"])
    if mode == "TREND_ONLY":
        assert "multiband_joint_rules" not in result
        assert result["fault_hypothesis_inference"]["ranked_hypotheses"]
    conclusion = build_concise_conclusion_report(result)
    conclusion.headline_conclusion = "人工确认结论"
    conclusion.edited_maintenance = {"online": ["人工复核动作"]}
    conclusion.review = {"reviewer": "张工", "status": "amended", "notes": "复核签注"}
    panels = export_standalone_panel_charts(result, axis, snapshots, tmp_path / "panels", conclusion)
    assert ("panel_A" in panels) is trend
    assert ("panel_B" in panels) is bool(channels)
    options = {key: {"included": True, "title": "人工标题", "note": "人工批注"} for key in panels}
    if "panel_C2" in panels:
        options["panel_C2"] = {"included": False, "title": "隐藏图表"}
    summary = tmp_path / "overview.png"
    drawn = []
    from matplotlib.figure import Figure
    render_text = Figure.text

    def track(fig, x, y, text, *args, **kwargs):
        drawn.append(text)
        return render_text(fig, x, y, text, *args, **kwargs)

    monkeypatch.setattr(Figure, "text", track)
    render_diagnosis_summary_figure(result, axis, snapshots, summary, prebuilt_conclusion=conclusion,
                                    chart_options=options, panel_paths=panels, report_mode="full_audit")
    word = export_editable_word_report(result, axis, tmp_path / "report.docx", snapshot_source=snapshots,
                                       prebuilt_conclusion=conclusion, chart_options=options, panel_paths=panels,
                                       report_mode="full_audit")
    doc = Document(word)
    paragraphs = "\n".join([p.text for p in doc.paragraphs] + [c.text for table in doc.tables for row in table.rows for c in row.cells])
    image_text = "\n".join(drawn)
    for expected in ["人工确认结论", "人工复核动作", "复核签注", "人工标题", "人工批注"]:
        assert expected in paragraphs and expected in image_text
    assert "隐藏图表" not in paragraphs + image_text
    assert len(doc.inline_shapes) == sum(o["included"] for o in options.values())
    for output in [summary, *map(Path, conclusion.continuation_chart_paths)]:
        with Image.open(output) as image:
            image.verify()
