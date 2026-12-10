"""
Operator 04: 倒谱与调制边带簇算子 (Cepstrum & Modulation Sideband Operator - V3 Production Module)

专为“无齿轮齿数、无螺杆阴阳转子齿数”场景下的调制边带盲检设计：
1. 物理原理：
   - 当齿轮断齿/偏心或螺杆转子局部异常引发啮合调幅/调频时，高频频谱中围绕啮合载波 f_m 会出现等间距边带族 f_m ± k·f_mod；
   - 对数幅值谱做逆 FFT 得到实倒谱 C(q)，周期性等距边带在倒频率 q = 1 / f_mod 处汇聚为显著倒谱峰，完全不依赖齿轮齿数 Z。
2. 双模式契约：
   - `return_detail=False`（默认，兼容 `src/operators.py` / `src/check.py`）：返回 `{"candidate_spacing_hz": float}`，参数非法直接抛 `ValueError`。
   - `return_detail=True`：返回 `CepstrumSidebandResult`，含倒谱峰中位比 (dB)、倒频位置 (ms)、高置信度调制判定与中性非确诊证据说明。
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Sequence
import numpy as np
from order_energy_operator import samples


@dataclass
class CepstrumSidebandResult:
    """算子 04 倒谱与调制边带簇结构化审计输出"""
    status: str                                 # "筛查级候选（倒谱调制族）" | "未检出显著周期边带" | "待补证"
    fs_hz: Optional[float]
    n_samples: int
    spacing_range_hz: List[float]
    candidate_spacing_hz: Optional[float]       # 主倒谱峰对应的调制边带间距 f_mod (Hz)
    peak_quefrency_ms: Optional[float]          # 主倒谱峰倒频率 q (ms)
    peak_to_median_db: Optional[float]          # 倒谱峰相对搜索区间中位数的突出度 (dB)
    has_significant_modulation: bool
    evidence_summary: str = ""
    missing_evidence: List[str] = field(default_factory=list)
    audit_trail: List[str] = field(default_factory=list)
    next_check: str = ""

    def to_legacy_dict(self) -> Dict[str, Any]:
        return {"candidate_spacing_hz": self.candidate_spacing_hz}

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def cepstral_spacing(
    w: Sequence[float],
    fs: float,
    spacing_range: Sequence[float],
    *,
    return_detail: bool = False,
    snr_threshold_db: float = 10.0,
) -> Any:
    """
    核心算子 04：倒谱与调制边带簇盲检 (`cepstral_spacing`)。
    不依赖齿轮齿数或螺杆转子齿数即可识别频谱中的周期性等间距调制边带。
    """
    audit: List[str] = []
    missing: List[str] = []
    n_pts = len(w) if hasattr(w, "__len__") else 0

    try:
        a = samples(w, fs)
    except Exception as exc:
        if not return_detail:
            raise
        return CepstrumSidebandResult(
            status="待补证",
            fs_hz=fs,
            n_samples=n_pts,
            spacing_range_hz=list(spacing_range) if spacing_range else [],
            candidate_spacing_hz=None,
            peak_quefrency_ms=None,
            peak_to_median_db=None,
            has_significant_modulation=False,
            evidence_summary=f"输入波形校验未通过：{exc}",
            missing_evidence=[str(exc)],
            audit_trail=[f"波形校验拦截：{exc}"],
            next_check="核查原始波形有限性、长度与采样率",
        )

    lo, hi = float(spacing_range[0]), float(spacing_range[1])
    if not 0 < lo < hi < fs / 2:
        if not return_detail:
            raise ValueError("边带间距范围无效")
        return CepstrumSidebandResult(
            status="待补证",
            fs_hz=fs,
            n_samples=len(a),
            spacing_range_hz=[lo, hi],
            candidate_spacing_hz=None,
            peak_quefrency_ms=None,
            peak_to_median_db=None,
            has_significant_modulation=False,
            evidence_summary="边带间距搜索范围超出奈奎斯特有效域。",
            missing_evidence=["边带间距范围须满足 0 < lo < hi < fs/2"],
            audit_trail=[f"范围拦截：[{lo}, {hi}] Hz vs fs/2={fs/2} Hz"],
            next_check="按目标设备可能转频范围重新设置 spacing_range",
        )

    log_amp = np.log(np.maximum(np.abs(np.fft.rfft(a * np.hanning(len(a)))), np.finfo(float).eps))
    c = np.fft.irfft(log_amp, n=len(a))
    q = np.arange(len(c)) / fs
    mask = (q >= 1.0 / hi) & (q <= 1.0 / lo) & (q < len(a) / (2.0 * fs))
    if not np.any(mask):
        if not return_detail:
            raise ValueError("倒频区间不可分辨")
        return CepstrumSidebandResult(
            status="待补证",
            fs_hz=fs,
            n_samples=len(a),
            spacing_range_hz=[lo, hi],
            candidate_spacing_hz=None,
            peak_quefrency_ms=None,
            peak_to_median_db=None,
            has_significant_modulation=False,
            evidence_summary="采样长度不足，目标倒频区间不可分辨。",
            missing_evidence=["采样时长不足以分辨低频边带倒频率"],
            audit_trail=["倒频区间掩码为空"],
            next_check="延长采样点数 N 或提高低端搜索频率 lo",
        )

    q_sub = q[mask]
    c_abs = np.abs(c[mask])
    pk_i = int(np.argmax(c_abs))
    q_peak = float(q_sub[pk_i])
    c_peak = float(c_abs[pk_i])
    spacing_hz = float(1.0 / q_peak)

    if not return_detail:
        return {"candidate_spacing_hz": spacing_hz}

    # 计算倒谱主峰相对搜索区间背景中位数的 dB 突出度（避开主峰相邻 ±2 个采样点）
    bg_mask = np.abs(np.arange(len(c_abs)) - pk_i) > 2
    bg_med = float(np.median(c_abs[bg_mask])) if np.any(bg_mask) else float(np.median(c_abs))
    snr_db = float(20.0 * np.log10(max(c_peak, 1e-30) / max(bg_med, 1e-30)))
    has_mod = snr_db >= snr_threshold_db

    audit.append(
        f"倒频搜索范围 [{1000.0/hi:.2f}, {1000.0/lo:.2f}] ms（对应边带间距 [{lo:.1f}, {hi:.1f}] Hz），"
        f"主倒谱峰 q={q_peak*1000.0:.3f} ms -> f_mod={spacing_hz:.2f} Hz，突出度 +{snr_db:.2f} dB。"
    )

    if has_mod:
        status = "筛查级候选（倒谱调制族）"
        summary = (
            f"在无齿数盲检模式下，倒谱检出显著周期调制边带族：候选调制间距 {spacing_hz:.2f} Hz"
            f"（倒频率 {q_peak*1000.0:.2f} ms，峰中位比 +{snr_db:.2f} dB）。"
            "提示齿轮啮合/螺杆转子或周期冲击存在等间距边带调制，待结合实测转频与传动简图确认具体故障轴。"
        )
        next_check = "比对候选调制间距与电机/从动轴转频，核查齿轮箱或螺杆主机啮合面与对中状态"
    else:
        status = "未检出显著周期边带"
        summary = (
            f"倒谱搜索区间内主峰 {spacing_hz:.2f} Hz 突出度仅 +{snr_db:.2f} dB（低于 {snr_threshold_db:.1f} dB 门限），"
            "未观察到清晰等间距边带调制族（不作为排除轻微磨损的依据）。"
        )
        next_check = "结合高频盲包络与 10 分钟温振趋势继续观察"

    return CepstrumSidebandResult(
        status=status,
        fs_hz=fs,
        n_samples=len(a),
        spacing_range_hz=[lo, hi],
        candidate_spacing_hz=round(spacing_hz, 4),
        peak_quefrency_ms=round(q_peak * 1000.0, 4),
        peak_to_median_db=round(snr_db, 2),
        has_significant_modulation=has_mod,
        evidence_summary=summary,
        missing_evidence=["无齿轮/转子齿数台账（当前为倒谱盲检模式）"],
        audit_trail=audit,
        next_check=next_check,
    )
