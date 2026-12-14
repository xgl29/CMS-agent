"""Bridge extension waveforms to the normal CMS-agent diagnostic pipeline."""

from collections import defaultdict
from datetime import datetime

import numpy as np

from app.services.extension_inputs import number, waveform_record
from engine_versions import CURRENT_ENGINE
from fault_hypothesis_engine import run_flexible_diagnosis_pipeline
from maintenance_kb_engine import MaintenanceKB


DISPOSITIONS = {"STOP": 6, "HOLD_STOP": 6, "URGENT_REVIEW": 5, "PRIORITY_RECHECK": 4,
                "VERIFY_DATA": 3, "TREND_RECHECK": 2, "ROUTINE": 1}
MAX_NATIVE_POINTS = 8
MAX_NATIVE_SAMPLES = 262_144
BASELINE_SAMPLES = 32_768
MIN_NATIVE_RATE_HZ = 4000


def _waveform_csv(wave, fs):
    header = "序号,时间(s),加速度(m/s²)"
    return [header, *(f"{i + 1},{i / fs:.12f},{sample:.10g}" for i, sample in enumerate(wave))]


def _baseline_points(signals, fs, profile, manifest):
    groups = defaultdict(dict)
    selected=defaultdict(dict)
    trial=profile.get("plugin_version")=="1.1.0"
    mapping = manifest.get("native_axis_map", {})
    for channel in profile.get("channel_topology", []):
        axis = mapping.get(channel.get("direction"))
        name = channel["channel_id"]
        if axis in {"V", "H", "A"} and name in signals:
            bid=channel["bearing_id"]
            if trial:
                prefer=profile.get("native_channels",{}).get(bid,{}).get(axis)
                if (prefer and name!=prefer) or (not prefer and channel["direction"]=="radial_load_zone"):
                    continue
            groups[bid].setdefault(axis, signals[name])
            selected[bid].setdefault(axis,name)
    named = {row["bearing_id"]: row.get("label", row["bearing_id"]) for row in profile.get("bearings", [])}
    if not groups and set(signals) <= {"V", "H", "A"}:
        groups["测点"] = signals
    for key, axes in groups.items():
        length = min(len(arr) for arr in axes.values())
        size = min(BASELINE_SAMPLES, length)
        if size < 32 or any(len(wave) != length for wave in axes.values()):
            continue
        start = (length - size) // 2
        note=f"外挂文件中部 {size:,} 点，按预设方向映射，速度评价频带 10–1000 Hz。"
        if trial:
            names=list(selected[key].values())
            excluded=sorted(set(signals)-set(names))
            rpm=profile.get("native_rpm")
            turns=f"{rpm*size/fs/60:.2f}" if rpm else "待核"
            note=f"同源 {names}，排除 {excluded}，{start/fs:.3f}–{(start+size)/fs:.3f} s，约 {turns} 转，10–1000 Hz。与主轴阶次口径不可比，不重复计票。"
        yield {
            "point_name": named.get(key, key) + " 原生基线", "signals": {axis: wave[start:start + size] for axis, wave in axes.items()},
            "fs_hz": fs, "component_role": "bearing", "template_id": manifest.get("native_reference_template", 2),
            "window_note": note,
        }


def _unqualified_point(name, reason, window):
    return {"point_name": name, "risk_level": "原生测点待核", "summary": reason,
            "decision": {"code": "VERIFY_DATA", "basis": reason}, "template_id": None,
            "hypotheses": [], "maintenance_plan": {}, "windows": window, "velocity_mm_s": {}}


def run_native_comparison(payload, profile, manifest, native_points, kb_dir, render_native=None):
    if native_points is not None and (not isinstance(native_points, list) or len(native_points) > MAX_NATIVE_POINTS):
        raise ValueError(f"native_points 须为最多 {MAX_NATIVE_POINTS} 个测点组成的数组。")
    profile=dict(profile,native_rpm=payload.get("rpm"))
    points = native_points or list(_baseline_points(payload["signals"], payload["fs_hz"], profile, manifest))
    results = []
    plot_inputs = {}
    for point in points:
        if not isinstance(point, dict):
            raise ValueError("每个原生测点须提供测点名称、采样率和 signals。")
        signals, fs = waveform_record(point)
        if set(signals) - {"V", "H", "A"} or len({len(wave) for wave in signals.values()}) != 1:
            raise ValueError("原生测点使用等长 V/H/A 波形，至少提供一轴。")
        if not 32 <= len(next(iter(signals.values()))) <= MAX_NATIVE_SAMPLES:
            raise ValueError(f"原生测点的每轴样本数须在 32 至 {MAX_NATIVE_SAMPLES:,} 之间。")
        name = str(point.get("point_name") or "同机对照测点")[:120]
        window = point.get("window_note", "独立原生测点上传波形")
        if fs < MIN_NATIVE_RATE_HZ:
            results.append(_unqualified_point(name,
                f"采样率 {fs:.0f} Hz，原生全频段通用诊断需至少 {MIN_NATIVE_RATE_HZ} Hz。", window))
            continue
        when = point.get("waveform_timestamp")
        if when:
            try:
                datetime.fromisoformat(when)
            except (TypeError, ValueError) as exc:
                raise ValueError("原生波形时间须为 ISO 日期和时间。") from exc
        measured_rpm = number(point.get("measured_rpm"), "原生测点转速", positive=True)
        try:
            analysis = run_flexible_diagnosis_pipeline(
                {axis: _waveform_csv(wave, fs) for axis, wave in signals.items()}, point.get("template_id", 2),
                point_name=name, waveform_timestamp=when, kb_dir=kb_dir, engine_version=CURRENT_ENGINE,
                asset_metadata={"asset_id": payload["equipment_id"], "axes_synchronous": point.get("axes_synchronous") is True,
                                "component_role": point.get("component_role"), "measured_rpm": measured_rpm},
                include_v40_plot_series=render_native is not None,
            )
        except ValueError as exc:
            results.append(_unqualified_point(name, str(exc), window))
            continue
        decision = analysis["operating_decision"]
        risk = analysis["joint_trend_spectrum_evidence"]["risk_assessment"]
        inference = analysis["fault_hypothesis_inference"]
        plan = MaintenanceKB(kb_dir.parent / "maintenance_kb").generate_maintenance_plan(
            inference, point_name=name, return_detail=True, v40_analysis=analysis["diagnostic_v40"])
        hypotheses = [{"rank": h["rank"], "id": h["hypothesis_id"], "name": h["name_zh"],
                       "tier": h["mechanism_support_level"], "evidence": " ".join(h.get("evidence_notes", [])[:1])}
                      for h in inference["ranked_hypotheses"] if h.get("rank")]
        if render_native is not None:
            plot_inputs[len(results)] = analysis
        results.append({"point_name": name, "risk_level": risk.get("risk_display_label", decision["severity"]),
                        "summary": decision["basis"], "decision": decision,
                        "template_id": inference.get("matched_template_id"), "hypotheses": hypotheses,
                        "maintenance_plan": {
                            stage: {"label": label, "actions": plan[key]}
                            for stage, label, key in (
                                ("online", "原生在线核查", "consolidated_online_checks"),
                                ("shutdown", "原生计划停机复核", "consolidated_scheduled_actions"),
                                ("retest", "原生同工况复测", "consolidated_retest"),
                            ) if plan[key]
                        }, "windows": window,
                        "velocity_mm_s": risk.get("r0", {}).get("valid_waveform_rms_by_axis", {})})
    if not results:
        return {"engine_version": CURRENT_ENGINE, "risk_level": "原生测点资料不足",
                "summary": "请上传同机其他测点的 V/H/A 波形，或核对预设方向映射。", "points": []}
    def priority(index):
        return DISPOSITIONS.get(results[index]["decision"]["code"], 0)

    lead = results[max(range(len(results)), key=priority)]
    chart_point = None
    if plot_inputs:
        index = max(plot_inputs, key=priority)
        render_native(plot_inputs[index])
        chart_point = results[index]["point_name"]
    return {"engine_version": CURRENT_ENGINE, "risk_level": lead["risk_level"],
            "summary": f"{lead['point_name']}。{lead['summary']}", "points": results,
            "hypotheses": lead["hypotheses"], "maintenance_plan": lead["maintenance_plan"], "chart_point": chart_point}
