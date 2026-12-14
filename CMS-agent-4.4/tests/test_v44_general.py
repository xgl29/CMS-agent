from datetime import datetime, timedelta
import numpy as np
import pytest
from fault_hypothesis_engine import run_flexible_diagnosis_pipeline as run
from snapshot_sentinel_operator import SnapshotPoint


def points(speed=1, hf=20, interval=10):
    return [SnapshotPoint((datetime(2026,1,1)+timedelta(minutes=interval*i)).isoformat(),
                          vel_a=speed,vel_v=.8,vel_h=.9,hf_acc_a=hf,temp_c=30) for i in range(72)]


def waves():
    t=np.arange(8192)/8192
    return {k:["time_s,acc_m_s2"]+[f"{s:.10f},{v:.10f}" for s,v in zip(t,
        .18*np.sin(30*np.pi*t+i)+np.sin(60*np.pi*t+.2*i))] for i,k in enumerate("VAH")}


def test_g01():
    assert run({},84,snapshot_source=points())["engine_version"]=="4.3"


def test_g02():
    def low(**meta):
        return run(waves(),84,engine_version="4.4",asset_metadata=meta)["diagnostic_v40"]["low_frequency_orders"]
    x=low()
    assert x["ambiguous"] and np.allclose(sorted(x["candidate_hz"])[:2],[15,30],atol=.2)
    assert low(measured_rpm=900)["shaft_frequency_hz"]==15


def test_g03():
    r=run({},84,snapshot_source=points(),engine_version="4.4")
    q=r["joint_trend_spectrum_evidence"]["risk_assessment"]
    assert (q["risk_level"],q["risk_display_label"],r["operating_decision"]["code"])==("MODERATE","中度关注","PRIORITY_RECHECK")


@pytest.mark.parametrize("interval",[10,20])
def test_g04(interval):
    meta=dict(trend_contract=dict(unit="mm/s",band_hz=[10,1000],algorithm="RMS",confirmed=True,
                                  urgent_mm_s=15,interval_min=interval,valid_axes=["A"],running=True))
    def code(rows,**extra):
        return run({},84,snapshot_source=rows,engine_version="4.4",asset_metadata={**meta,**extra})["operating_decision"]["code"]
    p=points(18,1,interval)
    assert code(p)=="URGENT_REVIEW"
    assert code(p,trend_contract={}) not in ("STOP","URGENT_REVIEW")
    assert code(p,stop_mode="trip",stop_source="PLC")=="HOLD_STOP"
    assert code(p,stop_mode="field_stop",stop_source="log")=="STOP"
    for i,x in enumerate(p):
        if i%3==2: x.vel_a=None
    assert code(p)!="URGENT_REVIEW"

