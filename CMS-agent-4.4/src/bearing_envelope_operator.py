"""
Operator 03: 轴承包络算子 (Bearing Envelope Operator - V3 Production Module)

Strictly implements the V3 data contract and decision rules defined in `design/接口与决策规则.md`
and `design/工程台账与设备映射.xlsx`:
1. 前置证据与量纲门控：
   - 必须提供经校验的一维等间隔加速度波形（单位严格为 `m/s²`，若为 `g` 或未知单位则拦截降级）、采样率 `fs` (Hz)、来自算子01准入的实测转频 `fr` (Hz)、显式指定的带通解调频带 `band = [f_lo, f_hi]` (Hz) 以及经核对的轴承故障特征阶次字典 `orders = {"BPFO": ..., "BPFI": ..., "BSF": ..., "FTF": ...}`。
   - 严禁从截图单点低频加速度 RMS（如 3.177 m/s²）或无原始波形的图片像素逆推包络 SNR。
2. 4阶零相移带通滤波与 Hilbert 包络解调 (`envelope`)：
   - 校验解调频带严格位于奈奎斯特频率之内 (`0 < f_lo < f_hi < fs / 2`)。
   - 去均值后分别计算并保留宽带加速度有效值 (`broadband_rms_m_s2`) 与带通滤波后带内有效值 (`band_rms_m_s2`)。
   - 对 4 阶 Butterworth 零相移带通滤波信号 (`sosfiltfilt`) 取 Hilbert 解析信号幅值包络，并对包络信号做去均值 Hann 窗周期图谱 `(f_env, psd_env)`。
3. 靶频局部峰值与环形邻域中位数背景比 (`bearing_metrics`)：
   - 对每个轴承阶次靶频 `target = k * fr`，定义局部搜索半宽 `width = max(2 * df, 0.01 * target)`。
   - 校验边带与背景可分辨条件：`target > 6 * width`、`target + 6 * width < fs / 2` 且 `target + width < (f_hi - f_lo)`（解调载波带宽必须大于调制靶频）。
   - 提取靶频局部窗口 `|f - target| <= width` 的最大功率 `peak`，以及环形隔离背景窗 `2 * width <= |f - target| <= 6 * width` 的中位数功率 `bg`，输出 `local_peak_to_median_db = round(10 * log10(peak / bg), 2)`。
4. 非确诊分支与证据分级原则：
   - 算子不输出任何故障确诊标签或百分比概率；
   - 高 dB 记录为“检出显著调制分量，待结合同工况复测、拆检与轴承型号核对”；
   - 单次低 dB 记录为“本次未观察到清晰特征，不能排除部件早期或稳态损伤”。
"""

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np
from scipy import signal
from order_energy_operator import samples, spectrum


def envelope(
    w: Sequence[float],
    fs: float,
    band: Sequence[float],
) -> Tuple[np.ndarray, np.ndarray, float, float]:
    """
    4阶零相移 Butterworth 带通滤波 + Hilbert 幅值包络 + Hann 周期图谱。
    返回: `(f_env, psd_env, broadband_rms_m_s2, band_rms_m_s2)`，与 `src/operators.py` 完全兼容。
    """
    a = samples(w, fs)
    lo, hi = float(band[0]), float(band[1])
    if not 0 < lo < hi < fs / 2:
        raise ValueError("解调带超出采样范围")
    sos = signal.butter(4, [lo, hi], fs=fs, btype="bandpass", output="sos")
    filtered = signal.sosfiltfilt(sos, a)
    env = np.abs(signal.hilbert(filtered))
    f, p = spectrum(env, fs)
    return f, p, float(np.sqrt(np.mean(a * a))), float(np.sqrt(np.mean(filtered * filtered)))


@dataclass
class BearingEnvelopeResult:
    """算子 03 轴承包络结构化审计输出契约"""
    direction: str                              # 测点方向 ("V" | "H" | "A")
    unit: str                                   # 加速度量纲 ("m/s²")
    status: str                                 # "特征可复核" | "待补证"
    fr_hz: Optional[float]                      # 实测转频 (Hz)
    fs_hz: Optional[float]                      # 采样率 (Hz)
    n_samples: int                              # 样本点数 N
    band_hz: List[float]                        # 解调带通频带 [f_lo, f_hi] (Hz)
    broadband_rms_m_s2: Optional[float]         # 原始宽带加速度有效值 (m/s²)
    band_rms_m_s2: Optional[float]              # 解调带内加速度有效值 (m/s²)
    band_energy_ratio: Optional[float]          # 带内能量占宽带能量比 (band_rms / broadband_rms)^2
    orders_source: str                          # 轴承阶次来源 ("verified_catalog" | "simulation_param" | "unverified")
    targets: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    evidence_summary: str = ""                  # 非确诊证据中性描述
    missing_evidence: List[str] = field(default_factory=list)
    audit_trail: List[str] = field(default_factory=list)
    next_check: str = ""

    def to_legacy_dict(self) -> Dict[str, Any]:
        """返回与 `src/check.py` / `src/replay.py` 100% 兼容的字典结构"""
        return {
            "band_hz": self.band_hz,
            "broadband_rms_m_s2": self.broadband_rms_m_s2,
            "band_rms_m_s2": self.band_rms_m_s2,
            "targets": {
                k: {"target_hz": v["target_hz"], "local_peak_to_median_db": v["local_peak_to_median_db"]}
                for k, v in self.targets.items()
            },
        }

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def bearing_metrics(
    w: Sequence[float],
    fs: float,
    fr: float,
    band: Sequence[float],
    orders: Dict[str, float],
    *,
    return_detail: bool = False,
    direction: str = "V",
    unit: str = "m/s²",
    quality: str = "validated",
    orders_source: str = "verified_catalog",
) -> Any:
    """
    核心算子 03：轴承包络算子 (`bearing_metrics`)。

    - 当 `return_detail=False`（默认，兼容 `src/check.py` 和 `src/replay.py`）时：
      遇到解调带越界、靶频边带不足或波形异常直接抛出 `ValueError`，成功时返回
      `{"band_hz", "broadband_rms_m_s2", "band_rms_m_s2", "targets"}`。
    - 当 `return_detail=True` 时：
      返回包含完整审计链、峰值/背景窗口边界、带内能量比及非确诊证据描述的 `BearingEnvelopeResult`。
    """
    audit: List[str] = []
    missing: List[str] = []
    n_pts = len(w) if hasattr(w, "__len__") else 0

    if return_detail:
        if unit != "m/s²":
            missing.append(f"加速度波形单位必须为 'm/s²'，当前为 {unit!r}（未标定换算系数前禁止直接合并）")
            audit.append(f"量纲门控拦截：输入单位 {unit!r} != 'm/s²'")
        if quality != "validated":
            missing.append(f"加速度波形采样质量未通过 ({quality!r})")
            audit.append(f"质量门控拦截：quality={quality!r}")
        if fr is None or not np.isfinite(fr) or fr <= 0:
            missing.append("缺少来自算子01的实测机械转频 f_r")
            audit.append("转频门控拦截：无实测转频时不计算轴承特征靶频")
        if not orders or not isinstance(orders, dict):
            missing.append("缺少经核对的轴承特征阶次字典 (bearing_orders)")
            audit.append("台账门控拦截：bearing_orders 为空")
        if band is None or len(band) != 2:
            missing.append("缺少有效的带通解调频带 (demod_band)")
            audit.append("频带门控拦截：demod_band 未指定")
        if missing:
            return BearingEnvelopeResult(
                direction=direction, unit=unit, status="待补证",
                fr_hz=float(fr) if (fr is not None and np.isfinite(fr)) else None,
                fs_hz=float(fs) if (fs is not None and np.isfinite(fs)) else None,
                n_samples=n_pts, band_hz=list(band) if band else [],
                broadband_rms_m_s2=None, band_rms_m_s2=None, band_energy_ratio=None,
                orders_source=orders_source, missing_evidence=missing, audit_trail=audit,
                evidence_summary="证据不足，未执行包络解调计算。",
                next_check="补齐有明确量纲(m/s²)的加速度波形、实测转速、经核对的轴承型号阶次与解调频带。"
            )

    try:
        f, p, rms, band_rms = envelope(w, fs, band)
    except ValueError as exc:
        if not return_detail:
            raise
        audit.append(f"带通解调门控拦截：{exc}")
        missing.append(str(exc))
        return BearingEnvelopeResult(
            direction=direction, unit=unit, status="待补证",
            fr_hz=float(fr), fs_hz=float(fs), n_samples=n_pts,
            band_hz=[float(band[0]), float(band[1])],
            broadband_rms_m_s2=None, band_rms_m_s2=None, band_energy_ratio=None,
            orders_source=orders_source, missing_evidence=missing, audit_trail=audit,
            evidence_summary=f"解调失败：{exc}",
            next_check="核对加速度通道实际采样率 fs，确保解调带上限严格小于 fs/2。"
        )

    lo, hi = float(band[0]), float(band[1])
    df = float(f[1])
    result: Dict[str, Dict[str, Any]] = {}
    detailed_targets: Dict[str, Dict[str, Any]] = {}

    for name, k in orders.items():
        target = float(k) * float(fr)
        width = max(2.0 * df, 0.01 * target)
        if target <= 6.0 * width or target + 6.0 * width >= fs / 2.0 or target + width >= (hi - lo):
            msg = (
                f"靶频 {name} ({target:.1f}Hz) 超出解调带宽 (ΔB={hi-lo:.1f}Hz) "
                f"或缺少可用环形背景窗 (6*width={6*width:.1f}Hz)"
            )
            if not return_detail:
                raise ValueError("靶频缺少可用边带或背景")
            audit.append(f"靶频窗口门控拦截：{msg}")
            missing.append(msg)
            return BearingEnvelopeResult(
                direction=direction, unit=unit, status="待补证",
                fr_hz=float(fr), fs_hz=float(fs), n_samples=n_pts,
                band_hz=[lo, hi], broadband_rms_m_s2=round(rms, 4), band_rms_m_s2=round(band_rms, 4),
                band_energy_ratio=round((band_rms / (rms + 1e-12)) ** 2, 4),
                orders_source=orders_source, missing_evidence=missing, audit_trail=audit,
                evidence_summary=f"靶频 {name} 窗口校验未通过。",
                next_check="拓宽带通解调频带宽度 (f_hi - f_lo) 或加长采样时间以减小频率栅格 df。"
            )

        delta = np.abs(f - target)
        peak = float(np.max(p[delta <= width]))
        bg = float(np.median(p[(delta >= 2.0 * width) & (delta <= 6.0 * width)]))
        if peak <= 0 or bg <= 0:
            if not return_detail:
                raise ValueError("局部功率或背景不可估计")
            missing.append(f"靶频 {name} 局部功率或背景中位数为零")
            return BearingEnvelopeResult(
                direction=direction, unit=unit, status="待补证",
                fr_hz=float(fr), fs_hz=float(fs), n_samples=n_pts,
                band_hz=[lo, hi], broadband_rms_m_s2=round(rms, 4), band_rms_m_s2=round(band_rms, 4),
                band_energy_ratio=None, orders_source=orders_source,
                missing_evidence=missing, audit_trail=audit,
                next_check="检查加速度传感器信号是否断线或全零。"
            )

        db_val = round(10.0 * float(np.log10(peak / bg)), 2)
        result[name] = {"target_hz": target, "local_peak_to_median_db": db_val}
        detailed_targets[name] = {
            "order_coeff": float(k),
            "target_hz": round(target, 2),
            "peak_window_hz": [round(target - width, 2), round(target + width, 2)],
            "bg_annulus_hz": [round(target - 6.0 * width, 2), round(target + 6.0 * width, 2)],
            "local_peak_to_median_db": db_val,
            "observation_note": (
                f"检出显著包络调制峰 ({db_val:.2f} dB)，待结合现场轴承型号与复测核实"
                if db_val >= 15.0
                else f"本次未观察到清晰突出特征 ({db_val:.2f} dB)，不能单凭单次低信噪比排除部件损伤"
            ),
        }

    if not return_detail:
        return {
            "band_hz": [lo, hi],
            "broadband_rms_m_s2": rms,
            "band_rms_m_s2": band_rms,
            "targets": result,
        }

    max_name, max_item = max(detailed_targets.items(), key=lambda kv: kv[1]["local_peak_to_median_db"])
    max_db = max_item["local_peak_to_median_db"]
    ratio_e = round((band_rms / (rms + 1e-12)) ** 2, 4)

    audit.append(
        f"4阶Butterworth带通 [{lo:.0f}, {hi:.0f}] Hz + Hilbert包络完成: "
        f"宽带RMS={rms:.3f} m/s², 带内RMS={band_rms:.3f} m/s² (能量占比 {ratio_e:.1%})"
    )
    if max_db >= 15.0:
        summary_str = (
            f"在 {max_name} 靶频 ({max_item['target_hz']:.1f} Hz) 处观测到局部峰值/邻域中位数比达 {max_db:.2f} dB；"
            "无确诊分支，需核实轴承实际安装型号、共振传递路径及同工况重复性。"
        )
    else:
        summary_str = (
            f"各靶频局部峰值/背景中位数比最高为 {max_name}={max_db:.2f} dB；"
            "记录为“本次未观察到清晰特征”，不能据此排除轴承早期或均匀磨损损伤。"
        )
    audit.append(summary_str)

    return BearingEnvelopeResult(
        direction=direction,
        unit=unit,
        status="特征可复核",
        fr_hz=round(float(fr), 3),
        fs_hz=float(fs),
        n_samples=n_pts,
        band_hz=[lo, hi],
        broadband_rms_m_s2=round(rms, 4),
        band_rms_m_s2=round(band_rms, 4),
        band_energy_ratio=ratio_e,
        orders_source=orders_source,
        targets=detailed_targets,
        evidence_summary=summary_str,
        missing_evidence=missing,
        audit_trail=audit,
        next_check="核对现场轴承真实型号与几何阶次来源；在相同转速与负载下复测并对比邻近测点。",
    )
