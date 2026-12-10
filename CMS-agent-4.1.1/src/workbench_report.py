"""工作台预览、定稿大图与 Word 共用的报告结构和图表配置。"""
from pathlib import Path
import math

import numpy as np
from matplotlib import pyplot as plt
from matplotlib.ticker import MaxNLocator
from PIL import Image

from font_theme import AXIS_STYLES, configure_cms_report_theme
from format_timebase_audit_operator import audit_triaxial_bundle
from snapshot_sentinel_operator import load_cms_trend_excel

from chart_review import label_peaks, record, review_page
from report_features_v40 import V40_PANELS, feature_sections, render_v40_panels

MODES = {
    "FULL_TRIAXIAL": "温振＋完整三轴波形",
    "PARTIAL_WAVEFORM": "温振＋部分波形",
    "WAVEFORM_ONLY": "仅波形",
    "TREND_ONLY": "仅温振趋势",
}
PANEL_TITLES = {
    "panel_A": "温振趋势与推断工况",
    "panel_B": "分频带加速度有效值",
    "panel_C1": "低频速度谱",
    "panel_C2": "高频加速度谱",
    "panel_C_lf_accel": "低频加速度谱",
    **V40_PANELS,
}
TIERS = {"PRIMARY_CANDIDATE": "首要可能", "SECONDARY_CANDIDATE": "次要可能", "WATCH_ITEM": "跟踪观察"}
MAINTENANCE = {
    "online": "在线复核动作", "shutdown": "计划停机维保措施",
    "spares": "备件与工具", "redlines": "防过度维修红线", "retest": "同工况复测闭环",
}
REVIEW = {"confirmed": "确认无误", "amended": "人工修订后确认", "pending": "待现场补证"}
STATES = {
    "OFF": "停机", "COLD_RAMP": "冷机启升", "WARMING": "热爬坡",
    "THERMAL_STEADY": "热平衡稳态", "COOLING": "停机冷却",
    "STOPPED": "停机", "COLD_START": "冷机启动", "WARMUP_TRANSIENT": "热爬坡",
    "COOLDOWN": "冷却", "UNKNOWN": "无法判定",
    "off_stable": "停机", "cold_start_ramp": "冷机启升", "running_steady": "热平衡稳态",
    "shutdown_cooling": "停机冷却", "gap_unknown": "间隔缺失",
}


def format_value(value, digits=2):
    if value is None or isinstance(value, float) and not math.isfinite(value):
        return "未测"
    if isinstance(value, (int, float)):
        return f"{value:.{digits}f}"
    return str(value)


def report_sections(conclusion, pipeline):
    """以可编辑正文、指标单元格和复核签注组成两种格式的同一内容。"""
    unified = conclusion.unified_diagnosis
    metrics = conclusion.triaxial_key_metrics
    mode = pipeline.get("input_mode")
    tri = pipeline.get("triaxial_bundle_audit", {})
    trend = pipeline.get("snapshot_sentinel", {})
    ref = unified.get("reference_line", {})
    from operating_decision import operating_decision, decision_line
    decision = pipeline.get("operating_decision") or operating_decision(pipeline)
    first_line = decision_line(decision)
    detail = conclusion.headline_conclusion.removeprefix(first_line).strip()
    readout = [
        first_line, decision["trip_basis"], decision["basis"],
        f"设备编码：{conclusion.asset_id}　设备：{conclusion.equipment_name}　测点：{conclusion.point_name}",
        f"输入模式：{MODES.get(mode, '联合诊断')}　振动筛查分级：{unified.get('severity_short', '未定级')}",
        detail,
        conclusion.capture_context_summary,
        *pipeline.get("degraded_capabilities", []),
    ]
    if ref:
        readout.append(
            f"速度参考线：{ref.get('value_mm_s')} mm/s｜{ref.get('source', '')}｜"
            f"{ref.get('applicable_machine', '')}｜{ref.get('measurement_condition', '')}"
        )
    v40_analysis = pipeline.get("diagnostic_v40")
    if v40_analysis:
        readout.extend(row["message"] for row in v40_analysis.get("trend_context", []) if row["warning_code"])
    sections = [("诊断结论与工况", [line for line in readout if line], [], [])]
    sections.extend(feature_sections(v40_analysis, conclusion.maintenance_plan.get("decisive_test_cards", [])))

    if trend:
        steady = trend.get("steady_summary", {})
        directions = trend.get("triaxial_diagnosis", {})
        inc = trend.get("inclination_diagnosis", {})
        stats = [
            ("有效快照", trend.get("valid_snapshots", 0), "点"),
            ("稳态样本", steady.get("steady_points", 0), "点"),
            ("稳态时长", steady.get("steady_span_hours"), "h"),
            ("稳态速度 P50", steady.get("vel_p50_mm_s"), "mm/s"),
            ("稳态速度 P75", steady.get("vel_p75_mm_s"), "mm/s"),
            ("稳态高频加速度 P50", steady.get("hf_acc_p50_m_s2"), "m/s²"),
            ("稳态温度 P50", steady.get("temp_p50_c"), "°C"),
            ("趋势速度 A/径向", directions.get("axial_to_radial_ratio"), ""),
            ("趋势速度 V/H", directions.get("v_to_h_ratio"), ""),
            ("趋势高频加速度 A/径向", directions.get("hf_axial_to_radial_ratio"), ""),
            ("趋势高频加速度 V/H", directions.get("hf_v_to_h_ratio"), ""),
        ]
        lines = [trend.get("quadrant_label_zh", ""), directions.get("direction_clue", "")]
        lines.append("工况计数：" + "、".join(f"{STATES.get(k, k)} {v}" for k, v in trend.get("state_counts", {}).items()))
        if inc.get("has_inclination_data"):
            lines.append("倾角复核：疑似传感器松动" if inc.get("sensor_looseness_risk") else "已有倾角记录，当前未见松动风险跳变。")
        else:
            lines.append("倾角未测。")
        sections.append(("温振统计与方向线索", [line for line in lines if line], ["指标", "测值", "单位"],
                         [[label, format_value(value), unit] for label, value, unit in stats]))
    if tri:
        axis_audits = tri.get("axis_audits", {})
        names = [axis for axis in "VAH" if axis in axis_audits]
        lf = metrics.get("triaxial_lf_acceleration", {}).get("per_axis", {})
        stats = [
            ["采样率 (Hz)", *[format_value(axis_audits[a].get("recommended_fs_hz")) for a in names]],
            ["样本数", *[str(axis_audits[a].get("n_samples", "未测")) for a in names]],
            ["加速度 RMS (m/s²)", *[format_value(metrics.get("axis_acc_rms_m_s2", {}).get(a)) for a in names]],
            ["速度 RMS (mm/s)", *[format_value(metrics.get("axis_vel_rms_mm_s", {}).get(a), 3) for a in names]],
            ["低频加速度 RMS (m/s²)", *[format_value(lf.get(a, {}).get("lf_acc_rms_m_s2")) for a in names]],
        ]
        notes = [
            f"波形方向比核验：A/径向 {format_value(tri.get('direction_ratio_a'))}，V/H {format_value(tri.get('direction_ratio_vh'))}。",
            *tri.get("issues", []),
        ]
        notes.extend(f"{hit['rule_id']} · {hit['evidence_summary']}"
                     for hit in pipeline.get("multiband_joint_rules", {}).get("rule_hits", []))
        sections.append(("波形指标与规则证据", notes, ["指标", *[f"{a} 轴" for a in names]], stats))
        sections.append(("盲轴承筛查", [conclusion.bearing_screening_verdict], [], []))
    events = unified.get("joint_events", [])
    if events:
        event_lines = []
        for event in events:
            event_lines.extend(str(event[key]) for key in (
                "event_and_time", "trend_and_baseline_change", "paired_waveform_and_dt",
                "spectral_feature_and_axis", "judgment_and_retest_condition",
            ) if event.get(key))
        sections.append(("事件级证据及复测条件", event_lines, [], []))

    candidate_lines = []
    for rank, candidate in enumerate(conclusion.ranked_possibilities, 1):
        mech = candidate.get("mechanism_record", {})
        candidate_lines.append(
            f"{rank:02d}　{candidate.get('hypothesis_name_zh', '')} ｜ {TIERS.get(candidate.get('tier'), '跟踪观察')}"
            f" ｜ {candidate.get('mechanism_support_level', '人工判定')}"
        )
        candidate_lines.extend(f"依据：{line}" for line in candidate.get("measured_evidence", []))
        for key, label in [
            ("applicable_scope", "适用范围"), ("physical_mechanism", "机理及传递路径"),
            ("competing_explanations", "竞争解释"), ("discrimination_criteria", "判别复核动作"),
            ("priority_change_criteria", "优先级变更判据"),
        ]:
            value = mech.get(key)
            if value:
                candidate_lines.append(f"{label}：" + ("、".join(map(str, value)) if isinstance(value, list) else str(value)))
        ranking = mech.get("v40_ranking")
        if ranking:
            candidate_lines.append(f"证据分 {ranking['evidence_score']}，特征调整 {ranking['feature_adjustment']}，"
                                   f"反证扣分 {ranking['counter_penalty']}。")
        for key in ("supporting_evidence", "counter_evidence", "missing_or_unmeasured"):
            for item in mech.get(key, []):
                candidate_lines.append(f"{item.get('status', '未测')} · {item.get('expectation', '')}：{item.get('detail', '')}")
    sections.append(("候选机理与证据", candidate_lines or ["当前未保留候选机理。"], [], []))
    maintenance_rows = []
    for key, title in MAINTENANCE.items():
        actions = conclusion.edited_maintenance.get(key, [])
        maintenance_rows.extend([[title, str(i), action] for i, action in enumerate(actions, 1)]
                                or [[title, "—", "未列出。"]])
    sections.append(("分级维保建议", [], ["措施分组", "序号", "措施与执行要求"], maintenance_rows))
    supplements = [s.get("description") or s.get("item_text") or s.get("text") or "" for s in conclusion.supplement_checklist]
    sections.append(("待补证清单", [s for s in supplements if s] or ["未列出。"], [], []))
    review = conclusion.review
    sections.append(("人工复核签注", [f"复核备注：{review['notes']}"] if review.get("notes") else [],
                     ["复核人", "复核状态", "确认时间"],
                     [[review.get("reviewer", ""), REVIEW.get(review.get("status"), "待复核"), review.get("confirmed_at", "")]]))
    return sections


def _finish_panel(fig, directory, key, paths):
    path = directory / f"{key}.png"
    fig.tight_layout(pad=1.5)
    fig.savefig(path, dpi=154, facecolor="white", bbox_inches="tight")
    plt.close(fig)
    paths[key] = path


def render_panels(pipeline, axis_sources, snapshot_source, directory, options=None):
    configure_cms_report_theme()
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    enabled = lambda key: options is None or options.get(key, {}).get("included", True)
    paths = {}
    if snapshot_source is not None and enabled("panel_A"):
        points = load_cms_trend_excel(snapshot_source)[0] if isinstance(snapshot_source, (str, Path)) else list(snapshot_source)
        series = [
            ("振动速度 (mm/s)", "vel"), ("高频加速度 (m/s²)", "hf_acc"),
            ("温度 (°C)", "temp"), ("倾角 (°)", "inc"),
        ]
        series = [(label, attr) for label, attr in series if any(
            getattr(point, name) is not None for point in points
            for name in (["temp_c"] if attr == "temp" else [f"{attr}_{axis.lower()}" for axis in "VAH"])
        )]
        if series:
            fig, axes = plt.subplots(len(series), 1, figsize=(9.0, 1.65 * len(series) + 0.7), sharex=True, squeeze=False)
            x = np.arange(len(points))
            sentinel = pipeline.get("snapshot_sentinel", {})
            states = sentinel.get("point_states", [])
            from diagnosis_report_visualizer import STATE_STYLE_MAP, _contiguous_state_spans
            for axis, (label, attr) in zip(axes[:, 0], series):
                if len(states) == len(points):
                    shown = set()
                    for first, last, state in _contiguous_state_spans(states):
                        color, alpha, name = STATE_STYLE_MAP.get(state, ("#F0F4F8", .45, state))
                        legend = name if state not in shown and attr == series[0][1] else None
                        axis.axvspan(first - .5, last + .5, color=color, alpha=alpha, label=legend)
                        shown.add(state)
                specs = [("temp_c", "#BE3F4F", "温度")] if attr == "temp" else [
                    (f"{attr}_{key.lower()}", AXIS_STYLES[key]["color"], f"{key} 轴") for key in "VAH"
                ]
                for column, color, name in specs:
                    values = np.asarray([getattr(point, column) for point in points], dtype=float)
                    if np.isfinite(values).any():
                        axis.plot(x, values, color=color, lw=1.15, label=name)
                ref = pipeline.get("joint_trend_spectrum_evidence", {}).get("reference_line", {})
                if attr == "vel" and ref.get("value_mm_s"):
                    axis.axhline(ref["value_mm_s"], color="#BE3F4F", lw=1, ls="--", label="配置参考线")
                alignment = pipeline.get("waveform_snapshot_alignment", {})
                if alignment.get("matched"):
                    axis.axvline(alignment["snapshot_index"], color="#495372", ls=":", lw=1, label="波形匹配点")
                axis.set_ylabel(label, fontsize=9)
                axis.grid(alpha=.22)
                axis.yaxis.set_major_locator(MaxNLocator(4))
                axis.legend(loc="upper left", fontsize=7, ncol=5, framealpha=.85)
            ticks = np.unique(np.linspace(0, len(points) - 1, min(6, len(points)), dtype=int))
            axes[-1, 0].set_xticks(ticks, [points[i].timestamp.replace("T", " ")[5:16] for i in ticks], fontsize=8)
            steady = sentinel.get("steady_summary", {})
            record(pipeline, "panel_A", ["快照数", "稳态样本", "稳态速度中位 mm/s", "稳态温度中位 °C"],
                   [[str(len(points)), str(steady.get("steady_points", 0)), format_value(steady.get("vel_p50_mm_s")), format_value(steady.get("temp_p50_c"))]],
                   "横坐标按快照顺序排列。先确认波形采集时刻是否覆盖趋势高值段，再判断两者能否对应。")
            _finish_panel(fig, directory, "panel_A", paths)
    if not axis_sources:
        return paths

    audit, waves = audit_triaxial_bundle(axis_sources, acceleration_si=True)
    spectra = {}
    for axis, wave in waves.items():
        ac = wave - np.mean(wave)
        fs = audit.axis_audits[axis].recommended_fs_hz
        f = np.fft.rfftfreq(len(ac), d=1 / fs)
        win = np.hanning(len(ac))
        acc = np.abs(np.fft.rfft(ac * win)) * 2 / win.sum()
        vel = np.divide(acc * 1000, 2 * np.pi * f, out=np.zeros_like(acc), where=f >= 10)
        rms = np.abs(np.fft.rfft(ac)) ** 2 / len(ac) ** 2
        rms[1:] *= 2
        if len(ac) % 2 == 0:
            rms[-1] /= 2
        spectra[axis] = (f, acc, vel, rms)
    ordered = [a for a in "VAH" if a in spectra]
    if enabled("panel_B"):
        bands = [(0.5, None, "全频"), (10, 1000, "10–1000 Hz"), (1000, 3000, "1–3 kHz"),
                 (3000, 5000, "3–5 kHz"), (5000, 10000, "5–10 kHz")]
        fig, ax = plt.subplots(figsize=(8, 3.2))
        xx = np.arange(len(bands))
        width = .72 / len(ordered)
        band_rows = []
        for i, axis in enumerate(ordered):
            values = [axis]
            f, _, _, energy = spectra[axis]
            for j, (lo, hi, _) in enumerate(bands):
                pos = j + (i - (len(ordered) - 1) / 2) * width
                if f[-1] <= lo or hi is not None and f[-1] < hi:
                    values.append("未覆盖")
                    ax.text(pos, 0, "未覆盖", rotation=90, va="bottom", ha="center", fontsize=7)
                    continue
                mask = (f >= lo) & (f <= (hi or f[-1]))
                value = np.sqrt(energy[mask].sum())
                values.append(f"{value:.2f}")
                ax.bar(pos, value, width=.9 * width, color=AXIS_STYLES[axis]["color"], label=axis if j == 0 else None)
                ax.annotate(f"{value:.2f}", (pos, value), xytext=(0, 3), textcoords="offset points", ha="center", fontsize=7)
            band_rows.append(values)
        record(pipeline, "panel_B", ["轴", *[b[2] for b in bands]], band_rows, "柱高表示加速度有效值（m/s²）。在同一轴比较各频带，可定位振动集中的频段。")
        ax.margins(y=.25)
        ax.set_xticks(xx, [b[2] for b in bands])
        ax.set_ylabel("加速度 RMS (m/s²)")
        ax.grid(axis="y", alpha=.20)
        ax.legend(frameon=False)
        _finish_panel(fig, directory, "panel_B", paths)

    for key, lo, hi, column, label in [
        ("panel_C1", 10, 400, 2, "速度单边峰值 (mm/s)"),
        ("panel_C_lf_accel", 10, 1000, 1, "加速度单边峰值 (m/s²)"),
        ("panel_C2", 1000, 5500, 1, "加速度单边峰值 (m/s²)"),
    ]:
        if not enabled(key):
            continue
        lines = []
        for axis in ordered:
            spec = spectra[axis]
            f = spec[0]
            use = (f >= lo) & (f <= hi)
            if use.sum() > 1:
                lines.append((axis, f[use], spec[column][use]))
        if not lines:
            continue
        fig, ax = plt.subplots(figsize=(8, 3.0))
        peaks = []
        from diagnosis_report_visualizer import _find_top_peaks
        for axis, fq, amp in lines:
            ax.plot(fq, amp, color=AXIS_STYLES[axis]["color"], lw=1, label=f"{axis} 轴")
            peaks.extend((value, frequency, axis) for value, frequency in _find_top_peaks(
                fq, amp, lo, min(hi, float(fq[-1])), n_top=3, min_sep_hz=(hi - lo) / 18))
        unit = "mm/s" if column == 2 else "m/s²"
        table = []
        reading = "当前频带内没有检出可标注的局部峰。"
        if peaks:
            lead = max(peaks)[2]
            pair = sorted(sorted((p for p in peaks if p[2] == lead), reverse=True)[:2], key=lambda p: p[1])
            markers = []
            for i, (value, freq, axis) in enumerate(pair, 1):
                tag = f"P{i}"
                table.append([tag, axis, f"{freq:.2f}", f"{value:.3f}"])
                markers.append((freq, value, f"{tag} · {axis} 轴 {freq:.2f} Hz", AXIS_STYLES[axis]["color"]))
            label_peaks(ax, markers)
            reading = f"{lead} 轴在显示频带内出现最强峰。"
            if len(pair) == 2:
                gap = pair[1][1] - pair[0][1]
                ax.set_title(f"同轴两处突出峰的频差  Δf = {gap:.2f} Hz", fontsize=11, loc="left")
                reading += f"标出的两峰相差 {gap:.2f} Hz，中间可能还有其他谱峰。判断周期调制需结合边带图。"
        record(pipeline, key, ["标记", "轴", "频率 Hz", f"峰值 {unit}"], table, reading)
        ax.set_xlim(lo, min(hi, max(float(f[-1]) for _, f, _ in lines)))
        ax.margins(y=.24)
        ax.set_xlabel("频率 (Hz)")
        ax.set_ylabel(label)
        ax.grid(alpha=.20)
        ax.legend(frameon=False)
        _finish_panel(fig, directory, key, paths)
    paths.update(render_v40_panels(pipeline.get("diagnostic_v40"), directory, enabled, pipeline))
    return paths


def panel_entries(paths, options):
    priority = ["panel_G_modulation", "panel_E_envelope", "panel_H_orders"]
    for key in dict.fromkeys([*(k for k in priority if k in paths), *paths]):
        path = paths[key]
        option = (options or {}).get(key, {})
        if option.get("included", True):
            yield key, path, option.get("title", PANEL_TITLES[key]), option.get("note", "")


def render_workbench_summary(output, conclusion, pipeline, paths, options):
    from diagnosis_report_visualizer import _wrap_cjk
    output = Path(output)
    sections = report_sections(conclusion, pipeline)
    entries = list(panel_entries(paths, options))
    # 连续分页按行布局，用户长文本和候选全量保留。
    rows = []
    for title, lines, headers, table in sections:
        rows.append((title, True))
        rows.extend((line, False) for entry in lines for line in _wrap_cjk(entry, 93))
        if headers:
            rows.append(("　｜　".join(headers), True))
            rows.extend((line, False) for row in table for line in _wrap_cjk("　｜　".join(row), 93))
        rows.append(("", False))
    configure_cms_report_theme()
    page_count = len(entries) + math.ceil(len(rows)/39)
    out_paths = []
    def save_page(fig):
        i = len(out_paths) + 1
        path = output if i == 1 else output.with_name(f"{output.stem}_p{i}{output.suffix}")
        fig.text(.95, .18/fig.get_figheight(), f"{i} / {page_count}", ha="right", fontsize=9, color="#30506D")
        fig.savefig(path, dpi=150, facecolor=fig.get_facecolor())
        plt.close(fig)
        out_paths.append(path)
    for key, path, title, note in entries:
        evidence = pipeline.get("chart_review", {}).get(key, {})
        save_page(review_page(path, title, evidence, note, conclusion, pipeline))
    for start in range(0, len(rows), 39):
        chunk = rows[start:start + 39]
        fig = plt.figure(figsize=(15, max(3.2, 1.35 + .245 * len(chunk))), facecolor="#F1F6FC")
        size = fig.get_figheight()
        fig.text(.05, 1 - .39/size, "CMS-agent · 诊断与维保记录", fontsize=20, color="#173753", weight="bold")
        for i, (line, title) in enumerate(chunk):
            fig.text(.05, 1 - (1.02 + i * .245)/size, line, fontsize=11 if title else 10,
                     weight="bold" if title else "normal", color="#175580" if title else "#193953")
        save_page(fig)
    conclusion.chart_path = str(output)
    conclusion.continuation_chart_paths = [str(path) for path in out_paths[1:]]
    return output
