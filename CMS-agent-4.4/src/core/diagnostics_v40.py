"""V4.0 信号分析调度及可解释的设备机理推理输入。"""
import numpy as np

from core.physical_evidence_v43 import shaft_sideband_pair, spectrum_series
from engine_versions import VISUAL_ENGINES, PHYSICAL_EVIDENCE_ENGINES, POLICY_ENGINES
from evidence_v41 import stft_map, broadband
from kinematics_v40_operator import low_frequency_orders, validate_envelope_tracking
from multiband_joint_rules_operator import compute_triaxial_kinematics, _detect_midband_sidebands_and_coupling
from signal_features_v40 import waveform_metrics, window_spectrum
from stationarity_stft_operator import audit_stationarity
from weak_prior_screening_operator import blind_bearing_screening_v40


def analyze_signals(waves, audit, asset=None, known_shaft_freqs=None, *, include_bearing=True, include_series=True,
                    engine_version="4.1", profile=None):
    asset = asset or {}
    rates = {axis: audit.axis_audits[axis].recommended_fs_hz for axis in waves}
    for axis, wave in waves.items():
        if len(wave) < 32 or rates[axis] <= 0 or not np.isfinite(wave).all():
            raise ValueError(f"{axis} 轴时基或波形样本无效。")
    duplicate = audit.duplicate_channels_detected
    usable = {audit.primary_axis: waves[audit.primary_axis]} if duplicate else waves
    comparable_axes = {axis: all(abs(rates[axis] - rates[a]) <= .02 * rates[a] and
                       abs(len(waves[axis]) / rates[axis] - len(waves[a]) / rates[a]) <= .02 * (len(waves[a]) / rates[a])
                       for a in usable) for axis in usable}
    comparable = (not duplicate and all(comparable_axes.values())
                  and not any(audit.axis_audits[axis].timebase_conflict for axis in usable))
    representative = max(usable, key=lambda axis: audit.axis_acc_rms_m_s2[axis])
    order = [representative, *[axis for axis in usable if axis != representative]]
    audits = {axis: audit_stationarity(usable[axis], rates[axis], axis) for axis in order}
    stationary = audits[representative]
    if comparable and not any(r["band"] == "mid" for r in stationary.tracked_peaks_hz):
        stationary = next((audits[a] for a in order if any(r["band"] == "mid" for r in audits[a].tracked_peaks_hz)), stationary)
    segments = {}
    windows = {}
    for axis, raw in usable.items():
        station = stationary if comparable else audits[axis]
        selected = station.steady_slice_idx
        if selected and comparable and axis != station.representative_axis:
            factor = rates[axis] / rates[station.representative_axis]
            selected = tuple(min(len(raw), round(i * factor)) for i in selected)
        start, stop = selected or (0, len(raw))
        segments[axis] = raw[start:stop] if stop - start >= 32 else raw
        windows[axis] = [start / rates[axis], stop / rates[axis]]
    spectra = {axis: window_spectrum(wave, rates[axis]) for axis, wave in segments.items()}
    measured = asset.get("measured_rpm")
    if engine_version=="4.4" and any(asset.get(k) is False for k in ("rpm_same_window","rpm_axis_verified","rpm_quality_valid")):
        asset=dict(asset, measured_rpm=None)
        measured=None
    measured_hz = float(measured) / 60 if measured and measured > 0 else None
    if engine_version != "4.4" and not measured_hz and known_shaft_freqs and len(known_shaft_freqs) == 1:
        measured_hz = next(iter(known_shaft_freqs.values()))
    line = asset.get("mains_hz") or 50.
    expanded = engine_version in POLICY_ENGINES
    current = engine_version in VISUAL_ENGINES
    if engine_version in PHYSICAL_EVIDENCE_ENGINES:
        from physical_evidence_v421 import mains_frequency
        line = mains_frequency(asset)
    low = low_frequency_orders(spectra, rates, segments, measured_hz, line, expanded=expanded)
    if engine_version == "4.4":
        from core.trial import qualify_speed
        qualify_speed(low, asset, known_shaft_freqs, stationary.regime)
    if include_series and low["shaft_frequency_hz"] and not current:
        for axis,(frequency, amplitude) in spectra.items():
            fr=low["shaft_frequency_hz"]
            lower=max(4*rates[axis]/len(segments[axis]),min(5.,fr*.7))
            upper=min(rates[axis]/2,max(150.,6*fr))
            idx=np.flatnonzero((frequency>=lower)&(frequency<=upper))
            if len(idx)>5000:
                # 聚合每块最高峰再按原频率画谱，保留窄峰。
                idx=np.array([part[np.argmax(amplitude[part])] for part in np.array_split(idx,5000)])
            low["axis_orders"][axis]["plot"]={"order":(frequency[idx]/low["shaft_frequency_hz"]).tolist(),
                    "peak_mm_s":(amplitude[idx]*1000/(2*np.pi*frequency[idx])).tolist()}
    if not comparable:
        low["nonsynchronous_peaks"] = []
    kinematics = compute_triaxial_kinematics(segments, rates, low, synchronized=bool(asset.get("axes_synchronous")),
                                           comparable=comparable)
    bearing = (blind_bearing_screening_v40(segments, rates, joint_comparable=comparable, include_series=include_series,
                                          periodicity_gate=current)
               if include_bearing else {"status": "本次关闭 Layer2 筛查", "impact_stage": "UNMEASURED",
                                        "has_periodic_impact": False, "axis_results": {}})
    envfreq = bearing.get("candidate_impact_freq_hz") if bearing.get("has_periodic_impact") else None
    mid = _detect_midband_sidebands_and_coupling(
        spectra, segments, rates, low["shaft_frequency_hz"], envfreq, asset,
        expanded=expanded, shaft_candidates=tuple((known_shaft_freqs or {}).values()),
    )
    primary_mid = next((p for p in mid if p["coupled"]), mid[0] if mid else None)
    if current:
        from physical_evidence_v421 import get_evidence_thresholds

        thresholds = get_evidence_thresholds(profile, asset)
        for peak in mid:
            peak["shaft_spaced_pair"] = shaft_sideband_pair(
                peak, low["shaft_frequency_hz"], max_error=thresholds.sideband_max_error,
                min_snr_db=thresholds.sideband_min_snr_db)
        primary_mid = next((p for p in mid if p["shaft_spaced_pair"]), primary_mid)
        if primary_mid is not None:
            mid = [primary_mid, *(p for p in mid if p is not primary_mid)]
    if primary_mid:
        axis = primary_mid["axis"]
        raw_f, raw_a = window_spectrum(waves[axis], rates[axis])
        target = primary_mid["frequency_hz"]
        mask = abs(raw_f - target) <= max(rates[axis] / len(waves[axis]), 1.5)
        primary_mid["full_window_peak_m_s2"] = float(max(raw_a[mask], default=0.))
        if include_series:
            f, spec = spectra[axis]
            view = abs(f - target) <= max((low["shaft_frequency_hz"] or 0.) * 2.8, 70)
            primary_mid["plot"] = {"frequency_hz": f[view].tolist(), "peak_m_s2": spec[view].tolist()}
    cycles = {axis:len(w)/rates[axis]*low["shaft_frequency_hz"] for axis,w in segments.items()} if low["shaft_frequency_hz"] else {}
    result = {
        "shaft_cycles":cycles,
        "broadband":{axis:broadband(wave,rates[axis],bearing.get("axis_results",{}).get(axis,{}),include_series)
                     for axis,wave in usable.items()},
        "engine_version": engine_version, "stationarity": stationary.to_dict(), "analysis_windows_s": windows,
        "refined_metrics": {axis: waveform_metrics(wave, rates[axis]) for axis, wave in segments.items()},
        "waveform_metrics": {axis: waveform_metrics(wave, rates[axis]) for axis, wave in usable.items()},
        "low_frequency_orders": low, "kinematics": kinematics, "blind_bearing": bearing,
        "midband_peaks": mid[:32 if expanded else 14], "joint_comparable": comparable,
        "steady_segment_qualified": stationary.steady_slice_idx is not None,
        "available_axes": list(waves), "evaluated_axes": list(usable),
    }
    if engine_version == "4.4":
        from core.trial import measure
        result["facts"] = measure(usable, rates, segments, windows, low, primary_mid, asset)
    if current:
        result["physical_valid_axes"] = [
            axis for axis in usable
            if not (duplicate or asset.get("sensor_detached")) and rates[axis] >= 2000
            and (detail := audit.axis_audits[axis]).status != "BLOCK_INVALID"
            and detail.selected_time_col is not None and detail.units_confirmed
            and not (detail.timebase_conflict or detail.clipping_suspected)
        ]
        if include_series:
            result["spectrum_views"] = spectrum_series(spectra, low["shaft_frequency_hz"])
    if stationary.regime == "SPEED_RAMP_DETECTED" and stationary.steady_slice_idx:
        ridge = next((row for row in stationary.tracked_peaks_hz if row["band"] == "mid"), None)
        if comparable:
            migrations = []
            for axis, row in bearing.get("axis_results", {}).items():
                left = round(windows[axis][0] * rates[axis])
                migrations.extend(dict(item, axis=axis)
                                  for item in validate_envelope_tracking(waves[axis], rates[axis], left, row, ridge))
            bearing["speed_tracking"] = migrations
            result["stationarity"]["tracking_verified_freqs"].extend(migrations)
    if include_series:
        axis=stationary.representative_axis
        result["stationarity"]["plot"] = stft_map(usable[axis],rates[axis],stationary.tracked_peaks_hz)
    if asset.get("shaft_xy_file"):
        from evidence_v41 import proximity_orbit
        result["shaft_displacement"] = proximity_orbit(asset["shaft_xy_file"])
        if not include_series:
            result["shaft_displacement"].pop("plot")
    return result
