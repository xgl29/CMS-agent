"""4.4 evidence and decision boundary. Never used when replaying an explicit 4.3."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import numpy as np
from scipy import fft, signal


def qualify_speed(low, asset, known, regime):
    f = low["shaft_frequency_hz"]
    source = low["shaft_source"]
    candidates = [f] if f else []
    lines = [p for a in low["axis_orders"].values() for p in a["peaks"]]
    if asset.get("measured_rpm"):
        source = "SYNCHRONOUS_TACHO" if asset.get("tacho_verified") else "MEASURED_RPM"
    else:
        for x in (known or {}).values():
            if x and (not f or abs(x-f) > max(.6,.02*f)):
                candidates.append(x)
        if not f and known:
            source = "MANUAL_REFERENCE"
        if f:
            peak = max((p["peak_mm_s"] for p in lines if abs(p["frequency_hz"]-f)<.6),default=0)
            for x in (f/2, f/3):
                if any(abs(p["frequency_hz"]-x)<max(.5,.015*x) and p["peak_mm_s"]>.06*peak for p in lines):
                    candidates.append(x)
            for p in lines:
                x = p["frequency_hz"]
                if p["peak_mm_s"]>.65*peak and abs(x/f-round(x/f))>.08 and all(abs(x-c)>.6 for c in candidates):
                    candidates.append(x)
    low["variable_speed"]=regime=="SPEED_RAMP_DETECTED"
    ambiguous = len(candidates)>1
    low.update(shaft_source=source, candidate_hz=candidates, ambiguous=ambiguous,
               competing_hz={k:asset[k] for k in ("mains_hz","vfd_output_hz","process_hz","gear_hz") if asset.get(k)})
    if ambiguous:
        low.update(shaft_source="UNRESOLVED",shaft_frequency_hz=None,nonsynchronous_peaks=[],one_x_energy_share=None)
        for row in low["axis_orders"].values():
            row.update(orders={},one_x_energy_share=None)
            for p in row["peaks"]:
                p["shaft_order"]=None


def velocity_fact(x,fs):
    n=len(x)
    f=fft.rfftfreq(n,1/fs)
    m=(f>=10)&(f<=1000)
    if not m.any():
        return {}
    scale=1000/(2*np.pi*f[m])
    a=x-np.mean(x)
    raw=abs(fft.rfft(a)[m])*scale/n
    weights=np.where(2*f[m]==fs,1.,2.)
    power=weights*raw**2
    win=np.hanning(n)
    grid=abs(fft.rfft(a*win)[m])*scale/win.sum()*np.sqrt(weights)
    k=int(np.argmax(grid))
    center=float(f[m][k])
    band=abs(f[m]-center)<=3
    total=power.sum()
    return dict(total_rms=float(np.sqrt(total)),grid_hz=center,grid_rms=float(grid[k]),
                integration_hz=[max(10,center-3),min(1000,center+3)],band_rms=float(np.sqrt(power[band].sum())),
                share=float(power[band].sum()/total) if total>0 else None)


def measure(waves,rates,segments,windows,low,mid,asset):
    facts={}
    for axis,x in waves.items():
        fs=rates[axis]
        acq=hashlib.sha256(np.asarray(x,dtype='<f8').tobytes()).hexdigest()
        for kind,samples in (("full",x),("steady",segments[axis])):
            n=len(samples)
            start=0 if kind=="full" else round(windows[axis][0]*fs)
            fact=dict(acquisition_id=acq,axis=axis,start=start,stop=start+n,fs_hz=fs,seconds=n/fs,
                      raw_df_hz=fs/n,fft_df_hz=fs/n,window="rectangular power / Hann grid",
                      estimator="maximum bin",amplitude="RMS",unit="mm/s",denominator="10–1000 Hz mean square",
                      speed_source=low["shaft_source"],group=axis+"-velocity",rules=["R1","R6","R11","R13"],
                      **velocity_fact(samples,fs))
            if kind=="steady":
                fact.update(fine_peak=next(iter(low["axis_orders"][axis]["peaks"]),None),
                            fine_grid_hz=fs/fft.next_fast_len(8*n),fine_method="Hann interpolated peak mm/s")
                if fact["fine_peak"] and "grid_hz" in fact:
                    fact["same_line"]=abs(fact["fine_peak"]["frequency_hz"]-fact["grid_hz"])<=fs/n
            facts[axis+"."+kind]=fact
    if mid and mid.get("shaft_spaced_pair"):
        axis=mid["axis"]
        fs=rates[axis]
        center=mid["frequency_hz"]
        fr=low["shaft_frequency_hz"]
        lo,hi=center-3*fr,center+3*fr
        if 0<lo<hi<fs*.48:
            h=signal.sosfiltfilt(signal.butter(4,[lo,hi],fs=fs,btype="bandpass",output="sos"),segments[axis])
            env=np.abs(signal.hilbert(h))
            win=np.hanning(len(env))
            mod=2*abs(np.dot((env-env.mean())*win,np.exp(-2j*np.pi*fr*np.arange(len(env))/fs)))/win.sum()
            facts[axis+".steady"]["carrier_check"]=dict(band_hz=[lo,hi],carrier_hz=center,
                demodulation_hz=fr,peak_m_s2=float(mod),reason="覆盖载波及两侧边带")
    return facts


def trend_info(rows,meta,risk,when):
    c=meta.get("trend_contract") or {}
    confirmed=(c.get("confirmed") is True and c.get("unit")=="mm/s" and c.get("algorithm")=="RMS"
        and c.get("band_hz")==[10,1000] and c.get("running") is True and (c.get("interval_min") or 0)>0
        and (c.get("urgent_mm_s") or 0)>0)
    limit=c.get("urgent_mm_s") if confirmed else risk.get("velocity_critical_floor_mm_s",15.)
    def stamp(t):
        d=datetime.fromisoformat(str(t))
        return d.astimezone().replace(tzinfo=None) if d.tzinfo else d
    series=[(stamp(x.timestamp),x) for x in rows or []]
    capture=stamp(when) if when else None
    if meta.get("online") and capture:
        series=[r for r in series if r[0]<=capture]
    intervals=[(b[0]-a[0]).total_seconds() for a,b in zip(series,series[1:]) if b[0]>a[0]]
    dt=c["interval_min"]*60 if confirmed else float(np.median(intervals)) if intervals else None
    spans=[]
    peak=None
    for axis in "AVH":
        run=[]
        for t,x in series:
            v=getattr(x,"vel_"+axis.lower())
            if v is not None and np.isfinite(v) and v>=0 and x.axis_sync_skew_sec<=30:
                if peak is None or v>peak[0]:
                    peak=(v,t,axis)
                if v>=limit:
                    if not run or not dt or not .75*dt<=(t-run[-1]).total_seconds()<=1.25*dt:
                        run=[]
                        spans.append(dict(axis=axis,start=t.isoformat(),qualified=confirmed and axis in (c.get("valid_axes") or [])))
                    run.append(t)
                    spans[-1].update(count=len(run),duration_s=(t-run[0]).total_seconds(),end=t.isoformat())
                    continue
            run=[]
    info=dict(spans=spans,threshold=limit,confirmed=confirmed,interval_s=dt,plc_events=meta.get("plc_events",[]),
              mode="online" if meta.get("online") else "retrospective",time_coverage=None,same_segment=None,
              comparable=meta.get("same_load"),amplitude_ratio=None)
    if peak:
        v,t,axis=peak
        wave=risk["r0"]["valid_waveform_rms_by_axis"].get(axis)
        gap=(capture-t).total_seconds() if capture else None
        info.update(peak_time=t.isoformat(),peak_axis=axis,peak_mm_s=v,delay_s=gap,
                    amplitude_ratio=wave/v if wave is not None and v else None,
                    time_coverage=abs(gap)<=float(meta.get("event_tolerance_s",0)) if capture else None)
        if capture and dt:
            times=[s for s,x in series if min(capture,t)<=s<=max(capture,t) and
                   max(getattr(x,"vel_"+k) or 0 for k in "avh")>=.5]
            info["same_segment"]=all((b-a).total_seconds()<=1.5*dt for a,b in zip([min(capture,t)]+times,times+[max(capture,t)]))
        history=[[getattr(x,"hf_acc_"+k) for k in "avh"] for s,x in series if s<t
                 and max(getattr(x,"vel_"+k) or 0 for k in "avh")>=.5]
        for key,vals in (("axis_hf", [h["AVH".index(axis)] for h in history]),
                         ("max_hf",[max((v for v in h if v is not None),default=None) for h in history])):
            vals=[v for v in vals if v is not None and np.isfinite(v)]
            info[key]=dict(count=len(vals),median=float(np.median(vals)) if vals else None)
    return info


def exclusion(hid,d,meta):
    low=d.get("low_frequency_orders",{})
    reason=None
    if not d or low.get("ambiguous"):
        reason="缺少波形或转频存在多解"
    elif not low.get("shaft_frequency_hz") and any(k in hid for k in ("BELT","UNBALANCE","MISALIGNMENT","LOOSENESS")):
        reason="缺可用转频"
    elif hid=="HYP_GEAR_MESH_MODULATION" and not (meta.get("gear_teeth") and
            (meta.get("drive_type")=="gear" or meta.get("component_role")=="gear")):
        reason="未核实齿轮传动与齿数，保留调制观察"
    elif hid=="HYP_MULTI_DRIVE_LOAD_IMBALANCE" and not (meta.get("multi_drive_verified") is True
            and meta.get("load_imbalance_verified") is True):
        reason="缺多驱动配置与负荷分配记录"
    elif hid=="HYP_SCREW_ROTOR_MESH" and not (meta.get("component_role")=="screw" and meta.get("rotor_lobes")):
        reason="未确认螺杆部件与齿数"
    elif hid=="HYP_STRUCTURAL_RESONANCE" and not (meta.get("modal_test_verified") is True
            or meta.get("speed_sweep_amplification") is True):
        reason="单频幅值不能独立确认共振，需变速响应或模态试验"
    elif "LOOSENESS" in hid and not meta.get("support_change_verified"):
        reason="缺独立支承变化证据"
    elif "BELT" in hid and meta.get("drive_type")!="belt":
        reason="皮带未核实"
    elif ("FAN" in hid or "BLADE" in hid or "AERO" in hid) and not meta.get("blade_count"):
        reason="叶轮未核实"
    elif "MISALIGNMENT" in hid and not (meta.get("drive_type")=="direct" or meta.get("component_role")=="coupling"):
        reason="实际联接未核实，仅保留轴向观察"
    elif "VFD" in hid and (meta.get("motor_drive")!="vfd" or not meta.get("vfd_output_hz")):
        reason="变频输出待核"
    elif "AIRGAP" in hid and not electric_allowed(meta):
        reason="未确认定频电机及电频"
    elif "UNBALANCE" in hid and low.get("shaft_source") not in {"MEASURED_RPM","SYNCHRONOUS_TACHO"}:
        reason="待核转速与独立响应"
    return reason


def admit(result,meta,facts):
    d=result.get("diagnostic_v40",{})
    inf=result["fault_hypothesis_inference"]
    low=d.get("low_frequency_orders",{})
    rows=[]
    trace=list(d.get("preselection",[]))
    for h in inf["ranked_hypotheses"]:
        hid=h["hypothesis_id"]
        reason=exclusion(hid,d,meta)
        groups={"trend" if rule.startswith("TREND_") else "waveform" for rule in h["matched_rules"]}
        trace.append(dict(id=hid,hit=h["matched_rules"],scores=h.get("mechanism_record",{}).get("v40_ranking",{}),independent_groups=sorted(groups),allowed=not reason,
                          excluded=reason,rank=None if reason else len(rows)+1))
        if not reason:
            h["mechanism_record"]["independent_source_groups"]=len(groups)
            h.update(rank=len(rows)+1,independent_source_groups=len(groups),evidence_ids=list(facts),
                     field_inspection_actions=["核实工况，复测并查验独立记录。"])
            rows.append(h)
    inf.update(ranked_hypotheses=rows,admission_trace=trace)
    if d:
        d.setdefault("ranking_channels",{})["selected"]=[h["hypothesis_id"] for h in rows]
    return rows


def electric_allowed(meta):
    return meta.get("component_role")=="motor" and meta.get("motor_drive")=="fixed" and bool(meta.get("mains_freq_hz") or meta.get("mains_hz"))


def finalize(r,meta,points,when,kb_dir,template,known):
    from operating_decision import operating_decision
    joint=r["joint_trend_spectrum_evidence"]
    q=joint["risk_assessment"]
    d=r.get("diagnostic_v40",{})
    bundle=r["visual_evidence_bundle"]
    facts=d.get("facts",{})
    for item in facts.values():
        item["quality"]="有效检出" if item["axis"] in d["physical_valid_axes"] else "不可判"
    bundle.update(schema_version="4.4",facts=facts,evidence_ids=list(facts))
    low=d.get("low_frequency_orders",{})
    env=bundle.get("envelope",{})
    band=env.get("band_hz")
    status=("未测" if not d or d["blind_bearing"].get("impact_stage")=="UNMEASURED" else
            "不可判" if not band or not d["physical_valid_axes"] else
            "有效检出" if env.get("fundamental_hz") else "有效未检出")
    obs=[f"包络周期筛查{status}"+(f"，仅适用于 {band[0]:g}–{band[1]:g} Hz。" if band else "。")]
    if status=="有效检出":
        obs.append(f"包络基频 {env['fundamental_hz']:.2f} Hz，核对机械阶次与电源调制。")
    if low.get("ambiguous"):
        obs.append("转频多解，候选 "+"/".join(f"{f:.2f}" for f in low["candidate_hz"])+" Hz。")
    elif low.get("shaft_frequency_hz"):
        hz=low["shaft_frequency_hz"]
        obs.append(("推定参考" if low["shaft_source"]=="INFERRED_COMMON_1X" else "输入参考")+f" {hz:.2f} Hz。")
        ratio=bundle.get("low_frequency",{}).get("axial_to_radial_1x")
        if ratio and ratio>=1.5:
            obs.append(f"轴向峰为最大径向的 {ratio:.2f} 倍，核实转速、联接形式、安装面和端面跳动。")
    for item in facts.values():
        carrier=item.get("carrier_check")
        if carrier:
            covered=bool(band and band[0]<=carrier["carrier_hz"]<=band[1])
            carrier["inside_selected_band"]=covered
            obs.append(f"载波 {carrier['carrier_hz']:.2f} Hz 位于原解调带{'内' if covered else '外'}，另带解调峰 {carrier['peak_m_s2']:.3g} m/s²。")
    admit(r,meta,facts)
    if d:
        d["trial_observations"]=obs
        d["admission_trace"]=r["fault_hypothesis_inference"]["admission_trace"]
    detail=trend_info(points,meta,q,when)
    bundle["trend_event"]=detail
    reasons=["BASE_"+q["risk_level"]]
    if q["risk_tier"]=="中度关注" and q["risk_level"] in ("ROUTINE","LOW"):
        q.update(risk_level="MODERATE",risk_display_label="中度关注",maintenance_priority="PRIORITY_RECHECK")
        reasons.append(r["snapshot_sentinel"]["thermal_vib_quadrant"])
    if any(s["count"]>=3 and s["qualified"] for s in detail["spans"]) and q["r0"]["status"] not in ("INVALID","NO_VALID_DATA"):
        reasons.append("CONFIRMED_TREND_RUN")
        if q["risk_level"]!="CRITICAL":
            q.update(risk_tier="高度关注",risk_level="HIGH",risk_display_label="高风险",maintenance_priority="IMMEDIATE_FIELD_REVIEW")
        q["risk_statement"]="同轴连续至少三点达到已核实的趋势紧急核查线，立即现场复核。"
    elif detail["spans"] and not detail["confirmed"]:
        q["risk_statement"]+=" 趋势高值口径待核，及时核对仪表、带宽和运行记录。"
    if detail.get("delay_s") is not None:
        text=f"{detail['peak_axis']} 轴趋势峰 {detail['peak_mm_s']:.2f} mm/s，距抓拍 {abs(detail['delay_s']):g} 秒。"
        text+="已覆盖事件。" if detail["time_coverage"] else "未确认覆盖该事件，追采峰值时刻波形及负载。"
        joint["window_split"]["high_value_coverage"].update(label=text,status="TIME_MATCH" if detail["time_coverage"] else "TIME_UNCONFIRMED",
            amplitude_ratio=detail["amplitude_ratio"],axis=detail["peak_axis"],reason=text)
        obs.append(text)
    if points:
        from core.trend_windows import trend_evidence
        bundle["chart_4"]=trend_evidence(r)
    q.update(reason_codes=reasons,trend_evidence=detail)
    decision=operating_decision(r,meta)
    if meta.get("stop_source"):
        decision.update(override_source=meta["stop_source"],override_reason=decision["trip_basis"])
    r.update(schema_version="4.4",operating_decision=decision,observations=obs)
    root=Path(kb_dir) if kb_dir else Path(__file__).resolve().parents[2]/"data/fault_hypothesis_kb"
    r["rules_sha256"]=hashlib.sha256(b"".join(p.read_bytes() for p in sorted(root.glob("*.json")))).hexdigest()
    r["parameter_sha256"]=hashlib.sha256(json.dumps([template,meta,known],sort_keys=True,default=str).encode()).hexdigest()
    specs=[f"{k} 轴 {v['fs_hz']:.2f} Hz，{v['stop']} 点，{v['seconds']:.3f} 秒" for k in "VAH" if (v:=facts.get(k+".full"))]
    r["trial_plan"]=dict(consolidated_online_checks=["核对现场仪表、安装、转速与负载，保留异常时段事件记录。"],
        consolidated_scheduled_actions=["仅在独立证据支持并按规程停机隔离后检查，按厂家标准验收。"] if d else [],
        consolidated_retest=["同负载复测，记录转速和时间。"+("速度带 10–1000 Hz。"+"。".join(specs) if specs else "补采同窗波形。")],
        consolidated_spare_parts_and_tools=[],anti_over_maintenance_redlines=["单窗证据不足以决定拆换或更改定值。"])

