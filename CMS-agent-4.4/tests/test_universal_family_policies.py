import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from docx import Document

from app.services.kb_manager import KBManager
from diagnosis_report_visualizer import build_concise_conclusion_report
from export_editable_word_report import export_editable_word_report, export_standalone_panel_charts
from family_policy import BELT, DIRECT, GEAR, INCOMPLETE, MULTI, RECIP, resolve_family_policy
from fault_hypothesis_engine import FaultHypothesisKB, run_flexible_diagnosis_pipeline
from joint_evidence_engine import ReferenceLineMeta, assess_family_risk
from kinematics_v40_operator import detect_midband_sidebands, low_frequency_orders
from operating_decision import operating_decision
from signal_features_v40 import window_spectrum
from v40_equipment import component_context
from v40_reasoning import LOW_SECONDARY, MIDBAND_ROUTE, attach_reasoning, route_midband, trend_context
from workbench_report import report_sections


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "data/workbench_demo"
WET = ROOT / "extensions/wetmill"


def _policy(family, role="shaft", *, tags=(), bearing="unknown"):
    profile = {"family": family, "v40_component_scopes": list(tags)}
    return resolve_family_policy(profile, {"component_role": role, "bearing_type": bearing})


@pytest.mark.parametrize(("family", "role", "ratio", "ceiling"), [
    (DIRECT, "fluid", .25, 4.5), (GEAR, "gear", .12, 4.5), (BELT, "belt", .12, 4.5),
    (MULTI, "motor", .12, 4.5), (RECIP, "recip", .25, 10.), (INCOMPLETE, "motor", .25, 4.5),
])
def test_family_policy_matrix(family, role, ratio, ceiling):
    policy = _policy(family, role)
    assert policy.family == family
    assert policy.lf_secondary_peak_min_ratio == ratio
    assert policy.kurtosis_normal_ceiling == ceiling
    assert policy.vel_bands_mm_s == ((4.5, 7.1, 11.2) if role == "recip" else (2.8, 4.5, 7.1))


def test_policies_cover_all_builtin_templates_and_special_scopes():
    profiles = FaultHypothesisKB().profiles
    policies = [resolve_family_policy(profile, {}) for profile in profiles]
    assert len(policies) == 122
    assert {row.family for row in policies} == {DIRECT, GEAR, BELT, MULTI, RECIP, INCOMPLETE}
    low = _policy(GEAR, "drive_output", tags=("low_speed",))
    assert low.periodic_impact_gate and low.velocity_weight < 1 and low.kurtosis_normal_ceiling == 8.
    fluid = _policy(DIRECT, "bearing", bearing="fluid_film")
    assert "HYP_BEARING_OUTER_RACE" in fluid.blocked_hypotheses
    assert "HYP_BELT_SLIP_ECCENTRIC" in fluid.blocked_hypotheses


@pytest.mark.parametrize(("family", "weight"), [(DIRECT, 6), (GEAR, 22), (BELT, 22)])
def test_same_secondary_peak_is_screened_by_family(family, weight):
    fs = 4096
    t = np.arange(4 * fs) / fs
    primary, secondary = 18., 26.
    base = (primary * np.sin(2*np.pi*primary*t) + .15*secondary*np.sin(2*np.pi*secondary*t)) * (2*np.pi*2/1000)
    waves = {axis: factor * base for axis, factor in zip("VAH", (1., .7, .9))}
    rates = dict.fromkeys(waves, fs)
    spectra = {axis: window_spectrum(wave, fs) for axis, wave in waves.items()}
    low = low_frequency_orders(spectra, rates, waves, primary, expanded=True)
    assert low["nonsynchronous_peaks"][0]["ratio_to_1x"] == pytest.approx(.15, rel=.02)
    analysis = {"engine_version": "4.2", "low_frequency_orders": low, "kinematics": {"r6_phase_or_2x": False},
                "steady_segment_qualified": True, "stationarity": {"regime": "STATIONARY"},
                "joint_comparable": True, "midband_peaks": [], "evaluated_axes": list(waves), "blind_bearing": {}}
    attach_reasoning(analysis, {"family": family}, {"component_role": "drive_output"}, "", {}, [], None)
    rule = next(row for row in analysis["rule_hits"] if row["rule_id"] == LOW_SECONDARY)
    assert rule["priority_weights"]["HYP_EXTERNAL_TRANSMISSION"] == weight
    assert rule["triggered_metrics"]["observation_only"] == (weight == 6)


@pytest.mark.parametrize(("role", "tags", "candidate"), [
    ("motor", (), "HYP_VFD_PWM_EM_HARMONIC"), ("gear", ("gear",), "HYP_GEAR_MESH_MODULATION"),
    ("screw", ("screw",), "HYP_SCREW_ROTOR_MESH"), ("fluid", ("fluid",), "HYP_AERO_STALL_BPF"),
    ("bearing", ("bearing",), "HYP_BEARING_OUTER_OR_EDM"), ("recip", ("recip",), "HYP_RECIP_VALVE_IMPACT"),
])
def test_mid_high_peaks_enter_component_reasoning(role, tags, candidate):
    fs, shaft = 12800, 18.
    t = np.arange(4 * fs) / fs
    wave = ((1 + .35 * np.cos(2*np.pi*shaft*t)) * 2 * np.sin(2*np.pi*703.2*t)
            + 1.5 * np.sin(2*np.pi*2125*t))
    peaks = detect_midband_sidebands({"V": window_spectrum(wave, fs)}, {"V": wave}, {"V": fs},
                                     shaft, expanded=True)
    profile = {"family": DIRECT, "v40_component_scopes": list(tags)}
    asset = {"component_role": role, "recip_baseline_confirmed": True}
    ctx = component_context(profile, asset)
    policy = resolve_family_policy(profile, asset, ctx)
    analysis = {"midband_peaks": peaks, "blind_bearing": {"has_periodic_impact": True}}
    rule = route_midband(analysis, ctx, policy, asset)[0]
    assert rule["rule_id"] == MIDBAND_ROUTE and rule["candidate_hypothesis_ids"] == [candidate]
    assert "703.2 Hz" in rule["evidence_summary"] and "2125.0 Hz" in rule["evidence_summary"]
    carrier = next(row for row in rule["triggered_metrics"]["peaks"] if abs(row["frequency_hz"] - 703.2) < .3)
    assert [row["offset_hz"] for row in carrier["sidebands"]] == pytest.approx([-18., 18.], abs=.3)
    if role == "recip":
        assert not route_midband(analysis, ctx, policy, {})[0]["candidate_hypothesis_ids"]


def test_trend_ratio_reports_period_and_recommends_high_state_collection():
    pattern = (1., 1.2, 1.8, 3.3, 3.6, 2.4, 1.2, 1.)
    start = datetime.fromisoformat("2026-10-10T00:00:00+08:00")
    points = [SimpleNamespace(timestamp=(start + timedelta(minutes=10*i)).isoformat(), vel_v=pattern[i % len(pattern)],
                              vel_a=None, vel_h=None) for i in range(56)]
    row, = trend_context(points, {"V": 1.7}, None, {}, expanded=True)
    assert row["p90_p10_ratio"] >= 2. and row["trend_max_to_wave_rms"] >= 1.8
    assert row["period_min"] == 80
    assert "高值段补采" in row["message"]


def test_uncalibrated_default_and_reciprocating_process_impulses_do_not_prepare_stop():
    for policy, value, kurtosis in ((_policy(DIRECT), 8., 4.), (_policy(RECIP, "recip"), 8., 7.)):
        analysis = {"steady_segment_qualified": True, "refined_metrics": {
            "V": {"velocity_rms_10_1000_mm_s": value, "kurtosis": kurtosis}}}
        risk = assess_family_risk(policy.to_dict(), ReferenceLineMeta(), analysis, {}, value, 0., False)
        decision = operating_decision({"joint_trend_spectrum_evidence": {"risk_assessment": risk},
                                       "triaxial_bundle_audit": {"axis_audits": {"V": {"status": "PASS"}}}})
        assert risk["risk_tier"] == "中度关注" and decision["code"] == "PRIORITY_RECHECK"
        assert "做好停机准备" not in decision["action"]
        if policy.family == RECIP:
            assert "HYP_UNBALANCE_1X" in policy.blocked_hypotheses


def test_fluid_film_rejects_rolling_geometry_on_real_pipeline():
    waveforms = {axis: DEMO / f"demo_hotfan_26641Hz-{axis}.csv" for axis in "VAH"}
    result = run_flexible_diagnosis_pipeline(
        waveforms, 72, engine_version="4.2", include_v40_plot_series=False,
        asset_metadata={"component_role": "bearing", "bearing_type": "fluid_film", "bearing_bpfo_order": 4., "measured_rpm": 1080},
    )
    assert result["diagnostic_v40"]["bearing_geometry_check"]["bpfo_order"] is None
    assert result["diagnostic_v40"]["bearing_geometry_check"]["bpfo_match"] is None
    assert not any(row["hypothesis_id"].startswith("HYP_BEARING_")
                   for row in result["fault_hypothesis_inference"]["ranked_hypotheses"])


@pytest.mark.parametrize(("equipment_file", "template"), [
    (WET / "导入表/02_设备库_第123类.xlsx", 123), (WET / "升级选项/02_设备库_沿用10101.xlsx", 10101),
])
def test_wetmill_knowledge_import_and_positive_negative_controls(tmp_path, equipment_file, template):
    data = tmp_path / "data"
    shutil.copytree(ROOT / "data", data)
    manager = KBManager(data)
    for kind, file in (("fault", WET / "导入表/01_诊断知识库.xlsx"), ("equipment", equipment_file),
                       ("maintenance", WET / "导入表/03_维保建议库.xlsx")):
        content = file.read_bytes()
        preview = manager.import_excel(kind, content)
        assert not preview["errors"], preview["errors"]
        assert manager.import_excel(kind, content, False, preview["token"])["applied"]
    assert manager.choices("WM101-G01")[0]["template_id"] == template
    asset = {"component_role": "gear", "chain_rpm": 120., "chain_teeth": 12, "chain_links": 96, "chain_grinding": True}
    for letter, expected in (("A", True), ("B", False)):
        result = run_flexible_diagnosis_pipeline(
            {"V": next((WET / "合成验收").glob(f"{letter}_*.csv"))}, template,
            asset_metadata=asset, point_name="减速机顶部靠输出侧", engine_version="4.2",
            kb_dir=data / "fault_hypothesis_kb", include_v40_plot_series=False,
        )
        chain = result["diagnostic_v40"]["chain_evidence"]
        assert chain["target_hz"] == 24. and chain["chain_loop_hz"] == .25
        assert (chain["status"] == "MATCHED") is expected, chain
        hyps = [row["hypothesis_id"] for row in result["fault_hypothesis_inference"]["ranked_hypotheses"]]
        assert ("HYP_WETMILL_CHAIN_WEAR" in hyps) is expected
        assert result["operating_decision"]["code"] not in {"STOP", "HOLD_STOP", "URGENT_REVIEW"}


def test_hotfan_regression_and_report_modes(tmp_path):
    waveforms = {axis: DEMO / f"demo_hotfan_26641Hz-{axis}.csv" for axis in "VAH"}
    trend = DEMO / "演示_热风机温振趋势.xlsx"
    result = run_flexible_diagnosis_pipeline(
        waveforms, 72, snapshot_source=trend, engine_version="4.2", point_name="电机负载端",
        asset_metadata={"component_role": "motor", "axes_synchronous": True},
    )
    diag = result["diagnostic_v40"]
    assert diag["low_frequency_orders"]["one_x_energy_share"] >= .70
    ids = diag["ranking_channels"]["selected"]
    assert len(ids) <= 4 and "HYP_UNBALANCE_1X" in ids[:2]
    assert "HYP_BELT_SLIP_ECCENTRIC" not in ids or ids.index("HYP_UNBALANCE_1X") < ids.index("HYP_BELT_SLIP_ECCENTRIC")
    rules = [row for row in diag["rule_hits"] if row["rule_id"] == MIDBAND_ROUTE]
    assert any("658.4 Hz" in row["evidence_summary"] for row in rules)
    assert result["operating_decision"]["code"] != "URGENT_REVIEW"
    conclusion = build_concise_conclusion_report(result, equipment_display_name="热风机合成验收", point_name="电机负载端")
    plan = conclusion.maintenance_plan
    keys = {"online": "consolidated_online_checks", "shutdown": "consolidated_scheduled_actions",
            "redlines": "anti_over_maintenance_redlines", "retest": "consolidated_retest"}
    conclusion.edited_maintenance = {key: plan.get(field, []) for key, field in keys.items()}
    assert len(conclusion.edited_maintenance["online"]) <= 6 and len(conclusion.edited_maintenance["shutdown"]) <= 6
    sections = report_sections(conclusion, result)
    measures = next(section for section in sections if section[0] == "分级维保建议")
    assert len(measures[3]) <= 16
    panels = export_standalone_panel_charts(result, waveforms, trend, tmp_path / "p", conclusion)
    docx_counts = []
    for mode in ("executive", "full_audit"):
        filename = export_editable_word_report(result, waveforms, tmp_path / f"{mode}.docx",
                                               prebuilt_conclusion=conclusion, panel_paths=panels, report_mode=mode)
        doc = Document(filename)
        contents = "\n".join([p.text for p in doc.paragraphs] +
                             [cell.text for table in doc.tables for row in table.rows for cell in row.cells])
        assert not re.search(r"\.py\b|\bvel_a\b|算子\s*0?5", contents)
        docx_counts.append(len(doc.inline_shapes))
        if mode == "executive":
            assert 4 <= docx_counts[-1] <= 5
            assert sum(p.paragraph_format.page_break_before is True for p in doc.paragraphs) <= 7
    assert docx_counts[1] > docx_counts[0]
