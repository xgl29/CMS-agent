"""Trial 799LF front end. All angle arrays are in MAIN-shaft turns."""
import numpy as np
from scipy import integrate, signal

PINS={f"CH{i:02}":s+"_"+p for i,(s,p) in enumerate(
      [(s,p) for s in "FR" for p in ("12V","9H","7L","12A")],1)}
BANDS=((500,1200),(1200,1600),(1600,2400))


def angle(n,fs,ref,ticks=None,rpm=None,mean=None,scada=None):
    if (ref.get("axis_id") not in ("main","generator") or not ref.get("source") or
        ref.get("missing") is not False or ref.get("direction")!=1 or not ref.get("clock")
        or ref.get("quality")!="verified" or not ref.get("ratio")):
        raise ValueError("补核轴名、速比来源、方向、时钟、脉冲完整性及可信度")
    ratio=float(ref["ratio"])
    if not 0<ratio<=10000 or (ref["axis_id"]=="main" and ratio!=1) or (ref["axis_id"]=="generator" and ratio<=1):
        raise ValueError("测速轴速比无效")
    t=np.arange(n)/fs
    kind=ref.get("kind")
    if kind=="pulses":
        ppr=ref.get("ppr")
        if not isinstance(ppr,int) or ppr<=0 or ticks is None or len(ticks)<3:
            raise ValueError("需要 PPR 与至少三个脉冲")
        knots=np.asarray(ticks,dtype=float)/fs
        step=np.diff(knots)
        if (not np.isfinite(knots).all() or min(step)<=0 or knots[0]<0 or knots[-1]>t[-1]+1/fs
            or np.any(abs(step[1:]/step[:-1]-1)>.35) or knots[0]>1.2*step[0] or t[-1]-knots[-1]>1.2*step[-1]):
            raise ValueError("缺脉冲、重复、跳变或时钟覆盖不足")
        speed=60/(ppr*ratio*step)
        turns=np.arange(len(knots))/(ppr*ratio)
        a=np.interp(t,knots,turns,left=np.nan,right=np.nan)
        N=turns[-1]
    elif kind=="series":
        if rpm is None or len(rpm)<2:
            raise ValueError("缺转速序列")
        speed=np.asarray(rpm,float)/ratio
        knots=np.asarray(ref.get("time_s",t),float)
        if len(knots)!=len(speed) or np.any(np.diff(knots)<=0) or abs(knots[0])>1/fs or abs(knots[-1]-t[-1])>1/fs:
            raise ValueError("转速时钟不覆盖波形")
        turns=integrate.cumulative_trapezoid(speed/60,knots,initial=0)
        if len(knots)==n and np.allclose(t,knots,rtol=0,atol=1e-10):
            a=turns
        else:
            idx=np.clip(np.searchsorted(knots,t)-1,0,len(knots)-2)
            dt=t-knots[idx]
            a=turns[idx]+dt*(speed[idx]+np.interp(t,knots,speed))/120
        N=a[-1]-a[0]
    elif kind=="mean" and mean and ref.get("constant_verified"):
        speed=np.array([mean/ratio])
        knots=[0,t[-1]]
        a=t*speed[0]/60
        N=a[-1]
    else:
        raise ValueError("缺同窗可信转角，均值须确认近恒速")
    avg=60*N/(knots[-1]-knots[0])
    if not np.isfinite(speed).all() or speed.min()<4.999 or speed.max()>17.001:
        raise ValueError("转速越界或反向，需连续分段复核")
    if scada and abs(avg/scada-1)>.05:
        raise ValueError("折算主轴转速与 SCADA 不一致")
    return a,dict(revolutions=float(N),rpm=float(avg),rpm_range=[float(speed.min()),float(speed.max())],
                  coverage_s=[float(knots[0]),float(knots[-1])],approximate=kind=="mean",
                  angle_error_turns=ref.get("error_turns"),shaft_reference=f"{ref['axis_id']} / {kind} / i={ratio:g}")


def tracked(x,fs,a,max_order):
    """Filter before interpolation. N and order grid exclude filter transients."""
    idx=np.flatnonzero(np.isfinite(a))
    lo,hi=idx[0],idx[-1]+1
    step=np.diff(a[lo:hi])*fs
    ppr=256
    fc=max_order*step.max()
    while ppr*step.min()/2<2.8*fc and ppr<8192:
        ppr*=2
    if step.min()<=0 or 2.8*fc>min(fs/2,ppr*step.min()/2):
        raise ValueError("等角重采样过渡带不足")
    # Tenth order zero-phase lowpass. Restrict transition to available Nyquist margin.
    cutoff=min(1.35*fc,ppr*step.min()/4)
    filt=signal.butter(10,cutoff,fs=fs,output="sos")
    y=signal.sosfiltfilt(filt,x[lo:hi])
    edge=int(np.ceil(2*fs/cutoff))
    if len(y)<=2*edge+10:
        raise ValueError("滤波裁边后样本不足")
    start,end=a[lo+edge],a[hi-1-edge]
    # For low orders keep complete cycles, avoiding off-grid scalloping of 1P and 3P.
    if max_order<=6 and end-start>=3:
        end=start+np.floor(end-start)
    grid=start+np.arange(int((end-start)*ppr))/ppr
    z=np.interp(grid,a[lo:hi],y)
    z-=z.mean()
    w=np.hanning(len(z))
    f=np.fft.rfftfreq(len(z),1/ppr)
    mag=2*abs(np.fft.rfft(w*z))/w.sum()
    keep=f<=max_order
    return f[keep],mag[keep],dict(effective_turns=len(z)/ppr,df_order=ppr/len(z),points_per_turn=ppr,
        filter="butter10 sosfiltfilt",pass_hz=float(fc),cutoff_hz=float(cutoff),
        stop_hz=float(ppr*step.min()/2),edge_samples=edge,series=z)


def response(hz):
    return next((tag for lo,hi,tag in ((.3,1200,"±5%"),(.2,1600,"±10%"),(.1,2500,"±3 dB"))
                 if lo-1e-9<=hz<=hi), "带外")


def direct(rpm_range,chain):
    out={}
    for k in (1,3):
        lo,hi=[x*k/60 for x in rpm_range]
        state="未校验"
        if response(lo)=="带外" or chain and (lo<chain[0]-1e-8 or hi>chain[1]):
            state="带外" if response(hi)=="带外" or chain and hi<chain[0] else "受限"
        elif chain:
            state="已测" if lo>=.2-1e-8 else "受限"
        out[str(k)+"P"]=dict(hz=[lo,hi],response=response(lo),status=state)
    return out


def convert(x,cal):
    x=np.asarray(x,float)
    if x.ndim!=1 or not np.isfinite(x).all() or len(x)<32 or np.ptp(x)==0:
        raise ValueError("无效波形或死值")
    unit=cal.get("unit")
    sensitivity=cal.get("mv_g")
    if unit=="V" and sensitivity and sensitivity>0 and not cal.get("converted"):
        y=(x-x.mean())*(9806.65/sensitivity)
    elif unit=="g" and not cal.get("converted"):
        y=x*9.80665
    elif unit in ("m/s²","m/s2"):
        y=x
    else:
        raise ValueError("单位、灵敏度或转换历史冲突")
    clip=float(np.mean((x==x.max())|(x==x.min())))
    flat_peak=np.any((np.diff(x)==0)&((x[1:]==x.max())|(x[1:]==x.min())))
    if np.max(abs(y))>=98.0665 or cal.get("overload") or (clip>.005 and flat_peak):
        raise ValueError("过载或削顶")
    return y,dict(**cal,clip_fraction=clip,output_unit="m/s²")


def prepare(ctx,profile):
    signals={}
    cal={}
    flags=[]
    mapping=profile["wiring"]
    if set(mapping.values())!=set(PINS.values()) or len(mapping)!=8:
        raise ValueError("八路接线须与通道 ID 一一对应")
    fs=ctx.fs_hz
    seen=set()
    for raw,x in ctx.signals.items():
        name=mapping.get(raw,raw)
        if name in seen:
            raise ValueError("重复通道映射")
        seen.add(name)
        if name not in PINS.values():
            if name!="GB-IN":
                flags.append(raw+" 未映射")
            continue
        try:
            signals[name],cal[name]=convert(x,profile["calibration"].get(name,{}))
        except ValueError as exc:
            flags.append(name+" "+str(exc))
    sizes={len(y) for y in signals.values()}
    chain=profile.get("chain_hz")
    if chain and not (len(chain)==2 and 0<=chain[0]<chain[1]):
        raise ValueError("整链通带应为递增的上下限")
    audit=dict(passed=False,fs_hz=fs,channel_count=len(signals),channels=cal,warnings=flags,
               missing_channels=sorted(set(PINS.values())-signals.keys()),wiring=mapping,chain_hz=chain)
    if len(sizes)!=1:
        return dict(audit,reason="缺健康通道或波形不等长"),{},None
    n=sizes.pop()
    ref=ctx.shaft_reference or profile.get("shaft_reference") or {}
    if not isinstance(ref,dict):
        raise ValueError("轴参考须为对象")
    audit.update(passed=True,duration_s=n/fs,reference=ref)
    ref=dict(ref)
    try:
        a,details=angle(n,fs,ref,ctx.tacho_pulse_indices,ctx.rpm_series,ctx.mean_rpm,ctx.scada.get("rpm"))
        audit.update(details,direct=direct(details["rpm_range"],chain))
        if details["revolutions"]<5:
            flags.append("不足五转，仅保留能量和追采任务")
            a=None
    except (ValueError,TypeError) as exc:
        a=None
        flags.append(str(exc))
    bands=[]
    for lo,hi in BANDS:
        left=max(lo,chain[0]) if chain else lo
        right=min(hi,fs*.45,chain[1] if chain else hi)
        ok=bool(chain and right-left>=100)
        bands.append(dict(band=[left,right] if ok else None,nominal=[lo,hi],exploratory=lo>=1600,
                          reason=None if ok else "整链未校验或有效带宽不足"))
    audit["bands"]=bands
    sync=profile.get("sync") or {}
    audit["array_ok"]=bool(len(signals)==8 and sync.get("clock") and sync.get("verified") is True
        and sync.get("clock")==ref.get("clock") and 0<=sync.get("max_skew_s",1)<=.5/fs
        and all(row.get("verified") is True and row.get("calibration_id") for row in cal.values()))
    if not audit["array_ok"]:
        flags.append("时钟、标定或阵列不完整，关闭跨端定位及共模清理")
    if not chain:
        flags.append("缺实测整链通带，禁用载波定性")
    return audit,signals,a

