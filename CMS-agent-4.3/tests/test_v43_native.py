from datetime import datetime, timedelta

from docx import Document
import numpy as np
import pytest

from core.physical_evidence_v43 import AXIAL_RULE, SIDEBAND_RULE
from diagnosis_report_visualizer import build_concise_conclusion_report
from envelope_v40_operator import _evaluate_band
from export_editable_word_report import export_editable_word_report, export_standalone_panel_charts
from fault_hypothesis_engine import run_flexible_diagnosis_pipeline
from snapshot_sentinel_operator import SnapshotPoint, evaluate_discrete_snapshots


@pytest.fixture(scope="module")
def axial_input(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("v43-axes")
    fs = 12_800
    t = np.arange(fs) / fs
    rng = np.random.default_rng(413)
    implied_shaft = 25.
    sources = {}
    for axis, peak in zip("AVH", (19., 7., 8.)):
        acc = peak / 1000 * 2 * np.pi * implied_shaft * np.sin(2 * np.pi * implied_shaft * t)
        if axis == "A":
            for multiple in (2, 3):
                harmonic = implied_shaft * multiple
                acc += .14 * peak / 1000 * 2 * np.pi * harmonic * np.sin(2 * np.pi * harmonic * t)
            for hz, amplitude in ((875, 1.5), (850, .5), (900, .5)):
                acc += amplitude * np.sin(2 * np.pi * hz * t)
        acc += rng.normal(0, .6, len(t))
        sources[axis] = tmp / f"axis-{axis}.csv"
        np.savetxt(sources[axis], np.c_[t, acc], fmt="%.9f", delimiter=",", header="time_s,acc_m_s2", comments="")
    return sources


def _snapshots():
    start = datetime.fromisoformat("2026-12-10T09:00:00+08:00")
    return [SnapshotPoint(timestamp=(start + timedelta(minutes=10*i)).isoformat(),
                          vel_a=.21 if i in (9, 25) else 12, vel_h=.12 if i in (9, 25) else 4,
                          vel_v=.13 if i in (9, 25) else 5, temp_c=30. if i < 38 else 36.,
                          hf_acc_a=30. if i == 22 else 6.1, inc_a=.05)
            for i in range(50)]


def test_v43_qualifies_run_and_temperature_independently():
    data = _snapshots()
    result = evaluate_discrete_snapshots(data, engine_version="4.3")
    assert result.intermittent["standby_valley_points"] == 2
    assert result.point_states[9] == result.point_states[25] == "standby_valley"
    assert result.point_states[38] == "thermal_transition"
    assert result.intermittent["observed_starts"] == 2
    assert result.intermittent["isolated_hf_spikes"][0]["timestamp"] == data[22].timestamp
    assert result.intermittent["isolated_hf_spikes"][0]["axis"] == "A"


@pytest.mark.parametrize("template", [2, 34, 84, 96])
def test_v43_candidate_ranking_and_harmonics(axial_input, template):
    out = run_flexible_diagnosis_pipeline(axial_input, template, point_name="电机负载端",
        engine_version="4.3", asset_metadata={"component_role": "motor"}, include_v40_plot_series=False)
    inference = out["fault_hypothesis_inference"]
    ranks = inference["ranked_hypotheses"]
    assert ranks[0]["tier"] == "PRIMARY_CANDIDATE" and AXIAL_RULE in ranks[0]["matched_rules"]
    assert [row["rank"] for row in ranks] == list(range(1, len(ranks) + 1))
    assert not any(row["category"] == "模板与数据治理" for row in ranks)
    facts = out["visual_evidence_bundle"]
    assert {row["order"] for row in facts["low_frequency"]["significant_harmonics"] if row["axis"] == "A"} == {2, 3}
    assert facts["midband"]["shaft_spaced_pair"]
    assert any(row["rule_id"] == SIDEBAND_RULE for row in out["diagnostic_v40"]["rule_hits"])
    plan = build_concise_conclusion_report(out).maintenance_plan
    assert any("端面跳动" in action for action in plan["consolidated_scheduled_actions"])
    assert any("工艺工位节拍" in action for action in plan["consolidated_online_checks"])


def test_v43_envelope_keeps_measured_third_harmonic_in_plot():
    fs = 16_000
    n = fs * 2
    t = np.arange(n) / fs
    fundamental = 340
    env = 1. + sum(scale * np.cos(2*np.pi*fundamental*i*t) for i, scale in enumerate((.52, .31, .19), 1))
    wave = 6 * env * np.sin(2*np.pi*4200*t)
    freq = np.fft.rfftfreq(n, 1 / fs)
    power = abs(np.fft.rfft(wave) / n)**2 * 2
    facts = _evaluate_band(wave, fs, (3000, 5500), freq, power, power.sum(), True, periodicity_gate=True)
    assert facts["candidate_impact_freq_hz"] == pytest.approx(fundamental, rel=.02)
    assert facts["frequency_limit_hz"] >= 3.2 * facts["candidate_impact_freq_hz"]
    third = next(row["frequency_hz"] for row in facts["harmonic_hits"] if row["order"] == 3)
    assert facts["plot"]["envelope_frequency_hz"][-1] > third > 600


def test_v43_word_has_full_width_grouped_panels_and_regular_actions(axial_input, tmp_path):
    trend = _snapshots()
    result = run_flexible_diagnosis_pipeline(
        axial_input, 84, snapshot_source=trend, engine_version="4.3", point_name="电机负载端",
        waveform_timestamp=trend[16].timestamp, asset_metadata={"component_role": "motor"})
    assert result["visual_evidence_bundle"]["envelope"]["periodicity_gate"] == "NO_PERIODIC_IMPACT"
    assert not result["visual_evidence_bundle"]["chart_3"]["rows"]
    conclusion = build_concise_conclusion_report(result)
    plan = conclusion.maintenance_plan
    conclusion.edited_maintenance = {"online": plan["consolidated_online_checks"],
                                     "shutdown": plan["consolidated_scheduled_actions"],
                                     "redlines": plan["anti_over_maintenance_redlines"]}
    panels = export_standalone_panel_charts(result, axial_input, trend, tmp_path / "charts", conclusion)
    path = export_editable_word_report(result, axial_input, tmp_path / "report.docx", snapshot_source=trend,
                                      prebuilt_conclusion=conclusion, panel_paths=panels)
    doc = Document(path)
    assert len(doc.inline_shapes) == 4 and len({shape.width for shape in doc.inline_shapes}) == 1
    assert any("抓拍与趋势峰值" in p.text for p in doc.paragraphs)
    trend_heading = next(p for p in doc.paragraphs if p.text.startswith("图 4"))
    assert trend_heading.paragraph_format.page_break_before and trend_heading.paragraph_format.keep_with_next
    maintenance = next(t for t in doc.tables if t.rows[0].cells[0].text == "维保阶段及措施")
    action = next(row.cells[0].paragraphs[0] for row in maintenance.rows if "端面跳动" in row.cells[0].text)
    assert action.runs[0].bold is False
