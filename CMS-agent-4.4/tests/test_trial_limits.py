import numpy as np
import pytest
from core.trial import velocity_fact,electric_allowed
from core.signal_ops import waveform_metrics
from test_v44_general import run,waves
from test_wind_mechanisms import fixture,analyze,excite
from extensions.wind_2ts_main_bearing.src.acquisition import angle,convert,direct,tracked


@pytest.mark.parametrize("n,hz,other",[(8192,10,0),(8192,1000,0),(8191,22.4,0),(5001,23,24),(5111,25,0)])
def test_energy(n,hz,other):
    t=np.arange(n)/8192
    x=np.sin(2*np.pi*hz*t)+.1*np.sin(2*np.pi*other*t)
    fact=velocity_fact(x,8192)
    assert fact["total_rms"]==pytest.approx(waveform_metrics(x,8192)["velocity_rms_10_1000_mm_s"],rel=1e-6)
    assert fact["share"]==pytest.approx((fact["band_rms"]/fact["total_rms"])**2,rel=1e-6)
    if n==8192:
        assert fact["grid_rms"]==pytest.approx(1000/(2*np.pi*hz*np.sqrt(2)),rel=.02)


def test_defaults_and_stop_boundary():
    x=waves()
    def trial(version=None,**meta):
        return run(x,84,engine_version=version,asset_metadata=meta,include_v40_plot_series=False)
    assert trial()["operating_decision"]==trial("4.3")["operating_decision"]
    r=trial("4.4")
    v=r["joint_trend_spectrum_evidence"]["risk_assessment"]["r0"]["valid_waveform_rms_by_axis"]["A"]
    rule=dict(stop_mode="single_window",stop_source="simulation",stop_axis="A")
    assert trial("4.4",stop_limit=v,**rule)["operating_decision"]["code"]=="STOP"
    assert trial("4.4",stop_limit=v+.0001,**rule)["operating_decision"]["code"]!="STOP"
    assert not r["fault_hypothesis_inference"]["ranked_hypotheses"]
    assert run(x,2,engine_version="4.4")["observations"]


@pytest.mark.parametrize("role,drive,line,ok",[("motor","fixed",50,True),("motor","vfd",50,False),
                                              ("fluid","fixed",50,False),("motor","fixed",None,False)])
def test_electric_scope(role,drive,line,ok):
    assert electric_allowed(dict(component_role=role,motor_drive=drive,mains_hz=line))==ok


def test_variable_tracking():
    fs=4000
    t=np.arange(90*fs+1)/fs
    ref=dict(kind="series",axis_id="generator",ratio=100,clock="test",source="sim",missing=False,
             quality="verified",direction=1,time_s=[0,90])
    a,m=angle(len(t),fs,ref,rpm=[650,950])
    assert abs(m["revolutions"]-12)<1e-6
    with pytest.raises(ValueError):
        angle(len(t),fs,ref,rpm=[650,950],scada=15)
    f,y,info=tracked(np.cos(2*np.pi*18.5*a)+.5*np.cos(2*np.pi*37*a),fs,a,40)
    assert abs(f[y.argmax()]-18.5)<=.5*info["df_order"]
    assert max(y[abs(f-37)<.15])>.4


def test_response_and_calibration():
    x=.5*np.cos(2*np.pi*np.arange(1024)/64)+8
    y,_=convert(x,dict(unit="V",mv_g=500))
    assert y.max()==pytest.approx(9.80665)
    assert np.array_equal(convert(y,dict(unit="m/s²",converted=True))[0],y)
    with pytest.raises(ValueError): convert(x,dict(unit="V",mv_g=500,converted=True))
    with pytest.raises(ValueError): convert(x.clip(7.7,8.3),dict(unit="V",mv_g=500))
    assert [direct([r,r],[.1,2500])["1P"]["status"] for r in (5,6,8,12,17)]==["带外","受限","受限","已测","已测"]


@pytest.mark.parametrize("count",[2,7,8])
def test_isolated_channel(count):
    ctx,p,t=fixture(channels=count)
    ctx.signals["F_9H"]+=excite(t,26.862)
    ctx.signals["F_12V"]*=0
    out=analyze(ctx,p)
    assert out.hypotheses[0]["id"]=="BPFO" and not out.r0_audit["array_ok"]
    assert out.regime_assessment["temperature_status"]=="未测"
    p["chain_hz"]=[500,530]
    assert not analyze(ctx,p).hypotheses


def test_common_contamination():
    ctx,p,t=fixture()
    ctx.signals["F_7L"]+=excite(t,22.815)
    for x in ctx.signals.values():
        x[20000:20008]+=30*np.sin(np.arange(8)*1.6)
    out=analyze(ctx,p)
    assert out.wavefront_stats["wavefront_event_count"]>0
    row=out.to_dict()["per_bearing"]["front"]["channels"]["F_7L"]
    assert row["raw"]["matches"] and "clean" in row
    p["sync"]["verified"]=False
    assert not analyze(ctx,p).wavefront_stats

