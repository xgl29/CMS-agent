"""用同一输入验收 V3.6 对照与 V4.0 双轨、R6、R8 和维保闭环。"""
from argparse import ArgumentParser
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from fault_hypothesis_engine import run_flexible_diagnosis_pipeline, FaultHypothesisKB
from maintenance_kb_engine import MaintenanceKB, action_key
from report_features_v40 import without_plot
from test_v36_regression import _build_synthetic_xd010105_1127, _write_wave_csv
from v40_equipment import BASE_BEARING, VFD

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "data" / "workbench_demo"


def wave_paths(folder):
    result = {}
    for axis in "VAH":
        files = [p for p in Path(folder).glob("*.csv") if p.stem.upper().endswith(("-" + axis, "_" + axis))]
        if len(files) != 1:
            raise ValueError(f"{axis} 轴需提供以 -{axis}.csv 或 _{axis}.csv 结尾的唯一文件。")
        result[axis] = files[0]
    return result


def demo_paths():
    return {axis: DEMO / f"demo_hotfan_26641Hz-{axis}.csv" for axis in "VAH"}


def summarize_old(data):
    bearing = data.get("layer2_blind_bearing_screening") or {}
    tri = data["triaxial_bundle_audit"]
    return {
        "sample_rates_hz": {axis: row["recommended_fs_hz"] for axis, row in tri["axis_audits"].items()},
        "wave_speed_rms_mm_s": tri["axis_vel_rms_mm_s"], "wave_acc_rms_m_s2": tri["axis_acc_rms_m_s2"],
        "bearing_band_hz": bearing.get("selected_band_hz"), "bearing_band_kurtosis": bearing.get("selected_band_kurtosis"),
        "bearing_screen_positive": bearing.get("has_periodic_impact"),
        "bearing_status": bearing.get("status"), "tri_axial_ratio": tri["direction_ratio_a"],
        "rule_ids": [r["rule_id"] for r in data["multiband_joint_rules"]["rule_hits"]],
        "ranked_hypotheses": [h["hypothesis_id"] for h in data["fault_hypothesis_inference"]["ranked_hypotheses"]],
    }


def check_hotfan(paths, trend=None, capture=None, synchronous=False, *, real=False):
    priors = {"axes_synchronous": synchronous, "component_role": "motor", "motor_drive": "vfd",
              "observed_trend_axis": "A", "observed_trough_mm_s": 1.53, "observed_peak_mm_s": 11.5}
    args = dict(snapshot_source=trend, waveform_timestamp=capture, asset_metadata=priors, point_name="电机负载端",
                include_v40_plot_series=False)
    before = run_flexible_diagnosis_pipeline(paths, 72, engine_version="3.6", **args)
    after = run_flexible_diagnosis_pipeline(paths, 72, engine_version="4.0", **args)
    v4 = after["diagnostic_v40"]
    station = v4["stationarity"]
    assert station["regime"] == "SPEED_RAMP_DETECTED" and station["speed_ramp_pct"] >= 1.5
    main_axis = station["representative_axis"]
    assert .40 <= v4["analysis_windows_s"][main_axis][0] <= .60
    assert v4["analysis_windows_s"][main_axis][1] > 1
    bearing = v4["blind_bearing"]
    assert bearing["has_periodic_impact"] and bearing["impact_stage"] == "DEVELOPED_DISTRIBUTED_OR_FLUTING"
    assert 72 <= bearing["candidate_impact_freq_hz"] <= 74.5 and bearing["autocorr_max"] >= .30
    assert {axis for axis, row in bearing["axis_results"].items() if row["track_b"] and len(row["harmonic_hits"]) >= 4} == {"V", "A", "H"}
    assert all(row["selected_band_hz"] == [3500, 4800] for row in bearing["axis_results"].values())
    assert all(12.9 < next(p["lag_ms"] for p in row["autocorrelation_peaks"] if p["order"] == 1) < 14.3
               for row in bearing["axis_results"].values())
    ids = {r["rule_id"] for r in v4["rule_hits"]}
    kinetic = v4["kinematics"]
    assert "R6_MISALIGNMENT_PHASE_OR_2X" in ids and kinetic["axial_2x_1x_ratio"] >= .35
    if synchronous:
        assert abs(kinetic["phase_hv_deg"]) >= 150
    else:
        assert kinetic["phase_hv_deg"] is None
    peak = next(r for r in v4["midband_peaks"] if r["axis"] == "A" and r["coupled"] and abs(r["frequency_hz"] - 658.4) <= 1.)
    assert peak["peak_m_s2"] >= 1 and len(peak["sidebands"]) == 2 and peak["envelope_multiplier"] == 9
    assert peak["peak_m_s2"] > peak["full_window_peak_m_s2"] and "R8_CROSSBAND_HARMONIC_MODULATION" in ids
    hypotheses = after["fault_hypothesis_inference"]
    hi = hypotheses["ranked_hypotheses"]
    assert {h["hypothesis_id"] for h in hi[:2]} == {BASE_BEARING, "HYP_MISALIGNMENT"}
    assert v4["competing_pairs"][0]["competing_hypothesis"] == VFD
    assert all(h["rank"] > 1 and h["tier"] != "PRIMARY_CANDIDATE" for h in hi
               if h["hypothesis_id"] == "HYP_AERO_STALL_BPF")
    if real:
        aero = next(h for h in hi if h["hypothesis_id"] == "HYP_AERO_STALL_BPF")
        assert aero["mechanism_record"]["v40_ranking"]["counter_penalty"] == -35
    plan = MaintenanceKB().generate_maintenance_plan(hypotheses, v40_analysis=v4, return_detail=True)
    online, shutdown = plan["consolidated_online_checks"], plan["consolidated_scheduled_actions"]
    assert any("断电滑行试验" in row for row in online)
    assert not ({action_key(row) for row in online} & {action_key(row) for row in shutdown})
    assert any(r["warning_code"] == "LOW_SPEED_TROUGH_BIAS_WARNING" for r in v4["trend_context"])
    return {
        "data_source": "用户提供的三轴实测 CSV" if real else "完全合成的热风机演示数据",
        "trend_source": ("数值趋势" if trend is not None else "附件案例记录的峰谷参考；无数值时序对齐"),
        "phase_gate": "按同窗同步声明计算" if synchronous else "未声明同步，H–V 相位未测",
        "inputs_sha256": {axis: hashlib.sha256(path.read_bytes()).hexdigest() for axis, path in paths.items()},
        "contract_checks_passed": 6, "v36": summarize_old(before), "v40": without_plot(v4),
        "v40_rankings": hi, "v40_maintenance": {
            "decisive_test_cards": plan["decisive_test_cards"],
            "online": online, "shutdown": shutdown, "retest": plan["consolidated_retest"],
        },
    }


def guard_legacy_motifs():
    with TemporaryDirectory() as name:
        path = Path(name)
        pump = _build_synthetic_xd010105_1127(path)
        fs = 25600.
        t = np.arange(16384) / fs
        rng = np.random.default_rng(20802)
        waves = {}
        for axis, amplitude, noise in (("V", 5.5, .8), ("A", 4.2, .7), ("H", 3.1, .6)):
            values = amplitude * (1 + .4 * np.cos(2*np.pi*67.15*t)) * np.sin(2*np.pi*4000*t)
            values += rng.normal(0, noise, len(t))
            waves[axis] = _write_wave_csv(path / f"yb_{axis}.csv", values, fs)
        result = {}
        for name, sources, equipment in (("XD010105", pump["axis_sources"], "离心泵"), ("YB020802", waves, "螺杆式空压机")):
            item = run_flexible_diagnosis_pipeline(sources, equipment, point_name="电机负载端", include_v40_plot_series=False)
            diag = item["diagnostic_v40"]
            assert not diag["blind_bearing"]["has_periodic_impact"], (name, diag["blind_bearing"]["status"])
            assert diag["stationarity"]["regime"] == "STATIONARY", (name, diag["stationarity"])
            assert not diag["competing_pairs"]
            result[name] = {"data": "原 V3.6 回归合成配方", "new_bearing_false_alarm": False,
                            "stationarity": diag["stationarity"]["regime"],
                            "band_kurtosis": {a: row.get("band_kurtosis") for a, row in diag["blind_bearing"]["axis_results"].items()}}
        return result


def verify_profiles():
    kb = FaultHypothesisKB()
    maint = MaintenanceKB()
    assert len(kb.profiles) == 122
    for p in kb.profiles:
        assert p["v40_component_scopes"] and p["v40_prior_fields"] and p["v40_evidence_focus"]
        assert BASE_BEARING in p["applicable_hypothesis_ids"]
        assert all(hid in kb.hypotheses and maint.lookup_by_hypothesis(hid) for hid in p["applicable_hypothesis_ids"])
    return {"profiles": 122, "families": len(kb.list_families()), "mechanisms": kb.total_hypotheses,
            "maintenance_entries": maint.total_entries}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--hotfan-dir", type=Path, help="三轴热风机实测 CSV 目录，仅运行其中匹配的轴")
    parser.add_argument("--trend", type=Path, help="可选：同测点数值温振趋势")
    parser.add_argument("--waveform-timestamp", help="可选：可信抓拍时间")
    parser.add_argument("--axes-synchronous", action="store_true", help="确认 H/V 同窗同步并且轴向定义有效")
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "v40_regression_summary.json")
    args = parser.parse_args()
    checks = {"coverage": verify_profiles(), "legacy_guard": guard_legacy_motifs(),
              "demo": check_hotfan(demo_paths(), DEMO / "演示_热风机温振趋势.xlsx",
                                   "2026-11-27T09:00:00+08:00", True)}
    if args.hotfan_dir:
        checks["hotfan_measured"] = check_hotfan(wave_paths(args.hotfan_dir), args.trend, args.waveform_timestamp,
                                                 args.axes_synchronous, real=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(checks, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("V4.0 通过：122 类迁移路由、两组防误报回归谱、合成热风机 6 组验收"
          + ("、热风机实测 6 组验收。" if args.hotfan_dir else "。"))
    print(args.out)


if __name__ == "__main__":
    main()
