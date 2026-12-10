"""
Operators 05 & 06: 跨测点幅值比算子 & 同工况劣化趋势算子 (Cross-Point Ratio & Degradation Trend - V3 Production Module)

两者均不依赖精确转速、轴承型号或齿轮齿数，在 L0/L1/L2 全层级均可运行：
1. 算子 05 (`point_ratio`):
   - 同工况、同方向、同量纲下比较上游（如电机端）与下游（如泵/空压机负载端）振动有效值，
     辅助定位振源靠近哪一端或是否存在局部结构共振放大；
   - 明确声明：缺少同步键相/双通道相位数据时，仅输出幅值比与振源偏向线索，不做相位/相干性结论。
2. 算子 06 (`trend`):
   - 基于 Theil-Sen 稳健非参数斜率计算同工况历史序列的日劣化率，对偶发毛刺天然免疫；
   - 支持 `return_detail=True` 返回斜率置信区间、相对增幅、尾部突变比以及中性劣化分级提示。
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Sequence
import numpy as np
from scipy import stats


@dataclass
class CrossPointRatioResult:
    """算子 05 跨测点幅值比结构化审计输出"""
    status: str                                 # "特征可复核" | "待补证"
    upstream_label: str
    downstream_label: str
    direction: str
    unit: str
    up_rms: Optional[float]
    down_rms: Optional[float]
    ratio_down_to_up: Optional[float]
    source_bias: str                            # "下游/负载端主导" | "上游/驱动端主导" | "双端均衡" | "无法判定"
    evidence_summary: str = ""
    missing_evidence: List[str] = field(default_factory=list)
    audit_trail: List[str] = field(default_factory=list)
    next_check: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def point_ratio(
    up_rms: float,
    down_rms: float,
    *,
    return_detail: bool = False,
    upstream_label: str = "电机非负载端/上游",
    downstream_label: str = "电机负载端/下游",
    direction: str = "V",
    unit: str = "mm/s",
    same_regime: bool = True,
    bias_threshold: float = 1.5,
) -> Any:
    """
    核心算子 05：跨测点幅值比 (`point_ratio`)。
    - `return_detail=False`：与旧版 100% 兼容，返回 `float(down_rms / up_rms)`。
    - `return_detail=True`：执行同工况门控，返回振源偏向定位审计对象。
    """
    if not return_detail:
        if not np.isfinite([up_rms, down_rms]).all() or up_rms <= 0 or down_rms < 0:
            raise ValueError("参考测点幅值无效")
        return float(down_rms / up_rms)

    missing: List[str] = []
    audit: List[str] = []
    if not same_regime:
        missing.append("双测点未确认处于同一工况（加载/转速不一致），禁止直接做跨测点幅值对比")
    if up_rms is None or down_rms is None or not np.isfinite([up_rms, down_rms]).all() or up_rms <= 0 or down_rms < 0:
        missing.append("参考测点幅值无效（要求 up_rms > 0 且 down_rms >= 0）")

    if missing:
        return CrossPointRatioResult(
            status="待补证",
            upstream_label=upstream_label,
            downstream_label=downstream_label,
            direction=direction,
            unit=unit,
            up_rms=up_rms if (up_rms is not None and np.isfinite(up_rms)) else None,
            down_rms=down_rms if (down_rms is not None and np.isfinite(down_rms)) else None,
            ratio_down_to_up=None,
            source_bias="无法判定",
            evidence_summary="跨测点对比门控未通过，未输出振源偏向结论。",
            missing_evidence=missing,
            audit_trail=["同工况或数值有效性门控拦截"],
            next_check="选取同一 10 分钟快照批次或同负载稳态窗口下的双测点同方向数据重试",
        )

    ratio = float(down_rms / up_rms)
    if ratio >= bias_threshold:
        bias = "下游/负载端主导"
        summary = (
            f"同方向 ({direction}) 跨测点幅值比 {downstream_label}/{upstream_label} = {ratio:.2f}"
            f"（{down_rms:.3f} vs {up_rms:.3f} {unit}），振源能量明显集中于【{downstream_label}】侧。"
            "注：无同步相位数据时仅作幅值传播定位参考。"
        )
        next_check = f"优先排查 {downstream_label} 轴承、联轴器或局部底座支撑刚度"
    elif ratio <= 1.0 / bias_threshold:
        bias = "上游/驱动端主导"
        summary = (
            f"同方向 ({direction}) 跨测点幅值比 {downstream_label}/{upstream_label} = {ratio:.2f}"
            f"（{down_rms:.3f} vs {up_rms:.3f} {unit}），振源能量明显集中于【{upstream_label}】侧。"
        )
        next_check = f"优先排查 {upstream_label} 电机端轴承、转子或电磁/风叶激励"
    else:
        bias = "双端均衡"
        summary = (
            f"同方向 ({direction}) 跨测点幅值比 = {ratio:.2f}（{down_rms:.3f} vs {up_rms:.3f} {unit}），"
            "上下游幅值处于同一量级，可能为整体机座耦合振动、转子不平衡或轴系整体不对中。"
        )
        next_check = "结合轴向 A/V 比例与 8K 速度谱进一步区分不平衡与轴系不对中"

    audit.append(f"同工况同向比值计算完成：down/up = {ratio:.3f}（偏置门限 {bias_threshold}）。")
    return CrossPointRatioResult(
        status="特征可复核",
        upstream_label=upstream_label,
        downstream_label=downstream_label,
        direction=direction,
        unit=unit,
        up_rms=round(float(up_rms), 4),
        down_rms=round(float(down_rms), 4),
        ratio_down_to_up=round(ratio, 4),
        source_bias=bias,
        evidence_summary=summary,
        missing_evidence=[],
        audit_trail=audit,
        next_check=next_check,
    )


@dataclass
class DegradationTrendResult:
    """算子 06 同工况劣化趋势结构化审计输出"""
    status: str                                 # "特征可复核" | "待补证"
    metric_name: str
    unit: str
    n_points: int
    span_days: Optional[float]
    theil_sen_slope_per_day: Optional[float]
    slope_ci_low: Optional[float]
    slope_ci_high: Optional[float]
    baseline_median: Optional[float]
    recent_median: Optional[float]
    step_change_ratio: Optional[float]          # 近期中位 / 基线中位
    trend_grade: str                            # "显著劣化上升" | "缓慢抬升" | "平稳" | "下降/改善" | "无法判定"
    evidence_summary: str = ""
    missing_evidence: List[str] = field(default_factory=list)
    audit_trail: List[str] = field(default_factory=list)
    next_check: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def trend(
    days: Sequence[float],
    values: Sequence[float],
    *,
    return_detail: bool = False,
    metric_name: str = "速度 RMS",
    unit: str = "mm/s",
    same_regime: bool = True,
    rise_slope_warn: float = 0.05,
    step_ratio_warn: float = 1.35,
) -> Any:
    """
    核心算子 06：同工况 Theil-Sen 稳健劣化趋势 (`trend`)。
    - `return_detail=False`：与旧版 100% 兼容，返回 `float(slope)`。
    - `return_detail=True`：返回 Theil-Sen 斜率、置信区间、首尾突变比与中性劣化分级。
    """
    x = np.asarray(days, dtype=float)
    y = np.asarray(values, dtype=float)

    if not return_detail:
        if len(x) != len(y) or len(x) < 3 or not np.isfinite([x, y]).all() or not np.all(np.diff(x) > 0):
            raise ValueError("至少三个时间有序的同工况有效点")
        return float(stats.theilslopes(y, x).slope)

    missing: List[str] = []
    if not same_regime:
        missing.append("历史点未经过同工况（稳态加载/卸载）对齐，禁止跨工况计算劣化斜率")
    if len(x) != len(y) or len(x) < 3 or not np.isfinite(x).all() or not np.isfinite(y).all() or not np.all(np.diff(x) > 0):
        missing.append("至少需要 3 个时间严格递增且数值有限的同工况有效点")

    if missing:
        return DegradationTrendResult(
            status="待补证",
            metric_name=metric_name,
            unit=unit,
            n_points=len(x),
            span_days=None,
            theil_sen_slope_per_day=None,
            slope_ci_low=None,
            slope_ci_high=None,
            baseline_median=None,
            recent_median=None,
            step_change_ratio=None,
            trend_grade="无法判定",
            evidence_summary="同工况劣化趋势校验未通过。",
            missing_evidence=missing,
            audit_trail=["趋势门控拦截"],
            next_check="先通过 Layer 1 哨兵剔除停机与冷机爬坡点并完成加载/卸载分层后再计算趋势",
        )

    res = stats.theilslopes(y, x, alpha=0.95)
    slope = float(res.slope)
    ci_lo = float(res.low_slope) if np.isfinite(res.low_slope) else slope
    ci_hi = float(res.high_slope) if np.isfinite(res.high_slope) else slope
    span = float(x[-1] - x[0])

    k_seg = max(1, len(y) // 3)
    base_med = float(np.median(y[:k_seg]))
    rec_med = float(np.median(y[-k_seg:]))
    step_ratio = float(rec_med / max(base_med, 1e-9))

    if (slope >= rise_slope_warn and ci_lo > 0) or step_ratio >= step_ratio_warn:
        grade = "显著劣化上升"
        next_check = "触发二层波形精诊并缩短点检周期，核查机械磨损或润滑状态"
    elif slope > 0 and ci_lo > 0:
        grade = "缓慢抬升"
        next_check = "保持 10 分钟温振哨兵持续跟踪，对比下周同工况基线"
    elif slope < -rise_slope_warn and ci_hi < 0:
        grade = "下降/改善"
        next_check = "核实是否发生了检修操作或运行负载下调（避免将降负载误判为维修有效）"
    else:
        grade = "平稳"
        next_check = "维持常规 10 分钟快照巡检"

    summary = (
        f"共 {len(x)} 个同工况有效点（跨度 {span:.2f} 天），{metric_name} Theil-Sen 稳健斜率 = "
        f"{slope:+.4f} {unit}/天（95% CI [{ci_lo:+.4f}, {ci_hi:+.4f}]），"
        f"近期中位/基线中位 = {rec_med:.3f}/{base_med:.3f}（比值 {step_ratio:.2f}x），趋势判定：{grade}。"
    )

    return DegradationTrendResult(
        status="特征可复核",
        metric_name=metric_name,
        unit=unit,
        n_points=len(x),
        span_days=round(span, 3),
        theil_sen_slope_per_day=round(slope, 5),
        slope_ci_low=round(ci_lo, 5),
        slope_ci_high=round(ci_hi, 5),
        baseline_median=round(base_med, 4),
        recent_median=round(rec_med, 4),
        step_change_ratio=round(step_ratio, 3),
        trend_grade=grade,
        evidence_summary=summary,
        missing_evidence=[],
        audit_trail=[f"Theil-Sen 稳健拟合完成（N={len(x)}, span={span:.2f}d）。"],
        next_check=next_check,
    )
