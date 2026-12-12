from io import BytesIO
import json
from pathlib import Path
from shutil import copytree, ignore_patterns

from docx import Document
from fastapi.testclient import TestClient
import pytest

from app.main import create_app
from app.services.diagnosis_service import DEMO_NAMES


@pytest.fixture(scope="module")
def demo_files():
    root = Path(__file__).resolve().parents[1]
    return {key: (name, (root / "data" / "workbench_demo" / name).read_bytes()) for key, name in DEMO_NAMES.items()}


@pytest.fixture
def client(tmp_path):
    root = Path(__file__).resolve().parents[1]
    copytree(root / "data", tmp_path / "data", ignore=ignore_patterns(".*", "kb_backups", "case_assets"))
    app = create_app(data=tmp_path / "data", sessions=tmp_path / "reports" / "sessions", design=root / "design")
    with TestClient(app, base_url="http://127.0.0.1") as checked:
        yield checked


def test_precheck_duplicate_device_and_local_origin(client, demo_files):
    files = {a: demo_files["V"] for a in "VA"}
    check = client.post("/api/diagnosis/precheck", files=files).json()
    assert check["duplicate_channels_detected"] and check["duplicate_pairs"] == ["V-A"]
    assert check["channels"]["V"]["preview"]
    resp = client.post("/api/kb/equipment/initialize", headers={"Origin": "https://example.net"})
    assert resp.status_code == 403
    assert client.get("/").status_code == 200
    assert "fonts.googleapis" not in client.get("/").text


@pytest.mark.parametrize("channels,mode", [
    ("trend V A H", "FULL_TRIAXIAL"), ("trend A", "PARTIAL_WAVEFORM"),
    ("H", "WAVEFORM_ONLY"), ("trend", "TREND_ONLY"),
])
def test_analyze_edit_finalize_archive(client, demo_files, channels, mode):
    files = {key: demo_files[key] for key in channels.split()}
    params = {"template_id": 1, "asset_id": "DEMO-PUMP-01", "equipment_name": "合成测试水泵",
              "waveform_timestamp": "2026-11-27T15:49:28"}
    response = client.post("/api/diagnosis/analyze", files=files, data={"params": json.dumps(params)})
    assert response.status_code == 200, response.text
    result = response.json()
    assert mode == result["input_mode"]
    sid = result["session_id"]
    assert client.get(f"/api/diagnosis/{sid}/files/final/0/diagnosis_report.docx").status_code == 404
    assert client.get("/api/diagnosis/sessions").json()[0]["session_id"] == sid
    draft = result["draft"]
    draft["headline_conclusion"] = "现场人员修订核心结论"
    draft["maintenance"]["online"] = ["现场人员复测过滤器压差"]
    draft["review"] = {"reviewer": "验收工程师", "status": "amended", "notes": "确认修订项"}
    for index, option in enumerate(draft["charts"].values()):
        option.update(title=f"确认子图 {index + 1}", note=f"确认批注 {index + 1}")
        if index > 0:
            option["included"] = False
    draft["candidates"].reverse()
    saved = client.put(f"/api/diagnosis/{sid}/draft?revision=0", json=draft)
    assert saved.status_code == 200
    assert client.put(f"/api/diagnosis/{sid}/draft?revision=0", json=draft).status_code == 409
    final = client.post(f"/api/diagnosis/{sid}/finalize", json={"revision": 1}).json()
    assert len(final["images"]) >= 2
    word = client.get(final["word"])
    assert word.status_code == 200
    doc = Document(BytesIO(word.content))
    text = "\n".join([p.text for p in doc.paragraphs] + [c.text for table in doc.tables for row in table.rows for c in row.cells])
    for expected in ["现场人员修订核心结论", "现场人员复测过滤器压差", "验收工程师", "确认子图 1", "确认批注 1"]:
        assert expected in text
    assert len(doc.inline_shapes) == 1 and "确认子图 2" not in text
    case = client.post("/api/cases", json={"session_id": sid, "revision": 1, "title": "水泵离线验收", "is_classic": True}).json()
    found = client.get("/api/cases", params={"q": "验收", "input_mode": mode, "is_classic": True}).json()
    assert found["items"][0]["case_id"] == case["case_id"]
    comparison = client.get(f"/api/cases/{case['case_id']}").json()
    assert comparison["confirmed_report"]["headline_conclusion"] == draft["headline_conclusion"]
    assert any(change["path"] == ["headline_conclusion"] for change in comparison["edit_diff"])
    assert len(comparison["raw_inputs"]) == len(files)


def test_verified_single_window_stop_in_review_and_export(client, demo_files):
    params = {"template_id":1, "stop_mode":"single_window", "stop_axis":"H",
              "stop_limit":0.001, "stop_source":"合成数据测试条款，不适用于现场"}
    response = client.post("/api/diagnosis/analyze", files={"H":demo_files["H"]},
                           data={"params":json.dumps(params)})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["operating_decision"]["code"] == "STOP"
    assert result["draft"]["headline_conclusion"].startswith("监测异常已达到本机停机条件")
    assert set(result["chart_review"]) == set(result["panels"])
    evidence = client.get(result["evidence_json"]).json()
    assert evidence["operating_decision"] == result["operating_decision"]
    draft = result["draft"]
    draft["review"]["reviewer"] = "回归测试"
    final = client.post("/api/diagnosis/" + result["session_id"] + "/finalize",
                        json={"revision":0,"draft":draft}).json()
    doc = Document(BytesIO(client.get(final["word"]).content))
    assert "按已核实的本机规程组织停机检修" in doc.tables[0].cell(0,0).text
