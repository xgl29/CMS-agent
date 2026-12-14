"""Health records are keyed by identity, provenance, time, regime and metric."""
from collections import Counter
from datetime import datetime
import numpy as np


def instant(x):
    try:
        dt=datetime.fromisoformat(x)
        return dt.timestamp() if dt.tzinfo else None
    except (ValueError,TypeError):
        return None


def regime(row):
    rpm,power=row.get("rpm"),row.get("active_power_mw")
    if rpm is None or power is None or not 5<=rpm<=17 or not 0<=power<=8:
        return None
    return int(rpm//2),int(power)


def assess(key,current,history):
    before=instant(current.get("timestamp"))
    target=regime(current)
    seen=set()
    times=[]
    data=[]
    rejected=Counter()
    for row in history:
        event=row.get("event_id")
        sample=instant(row.get("timestamp"))
        confirmed=instant(row.get("healthy_at"))
        value=row.get("value")
        if not target or target!=regime(row):
            reason="regime"
        elif not all(v is not None and v!="" and row.get(k)==v for k,v in key.items()):
            reason="identity"
        elif not (sample and confirmed and before and sample<=confirmed<before):
            reason="time"
        elif row.get("health")!="healthy" or any(row.get(k) for k in ("alarm","maintenance","sensor_change")):
            reason="health"
        elif not event or event in seen or sample in times:
            reason="duplicate"
        elif not isinstance(value,(int,float)) or not np.isfinite(value) or value<0:
            reason="missing"
        else:
            data.append(value)
            times.append(sample)
            seen.add(event)
            continue
        rejected[reason]+=1
    med=float(np.median(data)) if data else None
    mad=float(np.median(abs(np.array(data)-med))) if data else None
    ready=len(data)>=5 and mad>0
    return dict(key=key,count=len(data),rejected=dict(rejected),usable=ready,
        span_s=max(times)-min(times) if times else None,median=med,mad=mad,
        p95=float(np.percentile(data,95)) if data else None,
        z=(current["value"]-med)/(1.4826*mad) if ready else None)

