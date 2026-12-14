import hashlib
import platform
import numpy as np
import scipy
from app.services.storage import write_json
from app.services.diagnosis_service import json_ready


def fingerprints(ctx):
    streams={**ctx.signals,"$rpm":ctx.rpm_series,"$pulses":ctx.tacho_pulse_indices}
    return {k:hashlib.sha256(np.asarray(x,dtype="<f8").tobytes()).hexdigest() for k,x in streams.items() if x is not None}


def archive(folder,result,ctx,profile,payload):
    meta=dict(schema_version="4.4",equipment_id=ctx.equipment_id,fs_hz=ctx.fs_hz,
        input_sha256=fingerprints(ctx),shaft_reference=ctx.shaft_reference or profile.get("shaft_reference"),
        mean_rpm=ctx.mean_rpm,mode=ctx.mode.value,scada=ctx.scada,historical_samples=ctx.historical_samples,
        batch=payload.get("batch_header"),frames=payload.get("frames"),mapping=profile.get("wiring"),
        replay="需要原始输入及同版配置，按通道哈希校验，未存储原波形",
        native_points_required=bool(payload.get("native_points")))
    env=dict(python=platform.python_version(),numpy=np.__version__,scipy=scipy.__version__,plugin=result.plugin_version)
    for name,obj in (("result",result.to_dict()),("resolved_profile",profile),("input_manifest",meta),
                     ("evidence",dict(r0=result.r0_audit,spatial=result.spatial_localization,regime=result.regime_assessment,
                                      wavefront=result.wavefront_stats)),("environment",env)):
        write_json(folder/(name+".json"),json_ready(obj))

