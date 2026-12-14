"""波形、谱与阶次共享的数值证据。单位保留至报告边界。"""
import numpy as np
from scipy import signal


def velocity_band(wave, fs, peak_hz):
    """矩形窗 Parseval 积分。只在该轴可解析的速度频带内计算。"""
    if not 10 <= peak_hz <= min(1000, fs / 2):
        return None
    n = len(wave)
    f = np.fft.rfftfreq(n, 1/fs)
    spectrum = np.fft.rfft(wave - np.mean(wave)) / n
    use = (f >= 10) & (f <= 1000)
    weights = np.full(f.size, 2.)
    if n % 2 == 0:
        weights[-1] = 1.
    power = weights[use] * abs(spectrum[use] * 1000 / (2*np.pi*f[use]))**2
    width = max(3., 2 * fs/n)
    lo, hi = max(10., peak_hz-width), min(fs/2, 1000., peak_hz+width)
    within = (f[use] >= lo) & (f[use] <= hi)
    if not within.any() or power.sum() <= 0:
        return None
    band = power[within].sum()
    return dict(low_hz=lo, high_hz=hi, rms_mm_s=float(np.sqrt(band)),
                share_pct=float(100*band/power.sum()))


def stft_map(wave, fs, ridges):
    """计算代表轴的局部时频热图；取跟踪频带周围的物理频率区间。"""
    if len(wave) < 256:
        return None
    n = min(4096, len(wave)//2)
    f,t,z=signal.stft(wave-np.mean(wave),fs,window="hann",nperseg=n,noverlap=n//2,
                      nfft=max(n, 16384), boundary=None,padded=False)
    if len(t)<2:
        return None
    ridge = next((r for r in ridges if r["band"] == "mid"), next(iter(ridges), None))
    if ridge:
        values=ridge["frequency_hz"]
        margin=max(8*fs/n,.12*np.median(values))
        low, high=min(values)-margin, max(values)+margin
    else:
        low,high=0,min(1000,fs/2)
    ids=np.flatnonzero((f>=low)&(f<=high))
    ids=ids[::max(1,int(np.ceil(len(ids)/240)))]
    cols=np.linspace(0,len(t)-1,min(len(t),180),dtype=int)
    amp=2*abs(z[np.ix_(ids,cols)])
    amp_db=20*np.log10(np.maximum(amp,1e-12))
    return dict(frequency_hz=f[ids].tolist(),time_s=t[cols].tolist(),db=amp_db.round(2).tolist(),
                window_samples=n,hop_samples=n//2, resolution_hz=fs/n)


def chain_review_section(result):
    def fmt(value):
        return "未测" if value is None else f"{value:.2f}"

    rows = []
    for axis, row in result["axes"].items():
        correlation = row.get("correlations", [])
        rows.append([axis, fmt(row.get("window_s")), fmt(row.get("resolution_hz")), fmt(row.get("peak_hz")),
                     fmt(row.get("envelope_hz")), " / ".join(fmt(v) for v in correlation) or "未测", row["status"]])
    lines = [result["message"]]
    if result.get("target_hz") is not None:
        lines.append(f"理论齿通过 {result['target_hz']:.2f} Hz，整链循环 {fmt(result.get('chain_loop_hz'))} Hz。")
    return ("链传动周期证据", lines, ["轴", "有效窗 s", "分辨率 Hz", "齿通过 Hz", "包络 Hz", "1T / 2T", "复核"], rows)


def detail_sections(x):
    """同一批表行供前端、Word、Markdown 和结论大图使用。"""
    def fmt(a,d=2):
        return '未测' if a is None else f'{a:.{d}f}'
    sections=[]
    full=x['waveform_metrics']
    refined=x.get('refined_metrics',{})
    time_rows=[]
    time_lines=[]
    for group,metrics in [('全窗',full),('精细窗',refined)]:
        for axis,m in metrics.items():
            time_rows.append([group,axis,str(m['sample_count']),fmt(m['acceleration_rms_m_s2'],3),
                              fmt(m['peak_m_s2'],3),fmt(m['peak_to_peak_m_s2'],3),fmt(m['skewness'],3),
                              fmt(m['kurtosis'],3),fmt(m['shape_factor'],3),fmt(m['velocity_rms_10_1000_mm_s'],3)])
            if group=='全窗':
                band=max(m['bands'],key=lambda b:b['share_pct'])
                time_lines.append(f"{axis} 轴能量占比最高的频带为 {band['low_hz']:.0f}–{band['high_hz']:.0f} Hz，占 {band['share_pct']:.1f}%。")
    sections.append(('多时域数值与选窗对照',time_lines,['窗口','轴','点数','加速度 RMS¹','峰值¹','峰峰值¹','偏度','峭度','波形因数','速度 RMS²'],time_rows))
    sections[-1][1].append('¹ m/s²；² mm/s，10–1000 Hz。采用去均值信号与普通峭度（高斯分布为 3）。精细窗边界见工况表。')
    low=x['low_frequency_orders'];fr=low['shaft_frequency_hz']
    orders=[];harm=[];corr=[];res=[]
    for axis,entry in low['axis_orders'].items():
        for p in entry['peaks'][:7]:
            orders.append([axis,fmt(p['frequency_hz']),fmt(p['shaft_order'],3),fmt(p['peak_mm_s'],3),fmt(p['snr_db'],1)])
    for axis,b in x['blind_bearing'].get('axis_results',{}).items():
        if not b.get('band_hz'): continue
        res.append([axis,'–'.join(fmt(i,0) for i in b['band_hz']),fmt(b['spectral_centroid_hz']),fmt(b['spectral_width_rms_hz']),fmt(b['energy_share_pct'],1),fmt(b.get('tonal_fraction'),3)])
        for p in b['harmonic_hits']:
            harm.append([axis,str(p['order']),fmt(p['frequency_hz']),fmt(p['frequency_hz']/fr,3) if fr else '未测',fmt(p['amplitude_m_s2'],3),fmt(p['snr_db'],1)])
        for p in b['autocorrelation_peaks']:
            corr.append([axis,str(p['order']),fmt(p['lag_ms'],3),fmt(p['correlation'],3)])
    sections.extend([
        ('低频速度谱与阶次',['轴频来源见工况表；共用谱峰推算的阶次需独立测速验证。'],['轴','峰频 Hz','参考轴阶次','速度峰值 mm/s','局部信噪比 dB'],orders),
        ('共振带形态',['窄线能量比取所选频带最强谱峰附近 ±2 个原始频率间隔；高值提示窄带载波。'],['轴','频带 Hz','质心 Hz','均方根带宽 Hz','能量 %','窄线能量比'],res),
        ('逐轴包络解调谐波',['四阶 Butterworth 双向滤波、Hilbert 幅值包络、去均值后计算单边峰值谱。表列通过幅值及信噪比门限的谐波。'],['轴','包络倍次','频率 Hz','参考轴阶次','峰值 m/s²','信噪比 dB'],harm),
        ('周期自相关',['对同一包络去均值，以零延迟自相关归一化。频谱与自相关来自同一窗口，不能重复作为两份独立证据。'],['轴','周期数','峰延迟 ms','相关系数'],corr)])
    wide_rows=[]
    for axis,b in x.get("broadband",{}).items():
        sec=b.get("secondary") or {}
        wide_rows.append([axis,fmt(b.get("carrier_peak_hz")),fmt(b.get("carrier_peak_m_s2"),3),
                          (fmt(sec['low_hz'],0)+'–'+fmt(sec['high_hz'],0)) if sec else '未覆盖',fmt(sec.get("share_pct"),2)])
    sections.append(("宽频加速度谱与二次共振核对",["列出所选解调带在全窗加速度谱中的最强谱线。倍频邻域按 2 倍峰频 ±1.5% 或至少 ±3 个频率间隔积分；该带存在能量不能单独证明谐波来源。"],
                     ["轴","带内主峰 Hz","峰值 m/s²","2 倍频邻域 Hz","全窗能量 %"],wide_rows))
    ridges=x['stationarity']['tracked_peaks_hz']
    names={'low':'低频','mid':'中频','carrier':'载波'}
    rows=[[names.get(r['band'],r['band']),fmt(r['time_s'][0],3),fmt(r['time_s'][-1],3),fmt(r['frequency_hz'][0]),fmt(r['frequency_hz'][-1]),fmt(min(r['frequency_hz'])),fmt(max(r['frequency_hz']))] for r in ridges]
    sections.append(('STFT 频率演化',['首末帧为窗中心。谱脊稳定描述短窗频率行为，转速及加载状态另行核验。'],['脊线','起帧 s','末帧 s','起频 Hz','末频 Hz','最低 Hz','最高 Hz'],rows))
    mids=[[r['axis'],fmt(r['frequency_hz']),fmt(r['peak_m_s2'],3),fmt(r['shaft_order']),str(r['envelope_multiplier'] or '—'), ' / '.join(fmt(v['frequency_hz']) for v in r['sidebands']) or '未测'] for r in x['midband_peaks'][:10]]
    sections.append(('中频谱峰与跨频带关联',['记录边带与倍频关系；齿数、叶片数或槽数需台账核对。'],['轴','峰频 Hz','峰值 m/s²','参考轴阶次','包络倍次','边带 Hz'],mids))
    return sections


def synthesis(x, ranked, alignment):
    """连接当窗观测、设备传递路径和可以推翻解释的复核条件。"""
    lines=[]; rows=[]
    ctx=x["component_routing"]; geo=x["bearing_geometry_check"]; env=x["blind_bearing"]
    bundle = x.get("visual_evidence_bundle")
    if bundle:
        plotted = bundle["envelope"]
        if plotted["band_hz"]:
            lines.append(bundle["chart_3"]["reading"])
        for peak in bundle["low_frequency"]["secondary_lines"]:
            lines.append(f"{peak['axis']} 轴 {peak['frequency_hz']:.2f} Hz（{peak['shaft_order']:.3f}X）。"
                         + peak["disposition"])
    elif env.get("has_periodic_impact"):
        b=env.get("representative_axis",""); fq=env.get("candidate_impact_freq_hz")
        if fq:
            lines.append(f"{b} 轴选带包络基频 {fq:.2f} Hz，周期约 {1000/fq:.2f} ms。"
                         f"{geo.get('attribution','重复激励来源待核验')}。同窗多域的数值一致性不能独立确认损伤位置或发展阶段。")
    k=x["kinematics"]
    if k.get("r6_phase_or_2x"):
        lines.append("轴向倍频或径向定向响应达到复核条件。沿支承、联接和底座比较同频幅相，区分对中偏差、单向载荷及局部刚度差异。")
    from core.physical_evidence_v43 import AXIAL_RULE

    axial = next((rule for rule in x.get("rule_hits", ()) if rule["rule_id"] == AXIAL_RULE), None)
    if axial:
        lines.append(axial["evidence_summary"])
    centroids=[b.get("spectral_centroid_hz") for b in env.get("axis_results",{}).values() if b.get("spectral_centroid_hz")]
    if len(centroids)>1 and x.get("joint_comparable"):
        lines.append(f"各轴所选解调带的质心范围为 {min(centroids):.0f}–{max(centroids):.0f} Hz。比较不同方向传递函数时，应先统一频带与测点安装条件。")
    if geo.get("broad_agreement"):
        lines.append("多轴宽带响应与包络重复周期共同出现。连续调制、密集冲击或结构振铃重叠均可使峭度接近 3，单次波形不足以判定损伤阶段。")
    if bundle and bundle["midband"]["selected_peak"]:
        lines.append(bundle["chart_2"]["reading"])
    elif x.get("midband_peaks"):
        seen=next((r for r in x["midband_peaks"] if r.get("coupled")),None)
        if seen:
            lines.append(f"{seen['axis']} 轴 {seen['frequency_hz']:.2f} Hz 峰两侧存在与轴频相近的边带，可由周期调制或多部件传递形成；需比较带载状态与轴速改变时的迁移。")
    for row in x.get("trend_context", []):
        if row.get("warning_code"):
            lines.append(row["message"])
    if alignment and not alignment.get("matched"):
        lines.append("波形与快照未在时间上配对；趋势峰值和短窗调制分开归因。")
    # 只有对应传动链才引用该机理的现场变量。
    tests={"screw":("螺杆转子与排气脉动","不同加载状态下对比转子齿数×实测转频、压力与主机两端响应。"),
           "gear":("齿轮传动","用相应轴的实际转速与齿数预测啮合线及边带；比较输入、输出轴承座。"),
           "recip":("往复冲击","对齐曲轴相位、阀事件与正常工作循环，比较同相位冲击。"),
           "belt":("皮带／从动轴","独立测量两轴转速、轮径与滑差，对照非同步阶次。"),
           "multi":("多驱动响应","分电机记录参考转速与负载，比较同频线及传递方向。"),
           "low_speed":("低速重载部件","延长采集窗，使轴频至少覆盖四个周期，再比较同负载状态。"),
           "magnetic":("磁耦合","分别记录内外转速、滑差和支承形式，再比较驱动和负载侧谱线。"),
           "fluid":("流体机械","用实测转速、叶片数与流量或风门工况复核叶频、气动或水力脉动。")}
    for tag in ctx["scope_tags"]:
        if tag in tests and not (tag=="fluid" and "screw" in ctx["scope_tags"]):
            title,note=tests[tag];lines.append(f"{title}传递路径核验：{note}")
    for h in ranked[:5]:
        rec=h.mechanism_record
        evidence=next((v["detail"] for v in rec.get("supporting_evidence",[]) if v.get("detail")),"当前缺直接阳性证据")
        if not bundle:
            evidence = evidence.split("；")[0][:170]
        rows.append([h.name_zh,h.mechanism_support_level,evidence,rec.get("physical_mechanism",""),rec.get("discrimination_criteria","")])
    return ("综合物理机理解析",lines,["候选","支持度","本次依据","激励与传递路径","改变判断的复核"],rows)


def proximity_orbit(source):
    """同步正交电涡流探头文件，轴相对机壳位移；沿时间顺序保留轨迹。"""
    import csv
    from pathlib import Path
    with Path(source).open(encoding="utf-8-sig",newline="") as file:
        reader=csv.DictReader(file)
        if not {"time_s","x_um","y_um"} <= set(reader.fieldnames or []):
            raise ValueError("轴心位移 CSV 须包含 time_s、x_um、y_um 三列。")
        try:
            values=np.array([[float(r[k]) for k in ("time_s","x_um","y_um")] for r in reader])
        except (ValueError,TypeError) as exc:
            raise ValueError("位移或相对时间含无效数值。") from exc
    if len(values)<32 or not np.isfinite(values).all() or np.any(np.diff(values[:,0])<=0):
        raise ValueError("同步正交位移需至少 32 个连续有效样本，时间须递增。")
    dx=values[:,1:]-values[:,1:].mean(axis=0)
    # 选用开头一段连续原始样本，避免抽点造成假旋向或跨周期连线。
    limit=min(2048,len(dx))
    return {"samples":len(dx),"duration_s":float(values[-1,0]-values[0,0]),
            "x_p2p_um":float(np.ptp(dx[:,0])),"y_p2p_um":float(np.ptp(dx[:,1])),
            "plot":{"x_um":dx[:limit,0].tolist(),"y_um":dx[:limit,1].tolist(),"samples_shown":limit},
            "note":"正交探头同步采集的相对位移，去除各轴平均间隙；无键相信号，未确定轴上相位零点。"}


def broadband(wave,fs,band_result,include_series):
    """全窗 Hann 谱和共振倍频邻域。以主带质心为参考，不写死风机频段。"""
    n=len(wave)
    ac=wave-wave.mean()
    f=np.fft.rfftfreq(n,1/fs)
    win=signal.windows.hann(n,sym=False)
    amp=2*abs(np.fft.rfft(ac*win))/sum(win)
    amp[0]*=.5
    power=2*abs(np.fft.rfft(ac)/n)**2
    power[0]*=.5
    if n%2==0:
        amp[-1]*=.5
        power[-1]*=.5
    band=band_result.get("selected_band_hz")
    row={"secondary":None,"carrier_peak_hz":None}
    if band:
        selected=np.flatnonzero((f>=band[0])&(f<=band[1]))
        if len(selected):
            index=selected[amp[selected].argmax()]
            row["carrier_peak_hz"]=float(f[index])
            row["carrier_peak_m_s2"]=float(amp[index])
            center=2*float(f[index]);width=max(3*fs/n,.015*center)
            lo,hi=center-width,center+width
            select=(f>=lo)&(f<=hi)
            if hi<=fs/2 and select.any() and power.sum()>0:
                row["secondary"]={"low_hz":lo,"high_hz":hi,"share_pct":float(100*power[select].sum()/power.sum())}
    if include_series:
        # 每个时间箱保留一对真实极值，每个频率箱保留最高谱线，绘图压缩不参与算子。
        groups=np.array_split(np.arange(n),min(n,900))
        ti=np.concatenate([np.sort([g[np.argmin(ac[g])],g[np.argmax(ac[g])]]) for g in groups])
        bins=np.array_split(np.arange(len(f)),min(len(f),2300))
        fi=np.array([b[np.argmax(amp[b])] for b in bins])
        row["plot"]={"time_s":(ti/fs).tolist(),"acceleration_m_s2":ac[ti].tolist(),
                     "frequency_hz":f[fi].tolist(),"peak_m_s2":amp[fi].tolist()}
    return row
