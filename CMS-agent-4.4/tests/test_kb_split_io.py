from io import BytesIO
from pathlib import Path
from shutil import copytree

import openpyxl
import pytest

from app.services.kb_manager import ASSETS, FAULTS, MAINT, KBManager
from kb_excel_io import export_fault_kb_to_excel, import_fault_kb_from_excel


@pytest.fixture
def kb(tmp_path):
    root = Path(__file__).resolve().parents[1]
    copytree(root / "data", tmp_path / "data", ignore=lambda path, names: [n for n in names if n.startswith(".") or n in {"kb_backups", "case_assets"}])
    return KBManager(tmp_path / "data", tmp_path / "design")


def excel_edit(blob, sheet, row, values):
    wb = openpyxl.load_workbook(BytesIO(blob))
    ws = wb[sheet.name]
    columns = {c.value: c.column for c in ws[1]}
    for field, value in values.items():
        ws.cell(row, columns[field], value)
    result = BytesIO()
    wb.save(result)
    return result.getvalue()


@pytest.mark.parametrize("kind,sheet,values", [
    ("equipment", ASSETS, {"asset_id": "DEMO-NEW", "asset_name": "一号试验泵", "template_id": 1}),
    ("fault", FAULTS, {"hypothesis_id": "HYP_TEST", "name_zh": "试验机理", "category": "测试", "excitation_and_path": "路径"}),
    ("maintenance", MAINT, {"maintenance_id": "MAINT_VFD_PWM_EM_HARMONIC", "hypothesis_id": "HYP_VFD_PWM_EM_HARMONIC",
                           "name_zh": "新版规程", "category": "测试", "urgency_primary": "班内复核"}),
])
def test_excel_validate_apply_rollback(kb, kind, sheet, values):
    before = kb.list(kind, sheet.collection, size=500)["items"]
    payload = excel_edit(kb.excel(kind, template=True), sheet, 2, values)
    checked = kb.import_excel(kind, payload)
    assert not checked["errors"]
    assert checked["added"] + checked["updated"] == 1
    assert kb.list(kind, sheet.collection, size=500)["items"] == before
    assert kb.import_excel(kind, payload, False, "wrong")["errors"]
    assert kb.import_excel(kind, payload, False, checked["token"])["applied"]
    rows = kb.list(kind, sheet.collection, size=500)["items"]
    assert any(all(row[k] == v for k, v in values.items()) for row in rows)
    kb.rollback(kind)
    assert kb.list(kind, sheet.collection, size=500)["items"] == before


def test_bad_keys_and_references(kb):
    payload = excel_edit(kb.excel("maintenance", True), MAINT, 2, {
        "maintenance_id": "MAINT_UNKNOWN", "hypothesis_id": "HYP_UNKNOWN", "name_zh": "未知机理", "category": "试验",
    })
    payload = excel_edit(payload, MAINT, 5, {"name_zh": "空主键"})
    checked = kb.import_excel("maintenance", payload)
    assert {(e["sheet"], e["row"]) for e in checked["errors"]} == {(MAINT.name, 2), (MAINT.name, 5)}


def test_legacy_mechanism_and_ledger(kb, tmp_path):
    old_dir = kb.data / "fault_hypothesis_kb"
    path = export_fault_kb_to_excel(tmp_path / "legacy.xlsx", old_dir)
    assert import_fault_kb_from_excel(path, old_dir) == (26, 122)
    assert kb.list("fault", size=50)["items"][0]["expected_signatures"]

    kb.design.mkdir()
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "现场实例能力"
    sheet.append(["设备编码", "设备名称", "设备模板", "模板编号", "测点指标",
                  "可用信息", "判读限制", "证据", "状态", "补充"])
    sheet.append(["DEMO-LEDGER-01", "合成台账水泵一", "中开泵", 1, "电机负载端-振动",
                  None, None, None, None, "合成测试"])
    sheet.append(["DEMO-LEDGER-02", "合成台账水泵二", "中开泵1", 1, "电机负载端-振动",
                  None, None, None, None, "合成测试"])
    workbook.save(kb.design / "工程台账与设备映射.xlsx")
    workbook.close()

    preview = kb.initialize_equipment(True)
    assert preview["added"] == 2 and not preview["errors"]
    assert kb.initialize_equipment(False)["added"] == 2
    assert kb.initialize_equipment(False)["added"] == 0
    assert kb.choices("DEMO-LEDGER-02")[0]["point_name"] == "电机负载端"
