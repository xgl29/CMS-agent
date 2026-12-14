"""CMS1 framed float32 input. No frame is filtered or classified on its own."""
import hashlib
import json
import math
import numpy as np


class ContinuousBatch(dict):
    """Only constructed after frame validation. JSON keys cannot bypass CSV limits."""


def line(stream):
    raw=stream.readline(65537)
    if len(raw)>65536 or not raw.endswith(b"\n"):
        raise ValueError("批次中断或头部超长，请从原连续缓存恢复")
    obj=json.loads(raw)
    if not isinstance(obj,dict):
        raise ValueError("分块描述须为 JSON 对象")
    return obj


def read(stream):
    header=line(stream)
    n=header.get("samples")
    names=header.get("columns",[])
    fs=header.get("fs_hz")
    if (header.get("format")!="CMS1" or not all(header.get(k) for k in ("batch","clock","calibration_id","started_at"))
        or not isinstance(n,int) or not 32<=n<=4_000_000 or not isinstance(names,list) or not 1<=len(names)<=10
        or not all(isinstance(s,str) and 0<len(s)<81 for s in names) or len(set(names))!=len(names)
        or not isinstance(fs,(float,int)) or not 1<=fs<=100000):
        raise ValueError("长窗格式、时钟、校准或容量不符合 CMS1")
    buf=np.empty((n,len(names)),dtype="<f4")
    offset=seq=0
    frames=[]
    while offset<n:
        part=line(stream)
        if any(part.get(k)!=header[k] for k in ("batch","clock","calibration_id")):
            raise ValueError("分块时钟、批次或校准变化")
        if part.get("seq")!=seq:
            raise ValueError("分块重复" if part.get("seq")==seq-1 else "分块乱序")
        if part.get("start")!=offset:
            raise ValueError("分块重叠" if part.get("start",-1)<offset else "分块空洞")
        count=part.get("count")
        if not isinstance(count,int) or not 0<count<=min(262144,n-offset) or seq>=4096:
            raise ValueError("分块样点数或分块总数异常")
        for key,index in (("t0",offset),("t1",offset+count-1)):
            if not math.isclose(part.get(key,-1),index/fs,abs_tol=1e-8):
                raise ValueError("分块时刻不连续")
        size=4*len(names)*count
        data=stream.read(size)
        if len(data)!=size or hashlib.sha256(data).hexdigest()!=part.get("sha256"):
            raise ValueError("分块中断或校验和错误，重新提交完整批次")
        buf[offset:offset+count]=np.frombuffer(data,"<f4").reshape(count,-1)
        offset+=count
        seq+=1
        frames.append(part)
    if stream.read(1) or not np.isfinite(buf).all():
        raise ValueError("多余数据或无效样点")
    signals={k:buf[:,i] for i,k in enumerate(names)}
    return ContinuousBatch(fs_hz=fs,signals=signals,rpm_series=signals.pop("rpm",None),
                           shaft_reference=header.get("shaft_reference"),batch_header=header,frames=frames)


def write(stream,matrix,names,fs,meta,block=131072):
    """Write from a contiguous sample-by-channel array or memory map."""
    def emit(row):
        stream.write((json.dumps(row,ensure_ascii=False)+"\n").encode())
    emit(dict(meta,format="CMS1",samples=len(matrix),columns=names,fs_hz=fs))
    common={k:meta[k] for k in ("batch","clock","calibration_id")}
    for seq,start in enumerate(range(0,len(matrix),block)):
        chunk=np.asarray(matrix[start:start+block],dtype="<f4")
        data=chunk.tobytes()
        emit(dict(common,seq=seq,start=start,count=len(chunk),t0=start/fs,t1=(start+len(chunk)-1)/fs,
                  sha256=hashlib.sha256(data).hexdigest()))
        stream.write(data)

