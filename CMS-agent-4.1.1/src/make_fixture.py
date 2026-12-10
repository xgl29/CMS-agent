"""Generate a deterministic synthetic pump input, unrelated to the plant alarm snapshots."""
from datetime import datetime, timedelta, timezone
import csv
import hashlib
from pathlib import Path
import numpy as np
from replay import ROOT, write_json


def generate(out):
    out.mkdir(parents=True,exist_ok=True)
    rng=np.random.default_rng(20261121)
    fs=8192
    t=np.arange(2*fs)/fs
    fr=35.
    vel=4*np.sin(2*np.pi*fr*t)+2*np.sin(2*np.pi*2*fr*t)+7*np.sin(2*np.pi*310*t)+rng.normal(0,.13,t.size)
    acc=(1+.55*np.sin(2*np.pi*105*t))*np.sin(2*np.pi*2100*t)+rng.normal(0,.15,t.size)
    np.savez_compressed(out/"demo_pump.npz",velocity_v=vel,acc_v=acc)
    sha=hashlib.sha256((out/"demo_pump.npz").read_bytes()).hexdigest()
    states=["off","transient","steady","steady","steady","unloaded","off"]
    start=datetime(2026,11,1,8,tzinfo=timezone(timedelta(hours=8)))
    rows=[]
    for i,state in enumerate(states):
        row={"event_id":f"DEMO-{i+1:02d}","asset_id":"SIM-PUMP-01","point_id":"MOTOR-DE","source":"合成演示",
             "time":(start+timedelta(minutes=20*i)).isoformat(),"state":state,"rpm":2100 if state=="steady" else None,
             "rpm_source":"tachometer" if i==2 else None}
        if i in (2,3):
            row["wave"]={k:row[k] for k in ("asset_id","point_id","time")}
            row["wave"].update(file="demo_pump.npz",sha256=sha,fs=fs,quality="validated",velocity_unit="mm/s",acc_unit="m/s²")
            row.update(velocity_band=[5,1000],demod_band=[1650,2550],bearing_orders={"BPFO":3.0,"BPFI":4.9,"BSF":2.1,"FTF":.4})
        if i==4:
            row["rpm_source"]="tachometer"
        rows.append(row)
    write_json(out/"events.json",rows)
    with (out/"demo_trend.csv").open("w",newline="",encoding="utf-8-sig") as fh:
        wr=csv.writer(fh)
        wr.writerow(["event_id","time","state","velocity_v_rms_mm_s","source"])
        values=[.06,2.7,float(np.std(vel)),5.83,5.61,1.52,.07]
        for row,val in zip(rows,values):
            wr.writerow([row["event_id"],row["time"],row["state"],val,"合成演示"])


if __name__=="__main__":
    generate(ROOT/"data")
