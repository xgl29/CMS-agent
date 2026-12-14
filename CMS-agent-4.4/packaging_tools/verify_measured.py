"""对实际导出的证据和 Word 复核，并用空压机 V 轴构造单位反例。"""
from pathlib import Path
import json
import sys
import tempfile
from zipfile import ZipFile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from fault_hypothesis_engine import run_flexible_diagnosis_pipeline


def verify_case(mode):
    base = ROOT / "reports" / "replay_v41" / mode
    analysis = json.loads((base / "诊断报告.json").read_text(encoding="utf-8"))["analysis"]
    x = analysis["diagnostic_v40"]
    with ZipFile(base / "诊断报告.docx") as archive:
        assert archive.testzip() is None
        doc = archive.read("word/document.xml").decode()
        for caption in ("宽频加速度谱", "低频速度与高频包络阶次谱", "综合物理机理解析", "STFT 时频演化与稳态窗"):
            assert caption in doc
    assert (base / "诊断报告_panels" / "panel_J_broadband.png").is_file()
    if mode == "fan":
        assert -179 < x["kinematics"]["phase_hv_deg"] < -175
        assert 4.0 < x["bearing_geometry_check"]["envelope_order"] < 4.1
        assert "H–V 同步壳体速度轨迹" in doc
    else:
        velocity = {axis: row["velocity_rms_10_1000_mm_s"] for axis, row in x["waveform_metrics"].items()}
        assert max(velocity, key=velocity.get) == "H"
        assert 0.45 < velocity["A"] / velocity["H"] < 0.47
        ranked = analysis["fault_hypothesis_inference"]["ranked_hypotheses"]
        assert [r["hypothesis_id"] for r in ranked[:2]] == ["HYP_VFD_PWM_EM_HARMONIC", "HYP_SCREW_ROTOR_MESH"]
        assert x["kinematics"]["phase_hv_deg"] is None
        assert "1.32" in doc and "0.46" in doc
    print(mode, "实测报告数值、候选及 Word 嵌图通过")


def verify_units():
    source = next((ROOT / "实测案例" / "YB020802").glob("*Hz-V*.csv"))
    raw = np.loadtxt(source, delimiter=",", skiprows=1)
    def analyze(file, **kwargs):
        return run_flexible_diagnosis_pipeline({"V": file}, 96, include_v40_plot_series=False, **kwargs)
    original = analyze(source)["diagnostic_v40"]["waveform_metrics"]["V"]
    with tempfile.TemporaryDirectory() as name:
        target = Path(name) / source.name
        raw[:, -1] /= 9.80665
        np.savetxt(target, raw, delimiter=",", header="Index,Time_ms,Amplitude_g", comments="")
        converted = analyze(target)["diagnostic_v40"]["waveform_metrics"]["V"]
        for key in ("velocity_rms_10_1000_mm_s", "acceleration_rms_m_s2"):
            np.testing.assert_allclose(converted[key], original[key], rtol=1e-8)
        np.savetxt(target, raw, delimiter=",", header="Index,Time_ms,Amplitude", comments="")
        try:
            analyze(target, alarm_velocity_rms_mm_s=1000)
        except ValueError as exc:
            assert "单位" in str(exc)
        else:
            raise AssertionError("缺单位且闭环失败的波形进入了推理")
    print("YB020802 等价 g 输入及闭环失败阻断通过")


if __name__ == "__main__":
    verify_case("fan")
    verify_case("screw")
    verify_units()
