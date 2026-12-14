from copy import deepcopy
from pathlib import Path
from shutil import copytree, ignore_patterns

import pytest

from app.services.kb_manager import KBManager
from fault_hypothesis_engine import FaultHypothesisKB, run_flexible_diagnosis_pipeline
from maintenance_kb_engine import MaintenanceKB, action_key
from test_v40_regression import demo_paths, verify_profiles
from v40_equipment import BASE_BEARING, VERIFIED_OUTER, VFD
from v40_reasoning import attach_reasoning


@pytest.fixture(scope="module")
def demo():
    # This fixture asserts the historical 4.2 maintenance contract, including its original online ordering.
    return run_flexible_diagnosis_pipeline(demo_paths(), 72, engine_version="4.2", point_name="电机负载端",
        include_v40_plot_series=False, asset_metadata={"axes_synchronous": True, "motor_drive": "vfd",
                         "observed_trend_axis": "A", "observed_trough_mm_s": 1.5, "observed_peak_mm_s": 11.5})


def test_supported_rules_and_phase_gate(demo):
    d = demo["diagnostic_v40"]
    assert d["stationarity"]["regime"] == "SPEED_RAMP_DETECTED"
    assert d["kinematics"]["phase_hv_deg"] < -150
    assert {rule["rule_id"] for rule in d["rule_hits"]} >= {
        "R6_MISALIGNMENT_PHASE_OR_2X", "R8_CROSSBAND_HARMONIC_MODULATION",
        "R9_DEVELOPED_ENVELOPE_PERIODICITY", "R9_4POLE_2FL_COMPETITION",
    }
    unsynchronized = run_flexible_diagnosis_pipeline(demo_paths(), 72, point_name="电机负载端",
                                                   include_v40_plot_series=False)
    assert unsynchronized["diagnostic_v40"]["kinematics"]["phase_hv_deg"] is None
    assert unsynchronized["diagnostic_v40"]["kinematics"]["orbit"] == {}

def test_all_122_scope_routing(demo):
    assert verify_profiles() == {"profiles": 122, "families": 6, "mechanisms": 26, "maintenance_entries": 26}
    kb = FaultHypothesisKB()
    for profile in kb.profiles:
        sample = attach_reasoning(deepcopy(demo["diagnostic_v40"]), profile, {"component_role": "motor"}, "电机侧", {}, [], {})
        assert sample["component_routing"]["template_id"] == profile["template_id"]
        assert sample["competing_pairs"]
        gear_scope = attach_reasoning(deepcopy(sample), profile, {"bearing_type": "fluid_film", "component_role": "structure"},
                                      "固定结构", {}, [], {})
        assert not gear_scope["competing_pairs"]
        assert all(BASE_BEARING not in r["candidate_hypothesis_ids"] for r in gear_scope["rule_hits"])
    examples = {5: "gear", 12: "belt", 13: "multi", 17: "low_speed", 20: "recip", 24: "magnetic", 96: "screw"}
    for tid, scope in examples.items():
        profile, _ = kb.lookup_equipment(tid)
        assert scope in profile["v40_component_scopes"]


def test_known_poles_and_bearing_priors(demo):
    profile, _ = FaultHypothesisKB().lookup_equipment(72)
    value = deepcopy(demo["diagnostic_v40"])
    freq = value["low_frequency_orders"]["shaft_frequency_hz"]
    order = value["blind_bearing"]["candidate_impact_freq_hz"] / freq
    value["low_frequency_orders"]["shaft_source"] = "MEASURED_RPM"
    result = attach_reasoning(value, profile, {"component_role": "motor", "motor_poles": 2, "bearing_bpfo_order": order},
                              "电机负载端", {}, [], {})
    check = result["bearing_geometry_check"]
    assert check["electrical_branch"] == "EXCLUDED_BY_MOTOR_POLES" and check["bpfo_match"] is True
    targets = {h for rule in result["rule_hits"] for h in rule["candidate_hypothesis_ids"]}
    assert VERIFIED_OUTER in targets and VFD not in targets
    bad = attach_reasoning(deepcopy(result), profile, {"component_role": "motor", "bearing_bpfo_order": order * 1.10},
                           "电机负载端", {}, [], {})
    assert bad["bearing_geometry_check"]["bpfo_match"] is False
    assert all(VERIFIED_OUTER not in r["candidate_hypothesis_ids"] for r in bad["rule_hits"])


def test_decisive_maintenance_actions(demo):
    plan = MaintenanceKB().generate_maintenance_plan(demo["fault_hypothesis_inference"], return_detail=True,
                                                     v40_analysis=demo["diagnostic_v40"])
    assert "断电滑行试验" in plan["consolidated_online_checks"][0]
    assert plan["decisive_test_cards"][0]["action_key"] == "verify_bpfo_vs_electric_2fl"
    assert {action_key(a) for a in plan["consolidated_online_checks"]}.isdisjoint(
        action_key(a) for a in plan["consolidated_scheduled_actions"])
    assert plan["consolidated_retest"]


def test_upgrade_v36_preserves_original_records(tmp_path):
    import json
    from build_v40_kbs import CATALOG, MAINTENANCE, PROFILES, MECHANISMS
    root = Path(__file__).resolve().parents[1]
    copytree(root / "data", tmp_path / "data", ignore=ignore_patterns(".*", "kb_backups", "case_assets"))
    data = tmp_path / "data"
    for filename, key in ((CATALOG, "hypotheses"), (MAINTENANCE, "entries"), (PROFILES, "profiles")):
        path = data / filename
        saved = json.loads(path.read_text(encoding="utf-8"))
        saved.pop("evidence_version")
        saved[key] = [row for row in saved[key] if row.get("hypothesis_id") not in MECHANISMS]
        if filename == PROFILES:
            saved[key][0]["aliases"].append("用户台账别名")
            for row in saved[key]:
                row["applicable_hypothesis_ids"] = [h for h in row["applicable_hypothesis_ids"] if h not in MECHANISMS]
                for field in [field for field in row if field.startswith("v40_")]:
                    row.pop(field)
        path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    mgr = KBManager(data)
    assert "用户台账别名" in mgr.list("equipment", size=500)["items"][0]["aliases"]
    assert mgr.list("fault", size=500)["total"] == 26
    assert list((data / "kb_backups/migration").glob("*.json"))
    for kind in ("equipment", "fault", "maintenance"):
        check = mgr.import_excel(kind, mgr.excel(kind))
        assert not check["errors"] and check["updated"] == 0
