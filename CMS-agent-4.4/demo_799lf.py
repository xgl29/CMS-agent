import json,sys,shutil
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import create_app
from replay_trial import replay
sys.path[:0]=[str(Path(__file__).parent/"tests"),str(Path(__file__).parent/"src")]
from test_wind_mechanisms import fixture,excite
from app.services.continuous import write
import numpy as np
from tempfile import TemporaryDirectory
root=Path(__file__).resolve().parent
report=Path(sys.argv[1]) if len(sys.argv)>1 else root/"reports"/"wind-example"
report.mkdir(parents=True,exist_ok=False)
ctx,p,t=fixture()
p.update(calibration_version="fixture",mesh_reference=dict(order=108,verified=True,source="simulation"))
ctx.signals["F_7L"]+=excite(t,22.815)
for k in ctx.signals:
    if k.startswith("R"):
        ctx.signals[k]+=2*excite(t,108)
m=np.stack([*ctx.signals.values(),t*0+12],axis=1)
with TemporaryDirectory() as tmp:
    temp=Path(tmp)
    shutil.copytree(root/"data",temp/"data")
    f=temp/"sim.cms"
    with f.open("wb") as stream:
        write(stream,m,list(p["wiring"])+["rpm"],4000,dict(clock="test",calibration_id="fixture",started_at="2026-01-01T00:00:00Z",
            batch="SIM",shaft_reference=dict(ctx.shaft_reference,kind="series")))
    shutil.copyfile(f,report/"sim.cms")
    with TestClient(create_app(data=temp/"data",sessions=temp/"reports/sessions",design=root/"design"),base_url="http://127.0.0.1") as client:
        url="/api/extensions/wind_2ts_main_bearing"
        x=client.post(url+"/diagnose",data=dict(equipment_id="合成对照 · 前端调制与后端干扰",preset_id=p["profile_id"],profile_override=json.dumps(p)),
            files={"waveform":("sim.cms",f.read_bytes())})
        if x.status_code!=200: raise ValueError(x.text[:250])
        result=x.json()
        folder=temp/"reports/extension_runs"/result["run_id"]
        print(result["risk_level"],result["hypotheses"])
        replay(folder,f)
        for k in ["input_manifest","result","environment","resolved_profile","evidence"]:
            shutil.copyfile(folder/(k+".json"),report/(k+".json"))
        shutil.copyfile(folder/"report.docx",report/"wind.docx")

