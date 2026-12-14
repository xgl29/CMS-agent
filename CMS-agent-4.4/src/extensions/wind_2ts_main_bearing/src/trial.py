"""Opt-in wind 1.1.0. Energy, periodic observations and interference stay separate."""
from pathlib import Path
import numpy as np
from scipy import fft,signal,ndimage
from extensions.protocol import DiagnosisResult
from .acquisition import prepare,tracked,PINS
from .bearing_kinematics import compute_all_bearings_kinematics
from .baseline import assess,instant

TRIAL="goldwind_8mw_2ts_799lf_trial"
LABELS={"BPFO":"外圈滚道","BPFI":"内圈滚道","BSF":"滚子","2xBSF":"滚子","FTF":"保持架","mesh":"传动干扰"}


def geometry(profile):
    geo=compute_all_bearings_kinematics(profile)
    for bid,row in geo.items():
        oem=profile.get("oem",{}).get(bid)
        if oem and oem.get("version") and oem.get("verified") is True:
            if not all(k in LABELS and 0<v<200 for k,v in oem["orders"].items()):
                raise ValueError("厂家阶次无效")
            row.update(orders=oem["orders"],geometry_source="OEM",note="厂家阶次 "+oem["version"])
        elif row.get("orders"):
            row["uncertainty"]="几何误差未标定，搜索容差不代表置信区间"
    return geo


def inspect_bands(x,fs,bands):
    f=fft.rfftfreq(len(x),1/fs)
    mag=abs(fft.rfft(x-x.mean()))
    power=2*(mag/len(x))**2
    total=power.sum()
    records=[]
    for spec in bands:
        if not spec["band"]:
            records.append(dict(spec,score=None))
            continue
        left,right=spec["band"]
        ids=np.flatnonzero((f>=left)&(f<=right))
        if not len(ids):
            records.append(dict(spec,score=None,reason="无频格"))
            continue
        k=ids[mag[ids].argmax()]
        energy=power[ids].sum()
        # Require energy in the actual band, reject significant out-of-band leakage.
        prominence=mag[k]/max(np.median(mag[ids]),np.finfo(float).tiny)
        guard=min(f[k]-left,right-f[k])
        records.append(dict(spec,rms=float(np.sqrt(energy)),carrier_hz=float(f[k]),margin_hz=float(guard),
             score=float(prominence*energy/total) if total and energy/total>.005 else None,
             reason="能量不足或带外泄漏" if not total or energy/total<=.005 else None))
    return records


def filtered(x,fs,band):
    return signal.sosfiltfilt(signal.butter(6,band,btype="bandpass",fs=fs,output="sos"),x)


def common_mask(waves,fs,band):
    votes=np.zeros(len(next(iter(waves.values()))),np.int8)
    width=max(1,int(fs*.003))
    for x in waves.values():
        y=abs(filtered(x,fs,band))
        votes+=ndimage.maximum_filter1d(y>6*np.median(y)/.6745,width)
    mask=ndimage.maximum_filter1d(votes>=6,3*width)
    cuts=np.flatnonzero(np.diff(np.r_[False,mask,False])).reshape(-1,2)
    return mask,cuts/fs


def peak(f,y,target,tol):
    ids=np.flatnonzero(abs(f-target)<=tol)
    if not len(ids):
        return None
    j=ids[y[ids].argmax()]
    if not 0<j<len(y)-1 or y[j]<max(y[j-1],y[j+1]):
        return None
    noise=np.median(y[(abs(f-target)>2*tol)&(abs(f-target)<max(3,10*tol))])
    if not np.isfinite(noise) or noise<=0:
        return None
    delta=.5*(y[j-1]-y[j+1])/(y[j-1]-2*y[j]+y[j+1]) if y[j]>y[j-1] or y[j]>y[j+1] else 0
    pos=f[j]+delta*f[1]
    return dict(order=float(pos),deviation=float(pos-target),amplitude=float(y[j]),
        snr_db=float(20*np.log10(y[j]/noise)),envelope_peak_prominence=float(max(0,(y[j]-noise)/(y[j]+3*noise))))


def spectrum(x,fs,angle,selected,orders,audit):
    env=abs(signal.hilbert(filtered(x,fs,selected["band"])))
    top=max(40,max(orders.values(),default=0)+3)
    f,y,info=tracked(env,fs,angle,top)
    z=info.pop("series")
    df=info["df_order"]
    matches=[]
    for name,target in orders.items():
        tol=max(.8*df,min(.02*target,.35))
        item=peak(f,y,target,tol)
        if not item or item["snr_db"]<18 or item["amplitude"]<.075*env.mean():
            continue
        if not (target*info["effective_turns"]>=3 and
                selected["margin_hz"]>target*audit["rpm_range"][1]/60+2*fs/len(x)):
            continue
        lag=round(info["points_per_turn"]/target)
        corr=[]
        for mult in (1,2):
            s=lag*mult
            corr.append(float(np.corrcoef(z[:-s],z[s:])[0,1]) if s and len(z)-s>len(z)*.3 else None)
        if not corr[0] or corr[0]<.15:
            continue
        sides=[]
        ftf=orders.get("FTF")
        if ftf and name in ("BSF","2xBSF") and ftf>2*df:
            sides=[peak(f,y,item["order"]+sign*ftf,max(.8*df,.04*ftf)) for sign in (-1,1)]
        matches.append(dict(item,family=name,target=target,cycles=target*info["effective_turns"],
              corr_1T_2T=corr,sidebands=sides,paired_ftf=bool(sides and all(p and p["snr_db"]>=8 for p in sides)),
              width_order=float(signal.peak_widths(y,[np.argmin(abs(f-item["order"]))])[0][0]*df)))
    peaks,_=signal.find_peaks(y)
    peaks=sorted(peaks,key=lambda j:-y[j])[:32]
    return dict(matches=matches,tracking=info,envelope_floor=float(np.median(y)),
                peaks=[[float(f[j]),float(y[j])] for j in peaks])


def analyze(ctx,profile):
    audit,waves,a=prepare(ctx,profile)
    out=DiagnosisResult("wind_2ts_main_bearing","1.1.0",ctx.mode.value,"资料不足","请复核采集条件。",audit)
    if not audit["passed"]:
        out.summary=audit["reason"]
        return out
    fs=ctx.fs_hz
    geo=out.kinematics=geometry(profile)
    topo={s["channel_id"]:s for s in profile["channel_topology"]}
    if set(topo)!=set(PINS.values()) or len(profile["channel_topology"])!=8 or any(x["bearing_id"] not in geo for x in topo.values()):
        raise ValueError("支承拓扑缺失或重复")
    scores={k:inspect_bands(x,fs,audit["bands"]) for k,x in waves.items()}
    def eligible(row):
        return row["score"] is not None and not row["exploratory"]
    options=[i for i in range(len(audit["bands"])) if all(eligible(v[i]) for v in scores.values())]
    idx=max(options,key=lambda i:sum(v[i]["score"] for v in scores.values()),default=None)
    common=audit["bands"][idx]["band"] if idx is not None else None
    energy={k:v[idx]["rms"] for k,v in scores.items()} if common else {}
    mask=None
    if common and audit["array_ok"]:
        mask,cuts=common_mask(waves,fs,common)
        out.wavefront_stats=dict(wavefront_event_count=len(cuts),masked_sample_pct=float(100*mask.mean()),
            intervals_s=cuts.tolist(),coverage_note=f"同步冲击 {len(cuts)} 段，掩码 {mask.mean():.2%}，保留原始谱。")
    per={}
    history={}
    alerts=[]
    mesh=profile.get("mesh_reference") or {}
    for bid,g in geo.items():
        orders=dict(g.get("orders") or {})
        if mesh.get("verified") is True and mesh.get("source") and mesh.get("order") and 0<mesh["order"]<200:
            orders["mesh"]=mesh["order"]
        channels={}
        matches=[]
        flags=[]
        reasons=[]
        if not g.get("orders"):
            reasons.append("无几何，仅追踪响应与已核实传动频率")
        for k,x in waves.items():
            if topo[k]["bearing_id"]!=bid:
                continue
            best=max(filter(eligible,scores[k]),key=lambda row:row["score"],default=None)
            row=channels[k]=dict(bands=scores[k],direction=topo[k]["direction"],selected=best,quality=audit["channels"][k])
            if not best:
                reasons.append(k+" 无合格定量带")
                continue
            cal=audit["channels"][k]
            key=dict(equipment_id=ctx.equipment_id,bearing_id=bid,channel_id=k,direction=row["direction"],
                     config_version=profile.get("config_version"),calibration_id=cal.get("calibration_id"),
                     metric="band_rms",unit="m/s²",band_hz=best["band"],processing_version="1.1.0")
            history[k]=assess(key,dict(ctx.scada,rpm=audit.get("rpm"),value=best["rms"]),ctx.historical_samples)
            if history[k]["usable"] and history[k]["z"]>=4:
                alerts.append(f"{k} 同箱健康偏差偏高")
            if a is None:
                reasons.append(k+" 无足够转角")
                continue
            if audit["direct"]["1P"]["status"]=="已测" or audit["direct"]["3P"]["status"]=="已测":
                lf,ly,li=tracked(x,fs,a,6)
                row["direct"]={str(j)+"P":peak(lf,ly,j,li["df_order"]) for j in (1,3)
                               if audit["direct"][str(j)+"P"]["status"]=="已测"}
            if cal.get("verified") is not True or not cal.get("calibration_id"):
                reasons.append(k+" 校准未核，保留能量观察")
                continue
            raw=row["raw"]=spectrum(x,fs,a,best,orders,audit)
            if mask is not None and mask.any() and not mask.all() and common==best["band"]:
                clean=x.copy()
                clean[mask]=np.interp(np.flatnonzero(mask),np.flatnonzero(~mask),x[~mask])
                after=row["clean"]=spectrum(clean,fs,a,best,orders,audit)
                row["lost"]=[m["family"] for m in raw["matches"] if m["family"] not in [p["family"] for p in after["matches"]]]
                if raw["matches"]:
                    flags.append(k+" 周期与共模可能重合，需复核")
            matches.extend(dict(m,channel=k,band=best["band"]) for m in raw["matches"])
        gradient=None
        if audit["array_ok"] and common:
            load=next((k for k in channels if topo[k]["is_load_zone"]),None)
            refs=[energy[k] for k in channels if k!=load and topo[k]["direction"].startswith("radial")]
            if load and refs and min(refs)>0:
                gradient=energy[load]/np.median(refs)
                if gradient>=1.55:
                    alerts.append(f"{load} 同带响应偏高（{gradient:.2f} 倍），核查标定与安装")
        if not matches:
            reasons.append("未取得满足幅值、周期和可辨条件的阶次族")
        per[bid]=dict(channels=channels,gradient=gradient,order_matches=matches,
               damage_candidates=[m for m in matches if m["family"]!="mesh"],
               interference_candidates=[m for m in matches if m["family"]=="mesh"],
               quality_flags=flags,suppressed_reasons=reasons)
        for family in dict.fromkeys(m["family"] for m in matches):
            m=max((x for x in matches if x["family"]==family),key=lambda x:x["snr_db"])
            out.hypotheses.append(dict(id=family,name=LABELS[family]+"阶次线索",target_bearing=bid,
               tier="待复核",evidence=f"{m['channel']} 实测 {m['order']:.3f}X，参考 {m['target']:.3f}X，{m['snr_db']:.1f} dB"+
               ("，±FTF" if m["paired_ftf"] else ""),score_terms={"envelope_snr_db":m["snr_db"]}))
    out.hypotheses.sort(key=lambda h:(h["id"]=="mesh",-h["score_terms"]["envelope_snr_db"]))
    for i,h in enumerate(out.hypotheses,1):
        h["rank"]=i
    out.spatial_localization=dict(per_bearing=per,per_channel_hf_rms=energy,common_band=common,observations=alerts,
        dominant_bearing_id=topo[max(energy,key=energy.get)]["bearing_id"] if energy and audit["array_ok"] else None)
    temps=[t for t in ctx.scada.get("temperatures",[]) if t.get("point_id") and t.get("unit")=="°C"
           and instant(t.get("timestamp")) and isinstance(t.get("value"),(int,float))]
    out.regime_assessment=dict(by_channel=history,temperatures=temps,temperature_status="已测" if temps else "未测")
    damage=any(p["damage_candidates"] for p in per.values())
    out.risk_level="周期异常待复核" if damage else "响应或干扰待核" if alerts or out.hypotheses or out.wavefront_stats.get("wavefront_event_count") else "机理依据不足"
    lead=next(iter(out.hypotheses),{})
    out.summary="。".join(filter(None,[f"{len(waves)} 路，共同比较带 {common} Hz" if common else "缺共同有效比较带",
        lead.get("evidence"),*alerts,"复核同负载连续波形、转角及安装，单窗不确认损伤形貌"]))
    out.maintenance_plan={"online":dict(label="本次复核",actions=["复核轴参考、整链通带和校准，补采连续 12–20 有效转及边缘余量。"]),
        "conditional":dict(label="条件性措施",actions=["跨窗复现并有独立证据后核对油脂与检修记录，不据单窗决定更换。"])}
    out.visual_evidence=dict(per_bearing=per,common_band=common)
    return out


def draw(result,folder):
    import matplotlib.pyplot as plt
    from font_theme import configure_cms_report_theme
    configure_cms_report_theme()
    fig,axes=plt.subplots(2,1,figsize=(10,5.5),layout="constrained")
    for ax,(bid,p) in zip(axes,result.spatial_localization["per_bearing"].items()):
        for k,ch in p["channels"].items():
            points=ch.get("raw",{}).get("peaks")
            if points:
                x,y=zip(*points)
                ax.vlines(x,0,y,alpha=.8,label=k+" "+str(ch["selected"]["band"])+" Hz")
        for m in p["order_matches"][:4]:
            ax.axvline(m["target"],ls="--",color="#cf6419",alpha=.7)
            ax.text(m["order"],m["amplitude"],f" {m['order']:.2f}X",fontsize=8)
        ax.set_title(("前" if bid=="front" else "后")+"支承 · 包络峰显著度筛查 / 虚线为匹配理论阶次",loc="left",fontsize=11)
        ax.set(xlabel="主轴阶次 X",ylabel="包络峰值 m/s²")
        if ax.collections:
            ax.legend(fontsize=7,ncol=2)
            ax.margins(y=.25)
        else:
            ax.text(.5,.5,"无可用阶次谱",ha="center",transform=ax.transAxes)
    path=Path(folder)/"orders.png"
    fig.savefig(path,dpi=145)
    plt.close(fig)
    return {"orders":path.name}

