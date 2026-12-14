import numpy as np
import pytest
from test_v44_general import run,waves
from core.trial import exclusion


@pytest.mark.parametrize("template",[84,2,34])
def test_actual_drive_precedes_template(template):
    t=np.arange(8192)/8192
    x={k:["time_s,acc_m_s2"]+[f"{s:.10f},{v:.10f}" for s,v in zip(t,
        2*np.sin(40*np.pi*t+i)+1.4*np.sin(56*np.pi*t+.2*i))] for i,k in enumerate("VAH")}
    for drive in ["unknown","belt"]:
        r=run(x,template,engine_version="4.4",asset_metadata={"component_role":"motor","drive_type":drive,"measured_rpm":1200},include_v40_plot_series=False)
        ids=[h["hypothesis_id"] for h in r["fault_hypothesis_inference"]["ranked_hypotheses"]]
        assert ("HYP_BELT_SLIP_ECCENTRIC" in ids)==(drive=="belt")
        assert "HYP_STRUCTURAL_RESONANCE" not in ids


def test_independent_response_required():
    d=dict(low_frequency_orders={"shaft_frequency_hz":25})
    assert exclusion("HYP_STRUCTURAL_RESONANCE",d,{})
    assert not exclusion("HYP_STRUCTURAL_RESONANCE",d,{"modal_test_verified":True})
    r=run(waves(),84,engine_version="4.4",asset_metadata=dict(measured_rpm=900,rpm_same_window=False))
    assert r["diagnostic_v40"]["low_frequency_orders"]["shaft_source"]=="UNRESOLVED"

