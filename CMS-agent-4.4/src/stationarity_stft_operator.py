"""短窗时频脊线、稳态分段及频率共同迁移审计。"""
from dataclasses import asdict, dataclass, field

import numpy as np
from scipy import signal


@dataclass
class StationarityAuditResult:
    regime: str
    steady_slice_idx: tuple[int, int] | None
    speed_ramp_pct: float | None = None
    ridge_excursion_pct: float | None = None
    representative_axis: str = ""
    tracked_peaks_hz: list[dict] = field(default_factory=list)
    tracking_verified_freqs: list[dict] = field(default_factory=list)
    note: str = ""

    def to_dict(self):
        return asdict(self)


def interpolate_peak(values, index, freqs):
    """谱线局部抛物线插值。保持原始窗长决定的频率分辨率。"""
    if index <= 0 or index >= len(values) - 1:
        return float(freqs[index]), float(values[index])
    a, b, c = np.log(np.maximum(values[index - 1:index + 2], 1e-30))
    offset = np.clip(.5 * (a - c) / (a - 2 * b + c), -.5, .5) if a - 2 * b + c < -1e-10 else 0
    return float(freqs[index] + offset * (freqs[1] - freqs[0])), float(np.exp(b - .25 * (a - c) * offset))


def _ridge(freqs, spectra, low, high, width):
    bins = np.flatnonzero((freqs >= low) & (freqs <= high))
    if len(bins) < 5:
        return []
    aggregate = np.median(spectra, axis=1)
    if not np.any(aggregate[bins] > 1e-10):
        return []
    for anchor in bins[np.argsort(aggregate[bins])[-8:][::-1]]:
        pick = bins[abs(freqs[bins] - freqs[anchor]) <= max(width, .037 * freqs[anchor])]
        noise = max(float(np.median(aggregate[bins])), 1e-15)
        result = []
        for column in spectra.T:
            idx = int(pick[np.argmax(column[pick])])
            freq, amplitude = interpolate_peak(column, idx, freqs)
            if amplitude < 4 * noise:
                result = []
                break
            result.append(freq)
        if result:
            return result
    return []


def audit_stationarity(wave, fs, axis="", *, stationary_pct=.8, minimum_seconds=.5):
    n = len(wave)
    if fs <= 0 or n / fs < minimum_seconds or n < 256:
        return StationarityAuditResult("INSUFFICIENT_DURATION", None, representative_axis=axis,
                                        note="波形时长不足以验证 0.5 s 连续稳态。")
    window = min(4096, n // 2)
    if window < 128:
        return StationarityAuditResult("INSUFFICIENT_DURATION", None, representative_axis=axis)
    frequencies, times, stft = signal.stft(wave, fs, window="hann", nperseg=window, noverlap=window // 2,
                                          nfft=max(16384, window), boundary=None, padded=False)
    if len(times) < 4:
        return StationarityAuditResult("UNRESOLVED", None, representative_axis=axis,
                                        note="STFT 有效时间窗不足四个。")
    magnitude = 2 * abs(stft)
    ridges = []
    for name, lo, hi in (("low", 5., 120.), ("mid", 300., 2000.)):
        peaks = _ridge(frequencies, magnitude, lo, hi, 3 * fs / window)
        if peaks:
            ridges.append({"band": name, "time_s": times.tolist(), "frequency_hz": peaks,
                           "shift_pct": float(100 * np.ptp(peaks) / np.median(peaks))})
    if not ridges:
        high = _ridge(frequencies, magnitude, 3000., min(5500., fs / 2), 3 * fs / window)
        if high:
            motion = float(100 * np.ptp(high) / np.median(high))
            if motion <= stationary_pct:
                return StationarityAuditResult(
                    "STATIONARY", (0, n), 0., motion, axis,
                    [{"band": "carrier", "time_s": times.tolist(), "frequency_hz": high, "shift_pct": motion}],
                    note="仅高频载波在当前截窗内保持稳定；本窗缺少可核验的轴转速脊线。",
                )
        return StationarityAuditResult("UNRESOLVED", None, representative_axis=axis, note="没有可持续跟踪的显著频率脊线。")
    # 中频分数分辨率更高。低频脊线至少覆盖两个周期后用于主判定。
    weight = {"mid": 2, "low": 1}
    viable = [r for r in ridges if np.median(r["frequency_hz"]) * window / fs >= 2]
    selected = max(viable or ridges, key=lambda row: weight[row["band"]])
    ridge = np.asarray(selected["frequency_hz"])
    drift = selected["shift_pct"]
    if drift <= stationary_pct:
        return StationarityAuditResult("STATIONARY", (0, n), 0.0, drift, axis, ridges,
                                       note="可跟踪脊线在本截窗内保持稳定。")
    best = None
    for start in range(len(ridge)):
        for end in range(start + 1, len(ridge)):
            local = ridge[start:end + 1]
            if np.ptp(local) / np.median(local) > stationary_pct / 100:
                break
            left = 0 if start == 0 else int(np.ceil(times[start] * fs)) + window // 2
            right = n if end == len(ridge) - 1 else int(times[end] * fs) - window // 2
            if (right - left) / fs < minimum_seconds:
                continue
            score = (right - left, -float(np.std(local) / np.median(local)), left)
            if best is None or score > best[0]:
                best = (score, left, right, start, end)
    if best is None:
        return StationarityAuditResult("SPEED_RAMP_DETECTED", None, drift, drift, axis, ridges,
                                        note="脊线显著迁移，未获得连续 0.5 s 稳态；精细谱仅供观察。")
    _, left, right, start, end = best
    tracked = []
    steady = float(np.median(ridge[start:end + 1]))
    for other in ridges:
        if other is selected:
            continue
        y = np.asarray(other["frequency_hz"])
        corr = float(np.corrcoef(ridge, y)[0, 1]) if np.std(y) > 1e-8 else 0.
        ratios = y / ridge
        if corr >= .80 and (other["shift_pct"] >= .65 * drift) and np.ptp(ratios) / np.median(ratios) <= .018:
            tracked.append({"reference_hz": steady, "frequency_hz": float(np.median(y[start:end + 1])),
                            "correlation": corr, "meaning": "与参考脊线同比迁移，转轴归属仍待现场核验"})
    return StationarityAuditResult("SPEED_RAMP_DETECTED", (left, right), drift, drift, axis, ridges, tracked,
                                   "频率脊线漂移。已在连续稳态段重算精细谱，转速变化需结合独立测速确认。")
