"""Use measured velocity and local temperature to qualify trend windows."""

import numpy as np


def standby_valleys(velocity, valid):
    finite = valid & np.isfinite(velocity)
    running = velocity[finite & (velocity >= .5)]
    if not len(running):
        return np.zeros(len(velocity), dtype=bool), None
    gate = min(.5, .25 * float(np.percentile(running, 75)))
    return finite & (velocity >= 0) & (velocity < gate), gate


def qualify_steady_temperatures(states, temperature, velocity, gaps, cfg):
    """Require a running measurement and a locally stable temperature observation."""
    i = 0
    while i < len(states):
        if states[i] != "running_steady":
            i += 1
            continue
        end = i + 1
        while end < len(states) and states[end] == "running_steady" and not gaps[end]:
            end += 1
        radius = max(1, cfg.thermal_ramp_window_pts // 2)
        for sample in range(i, end):
            local = temperature[max(i, sample - radius):min(end, sample + radius + 1)]
            paired = local[np.isfinite(local)]
            if not np.isfinite(velocity[sample]) or not np.isfinite(temperature[sample]) or len(paired) < 2:
                states[sample] = "running_unverified"
            elif np.ptp(paired) >= cfg.thermal_ramp_delta_c:
                states[sample] = "thermal_transition"
        i = end


def intermittent_facts(points, states, valleys, gate, hf, valid, gaps):
    off_mask = np.asarray([s.startswith("off_") or s == "standby_valley" for s in states], dtype=bool)
    previous_off = np.r_[False, off_mask[:-1]]
    previous_valley = np.r_[False, valleys[:-1]]
    running = np.asarray([s in {"running_steady", "running_unverified", "thermal_transition", "cold_start_ramp"}
                          for s in states], dtype=bool)
    prev_running = np.r_[False, running[:-1]]
    steady = np.asarray(states) == "running_steady"
    baseline_points = hf[np.isfinite(hf) & steady]
    median = float(np.median(baseline_points)) if len(baseline_points) >= 3 else None
    spikes = []
    if median is not None and median > 0:
        limit = 2.5 * median
        for i in np.flatnonzero(valid & np.isfinite(hf) & (hf > limit)):
            if not (0 < i < len(hf) - 1 and not (gaps[i] or gaps[i+1])
                    and np.isfinite(hf[i-1]) and hf[i-1] <= limit
                    and np.isfinite(hf[i+1]) and hf[i+1] <= limit):
                continue
            p = points[i]
            axis = max("AVH", key=lambda a: getattr(p, f"hf_acc_{a.lower()}", None)
                       if getattr(p, f"hf_acc_{a.lower()}", None) is not None else -1.)
            spikes.append({"index": int(i), "timestamp": p.timestamp, "axis": axis, "hf_acc_rms_m_s2": float(hf[i]),
                           "multiple_of_steady_median": float(hf[i] / median), "state": states[i]})
    return {"standby_gate_mm_s": gate, "standby_valley_points": int(valleys.sum()),
            "standby_valley_episodes": int(np.sum(valleys & (~previous_valley | gaps))),
            "off_or_standby_episodes": int(np.sum(off_mask & (~previous_off | gaps))),
            "observed_stops": int(np.sum(off_mask & prev_running & ~gaps)),
            "observed_starts": int(np.sum(running & previous_off & ~gaps)),
            "steady_hf_median_m_s2": median, "isolated_hf_spikes": spikes}


def trend_evidence(result):
    sentinel = result.get("snapshot_sentinel", {})
    if not sentinel.get("valid_snapshots"):
        return None
    summary = sentinel.get("steady_summary", {})
    intermittent = sentinel.get("intermittent", {})
    joint = result["joint_trend_spectrum_evidence"]
    risk = joint.get("risk_assessment", {})
    coverage = joint.get("window_split", {}).get("high_value_coverage", {})
    matched = result.get("waveform_snapshot_alignment", {})

    def measured(value, decimals=2):
        return f"{value:.{decimals}f}" if value is not None else "未测"

    reading = risk.get("temperature_label") or "温度未测"
    if risk.get("r0", {}).get("trend_velocity_comparable", True) and risk.get("steady_velocity_mm_s") is not None:
        reading = f"稳态速度中位 {measured(risk['steady_velocity_mm_s'])} mm/s。{reading}"
    if intermittent and intermittent.get("standby_gate_mm_s") is not None:
        n = intermittent["standby_valley_points"]
        episodes = intermittent["standby_valley_episodes"]
        reading += (f"。三轴最大速度门限 {intermittent['standby_gate_mm_s']:.3g} mm/s 筛除 {n} 个"
                    f"离散谷值（{episodes} 段）。推断停机 {intermittent['observed_stops']} 次、"
                    f"恢复运行 {intermittent['observed_starts']} 次")
    reading += "。"
    capture = []
    if matched.get("matched"):
        window_time = matched["waveform_timestamp"].replace("T", " ")[:19]
        trend_time = matched["timestamp"].replace("T", " ")[:19]
        short_time = trend_time[11:] if trend_time[:10] == window_time[:10] else trend_time
        capture.append(f"{window_time} 抓拍，最近趋势点 {short_time}，相差约 {matched['time_diff_sec']:g} 秒。")
    elif result.get("triaxial_bundle_audit"):
        capture.append("抓拍与趋势时刻待核，峰值时段应独立复采。")
    peak_event = next((event for event in joint.get("joint_events", ()) if event.get("event_id") == "EVT-01"), None)
    if peak_event:
        event = peak_event["event_and_time"].replace("，running_steady", "，稳态")
        capture.append(event + "。 " + peak_event["trend_and_baseline_change"].replace("；", "。") + "。")
    if result.get("engine_version")=="4.4" and coverage.get("amplitude_ratio") is not None:
        capture.append(f"{coverage['axis']} 轴抓拍与趋势峰幅值比 {coverage['amplitude_ratio']:.1%}，时间覆盖另核。")
    elif coverage.get("amplitude_ratio") is not None:
        capture.append(f"{coverage['axis']} 轴抓拍覆盖所在连续稳态段峰值的 {coverage['amplitude_ratio']:.1%}。")
    spikes = intermittent.get("isolated_hf_spikes", [])
    for event in sorted(spikes, key=lambda row: row["hf_acc_rms_m_s2"], reverse=True)[:2]:
        capture.append(f"{event['timestamp']} 的 {event['axis']} 轴高频加速度为 {event['hf_acc_rms_m_s2']:.3f} m/s²，"
                       f"为稳态中位的 {event['multiple_of_steady_median']:.1f} 倍。请核对启停、卡料或负载突变记录。")
    if result.get("engine_version")=="4.4":
        capture=[s.replace("为稳态中位的","为三轴最大值序列稳态中位的") for s in capture]
    return {"reading": reading, "capture": capture, "coverage": coverage, "isolated_hf_spikes": spikes,
            "headers": ["有效快照", "稳态样本", "稳态速度中位 (mm/s)", "稳态温度中位 (°C)"],
            "rows": [[str(sentinel["valid_snapshots"]), str(summary.get("steady_points", 0)),
                      measured(summary.get("vel_p50_mm_s")), measured(summary.get("temp_p50_c"))]]}
