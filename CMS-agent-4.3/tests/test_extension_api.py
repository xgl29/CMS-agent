import csv
from io import BytesIO, StringIO
import json
from pathlib import Path
from shutil import copytree

from docx import Document
from fastapi.testclient import TestClient
import numpy as np
import pytest

from app.main import create_app
from extensions.plugin_manager import PluginManager


ROOT = Path(__file__).resolve().parents[1]
WIND = "/api/extensions/wind_2ts_main_bearing"


@pytest.fixture(scope="module")
def extension_client(tmp_path_factory):
    root = tmp_path_factory.mktemp("extension-api")
    copytree(ROOT / "data", root / "data")
    with TestClient(create_app(data=root / "data", sessions=root / "reports" / "sessions", design=ROOT / "design"),
                    base_url="http://127.0.0.1") as client:
        yield client


@pytest.fixture(scope="module")
def wind_csv():
    fs = 4000
    time = np.arange(32 * fs) / fs
    channels = [f"{side}_{suffix}" for side in "FR" for suffix in ("12V", "12A", "9H", "7L")]
    rng = np.random.default_rng(815)
    waves = rng.normal(0., .05, (len(time), len(channels)))
    waves[:, 3] += .4 * np.sin(2 * np.pi * 1120 * time) * (1 + .6 * np.cos(2 * np.pi * 3.3 * time))
    data = StringIO()
    writer = csv.writer(data)
    writer.writerow(["time_s", *channels])
    for stamp, row in zip(time, waves):
        writer.writerow([f"{stamp:.9f}", *[f"{sample:.6f}" for sample in row]])
    return data.getvalue().encode()


def test_catalog_presets_and_preview(extension_client):
    listing = extension_client.get("/api/extensions")
    assert listing.status_code == 200
    assert [row["manifest"]["plugin_id"] for row in listing.json()] == ["wind_2ts_main_bearing"]
    assert "外挂设备 / 扩展包" in extension_client.get("/").text
    presets = extension_client.get(WIND + "/presets").json()
    assert len(presets) == 2
    reference = next(row for row in presets if row["profile_id"] == "timken_2ts_8mw_d1500_d1350")
    parameters = reference["config"]
    response = extension_client.post(WIND + "/preview", json={"preset_id": reference["profile_id"]})
    assert response.status_code == 200
    old = response.json()["kinematics"]
    assert old["rear"]["orders"] is None
    parameters["bearings"][1]["roller_count_Z"] = 48
    response = extension_client.post(WIND + "/preview", json={"profile_override": parameters})
    assert response.status_code == 200
    assert response.json()["kinematics"]["rear"]["orders"]["BPFO"] > 20
    parameters["channel_topology"][0]["bearing_id"] = "missing"
    assert extension_client.post(WIND + "/preview", json={"profile_override": parameters}).status_code == 400


def test_r0_requires_long_window_and_valid_topology(extension_client):
    signals = {"F_12V": [0.1, -0.2] * 16, "F_9H": [0.1, -0.3] * 16}
    payload = {"fs_hz": 4000, "signals": signals, "scada": {"rpm": 12}}
    validation = extension_client.post(WIND + "/validate", json=payload).json()
    assert not validation["passed"] and validation["revolutions"] < 5
    result = extension_client.post(WIND + "/diagnose", json=payload)
    assert result.status_code == 200, result.text
    assert not result.json()["hypotheses"] and not result.json()["visual_evidence"]
    payload["signals"]["unknown"] = payload["signals"].pop("F_9H")
    assert extension_client.post(WIND + "/validate", json=payload).json()["unknown_channels"] == ["unknown"]
    payload["fs_hz"] = 0
    assert extension_client.post(WIND + "/diagnose", json=payload).status_code == 400


@pytest.mark.parametrize("mode", ["extension_only", "hybrid_with_native", "native_fallback"])
def test_extension_diagnosis_all_modes_and_word(extension_client, wind_csv, mode):
    response = extension_client.post(WIND + "/diagnose", files={"waveform": ("wave.csv", wind_csv)},
                                     data={"mode": mode, "equipment_id": "合成风机", "scada": '{"rpm":12,"active_power_mw":2.5}'})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["mode_used"] == mode and result["r0_audit"]["passed"]
    assert bool(result["native_comparison"]) == (mode != "extension_only")
    if result["native_comparison"]:
        assert result["native_comparison"]["engine_version"] == "4.3"
        assert len(result["native_comparison"]["points"]) == 2
        assert all(point["decision"]["code"] and point["velocity_mm_s"] for point in result["native_comparison"]["points"])
    if mode != "native_fallback":
        assert len(result["spatial_localization"]["per_channel_hf_rms"]) == 8
        assert set(result["chart_urls"]) == {"spatial_localization", "angular_envelope_csc"}
    else:
        assert {"panel_H_orders", "panel_G_modulation"} <= result["chart_urls"].keys()
    assert all(extension_client.get(url).content.startswith(b"\x89PNG") for url in result["chart_urls"].values())
    report = extension_client.get(result["word_url"])
    assert report.status_code == 200
    doc = Document(BytesIO(report.content))
    assert len(doc.inline_shapes) == len(result["chart_urls"])


def test_tacho_validation_and_other_native_point(extension_client):
    fs = 2400
    pulses = [i * fs * 5 for i in range(6)]
    time = np.arange(pulses[-1] + 1) / fs
    signals = {"F_12V": np.sin(2*np.pi*330*time).tolist(), "F_9H": np.sin(2*np.pi*377*time).tolist()}
    payload = {"fs_hz": fs, "signals": signals, "tacho_pulse_indices": pulses}
    result = extension_client.post(WIND + "/validate", json=payload).json()
    assert result["passed"] and result["revolutions"] == 5 and "键相" in result["shaft_reference"]
    native_fs = 8000
    native_time = np.arange(native_fs) / native_fs
    native = {"point_name": "发电机端", "template_id": 2, "component_role": "motor", "fs_hz": native_fs,
              "signals": {"V": np.sin(2 * np.pi * 30 * native_time).tolist()}}
    response = extension_client.post(WIND + "/diagnose", json={**payload, "mode": "native_fallback", "native_points": [native]})
    assert response.status_code == 200, response.text
    assert response.json()["native_comparison"]["points"][0]["point_name"] == "发电机端"
    assert response.json()["native_comparison"]["points"][0]["velocity_mm_s"]
    response = extension_client.post(WIND + "/diagnose", json={**payload, "mode": "native_fallback"})
    assert response.status_code == 200, response.text
    assert all(point["decision"]["code"] == "VERIFY_DATA" for point in response.json()["native_comparison"]["points"])


def test_new_package_is_detected_after_startup(tmp_path, monkeypatch):
    import extensions

    monkeypatch.setattr(extensions, "__path__", [str(tmp_path)])
    manager = PluginManager(tmp_path)
    assert manager.catalog() == []
    package = tmp_path / "test_rotary"
    package.mkdir()
    manifest = package / "plugin_manifest.json"
    manifest.write_text(json.dumps({"plugin_id": package.name, "version": "1.0", "entry_point": "entry:Plugin"}),
                        encoding="utf-8")
    (package / "entry.py").write_text(
        'from extensions.protocol import ExtensionPlugin, DiagnosisResult\n'
        'class Plugin(ExtensionPlugin):\n'
        '    plugin_id = "test_rotary"\n'
        '    manifest = {"plugin_id": plugin_id, "version": "1.0"}\n'
        '    def list_presets(self): return []\n'
        '    def validate_inputs(self, ctx): return {"passed": True}\n'
        '    def diagnose(self, ctx): return DiagnosisResult(self.plugin_id, "1.0", ctx.mode.value, "low", "OK", {"passed": True})\n'
        '    def render_charts(self, result, output_dir): return {}\n', encoding="utf-8")
    assert [item["manifest"]["plugin_id"] for item in manager.catalog()] == [package.name]
    manifest.rename(package / "manifest_disabled.json")
    assert manager.catalog() == []
