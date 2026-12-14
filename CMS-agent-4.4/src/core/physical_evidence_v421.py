"""V4.2.1 物理证据及图表使用的结构化事实。"""

from dataclasses import dataclass, fields
from math import isfinite
from statistics import median


@dataclass(frozen=True)
class EvidenceThresholds:
    frequency_relative_tolerance: float = .015
    electrical_harmonic_snr_db: float = 16.
    electrical_period_correlation: float = .65
    electrical_retained_correlation: float = .80
    dominant_radial_energy_ratio: float = .70
    vertical_radial_ratio: float = 1.50
    axial_radial_ratio: float = .80
    significant_secondary_ratio: float = .10
    low_kurtosis: float = 2.5
    high_local_kurtosis: float = 6.
    axial_primary_ratio: float = 1.5
    significant_harmonic_ratio: float = .10
    sideband_max_error: float = .05
    sideband_min_snr_db: float = 8.


def get_evidence_thresholds(profile, asset):
    settings = dict((profile or {}).get("diagnostic_evidence_thresholds", {}))
    settings.update(asset.get("diagnostic_evidence_thresholds", {}))
    valid = {field.name for field in fields(EvidenceThresholds)}
    return EvidenceThresholds(**{key: float(value) for key, value in settings.items()
                                  if key in valid and _positive(value) is not None})


def _positive(value):
    try:
        value = float(value)
    except (ValueError, TypeError):
        return None
    return value if isfinite(value) and value > 0 else None


def mains_frequency(asset):
    return _positive(asset.get("mains_freq_hz")) or _positive(asset.get("mains_hz")) or 50.


def electrical_competition(analysis, asset, component, thresholds, signal_basis):
    """比较电频与机械阶次。频率比较与跨轴相位有效性无关。"""
    result = {"active": False, "diagnosis_limits": "同窗谱线和自相关为同源证据，来源待独立复核。"}
    low = analysis["low_frequency_orders"]
    shaft = low.get("shaft_frequency_hz")
    if not (signal_basis and shaft and component["component_role"] in {"motor", "bearing"}
            and component["bearing_allowed"]):
        return result

    references = [("mains", 2 * mains_frequency(asset))]
    vfd = _positive(asset.get("vfd_output_hz"))
    if vfd and asset.get("motor_drive") != "fixed":
        references.insert(0, ("vfd", 2 * vfd))
    source_order = {source: index for index, (source, _) in enumerate(references)}
    options = []
    for axis, value in analysis["blind_bearing"].get("axis_results", {}).items():
        observed = value.get("candidate_impact_freq_hz")
        band = value.get("band_hz")
        if not (observed and band):
            continue
        speed_order = observed / shaft
        resolution = analysis["refined_metrics"].get(axis, {}).get("df_hz", 0.)
        tolerance = max(resolution, thresholds.frequency_relative_tolerance * observed)
        if speed_order >= .5 and abs(observed - round(speed_order) * shaft) <= tolerance:
            continue
        harmonics = {row["order"]: row for row in value.get("harmonic_hits", [])}
        periods = {row["order"]: row for row in value.get("autocorrelation_peaks", [])}
        required = (1, 2, 3)
        if not all(order in harmonics and order in periods for order in required):
            continue
        if min(harmonics[order]["snr_db"] for order in required) < thresholds.electrical_harmonic_snr_db:
            continue
        correlation = [periods[order]["correlation"] for order in required]
        if (min(correlation) < thresholds.electrical_period_correlation
                or correlation[-1] < correlation[0] * thresholds.electrical_retained_correlation):
            continue
        for source, reference in references:
            offset = abs(observed - reference)
            if offset <= tolerance:
                option = {"active": True, "source": source, "reference_hz": reference,
                          "observed_hz": observed, "shaft_order": speed_order, "tolerance_hz": tolerance,
                          "frequency_difference_hz": offset, "harmonic_orders": list(required),
                          "autocorrelation": correlation, "band_hz": list(band), "selected_axis": axis,
                          "local_kurtosis": value.get("band_kurtosis"),
                          "diagnosis_limits": result["diagnosis_limits"]}
                options.append((min(correlation), -offset, -source_order[source], option))
    return max(options, key=lambda item: item[:3])[-1] if options else result


def _significant_lines(axis_facts, selected, reference, thresholds):
    # 方向峰值以同轴 1X 为标度。触发候选的弱峰也必须在图中标出。
    groups = []
    for axis, facts in axis_facts.items():
        one = facts["orders"].get("1", {}).get("peak_mm_s")
        if not one:
            continue
        for peak in facts["peaks"]:
            frequency = peak["frequency_hz"]
            order = frequency / reference
            width = max(facts["resolution_hz"], thresholds.frequency_relative_tolerance * frequency)
            if order >= .5 and abs(frequency - round(order) * reference) <= width:
                continue
            is_selected = selected is not None and abs(frequency - selected["frequency_hz"]) <= width
            ratio = peak["peak_mm_s"] / one
            if not is_selected and ratio < thresholds.significant_secondary_ratio:
                continue
            group = next((row for row in groups if abs(row["frequency_hz"] - frequency) <= width), None)
            specific = is_selected and axis == "A" and frequency == selected["frequency_hz"]
            candidate = {"axis": axis, **peak, "shaft_order": order, "ratio_to_1x": ratio,
                         "is_candidate_evidence": is_selected, "agreement_axes": [axis]}
            if group is None:
                groups.append(candidate)
                continue
            agreeing = list(dict.fromkeys([*group["agreement_axes"], axis]))
            group_specific = selected and group["axis"] == "A" and group["frequency_hz"] == selected["frequency_hz"]
            group_selected = group["is_candidate_evidence"]
            if specific or (not group_specific and ratio > group["ratio_to_1x"]):
                group.update(candidate)
            group["agreement_axes"] = agreeing
            group["is_candidate_evidence"] = group_selected or is_selected

    groups.sort(key=lambda row: (not row["is_candidate_evidence"], -row["ratio_to_1x"]))
    for row in groups[:3]:
        order = row["shaft_order"]
        specificity = ("低于参考转频" if order < 1 else "处于整数阶之间")
        candidate = (
            ("。三轴次峰相对幅值偏弱，保留观察" if selected["observation_only"] else "。传动与外部源待鉴别")
            if row["is_candidate_evidence"] else "。待核对其他轴系及外部传振"
        )
        row["disposition"] = f"{specificity}，峰幅为该轴 1X 的 {row['ratio_to_1x']:.1%}{candidate}。"
    return groups[:3]


def low_frequency_facts(analysis, selected, thresholds):
    low = analysis["low_frequency_orders"]
    reference = low.get("shaft_frequency_hz")
    by_axis = low["axis_orders"]
    metrics = analysis["waveform_metrics"]
    refined = analysis["refined_metrics"]
    axes = {}
    for axis, entry in by_axis.items():
        axes[axis] = {"orders": {key: value for key, value in entry["orders"].items() if int(key) <= 5},
                      "peaks": entry["peaks"], "dominant_peak": next(iter(entry["peaks"]), None),
                      "velocity_rms_mm_s": metrics[axis]["velocity_rms_10_1000_mm_s"],
                      "resolution_hz": refined[axis]["df_hz"]}
    one_x = {axis: entry["orders"]["1"]["peak_mm_s"] for axis, entry in axes.items() if "1" in entry["orders"]}
    radial = max((one_x.get(axis, 0.) for axis in "VH"), default=0.)
    ratios = (one_x["V"] / one_x["H"] if {"V", "H"} <= one_x.keys() and one_x["H"] > 0 else None,
              one_x["A"] / radial if "A" in one_x and radial > 0 else None)
    return {"reference_hz": reference, "reference_source": low["shaft_source"], "axes": axes,
            "one_x_direction": max(one_x, key=one_x.get) if one_x else None, "one_x_peak_mm_s": one_x,
            "vertical_to_horizontal_1x": ratios[0], "axial_to_radial_1x": ratios[1],
            "axial_2x_1x_ratio": analysis["kinematics"].get("axial_2x_1x_ratio"),
            "phase_status": analysis["kinematics"].get("phase_status"),
            "radial_energy_share": low.get("one_x_energy_share"),
            "nonsynchronous_selected": selected,
            "secondary_lines": _significant_lines(axes, selected, reference, thresholds) if reference else []}


def midband_facts(analysis, component, *, selected=None):
    peaks = analysis["midband_peaks"]
    peak = selected or next((row for row in peaks if row["coupled"]), peaks[0] if peaks else None)
    facts = {"selected_peak": None, "component_role": component["component_role"], "candidate_route": None,
             "gaps_hz": [], "mean_gap_hz": None, "gap_1x_difference_pct": None}
    if not peak:
        return facts
    gaps = [abs(side["frequency_hz"] - peak["frequency_hz"]) for side in peak["sidebands"]]
    mean_gap = sum(gaps) / len(gaps) if gaps else None
    shaft = analysis["low_frequency_orders"].get("shaft_frequency_hz")
    facts.update(selected_peak={k: v for k, v in peak.items() if k != "plot"},
                 gaps_hz=gaps, mean_gap_hz=mean_gap,
                 gap_1x_difference_pct=abs(mean_gap / shaft - 1.) * 100 if shaft and mean_gap else None)
    return facts


def envelope_facts(analysis, competition, thresholds, pwm_competing):
    screening = analysis["blind_bearing"]
    selected = competition.get("selected_axis") or screening.get("representative_axis")
    bands = screening.get("axis_results", {})
    if selected not in bands and bands:
        selected = next(iter(bands))
    detail = bands.get(selected, {})
    full = analysis["waveform_metrics"].get(selected, {}).get("kurtosis")
    local = detail.get("band_kurtosis")
    evaluated = [{"axis": axis, "band_hz": row["band_hz"], "kurtosis": row["band_kurtosis"]}
                 for axis, values in bands.items() for row in values.get("candidate_bands_evaluated", [])
                 if row.get("band_kurtosis") is not None]
    highest_local = max(evaluated, key=lambda row: row["kurtosis"], default=None)
    redline = None
    if (competition["active"] or pwm_competing) and highest_local and highest_local["kurtosis"] > thresholds.high_local_kurtosis:
        redline = "HIGH_LOCAL_KURTOSIS_WITH_COMPETITION"
    elif full is not None and local is not None and max(full, local) < thresholds.low_kurtosis:
        redline = "BOTH_KURTOSIS_BELOW_2_5"
    return {"selected_axis": selected, "band_hz": detail.get("band_hz"), "band_kurtosis": local,
            "local_kurtosis": local, "full_window_kurtosis": full, "highest_local_kurtosis": highest_local,
            "fundamental_hz": detail.get("candidate_impact_freq_hz"), "energy_share_pct": detail.get("energy_share_pct"),
            "harmonics": detail.get("harmonic_hits", []), "autocorrelation": detail.get("autocorrelation_peaks", []),
            "periodicity_gate": detail.get("periodicity_gate"), "autocorr_max": detail.get("autocorr_max"),
            "frequency_limit_hz": detail.get("frequency_limit_hz"),
            "status": detail.get("status"), "electrical_competition": competition, "dynamic_redline": redline}


def build_visual_evidence(low, mid, envelope):
    def value(number, digits=2):
        return "未测" if number is None else f"{number:.{digits}f}"

    shaft = low["reference_hz"]
    shaft_note = "实测转速" if low["reference_source"] == "MEASURED_RPM" else "共用谱峰推定"
    low_caption = (f"参考转频 {shaft:.2f} Hz（{shaft_note}）。" if shaft else "当前缺少可复核的参考转频。")
    if low["one_x_direction"]:
        low_caption += (f"1X 以 {low['one_x_direction']} 轴峰值较大，V/H 为 {value(low['vertical_to_horizontal_1x'])}，"
                        f"A/最大径向为 {value(low['axial_to_radial_1x'])}。")
    low_rows = [[axis, f"{peak['frequency_hz']:.2f} Hz / 1X", value(peak["peak_mm_s"], 3), "参考转频分量"]
                for axis, facts in low["axes"].items() if (peak := facts["orders"].get("1"))]
    low_rows.extend([line["axis"], f"{line['frequency_hz']:.2f} Hz / {line['shaft_order']:.3f}X",
                     value(line["peak_mm_s"], 3), line["disposition"]] for line in low["secondary_lines"])
    low_rows.extend([line["axis"], f"{line['frequency_hz']:.2f} Hz / {line['order']}X",
                     value(line["peak_mm_s"], 3), f"主轴 1X 峰值的 {line['ratio_to_primary_1x']:.1%}。"]
                    for line in low.get("significant_harmonics", ()))
    peak = mid["selected_peak"]
    mid_caption = "本窗未检出符合提取条件的调制主峰。"
    mid_rows = []
    if peak:
        order = peak.get("shaft_order")
        mid_caption = f"{peak['axis']} 轴调制主峰 {peak['frequency_hz']:.2f} Hz"
        mid_caption += f"（{order:.2f}X）。" if order is not None else "。"
        gaps = mid["gaps_hz"]
        mid_rows.append([peak["axis"], "调制主峰", value(peak["frequency_hz"]), value(peak["peak_m_s2"], 3), "基准"])
        mid_rows.extend([peak["axis"], "左边带" if side["frequency_hz"] < peak["frequency_hz"] else "右边带",
                         value(side["frequency_hz"]), value(side["peak_m_s2"], 3), value(gap)]
                        for side, gap in zip(peak["sidebands"], gaps))
        if gaps:
            mid_caption += f"边带间距 {' / '.join(value(gap) for gap in gaps)} Hz"
            difference = mid["gap_1x_difference_pct"]
            mid_caption += f"，平均间距与参考转频差 {difference:.1f}%。" if difference is not None else "。"
        else:
            mid_caption += "本窗无可信边带间距。"
        if mid.get("shaft_spaced_pair"):
            mid_caption += "两侧间距均落在参考转频容差内。对应部件待按槽数、齿数或工艺节拍核查。"
    band = envelope["band_hz"]
    envelope_caption = "当前波形没有可呈现的有效包络频带。"
    if band:
        envelope_caption = (f"{envelope['selected_axis']} 轴 {band[0]:g}–{band[1]:g} Hz 带内局部峭度 "
                            f"{value(envelope['band_kurtosis'])}，全窗峭度 {value(envelope['full_window_kurtosis'])}。")
        fundamental = envelope["fundamental_hz"]
        competition = envelope["electrical_competition"]
        if competition["active"]:
            source = "变频输出" if competition["source"] == "vfd" else "电网"
            envelope_caption += (f"{fundamental:.2f} Hz 包络谐波族与{source}倍频 {competition['reference_hz']:.2f} Hz 匹配，"
                                 "与参考转频为非整数关系，电源调制与滚动轴承局部损伤需独立鉴别。")
        elif envelope.get("periodicity_gate") == "NO_PERIODIC_IMPACT":
            from core.physical_evidence_v43 import NONPERIODIC_NOTE

            envelope_caption += NONPERIODIC_NOTE
        elif fundamental is not None:
            envelope_caption += f"包络谐波族拟合基频 {fundamental:.2f} Hz，标注值为实测谱峰。当前资料不足以确认响应源。"
    envelope_rows = [[envelope["selected_axis"], str(hit["order"]), value(hit["frequency_hz"]),
                      value(hit["amplitude_m_s2"], 3), value(hit["snr_db"], 1)] for hit in envelope["harmonics"][:3]]

    def chart(caption, headers, rows):
        return {"caption": caption, "reading": caption, "headers": headers, "rows": rows}

    return {"low_frequency": low, "midband": mid, "envelope": envelope,
            "chart_1": chart(low_caption, ["轴", "频率与阶次", "速度峰值 mm/s", "判读"], low_rows),
            "chart_2": chart(mid_caption, ["轴", "谱线", "峰频 Hz", "峰值 m/s²", "距主峰 Hz"], mid_rows),
            "chart_3": chart(envelope_caption,
                             ["轴", "包络倍次", "峰频 Hz", "峰值 m/s²", "信噪比 dB"] if envelope_rows else [],
                             envelope_rows)}
