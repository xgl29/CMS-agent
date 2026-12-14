from io import BytesIO
import json
import numpy as np
import pytest
from docx import Document
from test_wind_mechanisms import fixture,excite
from test_extension_api import extension_client,WIND
from app.services.continuous import read,write
from engine_versions import migrate_version


def pack():
    ctx,p,t=fixture(channels=2)
    p.update(calibration_version="sim1")
    ctx.signals["F_9H"]+=excite(t,22.815)
    m=np.stack([*ctx.signals.values(),t*0+12],axis=1)
    buf=BytesIO()
    write(buf,m,["CH01","CH02","rpm"],4000,dict(clock="test",calibration_id="sim1",started_at="2026-01-01T00:00:00Z",
          batch="trial",shaft_reference=dict(ctx.shaft_reference,kind="series")),block=20000)
    return p,buf.getvalue()


def test_recovery():
    p,b=pack()
    for data in (b[:-10],b.replace(b'"seq": 1',b'"seq": 0'),b.replace(b'"start": 20000',b'"start": 20001'),
                 b.replace(b'"seq": 1',b'"seq": 2'),b.replace(b'"start": 20000',b'"start": 19999'),b[:-1]+bytes([b[-1]^1])):
        with pytest.raises(ValueError):
            read(BytesIO(data))
    assert read(BytesIO(b))["signals"]["CH01"].size==120000
    assert migrate_version({})["effective_engine"] is None
    assert migrate_version({"legacy_entry":"flexible"})["effective_engine"]=="4.2"


@pytest.mark.parametrize("mode",["extension_only","hybrid_with_native","native_fallback"])
def test_delivery(extension_client,mode):
    p,b=pack()
    query=dict(preset_id=p["profile_id"],profile_override=p)
    preview=extension_client.post(WIND+"/preview",json=query).json()
    response=extension_client.post(WIND+"/diagnose",data=dict(preset_id=p["profile_id"],mode=mode,
        profile_override=json.dumps(p)),files={"waveform":("sim.cms",b)})
    assert response.status_code==200,response.text[:300]
    out=response.json()
    assert out["plugin_version"]=="1.1.0" and out["schema_version"]=="4.4"
    assert out["r0_audit"]["passed"]
    if mode!="native_fallback":
        assert out["kinematics"]==preview["kinematics"] and out["hypotheses"][0]["id"]=="2xBSF"
    doc=Document(BytesIO(extension_client.get(out["word_url"]).content))
    assert len(doc.inline_shapes)==len(out["chart_urls"])
    for key in ["evidence","resolved_profile","result","environment","input_manifest"]:
        record=extension_client.get(out["word_url"].replace("/word","/records/"+key)).json()
        if key=="resolved_profile":
            assert record==preview["resolved_profile"]
        if key=="result":
            assert record["hypotheses"]==out["hypotheses"]

