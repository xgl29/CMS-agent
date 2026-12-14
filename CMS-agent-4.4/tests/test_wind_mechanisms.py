"""Deterministic synthetic observations. No fault labels are inferred from these fixtures."""
import numpy as np
import pytest
from extensions.protocol import DiagnosisContext
from extensions.wind_2ts_main_bearing.src.plugin_entry import Wind2TSMainBearingPlugin
from extensions.wind_2ts_main_bearing.src.trial import analyze,geometry


def fixture(seed=0,fs=4000,seconds=30,channels=8):
    profile=Wind2TSMainBearingPlugin().trial_preset()["config"]
    for k,item in profile["calibration"].items():
        item.update(verified=True,calibration_id="sim-"+k)
    profile.update(chain_hz=[.1,2500],sync=dict(verified=True,clock="test",max_skew_s=0))
    ref=dict(axis_id="main",ratio=1,ppr=1,source="sim",clock="test",missing=False,quality="verified",
             kind="pulses",direction=1)
    rng=np.random.default_rng(seed)
    t=np.arange(fs*seconds)/fs
    waves={k:rng.normal(0,.08,len(t)) for k in list(profile["wiring"].values())[:channels]}
    ctx=DiagnosisContext("WT-03",fs,waves,profile_override=profile,shaft_reference=ref,
         tacho_pulse_indices=np.arange(0,len(t)+1,fs*5),scada=dict(rpm=12,active_power_mw=3.6))
    return ctx,profile,t


def excite(t,order,carrier=1050):
    return np.sin(2*np.pi*carrier*t)*(1+.65*np.cos(2*np.pi*.2*order*t))


@pytest.mark.parametrize("seed",range(32))
def test_w03_w04(seed):
    ctx,p,t=fixture(seed)
    assert not analyze(ctx,p).hypotheses
    ctx.signals["F_7L"]*=2
    out=analyze(ctx,p)
    assert not out.hypotheses and out.spatial_localization["observations"]


@pytest.mark.parametrize("family",["BPFO","BPFI","2xBSF"])
def test_w05(family):
    ctx,p,t=fixture()
    ctx.signals["F_7L"]+=excite(t,geometry(p)["front"]["orders"][family])
    assert [h["id"] for h in analyze(ctx,p).hypotheses]==[family]


def test_w06():
    ctx,p,t=fixture()
    p["mesh_reference"]=dict(verified=True,source="simulation",order=108)
    ctx.signals["F_7L"]+=excite(t,22.815)*(1+.4*np.sin(2*np.pi*.48*.2*t))
    for k in ctx.signals:
        if k.startswith("R"):
            ctx.signals[k]+=3*excite(t,108)
    out=analyze(ctx,p)
    assert out.hypotheses[0]["id"]=="2xBSF"
    assert out.to_dict()["per_bearing"]["rear"]["interference_candidates"]


@pytest.mark.parametrize("carrier,ok",[(1050,True),(1450,True),(2200,False),(4100,False),(1198,False)])
def test_w08(carrier,ok):
    ctx,p,t=fixture(fs=12800,channels=2)
    ctx.signals["F_9H"]+=excite(t,22.815,carrier)
    out=analyze(ctx,p)
    assert bool(out.hypotheses)==ok
    assert not out.r0_audit["array_ok"]

