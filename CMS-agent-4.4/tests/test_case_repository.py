from io import BytesIO
import json
from zipfile import ZipFile

import openpyxl

from app.services.case_repository import CaseRepository


def test_archive_query_update_and_exports(tmp_path):
    raw = tmp_path / "input"
    raw.mkdir()
    (raw / "trend.xlsx").write_bytes(b"sample")
    output = tmp_path / "confirmed"
    output.mkdir()
    (output / "panels").mkdir()
    (output / "panels" / "panel_A.png").write_bytes(b"sample")
    for filename in ("diagnosis_summary.png", "diagnosis_summary_p2.png", "diagnosis_report.docx"):
        (output / filename).write_bytes(b"sample")
    initial = {"headline_conclusion": "初判", "asset_id": "P-001", "equipment_name": "一号试验水泵", "point_name": "泵端",
               "candidates": [{"hypothesis_id": "HYP_MISALIGNMENT", "hypothesis_name_zh": "不对中"}],
               "review": {"reviewer": "张工", "status": "amended"}}
    confirmed = {**initial, "headline_conclusion": "人工定稿"}
    source = {"algorithm_draft": initial, "confirmed_report": confirmed, "revision": 1, "session_id": "s1",
              "metadata": {"template_id": 1, "input_mode": "TREND_ONLY", "severity": "中度关注"},
              "confirmed_at": "2026-12-02T18:00:00+08:00", "raw_inputs": raw, "output": output}
    repo = CaseRepository(tmp_path / "cases")
    record = repo.archive(source, "水泵案例", "", ["热态"])
    cid = record["case_id"]
    assert repo.archive(source, "重复归档", "")["case_id"] == cid
    found = repo.search({"asset_id": "P-001", "q": "水泵", "input_mode": "TREND_ONLY", "from_date": "2026-12-02"})
    assert found["total"] == 1
    assert repo.search({"asset_id": "invalid"})["total"] == 0
    detail = repo.detail(cid)
    assert detail["edit_diff"] == [{"path": ["headline_conclusion"], "before": "初判", "after": "人工定稿", "op": "修改"}]
    assert len(detail["images"]) == 2 and detail["raw_inputs"][0]["name"] == "trend.xlsx"
    repo.update(cid, {"is_classic": True, "tags": ["已复核"]})
    assert repo.search({"is_classic": True})["stats"] == {"total": 1, "classic": 1, "equipment_types": 1}
    excel, _ = repo.export([cid], "xlsx")
    assert openpyxl.load_workbook(BytesIO(excel)).active["B2"].value == "水泵案例"
    bundle, _ = repo.export([cid], "zip")
    with ZipFile(BytesIO(bundle)) as archive:
        assert {"raw_inputs/trend.xlsx", "algorithm_draft.json", "confirmed_report.json", "edit_diff.json",
                "diagnosis_summary.png", "diagnosis_report.docx", "panels/panel_A.png"} <= set(archive.namelist())
    dataset, _ = repo.export([cid], "jsonl")
    assert json.loads(dataset)["confirmed_report"] == confirmed
    reopened = CaseRepository(tmp_path / "cases")
    assert reopened.detail(cid)["item"]["is_classic"]
    reopened.delete(cid)
    assert reopened.search({})["total"] == 0
