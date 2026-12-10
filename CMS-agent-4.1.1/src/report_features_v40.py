"""诊断草稿、大图与 Word 共用的 V4.0 证据摘要和图表。"""
from pathlib import Path

import numpy as np
from matplotlib import pyplot as plt
from chart_review import label_peaks, record
from font_theme import AXIS_STYLES

REGIMES = {"STATIONARY": "稳态", "SPEED_RAMP_DETECTED": "检出频移", "UNRESOLVED": "未能确认稳态",
           "INSUFFICIENT_DURATION": "截窗不足"}
SHAFT_SOURCES = {"MEASURED_RPM": "实测转速", "INFERRED_COMMON_1X": "共用谱峰推定", "UNRESOLVED": "未测"}
STAGES = {"DEVELOPED_DISTRIBUTED_OR_FLUTING": "轨道 B", "EARLY_IMPULSIVE": "轨道 A",
          "NOT_TRIGGERED": "未触发", "UNMEASURED": "未测"}
V40_PANELS = {
    "panel_J_broadband": "三轴全窗波形与宽频加速度谱",
    "panel_D_stationarity": "STFT 时频演化与稳态窗",
    "panel_I_shaft": "同步正交探头轴心位移轨迹",
    "panel_H_orders": "低频速度与高频包络阶次谱",
    "panel_E_envelope": "高频包络谱与周期自相关",
    "panel_F_orbit": "H–V 同步壳体速度轨迹",
    "panel_G_modulation": "中频主峰、边带与跨带关联",
}


def number(value, digits=2):
    return "未测" if value is None else f"{value:.{digits}f}"


def without_plot(value):
    """保留可交付的数字指标，省略大数组与绘图缓存。"""
    if isinstance(value, dict):
        return {key: without_plot(item) for key, item in value.items() if key not in {"plot", "orbit"}}
    if isinstance(value, list):
        return [without_plot(item) for item in value]
    return value


def feature_sections(analysis, cards=()):
    if not analysis:
        return []
    station = analysis["stationarity"]
    low = analysis["low_frequency_orders"]
    kin = analysis["kinematics"]
    component = analysis["component_routing"]
    drift = station.get("speed_ramp_pct")
    lines = [
        f"稳态审核：{REGIMES.get(station['regime'], station['regime'])}。{station['note']}",
        f"脊线最大迁移：{number(drift)}%；参考轴：{station.get('representative_axis') or '未测'}。",
        f"1X：{number(low['shaft_frequency_hz'])} Hz｜{SHAFT_SOURCES.get(low['shaft_source'], low['shaft_source'])}",
        f"适用测点：{component['component_name']}（{component['component_source']}），{component['scope_note']}",
    ]
    ctx = component.get("unresolved_shaft_note")
    if ctx:
        lines.append(ctx)
    for axis, (left, right) in analysis["analysis_windows_s"].items():
        lines.append(f"{axis} 轴精细特征使用 {left:.3f}–{right:.3f} s。")
    lines.extend(row["message"] for row in analysis.get("trend_context", []) if row["warning_code"])
    sections = [(f"V{analysis.get('engine_version','4.0')} · 工况覆盖与分析窗口", lines, [], [])]

    waveform = []
    energy = []
    for axis, metrics in analysis.get("waveform_metrics", {}).items():
        waveform.append([axis, number(metrics["acceleration_rms_m_s2"]), number(metrics["velocity_rms_10_1000_mm_s"]),
                         number(metrics["peak_m_s2"]), number(metrics["peak_to_peak_m_s2"]), number(metrics["kurtosis"]),
                         number(metrics["crest_factor"]), number(metrics["impulse_factor"]), number(metrics["clearance_factor"])])
        for band in metrics["bands"]:
            energy.append([axis, f"{band['low_hz']:.0f}–{band['high_hz']:.0f}", number(band["rms_m_s2"]), number(band["share_pct"], 1)])
    if waveform:
        sections.append(("全窗时域特征", ["相位与阶次计算使用经过稳态门控的分析窗。速度 RMS 频带为 10–1000 Hz。"],
                         ["轴", "加速度 RMS", "速度 RMS", "峰值", "峰峰值", "峭度", "波峰因数", "脉冲因数", "裕度因数"], waveform))
        sections.append(("Parseval 分带能量", [], ["轴", "频带 Hz", "加速度 RMS m/s²", "能量占比 %"], energy))

    bearing = analysis["blind_bearing"]
    screen_rows = []
    for axis, row in bearing.get("axis_results", {}).items():
        band = "–".join(str(round(x)) for x in row.get("selected_band_hz", []))
        peaks = row.get("autocorrelation_peaks", [])
        period = next((p["lag_ms"] for p in peaks if p["order"] == 1), None)
        screen_rows.append([axis, band or "未测", number(row.get("selected_band_rms_m_s2")),
                            number(row.get("selected_band_kurtosis")), number(row.get("candidate_impact_freq_hz")),
                            str(len(row.get("harmonic_hits", []))), number(period), number(row.get("autocorr_max")),
                            STAGES.get(row["impact_stage"], row["impact_stage"])])
    if screen_rows:
        bearing_lines = [
            f"通过门控且同频的轴：{' / '.join(bearing.get('agreement_axes', [])) or '未验证'}。"
            f"共振带质心差 {number(bearing.get('centroid_spread_hz'))} Hz。",
            "已核验的稳态前后高阶包络频移用于判断是否随脊线迁移，仍需独立测速确认。",
        ]
        for row in bearing.get("speed_tracking", []):
            bearing_lines.append(f"{row.get('axis', '')} 轴包络 {row['harmonic_order']} 倍频从 {row['early_hz']:.2f} Hz 移至 {row['steady_hz']:.2f} Hz。")
        sections.append(("高频双轨包络", bearing_lines, ["轴", "带宽 Hz", "带内 RMS", "峭度", "基频 Hz", "谐波数", "周期 ms", "自相关", "门控"],
                         screen_rows))

    kinematics_lines = [f"A 轴 2X/1X {number(kin['axial_2x_1x_ratio'], 3)}；H–V 相位差 {number(kin['phase_hv_deg'])}°；"
                        f"径向定向指数 {number(kin['linear_directivity'], 3)}。{kin['phase_status']}。"]
    for row in low.get("nonsynchronous_peaks", []):
        kinematics_lines.append(f"{row['frequency_hz']:.2f} Hz（{row['order']:.2f}X）在三轴均可见，需核对从动轴或外部传振。")
    for row in analysis.get("rule_hits", []):
        if row["rule_id"] in {"R6_MISALIGNMENT_PHASE_OR_2X", "R8_CROSSBAND_HARMONIC_MODULATION"}:
            kinematics_lines.append(row["rule_id"] + " · " + row["evidence_summary"])
    sections.append(("轴向阶次、径向相位与中频边带", kinematics_lines, [], []))

    geo = analysis.get("bearing_geometry_check", {})
    competing = []
    if geo.get("envelope_order") is not None:
        competing.append(f"包络 {geo['envelope_order']:.3f}X；BPFO {number(geo['bpfo_order'], 3)}X（{geo['bpfo_source']}）。")
    electrical = {"EXCLUDED_BY_MOTOR_POLES": "实录极数排除本次 4 极电机 2fL 假设",
                  "2FL_MISMATCH": "录入的 VFD 电频与包络频率不吻合",
                  "COMPETING": "保留 4 极电机 2fL 竞争分支",
                  "NOT_APPLICABLE": "当前测点或证据未触发 4 极 2fL 鉴别"}
    competing.append(electrical.get(geo.get("electrical_branch"), geo.get("electrical_branch", "")))
    for pair in analysis.get("competing_pairs", []):
        competing.extend([pair["coupling_mechanism"], pair["centroid_evidence"]])
    for card in cards:
        competing.extend([card["title"], card["prerequisites"], card["electrical_expected"], card["mechanical_expected"]])
    sections.append(("竞争假设与判别条件", [line for line in competing if line], [], []))
    xy=analysis.get("shaft_displacement")
    if xy:
        sections.append(("实测径向轴心位移轨迹",[xy["note"]],["探头记录点数","时长 s","X 峰峰值 μm","Y 峰峰值 μm"],
                        [[str(xy["samples"]),number(xy["duration_s"],3),number(xy["x_p2p_um"]),number(xy["y_p2p_um"])]]))
    else:
        sections.append(("径向轨迹的测量边界",["本次未输入正交位移探头数据。H/V 同步加速度仅可重建轴承座的窄带速度轨迹，不能据此计算轴相对轴承座的位移。"],[],[]))
    sections.extend(analysis.get("detail_sections", []))
    integral=analysis.get("peak_velocity_band")
    if integral:
        sections.append(("主峰窄带速度积分",["矩形窗、去均值、单边能量积分。分母为同轴 10–1000 Hz 速度均方。"],
                         ["轴","主峰 Hz","积分带 Hz","速度 RMS mm/s","均方占比 %"],
                         [[integral["axis"],number(integral["peak_hz"]),f"{integral['low_hz']:.2f}–{integral['high_hz']:.2f}",
                           number(integral["rms_mm_s"],3),number(integral["share_pct"],1)]]))
    return sections


def render_v40_panels(analysis, directory, enabled, pipeline=None):
    if pipeline is None:
        pipeline = {}
    if not analysis:
        return {}
    output = {}

    def save(figure, key):
        path = Path(directory) / (key + ".png")
        figure.tight_layout()
        figure.savefig(path, dpi=154, facecolor="white", bbox_inches="tight")
        plt.close(figure)
        output[key] = path

    station = analysis["stationarity"]
    key = "panel_D_stationarity"
    ridges = station.get("tracked_peaks_hz", [])
    heat = station.get("plot")
    if (ridges or heat) and enabled(key):
        fig, axes = plt.subplots(len(ridges)+bool(heat), 1, figsize=(7.8, 2.2 * (len(ridges)+bool(heat)) + .5), squeeze=False, sharex=True)
        if heat:
            ax = axes[0,0]
            z = np.asarray(heat["db"])
            mesh = ax.pcolormesh(heat["time_s"],heat["frequency_hz"],z,shading="auto",cmap="viridis",vmin=z.max()-55,vmax=z.max())
            fig.colorbar(mesh,ax=ax,label="dB re 1 m/s²")
            ax.set_ylabel("频率 (Hz)")
            ax.set_title(f"{station['representative_axis']} 轴 · Hann 窗 {heat['window_samples']} 点 · 分辨率 {heat['resolution_hz']:.2f} Hz")
        for ax, ridge in zip(axes[int(bool(heat)):, 0], ridges):
            ax.plot(ridge["time_s"], ridge["frequency_hz"], "o-", color="#226ca6", ms=3.5, lw=1.5)
            if station["steady_slice_idx"]:
                left, right = analysis["analysis_windows_s"][station["representative_axis"]]
                ax.axvspan(left, right, color="#a6e3c9", alpha=.35, label="精细谱稳态窗")
                ax.legend(frameon=False, loc="best")
            ax.set_ylabel({"mid": "中频", "low": "低频", "carrier": "高频载波"}.get(ridge["band"], "跟踪") + "脊线 (Hz)")
            ax.grid(alpha=.22)
        names = {"low": "低频", "mid": "中频", "carrier": "载波"}
        record(pipeline, key, ["跟踪轴", "脊线", "起频 Hz", "末频 Hz"],
               [[station.get("representative_axis"), names.get(r["band"], r["band"]),
                 number(r["frequency_hz"][0]), number(r["frequency_hz"][-1])] for r in ridges],
               REGIMES.get(station["regime"], "待复核") + "。" + station["note"])
        axes[-1, 0].set_xlabel("时间 (s)")
        save(fig, key)

    key = "panel_E_envelope"
    bearing = analysis["blind_bearing"]
    axis_results = bearing.get("axis_results", {})
    if any(row.get("plot") for row in axis_results.values()) and enabled(key):
        fig, (raw, spec, acf) = plt.subplots(3, 1, figsize=(8.2, 7.5))
        lead=bearing.get("representative_axis") or next(iter(axis_results))
        series=axis_results[lead].get("plot",{})
        if "time_s" in series:
            raw.plot(np.asarray(series["time_s"])*1000,series["filtered_m_s2"],lw=.55,label="带通信号",color="#91a9bd")
            raw.plot(np.asarray(series["time_s"])*1000,series["envelope_m_s2"],lw=1,label="Hilbert 包络",color="#c55c36")
            raw.legend(frameon=False)
        raw.set(xlabel="局部相对时间 (ms)",ylabel="加速度 (m/s²)",title=f"{lead} 轴选带信号与解析包络")
        for axis, row in axis_results.items():
            plot = row.get("plot")
            if not plot:
                continue
            color = AXIS_STYLES.get(axis, {}).get("color", "#226ca6")
            spec.plot(plot["envelope_frequency_hz"], plot["envelope_peak_m_s2"], color=color, label=f"{axis} 轴", lw=1.)
            acf.plot(plot["lag_ms"], plot["autocorrelation"], color=color, lw=1.)
        lead_row = axis_results[lead]
        color = AXIS_STYLES[lead]["color"]
        hits = [h for h in lead_row.get("harmonic_hits", []) if len(series.get("envelope_frequency_hz", []))
                and series["envelope_frequency_hz"][0] <= h["frequency_hz"] <= series["envelope_frequency_hz"][-1]][:3]
        label_peaks(spec, [(h["frequency_hz"], h["amplitude_m_s2"],
                            f"{lead} 轴 · {h['frequency_hz']:.2f} Hz", color) for h in hits])
        first = next((h for h in lead_row.get("autocorrelation_peaks", []) if h["order"] == 1 and 2 <= h["lag_ms"] <= 80), None)
        if first:
            label_peaks(acf, [(first["lag_ms"], first["correlation"], f"{lead} 轴 · {first['lag_ms']:.2f} ms", color)])
        rows = [[lead, str(h["order"]), number(h["frequency_hz"]), number(h["amplitude_m_s2"],3), number(h["snr_db"],1)] for h in hits]
        gate = "达到周期激励筛查条件" if lead_row.get("has_periodic_impact") else "未达到周期激励筛查条件"
        reading = f"{lead} 轴{gate}。"
        if hits:
            reading += f"图中检出 {hits[0]['frequency_hz']:.2f} Hz 包络峰。"
            if first:
                reading += f"自相关的首个匹配周期为 {first['lag_ms']:.2f} ms。"
            reading += "需核对转速、轴承参数或电频以区分激励来源。"
        else:
            reading += "显示范围内没有通过谐波检出条件的峰。"
        record(pipeline, key, ["轴", "包络倍次", "峰频 Hz", "峰值 m/s²", "信噪比 dB"], rows, reading)
        spec.set_ylim(bottom=0)
        spec.set(xlabel="包络频率 (Hz)", ylabel="包络峰值 (m/s²)")
        acf.set(xlim=(2, 80), xlabel="滞后 (ms)", ylabel="归一化自相关")
        acf.axhline(.25, color="#65738a", ls=":", lw=.8)
        spec.legend(frameon=False, loc="upper right", bbox_to_anchor=(1, -.17), ncol=3, fontsize=8)
        for ax in (spec, acf):
            ax.grid(alpha=.20)
        save(fig, key)

    key = "panel_F_orbit"
    kin = analysis["kinematics"]
    orbit = kin.get("orbit")
    if orbit and enabled(key):
        fig, ax = plt.subplots(figsize=(6.3, 4))
        ax.plot(orbit["h_mm_s"], orbit["v_mm_s"], color="#176b98", lw=1.4,label="1X")
        if "h_combined_mm_s" in orbit:
            ax.plot(orbit["h_combined_mm_s"],orbit["v_combined_mm_s"],color="#c96635",lw=1.,label="1X + 2X")
        ax.legend(frameon=False)
        ax.axhline(0, color="#8ba5b6", lw=.7)
        ax.axvline(0, color="#8ba5b6", lw=.7)
        ax.set(xlabel="H 轴速度 (mm/s)", ylabel="V 轴速度 (mm/s)", aspect="equal")
        ax.set_title(f"壳体响应｜相位差 {kin['phase_hv_deg']:.1f}°｜定向指数 {kin['linear_directivity']:.3f}")
        ax.grid(alpha=.20)
        record(pipeline, key, ["H–V 相位差 °", "定向指数"],
               [[number(kin["phase_hv_deg"]), number(kin["linear_directivity"],3)]],
               "该轨迹来自同步壳体振动。对照测点方向和跨测点相位，可复核径向响应是否集中在一个方向。")
        save(fig, key)

    key = "panel_G_modulation"
    mid = next((row for row in analysis["midband_peaks"] if row.get("plot")), None)
    if mid and enabled(key):
        fig, ax = plt.subplots(figsize=(7.6, 3.45))
        plot = mid["plot"]
        ax.plot(plot["frequency_hz"], plot["peak_m_s2"], color="#176b98", lw=1.2)
        center = mid["frequency_hz"]
        rows = []
        markers = []
        gaps = []
        for fq, value in sorted([(center, mid["peak_m_s2"]), *[(r["frequency_hz"], r["peak_m_s2"]) for r in mid["sidebands"]]]):
            label = "目标主峰" if fq == center else ("左边带" if fq < center else "右边带")
            delta = abs(fq-center)
            if fq != center:
                gaps.append(f"{label}距主峰 {delta:.2f} Hz")
            rows.append([mid["axis"], label, number(fq), number(value,3), number(delta) if delta else "基准"])
            markers.append((fq, value, f"{label} {fq:.2f} Hz", "#a14a26" if delta else "#174e70"))
        label_peaks(ax, markers)
        ax.grid(alpha=.20)
        ax.set_ylim(bottom=0)
        ax.set(xlabel="频率 (Hz)", ylabel="加速度峰值 (m/s²)",
               title=f"{mid['axis']} 轴  ·  " + ("　/　".join(gaps) or "仅主峰"))
        reading = ("；".join(gaps) + "。比较间隔与同工况转频，有助于判断主峰是否受到周期调制。"
                   if gaps else "本窗口检出主峰，未检出满足判据的边带，无法计算边带间隔。")
        record(pipeline, key, ["轴", "谱线", "峰频 Hz", "峰值 m/s²", "距主峰 Hz"], rows, reading)
        save(fig, key)
    wide=analysis.get("broadband",{})
    if wide and enabled("panel_J_broadband") and any(r.get("plot") for r in wide.values()):
        fig,axes=plt.subplots(len(wide),2,figsize=(10,2.1*len(wide)+.8),squeeze=False)
        for (axis,row),(left,right) in zip(wide.items(),axes):
            plot=row.get("plot")
            if not plot: continue
            c=AXIS_STYLES.get(axis,{}).get("color","#226ca6")
            left.plot(plot["time_s"],plot["acceleration_m_s2"],color=c,lw=.55)
            right.plot(np.array(plot["frequency_hz"])/1000,plot["peak_m_s2"],color=c,lw=.65)
            left.set_ylabel(f"{axis} 加速度 (m/s²)")
            right.set_ylabel("单边峰值 (m/s²)")
        axes[-1,0].set_xlabel("时间 (s)")
        axes[-1,1].set_xlabel("频率 (kHz)")
        record(pipeline, "panel_J_broadband", ["轴", "选带主峰 Hz", "峰值 m/s²"],
               [[a, number(r.get("carrier_peak_hz")), number(r.get("carrier_peak_m_s2"),3)] for a,r in wide.items()],
               "左侧看各轴波形，右侧查能量集中的频段。表中列出各轴解调频带内的最高谱线。")
        save(fig,"panel_J_broadband")
    xy=analysis.get("shaft_displacement",{}).get("plot")
    if xy and enabled("panel_I_shaft"):
        fig,ax=plt.subplots(figsize=(6,4))
        ax.plot(xy["x_um"],xy["y_um"],color="#2a7487",lw=.8)
        ax.plot(xy["x_um"][0],xy["y_um"][0],"o",ms=5,label="起点")
        ax.set(xlabel="X 相对位移 (μm)",ylabel="Y 相对位移 (μm)",aspect="equal",
               title=f"正交探头同步位移 · 前 {xy['samples_shown']} 点")
        ax.grid(alpha=.22);ax.legend(frameon=False)
        shaft = analysis["shaft_displacement"]
        record(pipeline, "panel_I_shaft", ["点数", "时长 s", "X 峰峰值 μm", "Y 峰峰值 μm"],
               [[str(shaft["samples"]), number(shaft["duration_s"],3), number(shaft["x_p2p_um"]), number(shaft["y_p2p_um"])]], shaft["note"])
        save(fig,"panel_I_shaft")
    key = "panel_H_orders"
    fr = analysis["low_frequency_orders"]["shaft_frequency_hz"]
    if fr and enabled(key):
        fig,(ax,bx)=plt.subplots(2,1,figsize=(7.8,5.6))
        for axis,entry in analysis["low_frequency_orders"]["axis_orders"].items():
            c=AXIS_STYLES.get(axis,{}).get("color","#226ca6")
            spectrum=entry.get("plot")
            if spectrum:
                ax.plot(spectrum["order"],spectrum["peak_mm_s"],color=c,lw=1,label=axis+" 轴")
            env=axis_results.get(axis,{}).get("plot")
            if env:
                bx.plot(np.asarray(env["envelope_frequency_hz"])/fr,env["envelope_peak_m_s2"],color=c,lw=1)
        rows = []
        for subplot, domain in [(ax,"速度"), (bx,"包络")]:
            candidates = []
            for axis,entry in analysis["low_frequency_orders"]["axis_orders"].items():
                if domain == "速度":
                    series = entry.get("plot", {}).get("order", [])
                    peaks = [(p["peak_mm_s"],p["frequency_hz"]) for p in entry.get("peaks", [])]
                else:
                    env = axis_results.get(axis,{})
                    series = np.asarray(env.get("plot",{}).get("envelope_frequency_hz", []))/fr
                    peaks = [(p["amplitude_m_s2"],p["frequency_hz"]) for p in env.get("harmonic_hits", [])]
                candidates.extend((amp, fq, axis) for amp, fq in peaks if len(series) and series[0] <= fq/fr <= series[-1])
            axial = analysis["low_frequency_orders"]["axis_orders"].get("A",{})
            if domain == "速度" and kin.get("axial_harmonic_support") and axial.get("plot"):
                candidates = [(p["peak_mm_s"],p["frequency_hz"],"A") for n,p in axial.get("orders",{}).items() if n in {"1","2"}]
            markers = []
            for amp,fq,axis in sorted(candidates, reverse=True):
                order = fq/fr
                if any(abs(order-mark[0]) < .2 for mark in markers):
                    continue
                rows.append([domain,axis,number(fq),number(order,3), number(amp,3) + (" mm/s" if domain=="速度" else " m/s²")])
                markers.append((order,amp,f"{axis} 轴 · {order:.3f}X",AXIS_STYLES[axis]["color"]))
                if len(markers)==2: break
            label_peaks(subplot, markers)
            subplot.set_ylim(bottom=0)
        source = SHAFT_SOURCES.get(analysis["low_frequency_orders"]["shaft_source"], "来源待核")
        ax.set_title(f"1X = {fr:.2f} Hz（{source}）", loc="left", fontsize=11)
        record(pipeline, key, ["谱型","轴","峰频 Hz","阶次 X","峰值"], rows,
               f"1X = {fr:.2f} Hz（{source}）。阶次等于峰频除以参考转频。例如 2X 表示该分量每转重复两次。"
               + ("本次采用估算转频，请用同步测速复核。" if source=="共用谱峰推定" else ""))
        if kin.get("axial_harmonic_support"):
            pipeline["chart_review"][key]["reading"] += f" 本窗 A 轴 2X/1X 幅值比为 {kin['axial_2x_1x_ratio']:.3f}。"
        ax.set(xlabel="参考轴阶次",ylabel="速度峰值 (mm/s)")
        bx.set(xlabel="参考轴阶次",ylabel="包络峰值 (m/s²)")
        for a in (ax,bx): a.grid(alpha=.22)
        ax.legend(frameon=False, loc="lower right", fontsize=8)
        save(fig,key)
    return output
