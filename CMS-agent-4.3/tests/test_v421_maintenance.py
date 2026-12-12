import json

import openpyxl
import pytest

from app.services.kb_manager import MAINT, normalized
from kb_excel_io import export_maintenance_kb_to_excel, import_maintenance_kb_from_excel
from maintenance_kb_engine import (
    COASTDOWN_ACTION,
    DRIVE_CHECK,
    ONLINE_NON_CONTACT,
    SHUTDOWN_LOTO_NOTICE,
    SHUTDOWN_LOTO_ONLY,
    MaintenanceKB,
    action_key,
    safe_online_actions,
    safe_shutdown_actions,
)
from v40_equipment import component_context


BELT = "HYP_BELT_SLIP_ECCENTRIC"
GEAR = "HYP_GEAR_MESH_MODULATION"
BEARING = "HYP_BEARING_SPALLING_ASYNC"


def candidate(hypothesis_id, *, score=35, tier="PRIMARY_CANDIDATE", weak=False):
    return {
        "hypothesis_id": hypothesis_id,
        "name_zh": "待复核机理",
        "tier": tier,
        "rank": 1,
        "matched_rules": ["R2_DUAL_LF_NON_INTEGER_PEAKS"],
        "mechanism_record": {
            "v40_ranking": {
                "evidence_score": score, "channel": "low_frequency", "observation_only": weak,
                "counter_penalty": 0, "first_candidate_blocked": False,
            },
        },
    }


def plan(*candidates, drive="unknown", envelope=None, pairs=None):
    return MaintenanceKB().generate_maintenance_plan(
        {"ranked_hypotheses": candidates},
        engine_version="4.2.1",
        return_detail=True,
        v40_analysis={
            "component_routing": {"drive_type": drive},
            "visual_evidence_bundle": {"envelope": envelope or {}},
            "competing_pairs": pairs or [],
        },
    )


def test_known_drive_and_strong_candidate_required_for_maintenance():
    unknown = plan(candidate(BELT), candidate(GEAR))
    weak_belt = plan(candidate(BELT, score=6, tier="WATCH_ITEM", weak=True), drive="belt")
    for gated in (unknown, weak_belt):
        assert gated["consolidated_online_checks"] == [DRIVE_CHECK]
        assert gated["consolidated_scheduled_actions"] == []
        assert gated["consolidated_spare_parts_and_tools"] == []
    assert plan(candidate(BELT), drive="direct")["consolidated_scheduled_actions"] == []

    maint = plan(candidate(BELT, tier="SECONDARY_CANDIDATE"), drive="belt")
    assert any("张力计" in action for action in maint["consolidated_scheduled_actions"])
    assert not any(term in " ".join(maint["consolidated_online_checks"]) for term in ("张力计", "对中仪", "槽底"))
    assert maint["shutdown_loto_notice"] == SHUTDOWN_LOTO_NOTICE
    assert all(record["execution_safety_mode"] == SHUTDOWN_LOTO_ONLY
               for record in maint["maintenance_actions"] if record["stage"] == "shutdown")
    assert {action_key(action) for action in maint["consolidated_online_checks"]}.isdisjoint(
        action_key(action) for action in maint["consolidated_scheduled_actions"]
    )


def test_unconfirmed_profile_scope_does_not_establish_drive_type():
    ambiguous = {"normalized_type": "旋转机组", "sub_domain_tags": ["belt_slip_drive"]}
    assert component_context(ambiguous, {}, "皮带机侧")["drive_type"] == "unknown"
    assert component_context({**ambiguous, "drive_type": "belt"}, {})["drive_type"] == "belt"
    assert component_context({**ambiguous, "drive_type": "belt"}, {"drive_type": "unknown"})["drive_type"] == "unknown"
    assert component_context({"normalized_type": "离心机（皮带）"}, {})["drive_type"] == "belt"
    assert component_context({"normalized_type": "皮带传动减速机"}, {})["drive_type"] == "unknown"


def test_online_action_filter_checks_authored_text_and_structured_safety_mode():
    safe = "查阅监控系统已有转速与温度记录。"
    blocked = [
        "核查温度记录并拆罩检查皮带槽底。",
        "核对轴承座温度并立即运行中补脂。",
        "读取 DCS 温度并使用接触式传感器测量底座。",
        {"text": "读取既有振动记录。", "execution_safety_mode": SHUTDOWN_LOTO_ONLY},
        {"text": "核查台账后用张力计测皮带张力。", "execution_safety_mode": ONLINE_NON_CONTACT},
        {"text": "安全方式待核实。", "execution_safety_mode": "unknown"},
    ]
    assert safe_online_actions([safe, *blocked, safe + " "]) == [safe]
    assert safe_online_actions([safe], shutdown_actions=[safe]) == []
    assert safe_shutdown_actions(["运行中拆罩并补脂", "隔离后检查皮带"]) == ["隔离后检查皮带"]


def test_coastdown_is_authorized_shutdown_screening_and_kurtosis_redlines_are_dynamic():
    ambiguous = plan(candidate(BEARING), envelope={
        "selected_axis": "A", "band_kurtosis": 2.508, "full_window_kurtosis": 2.646,
        "highest_local_kurtosis": {"axis": "V", "band_hz": [4500, 7000], "kurtosis": 10.01},
        "electrical_competition": {"active": True},
        "dynamic_redline": "HIGH_LOCAL_KURTOSIS_WITH_COMPETITION",
    }, pairs=[{"pair_id": "BPFO_VS_4POLE_2FL"}, {"pair_id": "ELECTRIC_2FL_VS_BEARING"}])
    assert ambiguous["consolidated_scheduled_actions"] == [COASTDOWN_ACTION]
    assert len(ambiguous["decisive_test_cards"]) == 1
    card = ambiguous["decisive_test_cards"][0]
    assert "支持" in card["electrical_expected"] and "支持" in card["mechanical_expected"]
    assert "确诊" not in repr(card)
    assert not any("断电滑行" in a for a in ambiguous["consolidated_online_checks"])
    assert "严禁" in ambiguous["anti_over_maintenance_redlines"][0]
    assert "V 轴 4.5–7 kHz 带内峭度 10.01" in ambiguous["anti_over_maintenance_redlines"][0]
    assert not any("小于 2.5" in a for a in ambiguous["anti_over_maintenance_redlines"])

    low = plan(envelope={"band_kurtosis": 2.4, "full_window_kurtosis": 2.49})
    assert len(low["anti_over_maintenance_redlines"]) == 1
    assert "均小于 2.5" in low["anti_over_maintenance_redlines"][0]
    for missing in (plan(envelope={"band_kurtosis": 2.4}), plan(envelope={"band_kurtosis": 7.3})):
        assert not missing["anti_over_maintenance_redlines"]


def test_builtin_action_metadata_covers_every_legacy_list_item():
    kb = MaintenanceKB()
    assert kb.total_entries == 26
    for row in kb.entries_by_hyp.values():
        records = row["maintenance_actions"]
        online = [record["text"] for record in records if record["execution_safety_mode"] == ONLINE_NON_CONTACT]
        shutdown = [record["text"] for record in records if record["execution_safety_mode"] == SHUTDOWN_LOTO_ONLY]
        assert online == row["online_inspection_actions"] == safe_online_actions(online)
        assert shutdown == row["scheduled_maintenance_actions"]
        assert {action_key(action) for action in online}.isdisjoint(action_key(action) for action in shutdown)


@pytest.mark.parametrize("with_metadata", [False, True])
def test_legacy_and_annotated_workbook_round_trip(tmp_path, with_metadata):
    safe = "读取已有温度监测记录。"
    unsafe = "核对温度记录并拆开护罩。"
    record = {
        "maintenance_id": "MAINT_TEST", "hypothesis_id": BELT, "name_zh": "测试",
        "category": "测试", "online_inspection_actions": f"{safe}\n{unsafe}",
        "scheduled_maintenance_actions": "隔离后检查皮带。",
    }
    if with_metadata:
        record["maintenance_actions"] = json.dumps([
            {"text": safe, "execution_safety_mode": SHUTDOWN_LOTO_ONLY},
        ], ensure_ascii=False)
    workbook = openpyxl.Workbook()
    entries = workbook.active
    entries.title = "维保规程条目"
    entries.append(list(record))
    entries.append(list(record.values()))
    workbook.create_sheet("设备族群维保指南").append(["family", "key_focus_points"])
    imported = tmp_path / "input.xlsx"
    workbook.save(imported)
    kb_store = tmp_path / "catalog"
    assert import_maintenance_kb_from_excel(imported, kb_store) == (1, 0)
    row = MaintenanceKB(kb_store).lookup_by_hypothesis(BELT)
    assert row["online_inspection_actions"] == [safe, unsafe]
    assert row["maintenance_actions"][0]["execution_safety_mode"] == (
        SHUTDOWN_LOTO_ONLY if with_metadata else ONLINE_NON_CONTACT
    )
    assert row["maintenance_actions"][1]["execution_safety_mode"] == SHUTDOWN_LOTO_ONLY
    original = normalized(MAINT, record)
    assert original["maintenance_actions"] == row["maintenance_actions"]

    exported = export_maintenance_kb_to_excel(tmp_path / "roundtrip.xlsx", kb_store)
    second_store = tmp_path / "roundtrip"
    import_maintenance_kb_from_excel(exported, second_store)
    assert MaintenanceKB(second_store).lookup_by_hypothesis(BELT) == row
