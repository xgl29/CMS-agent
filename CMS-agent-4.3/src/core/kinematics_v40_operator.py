"""低频阶次、跨轴壳体速度轨迹、中频边带及跨带耦合。"""
import math

import numpy as np
from scipy import fft, signal

from envelope_v40_operator import _peak_at
from signal_features_v40 import finite_ratio, local_snr, window_spectrum
from stationarity_stft_operator import interpolate_peak


def _velocity_amplitude(freq, acc):
    return np.divide(acc * 1000, 2 * np.pi * freq, out=np.zeros_like(acc), where=freq > 0)


def low_frequency_orders(spectra, rates, waves, measured_hz=None, line_hz=50., *, expanded=False):
    lines = {}
    speed_choices = []
    for axis, (freq, amplitude) in spectra.items():
        delta = rates[axis] / len(waves[axis])
        velocity = _velocity_amplitude(freq, amplitude)
        peaks, _ = signal.find_peaks(velocity)
        rows = []
        min_f = max(4*delta,min(5.,.7*measured_hz)) if measured_hz else 5.
        max_f = min(rates[axis]/2,max(150.,6*measured_hz)) if measured_hz else 150.
        for i in peaks[(freq[peaks] >= min_f) & (freq[peaks] <= max_f)]:
            fq, value = interpolate_peak(velocity, i, freq)
            snr = local_snr(freq, velocity, fq, value, delta)
            if value >= .025 and snr >= 7:
                rows.append({"frequency_hz": fq, "peak_mm_s": value, "snr_db": snr})
                if fq <= 120 and value >= .20 and abs(fq - line_hz) > max(.6, .5 * delta):
                    speed_choices.append((value * (1 if axis != "A" else .45), fq))
        lines[axis] = sorted(rows, key=lambda x: -x["peak_mm_s"])[:10]
    fr = measured_hz
    source = "MEASURED_RPM" if measured_hz else "UNRESOLVED"
    if not fr and speed_choices:
        def score(item):
            _, target = item
            return sum(max((row["peak_mm_s"] for row in rows
                            if abs(row["frequency_hz"] - target) <= max(.6, target * .018)), default=0.)
                       * (1 if axis != "A" else .45) for axis, rows in lines.items())
        weight, tentative = max(speed_choices, key=score)
        supporting = sum(any(abs(row["frequency_hz"] - tentative) <= max(.6, tentative * .018)
                             for row in rows) for rows in lines.values())
        radial_support = any(any(abs(row["frequency_hz"] - tentative) <= max(.6, tentative * .018)
                                 for row in lines.get(axis, [])) for axis in ("H", "V"))
        if supporting >= 2 and radial_support:
            fr, source = tentative, "INFERRED_COMMON_1X"
    ordered = {}
    for axis, (freq, amplitude) in spectra.items():
        delta = rates[axis] / len(waves[axis])
        velocity = _velocity_amplitude(freq, amplitude)
        order_peaks = {}
        if fr and fr >= 4*delta:
            for order in range(1, 7):
                target = fr * order
                peak = _peak_at(freq, velocity, target, min(.22 * fr, max(.65 * delta, .018 * target)))
                if peak and peak[1] >= .02 and local_snr(freq, velocity, peak[0], peak[1], delta) >= 6:
                    order_peaks[str(order)] = {"frequency_hz": peak[0], "peak_mm_s": peak[1]}
        ordered[axis] = {"orders": order_peaks, "peaks": [dict(row, shaft_order=row["frequency_hz"] / fr if fr else None)
                                                         for row in lines[axis]]}
        if expanded and "1" in order_peaks:
            floor = max(4 * delta, min(5., .7 * fr))
            ceiling = min(rates[axis] / 2, max(150., 6 * fr))
            band = (freq >= floor) & (freq <= ceiling)
            center = order_peaks["1"]["frequency_hz"]
            narrow = band & (abs(freq - center) <= min(.22 * fr, max(1.6 * delta, .02 * fr)))
            ordered[axis]["one_x_energy_share"] = finite_ratio(np.sum(velocity[narrow]**2), np.sum(velocity[band]**2))
            ordered[axis]["energy_band_hz"] = [floor, ceiling]
    non_sync = []
    if fr and set(spectra) == {"V", "H", "A"}:
        for row in lines["A"]:
            freq = row["frequency_hz"]
            order = freq / fr
            secondary = (1.10 <= order <= 5.9 and abs(order - round(order)) >= .12) if expanded else 1.15 <= order <= 1.85
            if not secondary or min(abs(freq - line_hz), abs(freq - 2*line_hz)) < .7:
                continue
            if all(any(abs(r["frequency_hz"] - freq) <= max(.6, .018 * freq) for r in lines[axis])
                   for axis in ("H", "V")):
                followers = [axis for axis, rows in lines.items() if any(
                    abs(r["frequency_hz"] - 3 * freq) <= max(.65, .015 * freq * 3) for r in rows)]
                non_sync.append({"frequency_hz": freq, "order": freq / fr, "agreement_axes": ["A", "H", "V"],
                                 "third_harmonic_axes": followers})
                if expanded:
                    ratios = {}
                    for axis, rows in lines.items():
                        main = ordered[axis]["orders"].get("1")
                        if main:
                            nearby = [r["peak_mm_s"] for r in rows if abs(r["frequency_hz"] - freq) <= max(.6, .018 * freq)]
                            if nearby:
                                ratios[axis] = max(nearby) / main["peak_mm_s"]
                    non_sync[-1]["ratio_to_1x"] = float(np.median(list(ratios.values()))) if ratios else None
                    non_sync[-1]["ratio_to_1x_by_axis"] = ratios
    result = {"shaft_frequency_hz": fr, "shaft_source": source, "axis_orders": ordered, "nonsynchronous_peaks": non_sync}
    if expanded:
        comparable_radial = [ordered[axis]["one_x_energy_share"] for axis in ("H", "V")
                             if ordered.get(axis, {}).get("one_x_energy_share") is not None]
        result["one_x_energy_share"] = float(np.median(comparable_radial)) if comparable_radial else None
    return result


def _component(wave, fs, f):
    t = np.arange(len(wave)) / fs
    window = signal.windows.hann(len(wave), sym=False)
    return 2 * np.dot(wave * window, np.exp(-2j * np.pi * f * t)) / window.sum() / (2j * np.pi * f) * 1000


def compute_triaxial_kinematics(waves, rates, low, *, synchronized=False, comparable=True):
    fr = low["shaft_frequency_hz"]
    evidence = {"phase_hv_deg": None, "linear_directivity": None, "axial_2x_1x_ratio": None,
                "axial_1x_peak_mm_s": None, "max_radial_1x_peak_mm_s": None,
                "orbit": {}, "phase_status": "未测", "r6_phase_or_2x": False}
    if not fr:
        evidence["phase_status"] = "缺少可复核的 1X 参考"
        return evidence
    axes = low["axis_orders"]
    axial = axes.get("A", {}).get("orders", {})
    a1 = axial.get("1", {}).get("peak_mm_s")
    a2 = axial.get("2", {}).get("peak_mm_s")
    ratio = finite_ratio(a2, a1) if a1 and a2 is not None else None
    evidence.update(axial_2x_1x_ratio=ratio, axial_1x_peak_mm_s=a1)
    radial = [axes.get(axis, {}).get("orders", {}).get("1", {}).get("peak_mm_s", 0.) for axis in ("H", "V")]
    evidence["max_radial_1x_peak_mm_s"] = max(radial) if any(radial) else None
    if not set(("H", "V")) <= waves.keys():
        evidence["phase_status"] = "缺少 H/V 双轴"
    elif not comparable:
        evidence["phase_status"] = "H/V 时基、长度或同源校验不通过"
    elif not synchronized:
        evidence["phase_status"] = "需确认 H/V 同步采样与轴向定义"
    elif len(waves["H"]) != len(waves["V"]) or min(radial) < .20 or len(waves["H"]) / rates["H"] * fr < 4:
        evidence["phase_status"] = "H/V 对应 1X 有效幅值或共窗周期不足"
    else:
        rates_ok = abs(rates["H"] - rates["V"]) / rates["H"] <= .001
        if rates_ok:
            hs = _component(waves["H"], rates["H"], fr)
            vs = _component(waves["V"], rates["V"], fr)
            phase = float(np.degrees(np.angle(hs / vs)))
            linear = abs(math.cos(math.radians(phase)))
            samples = min(len(waves["H"]), int(rates["H"] * 4 / fr))
            t = np.arange(samples) / rates["H"]
            phase_ref = np.exp(2j * np.pi * fr * t)
            # 仅展示 1X 壳体速度轨迹，便于读出定向性。
            orbit = {"h_mm_s": (hs * phase_ref).real[::max(1, samples // 250)].tolist(),
                     "v_mm_s": (vs * phase_ref).real[::max(1, samples // 250)].tolist()}
            if all("2" in axes[a]["orders"] for a in ("H","V")):
                for a, first in (("H",hs),("V",vs)):
                    second = _component(waves[a],rates[a],2*fr)
                    orbit[a.lower()+"_combined_mm_s"] = (first*phase_ref+second*phase_ref**2).real[::max(1,samples//250)].tolist()
            evidence.update(phase_hv_deg=phase, linear_directivity=linear, orbit=orbit,
                            phase_status="H/V 同步声明且频率与幅值有效")
        else:
            evidence["phase_status"] = "H/V 采样率偏差超出相位分析容差"
    linear = evidence["linear_directivity"]
    supported = bool(ratio is not None and ratio >= .35 and a1 >= .5)
    radial_support = linear is not None and linear >= .85 and max(radial) >= 2.
    evidence.update(axial_harmonic_support=supported, radial_phase_support=radial_support,
                    r6_phase_or_2x=supported or radial_support)
    return evidence


def detect_midband_sidebands(spectra, waves, rates, shaft_hz, envelope_hz=None, asset=None,
                             *, expanded=False, shaft_candidates=()):
    if not shaft_hz and not expanded:
        return []
    asset = asset or {}
    known_orders = {int(v): label for key, label in (("slot_count", "台账槽数"), ("blade_count", "台账叶片数"),
                                                     ("gear_teeth", "台账齿数")) if (v := asset.get(key))}
    results = []
    for axis, (freq, amp) in spectra.items():
        delta = rates[axis] / len(waves[axis])
        peaks, _ = signal.find_peaks(amp)
        upper = 5500 if expanded else 2000
        peaks = peaks[(freq[peaks] >= 300) & (freq[peaks] <= upper) & (amp[peaks] >= .30)]
        for index in sorted(peaks, key=lambda p: -amp[p])[:24 if expanded else 14]:
            fq, value = interpolate_peak(amp, index, freq)
            snr = local_snr(freq, amp, fq, value, delta)
            if snr < 12:
                continue
            sidebands = []
            offset_basis = None
            offsets = dict.fromkeys(v for v in (shaft_hz, *(shaft_candidates if expanded else ())) if v and v > 0)
            for offset in offsets:
                sb_tol = max(1.5 * delta, .02 * offset)
                if expanded and offset < 4 * delta:
                    continue
                pair = []
                for sign in (-1, 1):
                    peak = _peak_at(freq, amp, fq + sign * offset, sb_tol)
                    if peak and peak[1] >= .035 * value:
                        side_snr = local_snr(freq, amp, peak[0], peak[1], delta)
                        if side_snr >= 6:
                            pair.append({"frequency_hz": peak[0], "peak_m_s2": peak[1], "offset_hz": peak[0] - fq,
                                         "snr_db": side_snr})
                if len(pair) == 2 and abs(sum(row["offset_hz"] for row in pair)) > sb_tol:
                    continue
                if len(pair) == 2 or (len(pair) == 1 and not sidebands):
                    sidebands, offset_basis = pair, offset
                if len(pair) == 2:
                    break
            env_multiple = round(fq / envelope_hz) if envelope_hz else None
            if env_multiple and (env_multiple < 2 or abs(fq / envelope_hz - env_multiple) > .03):
                env_multiple = None
            shaft_order = fq / shaft_hz if shaft_hz else None
            order_candidate = round(shaft_order) if shaft_order is not None else None
            near_order = shaft_order is not None and abs(shaft_order - order_candidate) <= max(.12, 1.25 * delta / shaft_hz)
            order_hint = known_orders.get(order_candidate) if near_order else None
            if near_order and order_candidate in (24, 30, 36, 44, 48) and not order_hint:
                order_hint = "常见阶次提示，部件来源待核验"
            local = abs(freq - fq)
            narrow = finite_ratio(np.sum(amp[local <= 1.6 * delta]**2),
                                  np.sum(amp[local <= max(36, 8 * delta)]**2)) if expanded else None
            strong_line = bool(expanded and snr >= 18 and narrow is not None and narrow >= .60)
            if sidebands or env_multiple or order_hint or strong_line:
                results.append({"axis": axis, "frequency_hz": fq, "peak_m_s2": value,
                                "sidebands": sidebands, "sideband_symmetry_pct": (
                                    100 * min(x["peak_m_s2"] for x in sidebands) / max(x["peak_m_s2"] for x in sidebands)
                                    if sidebands else None),
                                "shaft_order": shaft_order, "order_source": order_hint,
                                "narrow_line_share": narrow, "snr_db": snr, "strong_narrow_line": strong_line,
                                "sideband_reference_hz": offset_basis,
                                "envelope_multiplier": env_multiple, "coupled": bool(len(sidebands) == 2 and (env_multiple or order_hint)),
                                "envelope_frequency_hz": envelope_hz if env_multiple else None})
    if expanded:
        return sorted(results, key=lambda r: (len(r["sidebands"]) == 2, r["coupled"], r["peak_m_s2"]), reverse=True)
    return sorted(results, key=lambda r: (r["coupled"], len(r["sidebands"]), r["peak_m_s2"]), reverse=True)


def validate_envelope_tracking(wave, fs, steady_left, screen, main_ridge):
    """用解析度足够的高阶包络谐波核验是否随脊线同比迁移。"""
    if not main_ridge or steady_left / fs < .20 or not screen.get("has_periodic_impact"):
        return []
    band = screen["band_hz"]
    sos = signal.butter(4, band, fs=fs, btype="bandpass", output="sos")
    env = abs(signal.hilbert(signal.sosfiltfilt(sos, wave[:steady_left])))
    freq, amp = window_spectrum(env, fs)
    delta = fs / len(env)
    before = [f for t, f in zip(main_ridge["time_s"], main_ridge["frequency_hz"]) if t < steady_left / fs]
    after = [f for t, f in zip(main_ridge["time_s"], main_ridge["frequency_hz"]) if t >= steady_left / fs]
    if not before or not after:
        return []
    ratio = float(np.median(before) / np.median(after))
    results = []
    for row in reversed(screen["harmonic_hits"]):
        steady_f = row["frequency_hz"]
        expected = steady_f * ratio
        if abs(steady_f - expected) < delta:
            continue
        peak = _peak_at(freq, amp, expected, .85 * delta)
        if peak and abs(peak[0] - steady_f) > .65 * delta and local_snr(freq, amp, peak[0], peak[1], delta) >= 9:
            results.append({"harmonic_order": row["order"], "early_hz": peak[0], "steady_hz": steady_f,
                            "ridge_ratio": ratio, "envelope_ratio": peak[0] / steady_f})
    return results[:3]
