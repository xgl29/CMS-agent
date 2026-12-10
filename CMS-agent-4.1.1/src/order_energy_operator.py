"""
Operator 02: 阶次能量算子 (Order Energy Operator - V3 Production Module)

Strictly implements the V3 data contract and decision rules defined in `design/接口与决策规则.md`
and `design/工程台账与设备映射.xlsx`:
1. 前置证据与量纲门控：
   - 必须提供经校验的一维等间隔速度波形（单位严格为 `mm/s`）、采样率 `fs` (Hz)、来自实测准入（算子01 `speed_context`）的机械转频 `fr` (Hz) 以及显式指定的总频带 `band = [f_low, f_high]` (Hz)。
   - 严禁将频谱图屏幕横轴或“分析频率”（如 1.6 kHz）当作采样率 `fs`；严禁将不同方向（V/H/A）、不同时间窗或不同单位的通道混算。
2. 频率分辨率与通带覆盖门控：
   - 频率栅格分辨率 `df = fs / N`。
   - 必须满足 `0 < f_low < f_high <= fs / 2`（奈奎斯特边界）。
   - 必须满足 `fr > 4 * df`（保证各阶次 `±2*df` 积分窗口互不重叠，且不与直流/低频基线混叠）。
   - 必须满足 `fr - 2*df >= f_low` 且 `3*fr + 2*df <= f_high`（保证 1X、2X、3X 三个阶次的积分窗口 100% 落入指定分母总频带内）。
3. Hann 周期图与固定总频带分母积分 (`harmonic_energy`)：
   - 去均值后采用 Hann 窗周期图 (`scipy.signal.periodogram(..., window="hann", detrend=False, scaling="density")`)。
   - 以指定总频带 `[f_low, f_high]` 内的总功率为唯一分母（绝不把非阶次分量从分母中剔除，防止虚高阶次占比）。
   - 每个阶次 `k in (1, 2, 3)` 在 `|f - k * fr| <= 2 * df` 窗口内积分求和，返回 `shares={"1": ..., "2": ..., "3": ...}` 及 `other_share = max(0, 1 - sum(shares.values()))`。
"""

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np
from scipy import signal


def samples(values: Sequence[float], fs: float) -> np.ndarray:
    """基础一维等间隔采样数组与去均值校验（与 src/operators.py 保持一致）"""
    a = np.asarray(values, dtype=float)
    if not np.isfinite(fs) or fs <= 0 or a.ndim != 1 or len(a) < 64 or not np.isfinite(a).all():
        raise ValueError("波形或采样率无效")
    if np.ptp(a) == 0:
        raise ValueError("波形恒定")
    return a - a.mean()


def spectrum(w: Sequence[float], fs: float) -> Tuple[np.ndarray, np.ndarray]:
    """Hann 窗功率谱密度周期图 ((mm/s)^2 / Hz)"""
    a = samples(w, fs)
    return signal.periodogram(a, fs=fs, window="hann", detrend=False, scaling="density")


@dataclass
class OrderEnergyResult:
    """算子 02 阶次能量结构化审计输出契约"""
    direction: str                              # 测点方向 ("V" | "H" | "A")
    unit: str                                   # 物理量纲 ("mm/s")
    status: str                                 # "特征可复核" | "待补证"
    fr_hz: Optional[float]                      # 实测转频 (Hz)
    fs_hz: Optional[float]                      # 采样率 (Hz)
    n_samples: int                              # 样本点数 N
    total_band_hz: List[float]                  # 分母总频带 [f_low, f_high] (Hz)
    resolution_hz: Optional[float]              # 频率栅格分辨率 df (Hz)
    order_halfwidth_hz: Optional[float]         # 阶次积分半宽 2*df (Hz)
    total_band_rms_mm_s: Optional[float]        # 指定总频带内的等效有效值 (mm/s)
    shares: Dict[str, float] = field(default_factory=dict)          # {"1": ..., "2": ..., "3": ...}
    order_rms_mm_s: Dict[str, float] = field(default_factory=dict)  # 各阶次等效有效值 (mm/s)
    other_share: Optional[float] = None         # 总频带内非 1X~3X 其余能量占比
    dominant_non_order_hz: Optional[float] = None # 最显著的非阶次峰值频率 (Hz)
    missing_evidence: List[str] = field(default_factory=list)
    audit_trail: List[str] = field(default_factory=list)
    next_check: str = ""

    def to_legacy_dict(self) -> Dict[str, Any]:
        """返回与 `src/check.py` / `src/replay.py` 100% 兼容的字典结构"""
        return {
            "total_band_hz": self.total_band_hz,
            "resolution_hz": self.resolution_hz,
            "order_halfwidth_hz": self.order_halfwidth_hz,
            "shares": self.shares,
            "other_share": self.other_share,
        }

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def harmonic_energy(
    w: Sequence[float],
    fs: float,
    fr: float,
    band: Sequence[float],
    *,
    return_detail: bool = False,
    direction: str = "V",
    unit: str = "mm/s",
    quality: str = "validated",
) -> Any:
    """
    核心算子 02：阶次能量算子 (`harmonic_energy`)。

    - 当 `return_detail=False`（默认，兼容 `src/check.py` 和 `src/replay.py`）时：
      遇到频带、分辨率或波形异常直接抛出 `ValueError`，成功时返回
      `{"total_band_hz", "resolution_hz", "order_halfwidth_hz", "shares", "other_share"}`。
    - 当 `return_detail=True` 时：
      返回包含完整审计链、各阶次等效 RMS、非阶次主峰定位及缺证说明的 `OrderEnergyResult`。
    """
    audit: List[str] = []
    missing: List[str] = []

    if return_detail:
        if unit != "mm/s":
            missing.append(f"速度波形单位必须为 'mm/s'，当前输入为 {unit!r}")
            audit.append(f"量纲门控拦截：输入单位 {unit!r} 非法，禁止对非速度量纲执行速度阶次占比计算")
        if quality != "validated":
            missing.append(f"波形采样质量标志未通过 ({quality!r})")
            audit.append(f"质量门控拦截：quality={quality!r} (可能存在削顶、丢样或未校验)")
        if fr is None or not np.isfinite(fr) or fr <= 0:
            missing.append("缺少来自算子01的实测机械转频 f_r")
            audit.append(f"转频门控拦截：fr={fr!r} 无效，无实测转频时不输出机械阶次")
        if missing:
            return OrderEnergyResult(
                direction=direction, unit=unit, status="待补证",
                fr_hz=float(fr) if (fr is not None and np.isfinite(fr)) else None,
                fs_hz=float(fs) if (fs is not None and np.isfinite(fs)) else None,
                n_samples=len(w) if hasattr(w, "__len__") else 0,
                total_band_hz=list(band) if band is not None else [],
                resolution_hz=None, order_halfwidth_hz=None, total_band_rms_mm_s=None,
                missing_evidence=missing, audit_trail=audit,
                next_check="核对速度波形量纲(mm/s)、采样质量标志与同窗实测转速后再复算。"
            )

    # 执行基础波形校验与 Hann 周期图计算
    f, psd = spectrum(w, fs)
    low, high = float(band[0]), float(band[1])
    df = float(f[1])
    n_pts = len(w)

    if not 0 < low < high <= fs / 2 or fr is None or not np.isfinite(fr) or fr <= 4 * df:
        msg = f"频带 ([{low}, {high}] Hz vs Nyquist {fs/2:.1f} Hz) 或转频分辨率 (fr={fr} Hz vs 4*df={4*df:.2f} Hz) 不足"
        if not return_detail:
            raise ValueError("频带或转频分辨率不足")
        audit.append(f"分辨率/奈奎斯特门控拦截：{msg}")
        missing.append(msg)
        return OrderEnergyResult(
            direction=direction, unit=unit, status="待补证",
            fr_hz=float(fr) if fr else None, fs_hz=float(fs), n_samples=n_pts,
            total_band_hz=[low, high], resolution_hz=df, order_halfwidth_hz=2.0 * df,
            total_band_rms_mm_s=None, missing_evidence=missing, audit_trail=audit,
            next_check="加长单次连续采样时长以降低 df，或核对采样率 fs 与总频带上限。"
        )

    valid = (f >= low) & (f <= high)
    energy = float(psd[valid].sum())
    if energy <= 0 or fr - 2 * df < low or 3 * fr + 2 * df > high:
        msg = f"指定总频带 [{low}, {high}] Hz 无法完整包含 1X~3X 阶次积分窗 ([{fr-2*df:.1f}, {3*fr+2*df:.1f}] Hz)"
        if not return_detail:
            raise ValueError("指定总频带无法支持三个阶次")
        audit.append(f"阶次通带覆盖拦截：{msg}")
        missing.append(msg)
        return OrderEnergyResult(
            direction=direction, unit=unit, status="待补证",
            fr_hz=float(fr), fs_hz=float(fs), n_samples=n_pts,
            total_band_hz=[low, high], resolution_hz=df, order_halfwidth_hz=2.0 * df,
            total_band_rms_mm_s=None, missing_evidence=missing, audit_trail=audit,
            next_check="扩展分母总频带范围以覆盖 1X(f_r) 至 3X(3f_r) ± 2*df 积分窗口。"
        )

    shares: Dict[str, float] = {}
    order_rms: Dict[str, float] = {}
    order_union_mask = np.zeros_like(valid, dtype=bool)

    for k in (1, 2, 3):
        mask = valid & (np.abs(f - k * fr) <= 2 * df)
        order_union_mask |= mask
        k_sum = float(psd[mask].sum())
        shares[str(k)] = float(k_sum / energy)
        order_rms[str(k)] = round(float(np.sqrt(k_sum * df)), 4)

    other_share = float(max(0.0, 1.0 - sum(shares.values())))
    total_band_rms = round(float(np.sqrt(energy * df)), 4)

    # 识别总频带内除 1X~3X 以外最显著的非阶次频率分量（如合成泵中的 310 Hz 分量）
    non_order_mask = valid & (~order_union_mask)
    dom_non_order_hz: Optional[float] = None
    if np.any(non_order_mask):
        sub_f = f[non_order_mask]
        sub_p = psd[non_order_mask]
        dom_non_order_hz = round(float(sub_f[int(np.argmax(sub_p))]), 2)

    if not return_detail:
        return {
            "total_band_hz": [low, high],
            "resolution_hz": df,
            "order_halfwidth_hz": float(2 * df),
            "shares": shares,
            "other_share": other_share,
        }

    audit.append(
        f"Hann周期图积分完成 ({direction}向, df={df:.2f}Hz, 窗口±{2*df:.2f}Hz): "
        f"1X={shares['1']:.1%}, 2X={shares['2']:.1%}, 3X={shares['3']:.1%}, 其余={other_share:.1%}"
    )
    if dom_non_order_hz is not None and other_share > 0.40:
        audit.append(f"非阶次能量占主导 ({other_share:.1%})，检出非阶次主峰位于 {dom_non_order_hz:.1f} Hz（未从分母中剔除）")

    return OrderEnergyResult(
        direction=direction,
        unit=unit,
        status="特征可复核",
        fr_hz=round(float(fr), 3),
        fs_hz=float(fs),
        n_samples=n_pts,
        total_band_hz=[low, high],
        resolution_hz=df,
        order_halfwidth_hz=float(2 * df),
        total_band_rms_mm_s=total_band_rms,
        shares={k: round(v, 6) for k, v in shares.items()},
        order_rms_mm_s=order_rms,
        other_share=round(other_share, 6),
        dominant_non_order_hz=dom_non_order_hz,
        missing_evidence=missing,
        audit_trail=audit,
        next_check="按相同转速和负载复测，其他方向(H/A)须独立计算；由工程师区分工频阶次激励与非阶次共振/流体分量。",
    )
