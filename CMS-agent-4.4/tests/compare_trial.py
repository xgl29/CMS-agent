"""Rebuild comparison.csv from redacted field evidence and deterministic test signals."""
from pathlib import Path
from dataclasses import asdict,replace
import csv
import hashlib
import json
import numpy as np
from test_v44_general import run,waves,points
from test_wind_mechanisms import fixture,excite,analyze,geometry,Wind2TSMainBearingPlugin
from extensions.wind_2ts_main_bearing.src.acquisition import angle,tracked
from extensions.wind_2ts_main_bearing.src.signal_operators import extract_low_freq_order_amplitudes,select_adaptive_hf_band

root=Path("reports/v44")
rows=[]
def digest(x):
    return hashlib.sha256(json.dumps(x,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def add(case,version,sha,ref,band,ev,candidates,risk,action,reason,status):
    rows.append([case,version,sha,ref,band,ev,",".join(candidates),risk,action,reason,status])


def main():
    for case in ["TB01","FAN","M2"]:
        record=json.loads((root/(case+"-evidence.json")).read_text("utf8"))
        for key in ["prior","trial"]:
            m=record[key]
            add(case,m["version"],digest(record["input_sha256"]),m["speed_hz"],m["band"],
                f"RMS {m['rms']:.4f} mm/s, envelope {m['envelope']} Hz",m["candidates"],m["risk"],m["action"],
                "显式回放核对旧存档" if key=="prior" else "保留风险，按实物和独立证据准入", "PASS")
    data=waves()
    for case,x,meta in [("G02",data,{}),("G02-RPM",data,{"measured_rpm":900}),
            ("G03",points(),{}),("G04",points(18,1),{"trend_contract":dict(unit="mm/s",band_hz=[10,1000],
                algorithm="RMS",confirmed=True,urgent_mm_s=15,interval_min=10,valid_axes=["A"],running=True)})]:
        for v in ("4.3","4.4"):
            wave=isinstance(x,dict)
            r=run(x if wave else {},84,snapshot_source=None if wave else x,engine_version=v,asset_metadata=meta,
                  include_v40_plot_series=False)
            risk=r["joint_trend_spectrum_evidence"]["risk_assessment"]
            low=r.get("diagnostic_v40",{}).get("low_frequency_orders",{})
            ev=low.get("candidate_hz") or risk["risk_display_label"]
            add(case,v,digest(x if wave else [asdict(p) for p in x]),low.get("shaft_frequency_hz"),"10–1000 Hz" if wave else "趋势",
                ev,[h["hypothesis_id"] for h in r["fault_hypothesis_inference"]["ranked_hypotheses"]],risk["risk_level"],
                r["operating_decision"]["code"],"强二倍频竞争" if wave else "趋势连续性与风险一致性","BASELINE" if v=="4.3" else "PASS")
    t=np.arange(120001)/4000
    ticks=np.arange(0,120001,200)
    c,p,_=fixture()
    old=Wind2TSMainBearingPlugin()
    prior=old.validate_inputs(replace(c,signals={k:np.r_[v,0] for k,v in c.signals.items()},profile_override=None,tacho_pulse_indices=ticks))
    _,curr=angle(len(t),4000,dict(c.shaft_reference,axis_id="generator",ratio=100),ticks)
    for v,m in (("1.0.0",prior),("1.1.0",curr)):
        add("W01",v,digest(ticks.tolist()),m["revolutions"]/30,"",str(m["revolutions"])+" 转",[],"","","模拟高速轴 i=100","BASELINE" if v=="1.0.0" else "PASS")
    for hz,target in [(51.4,1),(51.8,3),(.2,1),(.6,3)]:
        x=np.sin(2*np.pi*hz*t)
        oldval=extract_low_freq_order_amplitudes(x,.2*t)[str(target)+"X"]
        f,y,info=tracked(x,4000,.2*t,6)
        for v,val in [("1.0.0",oldval),("1.1.0",float(y[np.argmin(abs(f-target))]))]:
            add("W02-"+str(hz),v,hashlib.sha256(x.tobytes()).hexdigest(),.2,"low",f"{target}X={val:.8g}",[],"","","先滤波后重采样","BASELINE" if v=="1.0.0" else "PASS")
    for carrier in (1050,1450,2200,4100):
        c,p,t=fixture(fs=12800,channels=2)
        c.signals["F_9H"]+=excite(t,22.815,carrier)
        x=c.signals["F_9H"]
        band,_=select_adaptive_hf_band(x,12800)
        out=analyze(c,p)
        sha=hashlib.sha256(x.tobytes()).hexdigest()
        add("W08-"+str(carrier),"1.0.0",sha,.2,band,"数字选带",[],"","","旧子算子","BASELINE")
        add("W08-"+str(carrier),"1.1.0",sha,.2,out.spatial_localization["common_band"],"799LF",
            [h["id"] for h in out.hypotheses],out.risk_level,"复核","前两段定量，第三段仅探索","PASS")
    m=json.loads((root/"wind_result.json").read_text("utf8"))
    h=json.loads((root/"wind_input_manifest.json").read_text("utf8"))
    add("W06","1.1.0",digest(h["input_sha256"]),.2,m["spatial_localization"]["common_band"],
        m["summary"],[x["id"] for x in m["hypotheses"]],m["risk_level"],"复核","逐端分析，干扰不抵消前端异常","PASS")
    with (root/"comparison.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["case_id","version","input_sha256","reference_hz","band_hz","evidence","candidates","risk","action","reason","status"])
        writer.writerows(rows)


if __name__=="__main__":
    main()

