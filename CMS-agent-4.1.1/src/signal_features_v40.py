"""同工况特征计算。所有输入波形均为 SI 加速度。"""
import math

import numpy as np
from scipy import fft, signal


def finite_ratio(a, b):
    return float(a / b) if b > 1e-14 else None


def waveform_metrics(wave, fs):
    ac = wave - wave.mean()
    magnitude = abs(ac)
    rms = float(np.sqrt(np.mean(ac**2)))
    peak = float(magnitude.max())
    kurt = float(np.mean((ac / rms)**4)) if rms > 1e-14 else None
    freq = fft.rfftfreq(len(ac), 1 / fs)
    raw = fft.rfft(ac)
    power = abs(raw / len(ac))**2
    power[1:] *= 2
    if len(ac) % 2 == 0:
        power[-1] *= .5
    totals = power.sum()
    edges = [0, 10, 100, 500, 1000, 3000, 5500]
    bands = []
    for lo, hi in zip(edges, edges[1:] + [float("inf")]):
        if lo >= fs / 2:
            continue
        mask = (freq >= lo) & (freq < hi)
        energy = float(power[mask].sum())
        bands.append({"low_hz": lo, "high_hz": min(hi, fs / 2), "rms_m_s2": math.sqrt(energy),
                      "share_pct": float(100 * energy / totals) if totals > 0 else 0.})
    vel = np.zeros_like(raw)
    valid = (freq >= 10) & (freq <= 1000)
    vel[valid] = raw[valid] * 1000 / (2j * np.pi * freq[valid])
    vel_t = fft.irfft(vel, len(ac))
    return {
        "sample_rate_hz": fs, "sample_count": len(ac), "df_hz": fs / len(ac),
        "acceleration_rms_m_s2": rms, "velocity_rms_10_1000_mm_s": float(np.sqrt(np.mean(vel_t**2))),
        "peak_m_s2": peak, "peak_to_peak_m_s2": float(np.ptp(ac)),
        "skewness": float(np.mean((ac/rms)**3)) if rms > 1e-14 else None,
        "shape_factor": finite_ratio(rms,np.mean(magnitude)),
        "crest_factor": finite_ratio(peak, rms), "kurtosis": kurt,
        "impulse_factor": finite_ratio(peak, np.mean(magnitude)),
        "clearance_factor": finite_ratio(peak, np.mean(np.sqrt(magnitude))**2), "bands": bands,
    }


def window_spectrum(wave, fs):
    n = len(wave)
    win = signal.windows.hann(n, sym=False)
    nfft = fft.next_fast_len(8 * n)
    freqs = fft.rfftfreq(nfft, 1 / fs)
    amplitude = 2 * abs(fft.rfft((wave - wave.mean()) * win, nfft)) / win.sum()
    amplitude[0] *= .5
    if nfft % 2 == 0:
        amplitude[-1] *= .5
    return freqs, amplitude


def local_snr(freqs, spectrum, frequency, amplitude, width_hz):
    shoulder = np.abs(freqs - frequency)
    noise = spectrum[(shoulder >= 2.5 * width_hz) & (shoulder <= 12 * width_hz)]
    floor = float(np.median(noise)) if len(noise) else float(np.median(spectrum))
    return 20 * math.log10(max(amplitude, 1e-15) / max(floor, .000001 * float(spectrum.max()), 1e-15))
