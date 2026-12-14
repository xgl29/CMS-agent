"""同一链轮、同一稳态窗的齿通过及包络周期筛查。"""
import math

import numpy as np
from scipy import signal

from signal_features_v40 import local_snr, window_spectrum


CHAIN_RULE = "R8_CHAIN_DRIVE_WEAR_OR_LUBE"
AUTOCORRELATION_MIN = .25


def _local_peak(wave, sample_rate, target):
    frequencies, spectrum = window_spectrum(wave, sample_rate)
    resolution = sample_rate / len(wave)
    peaks, _ = signal.find_peaks(spectrum)
    nearby = peaks[abs(frequencies[peaks] - target) <= max(.015 * target, resolution)]
    if not len(nearby):
        return None
    index = nearby[np.argmax(spectrum[nearby])]
    measured = float(frequencies[index])
    value = spectrum[index]
    if value < .01 * spectrum.max() or local_snr(frequencies, spectrum, measured, value, resolution) < 15:
        return None
    return measured


def assess_chain_drive(analysis, asset, waves, audit, hypothesis_ids):
    result = {"status": "NEED_INPUT", "message": "", "axes": {}, "target_hz": None,
              "chain_loop_hz": None, "correlation_min": AUTOCORRELATION_MIN}
    role = analysis["component_routing"]["component_role"]
    if role not in {"gear", "bearing", "drive_output", "drive_input"}:
        return dict(result, message="请在链传动轴或对应支承测点复采。")
    if not asset.get("chain_grinding"):
        return dict(result, message="请确认波形采集于同负荷稳定运行阶段，启停和倾转单列。")
    rpm, teeth, links = (asset.get(key) for key in ("chain_rpm", "chain_teeth", "chain_links"))
    if not rpm or not teeth or rpm <= 0 or teeth < 2:
        return dict(result, message="请补录同一只链轮轴的实测转速与齿数。")
    target = rpm * teeth / 60
    result.update(target_hz=target, chain_loop_hz=target / links if links and links >= 2 else None)
    if audit.duplicate_channels_detected or not analysis["steady_segment_qualified"] or not analysis["joint_comparable"]:
        return dict(result, status="INSUFFICIENT_QUALITY", message="稳态窗或通道质量不足，请同工况复采。")
    if not math.isfinite(target) or target >= 750:
        return dict(result, status="OUT_OF_SCOPE", message="理论齿通过频率超出此项筛查的有效范围。")
    passed = []
    for axis in analysis["evaluated_axes"]:
        audit_axis = audit.axis_audits[axis]
        fs = audit_axis.recommended_fs_hz
        left, right = (round(second * fs) for second in analysis["analysis_windows_s"][axis])
        wave = np.asarray(waves[axis][left:right])
        duration = len(wave) / fs
        row = dict(window_s=duration, cycles=duration * rpm / 60, resolution_hz=fs / len(wave) if len(wave) else None)
        result["axes"][axis] = row
        if audit_axis.status != "PASS" or row["cycles"] < 4 - 1e-8 or fs <= 10000:
            row["status"] = "窗长、时基或有效频带不足"
            continue
        band = signal.butter(4, [1500, 5000], btype="bandpass", fs=fs, output="sos")
        envelope = abs(signal.hilbert(signal.sosfiltfilt(band, wave)))
        envelope -= envelope.mean()
        power = float(envelope @ envelope)
        correlations = []
        for multiple in (1, 2):
            lag = round(multiple * fs / target)
            correlations.append(float(envelope[:-lag] @ envelope[lag:] / power)
                                if 0 < lag < len(envelope) and power > 1e-18 else None)
        direct, modulated = (_local_peak(w, fs, target) for w in (wave, envelope))
        hit = (direct is not None and modulated is not None
               and all(value is not None and value >= AUTOCORRELATION_MIN for value in correlations))
        row.update(peak_hz=direct, envelope_hz=modulated, correlations=correlations, matched=hit,
                   status="重复周期吻合" if hit else "重复周期证据不足")
        if hit:
            passed.append(axis)
    if passed:
        message = (f"{'、'.join(passed)} 轴在理论齿通过 {target:.2f} Hz 附近同时检出原始谱峰、"
                   "包络同频谱峰和重复周期。结合同工况基线、链轮齿数及齿轮频率复核。")
        result.update(status="MATCHED", message=message)
        if hypothesis_ids:
            analysis["rule_hits"].append({
                "rule_id": CHAIN_RULE, "evidence_summary": message, "candidate_hypothesis_ids": list(hypothesis_ids),
                "triggered_metrics": {"target_hz": target, "matched_axes": passed},
                "priority_weights": dict.fromkeys(hypothesis_ids, 28),
            })
    else:
        result.update(status="NOT_ESTABLISHED", message="同窗证据不足以建立链传动周期候选，请结合底噪和同负荷基线复核。")
    return result
