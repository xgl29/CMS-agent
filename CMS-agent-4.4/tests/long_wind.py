"""Run one case per interpreter to measure the Windows process peak working set."""
import ctypes
import io
import json
from pathlib import Path
import sys
import time
import numpy as np
from test_wind_mechanisms import fixture,analyze
from app.services.continuous import read,write
from app.api.extension_routes import _context


def peak():
    if sys.platform=="win32":
        stats=(ctypes.c_size_t*12)()
        ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1),ctypes.byref(stats),ctypes.sizeof(stats))
        return stats[1]/2**20
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024


def run(seconds):
    fs=12800
    n=fs*seconds
    t=np.arange(n)/fs
    ctx,p,_=fixture(seconds=5)
    p.update(calibration_version="cfg")
    p["oem"]={"front":dict(orders={"2xBSF":18.5},version="fixture",verified=True)}
    ref=dict(ctx.shaft_reference,kind="series")
    meta=dict(batch="long",clock="test",calibration_id="cfg",started_at="2026-01-01T00:00:00Z",shaft_reference=ref)
    matrix=np.empty((n,9),dtype="<f4")
    rng=np.random.default_rng(815)
    for i in range(8):
        matrix[:,i]=rng.normal(0,.05,n)
    matrix[:,2]+=np.sin(2*np.pi*1050*t)*(1+.6*np.cos(2*np.pi*18.5*5/60*t))
    matrix[:,8]=5
    buf=io.BytesIO()
    write(buf,matrix,list(p["wiring"])+["rpm"],fs,meta)
    start=time.perf_counter()
    buf.seek(0)
    batch=read(buf)
    c=_context(batch,p)
    assert np.array_equal(c.signals["CH03"],matrix[:,2])
    r=analyze(c,p)
    duration=time.perf_counter()-start
    row=r.to_dict()["per_bearing"]["front"]["channels"]["F_7L"]["raw"]
    # Independent whole-window input bypasses framing and runs the same endpoint on one unmixed channel.
    ctx.signals={"F_7L":matrix[:,2]}
    ctx.fs_hz=fs
    ctx.shaft_reference=ref
    ctx.tacho_pulse_indices=None
    ctx.rpm_series=matrix[:,8]
    ctx.scada={}
    base=analyze(ctx,p).to_dict()["per_bearing"]["front"]["channels"]["F_7L"]["raw"]
    a,b=row["matches"][0],base["matches"][0]
    turns=row["tracking"]["effective_turns"]
    result=dict(seconds=seconds,fs=fs,channels=8,elapsed_s=duration,peak_mib=peak(),effective_turns=turns,
        amplitude_relative_error=abs(a["amplitude"]/b["amplitude"]-1),order_diff=abs(a["order"]-b["order"]),
        order=a["order"],peak_amplitude=a["amplitude"],same_peaks=row["peaks"]==base["peaks"])
    print(result,flush=True)
    assert result["same_peaks"] and result["order_diff"]<=.5/turns and result["amplitude_relative_error"]<=.02
    Path(f"reports/v44/long-{seconds}.json").write_text(json.dumps(result,indent=2),encoding="utf8")


if __name__=="__main__":
    run(int(sys.argv[1]))

