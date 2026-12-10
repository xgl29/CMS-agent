"""Regression checks for past misdiagnoses, the export, all independent feature functions, and the Two-Layer Funnel Architecture (Layer 1 Discrete 10-min Sentinel + Layer 2 L1/L2 Operators 01~06)."""
import json
import sqlite3
from copy import deepcopy
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from evidence_cards import render_evidence
from pathlib import Path
import numpy as np
from import_alarms import load_exports
from operators import (
    speed_context,
    evaluate_regime_and_speed,
    infer_regime_from_telemetry,
    RegimeCalibrationConfig,
    harmonic_energy,
    envelope,
    bearing_metrics,
    cepstral_spacing,
    point_ratio,
    trend,
    crank_profile,
    fixed_axis_mesh,
    slip,
    power_asymmetry,
    SnapshotPoint,
    SentinelConfig,
    evaluate_discrete_snapshots,
    infer_rated_guided_speed,
    blind_bearing_screening,
)
from replay import ROOT, analyze, snapshot_cards
from workorders import intake, feedback


def test_regime_and_speed_operator_v3():
    """Unit tests for V3 Operator 01 (工况状态机与实测转频准入算子)."""
    assert speed_context("off", 2975, "tachometer") is None
    assert speed_context("transient", 2975, "tachometer") is None
    assert speed_context("unknown", 2975, "tachometer") is None
    assert speed_context("steady", 2975, "nameplate") is None
    assert speed_context("steady", 2975, "assumed") is None
    assert speed_context("steady", 2100, "tachometer") == 35.0
    assert speed_context("unloaded", 1800, "encoder") == 30.0

    screw_cfg = RegimeCalibrationConfig(equipment_category="screw_compressor", min_steady_dwell_sec=30.0)
    res_low_vib = speed_context(
        None, None, None,
        return_detail=True,
        telemetry={"velocity_rms_mm_s": 0.072},
        config=screw_cfg,
    )
    assert res_low_vib.state == "unknown" and res_low_vib.fr_hz is None
    assert not res_low_vib.allow_steady_feature_calc


def test_order_energy_and_bearing_envelope_v3():
    """Comprehensive unit tests for V3 Operator 02 (阶次能量算子) and Operator 03 (轴承包络算子)."""
    base = ROOT / "data"
    with np.load(base / "demo_pump.npz") as d:
        vel_v = d["velocity_v"]
        acc_v = d["acc_v"]

    # --- Operator 02 (Order Energy) Tests ---
    res_ord = harmonic_energy(vel_v, 8192, 35.0, [5, 1000], return_detail=True, direction="V", unit="mm/s")
    assert res_ord.status == "特征可复核"
    assert 0.22 < res_ord.shares["1"] < 0.24
    assert 0.05 < res_ord.shares["2"] < 0.07
    assert res_ord.other_share > 0.70
    assert abs(res_ord.dominant_non_order_hz - 310.0) <= 1.0

    res_bad_unit = harmonic_energy(vel_v, 8192, 35.0, [5, 1000], return_detail=True, unit="m/s²")
    assert res_bad_unit.status == "待补证" and not res_bad_unit.shares

    res_narrow = harmonic_energy(vel_v, 8192, 35.0, [5, 80], return_detail=True)
    assert res_narrow.status == "待补证"
    try:
        harmonic_energy(vel_v, 8192, 35.0, [5, 80], return_detail=False)
    except ValueError:
        pass
    else:
        raise AssertionError("频带无法容纳 3X 时应抛出 ValueError")

    res_low_res = harmonic_energy(vel_v[:256], 8192, 35.0, [5, 1000], return_detail=True)
    assert res_low_res.status == "待补证"

    # --- Operator 03 (Bearing Envelope) Tests ---
    orders = {"BPFO": 3.0, "BPFI": 4.9, "BSF": 2.1, "FTF": 0.4}
    res_env = bearing_metrics(acc_v, 8192, 35.0, [1650, 2550], orders, return_detail=True, unit="m/s²")
    assert res_env.status == "特征可复核"
    assert res_env.targets["BPFO"]["target_hz"] == 105.0
    assert res_env.targets["BPFO"]["local_peak_to_median_db"] > 40.0
    assert "无确诊分支" in res_env.evidence_summary

    res_nyq = bearing_metrics(acc_v, 8192, 35.0, [1650, 4500], orders, return_detail=True)
    assert res_nyq.status == "待补证"

    res_narrow_bw = bearing_metrics(acc_v, 8192, 35.0, [2000, 2120], orders, return_detail=True)
    assert res_narrow_bw.status == "待补证"

    rng = np.random.default_rng(42)
    pure_noise = rng.normal(0, 0.2, len(acc_v))
    res_noise = bearing_metrics(pure_noise, 8192, 35.0, [1650, 2550], orders, return_detail=True)
    assert res_noise.status == "特征可复核"
    assert "不能据此排除" in res_noise.evidence_summary


def test_layer1_discrete_sentinel_v3():
    """Unit tests for Layer 1 10-min Discrete Snapshot Thermal-Vibration 3-Axis Sentinel."""
    t0 = datetime(2026, 10, 19, 0, 0, 0)
    pts = []
    # 复现 1号低压 10-19~10-23 现场真实工况特征（每10分钟离散快照，非连续采集）：
    # 0~359: 停机环境温 ~26°C
    # 360~383: 冷机启机热爬坡 (26°C -> 65°C, 高频加速度从 40 m/s² 回落至 16 m/s²)
    # 384~679: 热平衡稳态双台阶运行 (速度 1.4 mm/s 卸载 / 2.4 mm/s 加载, 高频 16.2 m/s², 温度 65.7°C)
    # 680~719: 停机冷却 (振动归底噪, 温度 68°C -> 50°C)
    for i in range(720):
        ts = (t0 + timedelta(minutes=10 * i)).isoformat()
        if i < 360:
            pts.append(SnapshotPoint(ts, vel_v=0.08, vel_h=0.07, vel_a=0.05, hf_acc_v=0.4, temp_c=26.0))
        elif i < 384:
            frac = (i - 360) / 23.0
            pts.append(SnapshotPoint(
                ts,
                vel_v=1.5 + 0.6 * frac, vel_h=1.2, vel_a=0.6,
                hf_acc_v=40.0 - 23.0 * frac,
                temp_c=26.0 + 39.0 * frac,
            ))
        elif i < 680:
            loaded = (i % 6) < 3
            v = 2.35 if loaded else 1.40
            pts.append(SnapshotPoint(
                ts,
                vel_v=v, vel_h=v * 0.85, vel_a=v * 0.40,
                hf_acc_v=16.2 if loaded else 14.5,
                temp_c=65.7 + (1.5 if loaded else -1.0),
            ))
        else:
            frac = (i - 680) / 39.0
            pts.append(SnapshotPoint(ts, vel_v=0.08, vel_h=0.07, vel_a=0.05, hf_acc_v=0.4, temp_c=68.0 - 18.0 * frac))

    res = evaluate_discrete_snapshots(pts, asset_id="YB020801", point_name="电机负载端")
    assert res.ambient_temp_c is not None and abs(res.ambient_temp_c - 26.0) < 0.5
    assert res.state_counts.get("cold_start_ramp", 0) >= 12
    assert res.state_counts.get("off_cooling", 0) >= 20
    assert res.steady_summary["dual_band_load_unload"] is True
    assert res.thermal_vib_quadrant == "Q2_HF_THERMAL_STABLE"
    assert res.trigger_layer2 is True

    # Q1 热机耦合恶化用例：高频高 + 净温升超标 + 轴向异常主导
    pts_q1 = [
        SnapshotPoint((t0 + timedelta(minutes=10 * i)).isoformat(), vel_v=0.08, vel_h=0.07, vel_a=0.05, hf_acc_v=0.4, temp_c=25.0)
        for i in range(6)
    ] + [
        SnapshotPoint((t0 + timedelta(minutes=10 * (6 + i))).isoformat(), vel_v=3.2, vel_h=2.8, vel_a=2.9, hf_acc_v=19.5, temp_c=78.0)
        for i in range(18)
    ]
    res_q1 = evaluate_discrete_snapshots(pts_q1, asset_id="YB020801", point_name="电机负载端")
    assert res_q1.thermal_vib_quadrant == "Q1_THERMAL_HF_COUPLED"
    assert res_q1.triaxial_diagnosis["axial_to_radial_ratio"] >= 0.65
    assert res_q1.trigger_layer2 is True

    # Q4 仅温度异常但振动平稳 -> 不触发二层高频波形精诊
    pts_q4 = [
        SnapshotPoint((t0 + timedelta(minutes=10 * i)).isoformat(), vel_v=1.5, vel_h=1.3, vel_a=0.6, hf_acc_v=3.5, temp_c=82.0)
        for i in range(12)
    ]
    res_q4 = evaluate_discrete_snapshots(pts_q4, asset_id="YB020701", point_name="电机负载端")
    assert res_q4.thermal_vib_quadrant == "Q4_THERMAL_ONLY"
    assert res_q4.trigger_layer2 is False

    # 异步批次拦截检查
    pts_skew = [
        SnapshotPoint((t0 + timedelta(minutes=10 * i)).isoformat(), vel_v=1.5, temp_c=50.0, axis_sync_skew_sec=120.0)
        for i in range(6)
    ]
    res_skew = evaluate_discrete_snapshots(pts_skew, asset_id="TEST", point_name="P1")
    assert res_skew.sync_rejected_count == 6 and res_skew.thermal_vib_quadrant == "INSUFFICIENT_DATA"


def test_layer2_weak_prior_and_ops_04_06_v3():
    """Unit tests for Layer 2 L1 Weak-Prior Screening + Operators 04/05/06."""
    base = ROOT / "data"
    with np.load(base / "demo_pump.npz") as d:
        vel_v = d["velocity_v"]
        acc_v = d["acc_v"]

    # 1. L1 额定转速滑差窗引导：工频 4 极电机 (nameplate=1480 -> ~24.67Hz) 合成验证
    fs = 4096.0
    t = np.arange(8192) / fs
    f_true = 24.75  # 实测 1485 r/min
    rng = np.random.default_rng(7)
    vel_motor = (
        3.5 * np.sin(2 * np.pi * f_true * t)
        + 1.6 * np.sin(2 * np.pi * 2 * f_true * t)
        + 0.9 * np.sin(2 * np.pi * 3 * f_true * t)
        + rng.normal(0, 0.15, len(t))
    )
    res_rg = infer_rated_guided_speed(vel_motor, fs, nameplate_rpm=1480.0, velocity_band=[5, 1000], is_vfd=False)
    assert res_rg.status == "筛查级候选（缺实测转速）"
    assert res_rg.speed_tier == "rated_guided"
    assert abs(res_rg.candidate_fr_hz - f_true) < 0.6
    assert res_rg.harmonic_corroboration_hits == 2

    # 变频电机必须拦截，禁止用额定转速滑差窗
    res_vfd = infer_rated_guided_speed(vel_motor, fs, nameplate_rpm=1480.0, velocity_band=[5, 1000], is_vfd=True)
    assert res_vfd.status == "待补证" and res_vfd.speed_tier == "unknown"

    # 2. L1 无轴承型号盲包络筛查：对 DEMO-03 加速度盲检，应检出 105 Hz 周期冲击且无需型号
    res_blind = blind_bearing_screening(acc_v, 8192.0, unit="m/s²")
    assert res_blind.has_periodic_impact is True
    assert abs(res_blind.candidate_impact_freq_hz - 105.0) <= 1.5
    assert "筛查级候选" in res_blind.status

    # 纯噪声盲检应返回中性结论
    res_blind_noise = blind_bearing_screening(rng.normal(0, 0.2, len(acc_v)), 8192.0, unit="m/s²")
    assert res_blind_noise.has_periodic_impact is False
    assert "不能据此排除" in res_blind_noise.evidence_summary

    # 3. Operator 04 倒谱调制边带簇（无齿数盲检）
    # 合成载波 1200 Hz 被 25 Hz 调幅的齿轮/螺杆信号
    t_cep = np.arange(16384) / 8192.0
    mod_sig = sum(
        (0.8 ** k) * (1.0 + 0.6 * np.cos(2 * np.pi * 25.0 * t_cep)) * np.sin(2 * np.pi * (800.0 * k) * t_cep + 1.4 * np.sin(2 * np.pi * 25.0 * t_cep))
        for k in (1, 2, 3)
    ) + 0.05 * rng.normal(0, 1, len(t_cep))
    res_cep = cepstral_spacing(mod_sig, 8192.0, [15, 60], return_detail=True)
    assert res_cep.has_significant_modulation is True
    assert abs(res_cep.candidate_spacing_hz - 25.0) <= 1.0

    # 4. Operator 05 跨测点幅值比（detail模式）
    res_pr = point_ratio(1.8, 4.5, return_detail=True, same_regime=True)
    assert res_pr.status == "特征可复核" and res_pr.source_bias == "下游/负载端主导"
    res_pr_bad = point_ratio(1.8, 4.5, return_detail=True, same_regime=False)
    assert res_pr_bad.status == "待补证"

    # 5. Operator 06 同工况劣化趋势（detail模式）
    res_tr = trend([0, 2, 4, 6, 8, 10], [2.0, 2.2, 2.5, 2.9, 3.2, 3.6], return_detail=True, same_regime=True)
    assert res_tr.status == "特征可复核" and res_tr.trend_grade == "显著劣化上升"
    res_tr_bad = trend([0, 2, 4], [2.0, 2.5, 3.0], return_detail=True, same_regime=False)
    assert res_tr_bad.status == "待补证"


def main():
    test_regime_and_speed_operator_v3()
    test_order_energy_and_bearing_envelope_v3()
    test_layer1_discrete_sentinel_v3()
    test_layer2_weak_prior_and_ops_04_06_v3()
    events=json.loads((ROOT/"data/events.json").read_text(encoding="utf-8"))
    base=ROOT/"data"
    active=events[2]
    res=analyze(active,base)
    assert res["status"]=="特征可复核"
    shares=res["features"]["velocity_v"]
    assert .22<shares["shares"]["1"]<.24 and shares["other_share"]>.70
    assert res["features"]["bearing"]["targets"]["BPFO"]["target_hz"]==105
    assert speed_context("off",2975,"tachometer") is None
    assert speed_context("steady",2975,"nameplate") is None
    assert speed_context("steady",2100,"tachometer")==35
    assert all(not analyze(e,base)["features"] for i,e in enumerate(events) if i!=2)
    for key,value in (("time","wrong"),("point_id","wrong"),("quality","clipped"),("sha256","wrong")):
        e=deepcopy(active);e["wave"][key]=value
        assert not analyze(e,base)["features"]
    e=deepcopy(active);e["wave"]["acc_unit"]="g"
    assert analyze(e,base)["status"]=="部分特征可复核"
    with np.load(base/"demo_pump.npz") as d:
        a=d["velocity_v"]
        c=cepstral_spacing(a,8192,[20,80]);assert 20<=c["candidate_spacing_hz"]<=80
        assert len(crank_profile(a,8192,[0,230,460]))==36
    assert point_ratio(2,4)==2 and trend([0,2,4],[2,3,4])==.5
    assert fixed_axis_mesh(30,[(20,60)])[0]=={"mesh_hz":600,"output_hz":10}
    assert abs(slip(1000,485,.5)-3)<1e-8 and power_asymmetry(9,11)==20
    cards=snapshot_cards(base/"cms_alarm_snapshots.csv")
    assert len(cards)==37 and len({r["snapshot_key"] for r in cards})==37
    with TemporaryDirectory() as out:
        illustrated=render_evidence(out=Path(out))
        doc=next(r for r in illustrated if r["asset_id"]=="YB020702")
        assert len(doc["screen_evidence"])==5
        assert all(len(x["sha256"])==64 for x in doc["screen_evidence"])
    files=sorted((base/"exports").glob("*.xls"))
    assert len(files)==2 and len(load_exports(files+files))==37
    asset=next(r for r in cards if r["asset_id"]=="YB020801")
    assert asset["cms_type"]=="螺杆式空压机"
    topology=json.loads((base/"topology.json").read_text(encoding="utf-8"))
    assert len(topology["templates"])==122 and len(topology["mappings"])==809
    assert not any(r["enabled"] for r in topology["mappings"])
    db=sqlite3.connect(":memory:")
    db.executescript((ROOT/"design/schema.sql").read_text(encoding="utf-8"))
    intake(db,cards);intake(db,cards)
    assert db.execute("SELECT COUNT(*) FROM review").fetchone()[0]==37
    feedback(db,1,0,"待补证","测试","回归测试记录","合成测试")
    try:
        feedback(db,1,0,"已复核","测试","过时编辑","合成测试")
    except ValueError:
        pass
    else:
        raise AssertionError("过时的版本不应覆盖审核结果")
    assert db.execute("SELECT COUNT(*) FROM review_history").fetchone()[0]==1
    db.close()

    # --- Layer 1 新增：格式与时基自检 + 多频段联合诊断规则 + 122类设备本地故障假设库回归 ---
    from format_timebase_audit_operator import audit_waveform_csv
    from multiband_joint_rules_operator import evaluate_multiband_joint_rules
    from fault_hypothesis_engine import FaultHypothesisKB

    # 构造带 4列头/5列数据、+4.065% 时基冲突与 50Hz 高频边带的合成验证 CSV
    n_syn = 16384
    fs_real = 26640.65
    t_real = np.arange(n_syn) / fs_real
    t_nom = np.arange(n_syn) / 25600.0
    sig = (
        6.8 * np.sin(2 * np.pi * 34.15 * t_real)
        + 0.8 * np.sin(2 * np.pi * 24.39 * t_real)
        + 0.35 * np.sin(2 * np.pi * 100.0 * t_real)
        + (7.5 + 2.5 * np.cos(2 * np.pi * 50.0 * t_real) + 2.0 * np.cos(2 * np.pi * 100.0 * t_real) + 1.8 * np.cos(2 * np.pi * 200.0 * t_real) + 1.5 * np.cos(2 * np.pi * 300.0 * t_real))
          * np.sin(2 * np.pi * 3950.0 * t_real)
    )
    # 注入 5-10kHz 同步于 34.15Hz 的周期微冲击以测试 R4 规则
    imp = np.zeros(n_syn)
    period = int(round(fs_real / 34.15))
    for k in range(0, n_syn - 40, period):
        tt = np.arange(40) / fs_real
        imp[k:k+40] += 4.5 * np.exp(-tt * 2200.0) * np.sin(2 * np.pi * 7200.0 * tt)
    sig = sig + imp
    lines = ["序号(Index),时间_秒(Time_s),时间_毫秒(Time_ms),幅值(Amplitude)"]
    for i in range(n_syn):
        lines.append(f"{i},{t_nom[i]:.7f},{t_nom[i]*1000:.4f},{t_real[i]*1000:.6f},{sig[i]:.5f}")
    audit_r, amp_r = audit_waveform_csv(lines, nominal_fs=25600.0, alarm_velocity_rms_mm_s=23.0)
    assert audit_r.status == "WARN_CALIBRATED" and audit_r.header_mismatch and audit_r.timebase_conflict
    assert abs(audit_r.recommended_fs_hz - fs_real) < 2.0 and audit_r.inferred_unit == "m/s²"
    joint_r = evaluate_multiband_joint_rules(amp_r, fs=audit_r.recommended_fs_hz)
    hit_ids = {h.rule_id for h in joint_r.rule_hits}
    assert "R1_LF_DOMINANT_VELOCITY" in hit_ids and "R3_HF_PWM_OR_EM_COMB" in hit_ids
    kb = FaultHypothesisKB()
    assert kb.total_templates == 122 and kb.total_hypotheses >= 20
    inf = kb.infer_hypotheses("离心通风机", joint_result=joint_r, audit_result=audit_r)
    assert inf.matched_template_id == 72 and inf.matched_equipment_name == "离心式风机"
    assert len(inf.ranked_hypotheses) >= 3 and inf.ranked_hypotheses[0].tier == "PRIMARY_CANDIDATE"
    # 验证单电机残缺与借用模板风险标红
    inf_sm = kb.infer_hypotheses("角柱折弯机电机", joint_result=joint_r)
    assert "single_motor_incomplete_template" in inf_sm.template_risk_flags
    inf_br = kb.infer_hypotheses("立式风机", joint_result=joint_r)
    assert "field_template_borrowing_risk" in inf_br.template_risk_flags

    test_v32_p0_p1_upgrades()
    test_v33_7_upgrades_and_maintenance_visualizer()
    print("PASS：报警导入、编码、122/809、Layer1(10分钟五态温振倾角哨兵+格式时基自检+多轴防呆+VFD边带&双啮合谐波梳R1~R7+122设备假设库)+Layer2(L1变频屏蔽&峭度门控盲检+从动轴转频引导+算子01~06)+独立维保建议库(22规程/6族群)+诊断图表整理与简易结论模块 [v3.3]")




def test_v32_p0_p1_upgrades():
    """Unit & integration tests for v3.2 P0/P1 upgrades (triaxial anti-dup, EM-shielded blind bearing, known shaft priors, structured supplement dedup)."""
    from format_timebase_audit_operator import audit_triaxial_bundle
    from multiband_joint_rules_operator import evaluate_multiband_joint_rules
    from fault_hypothesis_engine import FaultHypothesisKB, run_triaxial_layer1_to_kb_pipeline

    n_syn = 16384
    fs_real = 26640.65
    t_real = np.arange(n_syn) / fs_real
    rng = np.random.default_rng(123)

    # 构造含 34.15Hz 主峰 + 24.39Hz 次峰 + 3950Hz 载波 50/100/200/300Hz 电磁边带 + 7200Hz 同步于 34.15Hz 微冲击的信号
    sig_v = (
        6.8 * np.sin(2 * np.pi * 34.15 * t_real)
        + 0.8 * np.sin(2 * np.pi * 24.39 * t_real)
        + 0.35 * np.sin(2 * np.pi * 100.0 * t_real)
        + (7.5 + 2.5 * np.cos(2 * np.pi * 50.0 * t_real) + 2.2 * np.cos(2 * np.pi * 200.0 * t_real) + 1.5 * np.cos(2 * np.pi * 300.0 * t_real))
          * np.sin(2 * np.pi * 3950.0 * t_real)
        + rng.normal(0, 0.25, n_syn)
    )
    period = int(round(fs_real / 34.15))
    for k in range(0, n_syn - 40, period):
        tt = np.arange(40) / fs_real
        sig_v[k:k+40] += 4.5 * np.exp(-tt * 2200.0) * np.sin(2 * np.pi * 7200.0 * tt)

    def _to_csv_lines(sig):
        out = ["序号(Index),时间_秒(Time_s),时间_毫秒(Time_ms),幅值(Amplitude_m/s^2)"]
        for i in range(len(sig)):
            out.append(f"{i},{t_real[i]:.7f},{t_real[i]*1000:.6f},{sig[i]:.5f}")
        return out

    lines_v = _to_csv_lines(sig_v)

    # 1. P0-1: 假三轴（同源重复）必须被拦截并阻断 R6 方向比
    pipe_dup = run_triaxial_layer1_to_kb_pipeline(
        axis_sources={"A": lines_v, "H": lines_v, "V": lines_v},
        equipment_query="离心通风机",
        known_shaft_freqs={"fan": 33.994},
        return_detail=False,
    )
    tri_dup = pipe_dup["triaxial_bundle_audit"]
    jnt_dup = pipe_dup["multiband_joint_rules"]
    hyp_dup = pipe_dup["fault_hypothesis_inference"]
    l2_dup = pipe_dup["layer2_blind_bearing_screening"]

    assert tri_dup.status == "DUPLICATE_CHANNEL_BLOCK"
    assert tri_dup.duplicate_channels_detected is True
    assert tri_dup.direction_ratios_valid is False
    assert tri_dup.direction_ratio_a is None and tri_dup.direction_ratio_vh is None
    assert "HYP_MISALIGNMENT" not in jnt_dup.recommended_hypothesis_ids
    assert "DUPLICATE_CHANNEL_BLOCK" in jnt_dup.sentinel_fusion_note

    # 2. P0-2: Layer 2 盲轴承筛查屏蔽 50/200Hz 电磁谐波且避开 1-5kHz 电磁污染带
    assert l2_dup.candidate_impact_freq_hz is not None
    assert abs(l2_dup.candidate_impact_freq_hz - 200.0) > 5.0
    assert l2_dup.selected_band_hz[0] >= 4500.0
    assert len(l2_dup.em_excluded_bands_applied) >= 1

    # 3. P1-1: 已知转频注入后 R1 确认 1X，且 HYP_UNBALANCE_1X 晋升为 Rank #1
    r1 = next(h for h in jnt_dup.rule_hits if h.rule_id == "R1_LF_DOMINANT_VELOCITY")
    assert r1.triggered_metrics["confirmed_1x_match"] is True
    assert hyp_dup.ranked_hypotheses[0].hypothesis_id == "HYP_UNBALANCE_1X"

    # 4. P1-2: 补证清单结构化去重 + 自动消项（数量显著收敛，且无重复三轴项）
    assert len(hyp_dup.structured_supplement_checklist) <= 12
    assert len(hyp_dup.auto_cleared_supplements) >= 1
    tri_items = [x for x in hyp_dup.structured_supplement_checklist if x["item_key"] == "NEED_TRIAXIAL_WAVE"]
    assert len(tri_items) == 1 and "同源重复" in tri_items[0]["description"]

    # 5. 真三轴（独立波形）可正常计算 V/H 与 A/max(V,H) 并自动消去 NEED_TRIAXIAL_WAVE
    sig_h = 2.8 * np.sin(2 * np.pi * 34.15 * t_real + 0.9) + rng.normal(0, 0.3, n_syn)
    sig_a = 1.2 * np.sin(2 * np.pi * 34.15 * t_real + 1.8) + rng.normal(0, 0.2, n_syn)
    tri_ok, _ = audit_triaxial_bundle({"V": lines_v, "H": _to_csv_lines(sig_h), "A": _to_csv_lines(sig_a)})
    assert tri_ok.duplicate_channels_detected is False and tri_ok.direction_ratios_valid is True
    assert tri_ok.direction_ratio_vh is not None and tri_ok.direction_ratio_vh > 2.0
    assert tri_ok.direction_ratio_a is not None and tri_ok.direction_ratio_a < 0.4

    # 6. P1-1 (Layer 2 转速引导): driven_shaft_rpm 模式不误推 3000 rpm 同步速
    vel_fan = 22.0 * np.sin(2 * np.pi * 34.15 * t_real) + 1.5 * np.sin(2 * np.pi * 68.3 * t_real) + rng.normal(0, 0.2, n_syn)
    rgs_driven = infer_rated_guided_speed(
        vel_fan, fs_real, nameplate_rpm=None, velocity_band=[10, 1000], driven_shaft_rpm=33.994 * 60.0
    )
    assert rgs_driven.speed_tier == "known_driven_shaft_guided"
    assert rgs_driven.inferred_sync_rpm is None
    assert abs(rgs_driven.candidate_fr_hz - 34.15) < 1.0




def test_v33_7_upgrades_and_maintenance_visualizer():
    """Unit & integration tests for V3.3 7 core upgrades + MaintenanceKB + DiagnosisReportVisualizer."""
    from snapshot_sentinel_operator import SnapshotPoint, evaluate_discrete_snapshots, match_waveform_to_snapshot
    from multiband_joint_rules_operator import evaluate_multiband_joint_rules
    from weak_prior_screening_operator import blind_bearing_screening
    from fault_hypothesis_engine import run_triaxial_layer1_to_kb_pipeline
    from maintenance_kb_engine import MaintenanceKB
    from diagnosis_report_visualizer import build_concise_conclusion_report

    # 1. 验证维保建议库完整覆盖 22 条故障假设 + 6 大设备族群且零百分比伪造
    mkb = MaintenanceKB()
    assert mkb.total_entries == 22 and mkb.total_family_guides == 6
    m_vfd = mkb.lookup_by_hypothesis("HYP_VFD_PWM_EM_HARMONIC")
    assert m_vfd is not None and m_vfd["maintenance_id"] == "MAINT_VFD_PWM_EM_HARMONIC"

    # 2. 构造复现 2#低压螺杆机 (YB020802) 特征的五态温振+倾角快照与三轴波形
    t0 = datetime(2026, 10, 21, 0, 7, 18)
    snaps = []
    for i in range(60):
        ts = (t0 + timedelta(minutes=10 * i)).strftime("%Y-%m-%d %H:%M:%S")
        if i < 12:
            # 停机冷态基线 27.1°C
            snaps.append(SnapshotPoint(ts, vel_v=0.05, vel_h=0.04, vel_a=0.04, hf_acc_v=0.11, hf_acc_h=0.10, hf_acc_a=0.09, temp_c=27.1, inc_h=1.407, inc_v=0.0, inc_a=1.571))
        elif i < 22:
            # 冷机启机热爬坡：温度从 28°C 升至 55°C，高频从 67.5 降至 26.0 m/s² (强负相关)
            frac = (i - 12) / 9.0
            t_cur = 28.0 + 27.0 * frac
            hf_cur = 67.5 - 41.5 * frac
            inc_a_cur = 1.571 if t_cur < 47.0 else 1.561
            snaps.append(SnapshotPoint(ts, vel_v=0.95, vel_h=0.99, vel_a=0.46, hf_acc_v=hf_cur, hf_acc_h=19.8 - 4.0*frac, hf_acc_a=29.4 - 11.0*frac, temp_c=t_cur, inc_h=1.407, inc_v=0.0, inc_a=inc_a_cur))
        elif i < 34:
            # 热平衡加/卸载双台阶交替（含卸载态 +4.5°C 局部温波，测试不倒退回 cold_start_ramp；加载态轴向 vel_a=2.40 mm/s）
            loaded = (i % 2 == 0)
            snaps.append(SnapshotPoint(
                ts,
                vel_v=1.35 if loaded else 0.71,
                vel_h=0.59 if loaded else 0.60,
                vel_a=2.35 if loaded else 0.58,
                hf_acc_v=29.0 if loaded else 16.8,
                hf_acc_h=22.5 if loaded else 9.0,
                hf_acc_a=24.0 if loaded else 11.2,
                temp_c=58.0 if loaded else 63.2,
                inc_h=1.407, inc_v=0.0, inc_a=1.561,
            ))
        elif i < 40:
            # 刚停机余热反扑 (off_heat_soak)：振动归零但温度升至 71.0°C
            snaps.append(SnapshotPoint(ts, vel_v=0.07, vel_h=0.05, vel_a=0.05, hf_acc_v=0.11, hf_acc_h=0.10, hf_acc_a=0.10, temp_c=70.5, inc_h=1.407, inc_v=0.0, inc_a=1.561))
        else:
            # 停机自然冷却 (off_cooling)：温度从 66°C 降至 34°C
            frac = (i - 40) / 19.0
            snaps.append(SnapshotPoint(ts, vel_v=0.06, vel_h=0.04, vel_a=0.05, hf_acc_v=0.11, hf_acc_h=0.10, hf_acc_a=0.10, temp_c=66.0 - 32.0 * frac, inc_h=1.407, inc_v=0.0, inc_a=1.561))

    s_res = evaluate_discrete_snapshots(snaps, asset_id="YB020802", point_name="电机负载端")
    # 升级 #3 & #6 验证：
    assert abs(s_res.ambient_temp_c - 27.1) < 0.3
    assert s_res.state_counts.get("off_heat_soak", 0) == 6
    assert s_res.state_counts.get("running_steady", 0) >= 12 and all(s_res.point_states[k] == "running_steady" for k in range(22, 34))
    assert s_res.steady_summary["ramp_temp_hf_corr"] is not None and s_res.steady_summary["ramp_temp_hf_corr"] <= -0.90
    assert s_res.triaxial_diagnosis["axial_to_radial_ratio"] >= 1.40
    assert s_res.inclination_diagnosis["has_inclination_data"] is True
    assert s_res.inclination_diagnosis["sensor_looseness_risk"] is False
    assert len(s_res.inclination_diagnosis["thermal_shift_events"]) >= 1

    # 3. 构造含 4kHz 变频载波 ±67.15Hz 边带簇 + 270.58Hz / 422.17Hz 双啮合谐波梳的低峭度三轴波形
    fs = 26705.79
    n = 16384
    t = np.arange(n) / fs
    rng = np.random.default_rng(2026)

    # V轴：4kHz 载波簇占主导 (Kurtosis ~ 1.9)
    sig_v = (
        85.0 * np.sin(2 * np.pi * 3935.62 * t)
        + 25.5 * np.sin(2 * np.pi * 4002.77 * t + 0.4)
        + 14.0 * np.sin(2 * np.pi * 4069.92 * t + 0.8)
        + 2.3 * np.sin(2 * np.pi * 3868.47 * t + 1.1)
        + sum(1.2 * np.sin(2 * np.pi * (k * 270.58) * t) for k in range(2, 13))
        + 0.075 * np.sin(2 * np.pi * 16.69 * t)
        + rng.normal(0, 0.25, n)
    )
    # H轴：16.69Hz 1X + 270.58Hz & 422.17Hz 双啮合谐波梳显著
    sig_h = (
        0.124 * np.sin(2 * np.pi * 16.69 * t)
        + 10.0 * np.sin(2 * np.pi * 4002.77 * t)
        + 13.0 * np.sin(2 * np.pi * 4069.92 * t)
        + sum((1.1 + (0.25 if k == 12 else 0.0)) * np.sin(2 * np.pi * (k * 270.58) * t) for k in range(1, 14))
        + sum((1.2 + (4.5 if k == 8 else 0.0)) * np.sin(2 * np.pi * (k * 422.17) * t) for k in range(1, 11))
        + rng.normal(0, 0.20, n)
    )
    # A轴：4kHz + 双啮合谐波梳
    sig_a = (
        26.0 * np.sin(2 * np.pi * 3935.62 * t)
        + 19.5 * np.sin(2 * np.pi * 4002.77 * t)
        + sum(1.0 * np.sin(2 * np.pi * (k * 270.58) * t) for k in range(1, 13))
        + sum((1.1 + (3.2 if k == 8 else 0.0)) * np.sin(2 * np.pi * (k * 422.17) * t) for k in range(1, 10))
        + 0.038 * np.sin(2 * np.pi * 16.69 * t)
        + rng.normal(0, 0.20, n)
    )

    def _to_csv3(arr):
        lines = ["序号(Index),时间_毫秒(Time_ms),幅值(Amplitude_m/s^2)"]
        for idx_pt, val in enumerate(arr):
            lines.append(f"{idx_pt},{t[idx_pt]*1000.0:.6f},{val:.5f}")
        return lines

    pipe_v33 = run_triaxial_layer1_to_kb_pipeline(
        axis_sources={"V": _to_csv3(sig_v), "H": _to_csv3(sig_h), "A": _to_csv3(sig_a)},
        equipment_query="螺杆式空压机",
        snapshot_source=snaps,
        include_layer2_bearing_screen=True,
        return_detail=True,
    )

    # 升级 #1, #2, #4, #5, #7 验证：
    assert pipe_v33["waveform_snapshot_alignment"]["matched"] is True
    assert pipe_v33["waveform_snapshot_alignment"]["captured_during_cold_ramp"] is True
    r_ids = {h["rule_id"] for h in pipe_v33["multiband_joint_rules"]["rule_hits"]}
    assert "R3_HF_PWM_OR_EM_COMB" in r_ids
    assert "R7_HARMONIC_COMB_MESH" in r_ids
    assert "R6_DIRECTION_ANISOTROPY" in r_ids
    assert len(pipe_v33["multiband_joint_rules"]["em_modulation_freqs_hz"]) >= 3
    assert len(pipe_v33["multiband_joint_rules"]["harmonic_combs"]) >= 2

    # 盲轴承必须被电磁边带屏蔽+峭度硬门控拦截，绝不误报 has_periodic_impact=True
    l2_b = pipe_v33["layer2_blind_bearing_screening"]
    assert l2_b["has_periodic_impact"] is False
    assert "排除轴承" in l2_b["status"] or "未检出" in l2_b["status"]

    # 补证清单零 CUSTOM:: 冗余
    supps = pipe_v33["fault_hypothesis_inference"]["structured_supplement_checklist"]
    assert not any(item["item_key"].startswith("CUSTOM::") for item in supps)

    # 简易结论与维保建议联动模块验证
    conc = build_concise_conclusion_report(pipe_v33, asset_id="YB020802")
    assert len(conc.ranked_possibilities) >= 3
    assert conc.ranked_possibilities[0]["maintenance_id"].startswith("MAINT_")
    assert "%" not in conc.headline_conclusion  # 严守零伪造概率 % 红线


if __name__ == "__main__":
    main()
