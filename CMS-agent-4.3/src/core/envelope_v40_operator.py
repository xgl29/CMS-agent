"""能量优选带、包络谐波簇和周期自相关的双轨筛查。"""
import math

import numpy as np
from scipy import fft, signal

from signal_features_v40 import local_snr, window_spectrum
from stationarity_stft_operator import interpolate_peak

BANDS_HZ = ((3500, 4800), (3000, 5500), (1000, 3000), (1800, 3600),
            (4500, 7000), (6000, 11000), (8500, 13500))


def _peak_at(freq, amplitude, f_target, tolerance):
    left = max(1, int(np.searchsorted(freq, f_target - tolerance)))
    right = min(len(freq) - 1, int(np.searchsorted(freq, f_target + tolerance, side="right")))
    if right <= left:
        return None
    index = left + int(np.argmax(amplitude[left:right]))
    if amplitude[index] < max(amplitude[index - 1], amplitude[index + 1]):
        return None
    return interpolate_peak(amplitude, index, freq)


def _comb(freq, amp, delta, ac, fs):
    peaks, _ = signal.find_peaks(amp)
    retained = [i for i in peaks if 12.5 <= freq[i] <= 500]
    peak_indices = sorted(retained, key=lambda i: amp[i], reverse=True)[:5]
    ac_maxima, _ = signal.find_peaks(ac)
    best = None
    for index in peak_indices:
        for divisor in range(1, 7):
            guess = freq[index] / divisor
            if guess < 12.5:
                continue
            root = _peak_at(freq, amp, guess, max(.7 * delta, .02 * guess))
            if root is None or root[1] < .05 * amp[index]:
                continue
            fundamental, value = root
            root_snr = local_snr(freq, amp, fundamental, value, delta)
            if root_snr < 6:
                continue
            hits = []
            for number in range(1, 7):
                peak = _peak_at(freq, amp, fundamental * number, max(delta, .012 * fundamental * number))
                if peak and peak[1] >= .05 * amp[peak_indices[0]]:
                    snr = local_snr(freq, amp, peak[0], peak[1], delta)
                    if snr >= 6:
                        hits.append({"order": number, "frequency_hz": peak[0], "amplitude_m_s2": peak[1], "snr_db": snr})
            if len(hits) >= 3:
                # 使用高阶谐波反推基频，降低一阶宽峰的读取偏差。
                estimates = [row["frequency_hz"] / row["order"] for row in hits]
                refined = float(np.median(estimates))
                if abs(refined - fundamental) <= max(delta, .015 * fundamental):
                    fundamental = refined
            periods = _periods(ac, fs, fundamental, ac_maxima)
            valid = {row["order"] for row in periods if row["correlation"] >= .25}
            rmax = max((row["correlation"] for row in periods), default=0.)
            score = (valid.issuperset((1, 2, 3)), len(hits), len(valid), 13*rmax + min(root_snr, 45), value)
            if best is None or score > best[0]:
                best = (score, fundamental, root_snr, hits)
    return (best[1], best[2], best[3]) if best else (None, None, [])


def _periods(ac, fs, fundamental, maxima=None):
    if fundamental is None:
        return []
    period = fs / fundamental
    if maxima is None:
        maxima, _ = signal.find_peaks(ac)
    found = []
    for order in range(1, 6):
        center = period * order
        if not 2 <= center / fs * 1000 <= 80:
            continue
        near = maxima[abs(maxima - center) <= max(.03 * center, 1)]
        if len(near):
            index = near[np.argmax(ac[near])]
            found.append({"order": order, "lag_ms": float(index / fs * 1000), "correlation": float(ac[index])})
    return found


def _evaluate_band(wave, fs, band, freq, power, total, series, *, periodicity_gate=False):
    lo, hi = band
    selected = (freq >= lo) & (freq <= hi)
    e = power[selected]
    energy = float(e.sum())
    if energy < 1e-14:
        return None
    filtered = signal.sosfiltfilt(signal.butter(4, band, fs=fs, btype="bandpass", output="sos"), wave)
    border = min(len(wave) // 20, int(.008 * fs))
    usable = filtered[border:-border] if border else filtered
    centered = usable - usable.mean()
    band_rms = float(np.sqrt(np.mean(centered**2)))
    if band_rms < 1e-7:
        return None
    kurt = float(np.mean((centered / band_rms)**4))
    envelope = abs(signal.hilbert(filtered))
    envelope = envelope[border:-border] if border else envelope
    envelope -= envelope.mean()
    ef, amp = window_spectrum(envelope, fs)
    ac = signal.correlate(envelope, envelope, mode="full", method="fft")[len(envelope)-1:]
    ac /= max(float(ac[0]), 1e-18)
    if periodicity_gate:
        ac_peaks, _ = signal.find_peaks(ac[:int(.08 * fs) + 1])
        ac_peak = max((float(ac[index]) for index in ac_peaks if index >= .002 * fs), default=0.)
    else:
        ac_peak = None
    below_period_gate = ac_peak is not None and ac_peak < .15
    # With weak correlation and kurtosis below track A, neither bearing track can qualify.
    fundamental, snr, harmonics = (None, None, []) if below_period_gate and kurt < 3.8 else (
        _comb(ef, amp, fs / len(envelope), ac, fs))
    periods = _periods(ac, fs, fundamental)
    periodic_peaks = {p["order"]: p for p in periods if p["correlation"] >= .25}
    period_ok = all(n in periodic_peaks for n in (1, 2, 3))
    r_max = max((p["correlation"] for p in periods), default=0.)
    share = energy / total
    train_a = kurt >= 3.8 and snr is not None and snr >= 12.
    train_b = kurt >= 2.5 and band_rms >= 2.5 and share >= .40 and len(harmonics) >= 3 and period_ok
    no_period = periodicity_gate and max(r_max, ac_peak) < .15 and not (train_a or train_b)
    if no_period:
        fundamental, snr, harmonics, periods = None, None, [], []
    positive_e = np.maximum(e, 1e-24)
    peak_hz = freq[selected][int(np.argmax(e))]
    tonal = float(e[abs(freq[selected] - peak_hz) <= 2.01*fs/len(wave)].sum()/energy)
    centroid = float(np.dot(freq[selected], e) / energy)
    spread = float(np.sqrt(np.dot((freq[selected] - centroid)**2, e) / energy))
    details = {
        "selected_band_hz": list(band), "band_hz": list(band), "selected_band_kurtosis": kurt,
        "band_kurtosis": kurt, "selected_band_rms_m_s2": band_rms, "energy_share_pct": 100 * share,
        "tonal_fraction": tonal, "spectral_centroid_hz": centroid, "spectral_width_rms_hz": spread,
        "spectral_flatness": float(np.exp(np.log(positive_e).mean()) / positive_e.mean()),
        "candidate_impact_freq_hz": fundamental, "peak_to_median_db": snr, "harmonic_hits": harmonics,
        "autocorrelation_peaks": periods, "autocorr_max": r_max, "requires_period_confirmed": period_ok,
        "track_a": train_a, "track_b": train_b, "has_periodic_impact": train_a or train_b,
        "impact_stage": "DEVELOPED_DISTRIBUTED_OR_FLUTING" if train_b else "EARLY_IMPULSIVE" if train_a else "NOT_TRIGGERED",
        "score": min(snr or 0., 55.) + 4 * len(harmonics) + 6 * share + 15 * r_max,
    }
    if periodicity_gate:
        visible_harmonics = [row["frequency_hz"] for row in harmonics if row["order"] <= 3]
        limit = min(fs / 2, max(600., 3.2 * (fundamental or 0), 1.03 * max(visible_harmonics, default=0.)))
        details.update(periodicity_gate="NO_PERIODIC_IMPACT" if no_period else "EVALUATED",
                       autocorr_max=max(r_max, ac_peak), frequency_limit_hz=limit)
    if series:
        ix = np.flatnonzero((ef >= 2) & (ef <= details.get("frequency_limit_hz", min(600, fs / 2))))
        lag = np.arange(0, min(len(ac), int(.08 * fs) + 1), max(1, int(fs / 9000)))
        count=min(len(usable),max(64,int(fs*(min(.12,4/fundamental) if fundamental else .06))))
        details["plot"] = {"time_s":(np.arange(count)/fs).tolist(),"filtered_m_s2":usable[:count].tolist(),
                           "envelope_m_s2":abs(signal.hilbert(filtered))[border:border+count].tolist(),"envelope_frequency_hz": ef[ix].tolist(), "envelope_peak_m_s2": amp[ix].tolist(),
                           "lag_ms": (1000 * lag / fs).tolist(), "autocorrelation": ac[lag].tolist()}
    return details


def energy_envelope_screen(wave, fs, *, include_series=True, periodicity_gate=False):
    """单轴独立处理。在质量不足或频带未覆盖时显式降级。"""
    n = len(wave)
    if n < 64 or n / fs < .15:
        return {"status": "波形过短，高频包络未测", "has_periodic_impact": False, "impact_stage": "UNMEASURED"}
    x = wave - wave.mean()
    f = fft.rfftfreq(n, 1 / fs)
    power = abs(fft.rfft(x) / n)**2
    power[1:] *= 2
    if n % 2 == 0:
        power[-1] *= .5
    total = float(power.sum())
    bands = [(lo, min(hi, .97 * fs / 2)) for lo, hi in BANDS_HZ if lo + 300 < .97 * fs / 2]
    if total < 1e-12 or not bands:
        return {"status": "高频频带未有效覆盖", "has_periodic_impact": False, "impact_stage": "UNMEASURED"}
    candidates = []
    for band in bands:
        value = _evaluate_band(x, fs, band, f, power, total, False, periodicity_gate=periodicity_gate)
        if value is not None:
            candidates.append(value)
    if not candidates:
        return {"status": "高频频带无有效能量", "has_periodic_impact": False, "impact_stage": "UNMEASURED"}
    # 优先保留通过双轨检验的高能带。近似并列时选择较窄的有效覆盖带。
    def score(row):
        lo, hi = row["band_hz"]
        bandwidth_cost = 2.1 * math.log2((hi - lo) / 1300)
        return (row["track_b"], row["track_a"], row["score"] - bandwidth_cost)
    selected = max(candidates, key=score)
    # 在同一主共振中，窄带保留大部分能量且周期相关更清晰时优先使用窄带。
    lo, hi = selected["band_hz"]
    nested = [row for row in candidates
              if row["track_b"] and lo <= row["band_hz"][0] and row["band_hz"][1] <= hi
              and row["energy_share_pct"] >= .80 * selected["energy_share_pct"]
              and row["autocorr_max"] >= selected["autocorr_max"] - .02]
    if nested:
        selected = min(nested, key=lambda row: row["band_hz"][1] - row["band_hz"][0])
    if include_series:
        selected = _evaluate_band(x, fs, selected["band_hz"], f, power, total, True,
                                  periodicity_gate=periodicity_gate)
    stage = selected["impact_stage"]
    frequency = selected["candidate_impact_freq_hz"]
    selected["status"] = {"DEVELOPED_DISTRIBUTED_OR_FLUTING": "轨道 B · 高频强周期调制",
                          "EARLY_IMPULSIVE": "轨道 A · 冲击筛查候选",
                          "NOT_TRIGGERED": "双轨门控未触发"}[stage]
    selected["evidence_summary"] = (
        f"{selected['selected_band_hz'][0]:.0f}–{selected['selected_band_hz'][1]:.0f} Hz，"
        f"能量 {selected['energy_share_pct']:.1f}%，带内峭度 {selected['selected_band_kurtosis']:.2f}，"
        f"包络基频 {frequency:.2f} Hz，谐波 {len(selected['harmonic_hits'])} 阶，自相关 {selected['autocorr_max']:.2f}。"
        if frequency else f"该带高频能量 {selected['energy_share_pct']:.1f}%，包络基频未验证。"
    )
    if selected.get("periodicity_gate") == "NO_PERIODIC_IMPACT":
        from core.physical_evidence_v43 import NONPERIODIC_NOTE

        selected["evidence_summary"] = NONPERIODIC_NOTE
    selected["candidate_bands_evaluated"] = [{k: row[k] for k in ("band_hz", "energy_share_pct", "band_kurtosis", "track_a", "track_b")}
                                              for row in candidates]
    return selected
