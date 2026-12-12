import pytest
from operating_decision import operating_decision


def sample(value=3., tier="高度关注"):
    return {"triaxial_bundle_audit": {"status":"PASS","axis_audits":{"H":{"status":"PASS"}}},
            "diagnostic_v40":{"waveform_metrics":{"H":{"sample_rate_hz":24000, "velocity_rms_10_1000_mm_s":value}}},
            "joint_trend_spectrum_evidence":{"risk_assessment":{"risk_tier":tier}}}


def rule():
    return dict(stop_mode="single_window", stop_axis="H", stop_limit=3., stop_source="测试规程 H 通道")


def test_reference_and_unsigned_rules():
    assert operating_decision(sample(30.))["code"] == "URGENT_REVIEW"
    for mode in ("field_stop","trip","single_window"):
        with pytest.raises(ValueError):
            operating_decision(sample(), {"stop_mode":mode})


def test_limit_and_matching_channel():
    assert operating_decision(sample(),rule())["code"] == "STOP"
    assert operating_decision(sample(2.999),rule())["code"] == "URGENT_REVIEW"
    assert operating_decision(sample(),dict(rule(),stop_axis="V"))["code"] == "VERIFY_DATA"
    data = sample()
    data["diagnostic_v40"]["waveform_metrics"]["H"]["sample_rate_hz"] = 1200
    assert operating_decision(data,rule())["code"] == "VERIFY_DATA"


def test_quality_and_protection_priority():
    data = sample()
    data["triaxial_bundle_audit"]["status"] = "DUPLICATE_CHANNEL_BLOCK"
    assert operating_decision(data,rule())["code"] == "VERIFY_DATA"
    assert operating_decision(data,{"stop_mode":"trip","stop_source":"试验事件"})["code"] == "HOLD_STOP"
    assert operating_decision({},{"stop_mode":"field_stop","stop_source":"试验记录"})["code"] == "STOP"
    assert operating_decision({})["severity"] == "待定"
