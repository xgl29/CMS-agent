"""Check archived trial extension result against the user-supplied original file."""
from pathlib import Path
import argparse
import sys
import json
import math
sys.path.insert(0,str(Path(__file__).parent/"src"))
from app.services.extension_inputs import uploaded_record
from app.services.run_evidence import fingerprints
from app.services.storage import read_json
from app.api.extension_routes import _context
from app.services.diagnosis_service import json_ready
from extensions.wind_2ts_main_bearing.src.plugin_entry import Wind2TSMainBearingPlugin
from starlette.datastructures import UploadFile


def compare(x,y,key="root"):
    if isinstance(x,dict) and isinstance(y,dict) and x.keys()==y.keys():
        for k in x:
            compare(x[k],y[k],key+"."+k)
    elif isinstance(x,list) and isinstance(y,list) and len(x)==len(y):
        for i,(a,b) in enumerate(zip(x,y)):
            compare(a,b,f"{key}[{i}]")
    elif type(x) in (float,int) and type(y) in (float,int) and math.isclose(x,y,rel_tol=1e-6,abs_tol=1e-8):
        return
    elif x!=y or type(x)!=type(y):
        raise ValueError(f"回放不一致 {key}")


def replay(folder,source):
    meta=read_json(folder/"input_manifest.json")
    profile=read_json(folder/"resolved_profile.json")
    prior=read_json(folder/"result.json")
    if prior["plugin_version"]!="1.1.0" or meta["mode"]!="extension_only":
        raise ValueError("此独立回放器只接受 1.1.0 专用模式，原生对照请通过原接口复验")
    with source.open("rb") as f:
        payload=uploaded_record(UploadFile(f,filename=source.name,size=source.stat().st_size))
    payload.update({k:meta[k] for k in ("equipment_id","shaft_reference","mean_rpm","mode","scada","historical_samples")})
    payload["fs_override"]=meta["fs_hz"]
    ctx=_context(payload,profile)
    compare(meta["input_sha256"],fingerprints(ctx))
    compare(meta.get("frames"),payload.get("frames"))
    compare(prior,json_ready(Wind2TSMainBearingPlugin().diagnose(ctx).to_dict()))
    print("输入哈希、枚举、判据、动作及数值复验通过")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("source",type=Path)
    args=parser.parse_args()
    replay(args.folder,args.source)

