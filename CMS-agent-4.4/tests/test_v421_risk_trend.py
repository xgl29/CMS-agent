from datetime import datetime, timedelta

import numpy as np
import pytest

from family_policy import DIRECT, RECIP, resolve_family_policy
from format_timebase_audit_operator import FormatAuditConfig, audit_waveform_csv
from joint_evidence_engine import build_joint_trend_spectrum_evidence
from operating_decision import operating_decision
from snapshot_sentinel_operator import SnapshotPoint


VERSION = "4.2.1"
START = datetime.fromisoformat("2026-01-02T00:00:00+08:00")


def _case(value, *, peak=25.0, capture_minute=17, cold=False, temperature=61.1,
          family=DIRECT, quality=None, primary=False, suppressed=False, metadata=None):
    points = [
        SnapshotPoint(timestamp=(START + timedelta(minutes=10 * i)).isoformat(),
                      temp_c=temperature, vel_v=peak - (i % 2), vel_h=4.0)
        for i in range(5)
    ]
    states = ["running_steady"] * len(points)
    if cold:
        points[0].temp_c = temperature - 8.5
        states[0] = "off_ambient"
    audit = dict(status="PASS", units_confirmed=True, inferred_unit="m/s²",
                 selected_time_col=1, recommended_fs_hz=4096.0, ac_rms=1.)
    audit.update(quality or {})
    candidate = {
        "hypothesis_id": "HYP_STRUCTURAL_RESONANCE", "tier": "PRIMARY_CANDIDATE",
        "matched_rules": ["CRITICAL_RULE"], "mechanism_record": {"v40_ranking": {"first_candidate_blocked": suppressed}},
    }
    hit = dict(rule_id="CRITICAL_RULE", severity="CRITICAL", triggered_metrics={"axis": "V"},
               candidate_hypothesis_ids=[candidate["hypothesis_id"]])
    result = {
        "engine_version": VERSION,
        "triaxial_bundle_audit": {
            "status": "PASS", "primary_axis": "V", "axis_audits": {"V": audit},
            "axis_vel_rms_mm_s": {"V": value},
        },
        "diagnostic_v40": {"waveform_metrics": {"V": {
            "sample_rate_hz": 4096.0, "velocity_rms_10_1000_mm_s": value,
        }}},
        "snapshot_sentinel": {
            "point_states": states, "ambient_temp_c": temperature - 8.5 if cold else None,
            "steady_summary": {
                "steady_points": states.count("running_steady"), "temp_p50_c": temperature,
                "vel_p50_mm_s": peak - 0.4, "net_temp_rise_c": 8.5 if cold else None,
            },
        },
        "multiband_joint_rules": {"rule_hits": [hit] if primary else []},
        "fault_hypothesis_inference": {"ranked_hypotheses": [candidate] if primary else []},
        "waveform_snapshot_alignment": {
            "matched": False,
            "waveform_timestamp": (START + timedelta(minutes=capture_minute)).isoformat(),
        },
    }
    asset = {"component_role": "recip"} if family == RECIP else {}
    policy = resolve_family_policy({"family": family}, asset, engine_version=VERSION).to_dict()
    joint = build_joint_trend_spectrum_evidence(
        result, points, family_policy=policy, engine_version=VERSION, asset_metadata=metadata,
    )
    result["joint_trend_spectrum_evidence"] = joint
    return result, joint["risk_assessment"], joint["window_split"]["high_value_coverage"]


def test_absolute_floor_and_actual_steady_high_value_match():
    result, risk, coverage = _case(24.96)
    decision = operating_decision(result)
    assert risk["risk_level"] == "CRITICAL" and risk["risk_display_label"] == "高风险"
    assert decision["code"] == "URGENT_REVIEW"
    assert "评估降载或停机" in decision["action"]
    assert risk["temperature_label"] == "稳态温度 61.1 °C（缺冷机基线，净温升待核）"
    assert coverage["status"] == "HIGH_VALUE_SAME_REGIME_COVERED"
    assert coverage["axis"] == "V" and coverage["amplitude_ratio"] == pytest.approx(24.96 / 25.)


def test_family_defaults_and_planned_maintenance_regression():
    result, risk, _ = _case(5.32, peak=5.72, temperature=49.0, cold=True)
    assert risk["risk_display_label"] == "中偏高风险"
    assert risk["temperature_label"] == "稳态温度 49.0 °C（净温升 ΔT = 8.5 °C）"
    assert operating_decision(result)["code"] == "PRIORITY_RECHECK"
    assert "计划检修" in operating_decision(result)["action"]
    _, pulse_risk, _ = _case(13.0, peak=13.0, family=RECIP)
    assert pulse_risk["risk_level"] == "MODERATE"
    assert pulse_risk["velocity_critical_floor_mm_s"] > 15.0
    policy = resolve_family_policy({"family": DIRECT, "velocity_high_alert_mm_s": 9,
                                    "velocity_critical_floor_mm_s": 14}, {}, engine_version=VERSION)
    assert (policy.velocity_high_alert_mm_s, policy.velocity_critical_floor_mm_s) == (9., 14.)


@pytest.mark.parametrize("quality", [
    {"units_confirmed": False}, {"clipping_suspected": True}, {"sensor_detached": True},
    {"ac_rms": 0.}, {"timebase_conflict": True},
])
def test_r0_rejects_bad_motion_without_overriding_verified_trip(quality):
    result, risk, coverage = _case(35., quality=quality, primary=True)
    assert risk["risk_level"] == "UNVERIFIED"
    assert risk["r0"]["rejected_axes"]["V"]
    assert risk["unsuppressed_primary_critical_evidence"] == []
    assert coverage["status"] == "INPUT_NOT_COMPARABLE"
    assert operating_decision(result)["code"] == "VERIFY_DATA"
    assert operating_decision(result, {"stop_mode": "trip", "stop_source": "确认记录"})["code"] == "HOLD_STOP"


def test_primary_evidence_floor_and_suppression():
    result, risk, _ = _case(5.32, peak=5.72, primary=True)
    assert risk["risk_level"] == "HIGH"
    assert risk["unsuppressed_primary_critical_evidence"][0]["axis"] == "V"
    assert operating_decision(result)["code"] == "URGENT_REVIEW"
    result, risk, _ = _case(5.32, peak=5.72, primary=True, suppressed=True)
    assert risk["risk_level"] == "MODERATE"
    assert operating_decision(result)["code"] == "PRIORITY_RECHECK"


@pytest.mark.parametrize(("wave_value", "capture_minute", "status"), [
    (22.5, 17, "HIGH_VALUE_SAME_REGIME_COVERED"),
    (20.0, 17, "INTERMEDIATE_VALUE_COVERAGE"),
    (17.5, 17, "INTERMEDIATE_VALUE_COVERAGE"),
    (17.49, 17, "LOW_VALUE_PARTIAL_COVERAGE"),
    (25.0, 50, "WAVEFORM_OUTSIDE_STEADY"),
])
def test_coverage_bands_and_no_extrapolation(wave_value, capture_minute, status):
    _, risk, coverage = _case(wave_value, capture_minute=capture_minute, temperature=None)
    assert coverage["status"] == status
    assert risk["temperature_label"] == "温度未测"


def test_explicit_trend_peak_statistic_blocks_rms_coverage():
    _, _, coverage = _case(24.96, metadata={"trend_velocity_statistic": "PEAK"})
    assert coverage["status"] == "INPUT_NOT_COMPARABLE"


def test_flat_rail_saturation_distinguished_from_smooth_sinusoid():
    rate = 4096
    times = np.arange(rate) / rate
    smooth = np.sin(2 * np.pi * 24 * times)
    settings = FormatAuditConfig(structured_saturation=True)

    def audit(values):
        source = ["time_s,m/s²", *(f"{t},{a}" for t, a in zip(times, values))]
        return audit_waveform_csv(source, nominal_fs=rate, config=settings)[0]

    assert not audit(smooth).clipping_suspected
    assert audit(np.clip(smooth, -.7, .7)).clipping_suspected
