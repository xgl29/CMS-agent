"""
Layer 1 Sentinel: 10分钟离散快照温振三轴哨兵算子 (Discrete 10-Min Thermal-Vibration 3-Axis Sentinel - V3.3 Production Module)

严格按现场传感器“每 10 分钟定时唤醒回传一组瞬时快照标量（两点之间为采样盲区，非连续采集）”机制设计：
1. 离散快照质量与同批次对齐门控：
   - 校验时间戳单调递增，显式标记超过 `max_gap_min`（默认 25 分钟）的通信断层/掉线区间。
   - 校验同一次唤醒上报的 V/H/A 三轴与温度时间戳偏差 `axis_sync_skew_sec <= axis_sync_tolerance_sec`，严禁跨批次混算方向比与温振耦合。
2. 无 PLC 遥测时的离散多点工况状态机（V3.3 增强版）：
   - `off_ambient`（停机环境温基线）：连续低振且温度收敛于环境低温基线（`<= T_low_ref + 3.0°C`），用于标定环境温度基准 `T_env`。
   - `off_heat_soak`（停机余热反扑态）[v3.3 新增]：刚停机后风扇停转、定子/主机余热外传导致温度短暂反扑或维持高温平台（如 2#低压停机后由 64.4°C 反扑至 71.0°C），严禁混入 `off_ambient`。
   - `off_cooling`（停机自然冷却）：停机后温度向环境温持续回落阶段。
   - `cold_start_ramp`（冷机启机热爬坡瞬态）[v3.3 修正]：严格锁定在开机后的首个连续升温爬坡段；一旦进入热平衡稳态（`running_steady`），后续因螺杆机加/卸载切换引起的局部温波（4~6°C）不再误退回 `cold_start_ramp`。
   - `running_steady`（热平衡稳态运行）：用于统计分层基线、三轴方向比与温振耦合判定。
3. [v3.3 新增]：
   - 冷机热爬坡期温-振相关系数 `ramp_temp_hf_corr`（如 r = -0.94 证实冷态高频尖峰随温升单调收敛）；
   - 三轴倾角（`inc_v / inc_h / inc_a`）姿态监测（区分传感器松动脱落 `>=0.5°` 与热膨胀微位移 `0.01°~0.1°`）；
   - CMS 标准温振趋势 Excel 原生加载器 `load_cms_trend_excel`；
   - 32K 波形与 10 分钟快照自动时空对齐函数 `match_waveform_to_snapshot`。
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
import numpy as np
import pandas as pd
from scipy import stats

from core.trend_windows import intermittent_facts, qualify_steady_temperatures, standby_valleys
from engine_versions import VISUAL_ENGINES


@dataclass
class SnapshotPoint:
    """单次 10 分钟离散唤醒上报的温振三轴+倾角标量快照"""
    timestamp: str
    vel_v: Optional[float] = None          # 垂直向速度 RMS (mm/s)
    vel_h: Optional[float] = None          # 水平向速度 RMS (mm/s)
    vel_a: Optional[float] = None          # 轴向速度 RMS (mm/s)
    hf_acc_v: Optional[float] = None       # 垂直向高频加速度 RMS (m/s²)
    hf_acc_h: Optional[float] = None       # 水平向高频加速度 RMS (m/s²)
    hf_acc_a: Optional[float] = None       # 轴向高频加速度 RMS (m/s²)
    disp_v: Optional[float] = None         # 垂直向位移 (μm，可选)
    disp_h: Optional[float] = None         # 水平向位移 (μm，可选)
    disp_a: Optional[float] = None         # 轴向位移 (μm，可选)
    temp_c: Optional[float] = None         # 设备表面/轴承座温度 (°C)
    inc_v: Optional[float] = None          # 垂直向倾角 (°，v3.3 新增)
    inc_h: Optional[float] = None          # 水平向倾角 (°，v3.3 新增)
    inc_a: Optional[float] = None          # 轴向倾角 (°，v3.3 新增)
    axis_sync_skew_sec: float = 0.0        # 同批次三轴与温度采集时间差 (s)


@dataclass
class SentinelConfig:
    """10 分钟离散快照哨兵可标定工程参数"""
    expected_interval_min: float = 10.0
    max_gap_min: float = 25.0              # 超过 25 分钟视为通信缺口
    axis_sync_tolerance_sec: float = 30.0  # 同批次三轴/温度最大允许偏差
    min_confirm_points: int = 3            # 连续 >=3 点 (约30分钟) 防抖确认
    off_vel_threshold: float = 0.25        # 停机底噪速度上限 (mm/s)
    off_hf_acc_threshold: float = 1.5      # 停机底噪高频加速度上限 (m/s²)
    thermal_ramp_window_pts: int = 6       # 热平衡判稳窗口 (6点 ≈ 60分钟)
    thermal_ramp_delta_c: float = 4.0      # 60分钟累计温升/温降 >4°C 视为热过渡态
    vel_alert_mm_s: float = 4.5            # 稳态速度筛查关注阈值 (ISO 10816/20816 B/C边界参考)
    hf_acc_alert_m_s2: float = 12.0        # 稳态高频加速度关注阈值 (m/s²)
    net_temp_rise_warn_c: float = 45.0     # 净温升 ΔT 关注阈值 (°C)
    temp_abs_warn_c: float = 75.0          # 绝对温度关注阈值 (°C)
    temp_slope_warn_c_per_day: float = 2.0 # 稳态温度日爬坡关注斜率 (°C/day)
    axial_ratio_warn: float = 0.65         # A / max(V, H) 轴向异常主导阈值
    radial_anisotropy_warn: float = 2.0    # V/H 或 H/V 严重各向异性阈值
    inclination_looseness_deg: float = 0.50 # 传感器松动/脱落倾角突变告警阈值 (°)
    inclination_thermal_shift_deg: float = 0.005 # 热膨胀微倾角阶跃识别下限 (°)


@dataclass
class SnapshotSentinelResult:
    """Layer 1 温振三轴哨兵结构化审计输出"""
    asset_id: str
    point_name: str
    total_snapshots: int
    valid_snapshots: int
    data_gap_count: int
    sync_rejected_count: int
    ambient_temp_c: Optional[float]
    state_counts: Dict[str, int]
    point_states: List[str]
    steady_summary: Dict[str, Any]
    triaxial_diagnosis: Dict[str, Any]
    thermal_vib_quadrant: str              # "NORMAL" | "Q1_THERMAL_HF_COUPLED" | "Q2_HF_THERMAL_STABLE" | "Q3_VEL_THERMAL_STABLE" | "Q4_THERMAL_ONLY" | "INSUFFICIENT_DATA"
    quadrant_label_zh: str
    trigger_layer2: bool
    recommended_layer2_ops: List[str]
    evidence_level: str                    # "L0/L1 筛查级（10分钟离散快照）"
    summary_text: str
    next_checks: List[str]
    audit_trail: List[str] = field(default_factory=list)
    inclination_diagnosis: Dict[str, Any] = field(default_factory=dict)
    intermittent: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _parse_ts(ts: str) -> float:
    """将 ISO 或 'YYYY-MM-DD HH:MM:SS' 时间戳解析为 epoch 秒"""
    s = str(ts).strip().replace("Z", "+00:00").replace("/", "-")
    return datetime.fromisoformat(s).timestamp()


def _max_valid(vals: Sequence[Optional[float]]) -> Optional[float]:
    arr = [float(v) for v in vals if v is not None and np.isfinite(v)]
    return max(arr) if arr else None


def load_cms_trend_excel(
    xlsx_path: Union[str, Path],
    sheet_name: Optional[str] = None,
) -> Tuple[List[SnapshotPoint], Dict[str, str]]:
    """
    [v3.3.3 增强] 原生解析 CMS 导出的温振趋势 Excel 表。
    自动扫描全部工作表定位含“时间戳/采集时间”的时序数据表，兼容“速度-V / 振动速度-垂直V / Speed-V”等多种表头格式。
    返回: (snapshots_list, metadata_dict)
    """
    import re as _re

    p = Path(xlsx_path)
    xl = pd.ExcelFile(p)
    cand_sheets = [sheet_name] if sheet_name else list(xl.sheet_names)

    target_sheet = cand_sheets[0]
    header_row_idx = 0
    meta: Dict[str, str] = {"asset_id": "UNKNOWN", "point_name": "", "source_file": p.name}
    found_ts_header = False

    for sh in cand_sheets:
        raw_df = xl.parse(sh, header=None)
        for r_idx in range(min(12, len(raw_df))):
            row_vals = [str(v).strip() for v in raw_df.iloc[r_idx].tolist() if pd.notna(v)]
            joined = " ".join(row_vals)
            # 从标题/元信息行提取设备编码与测点
            if any(k in joined for k in ("测点编号：", "测点位置：", "设备编号：", "设备编码：")):
                for part in joined.replace("｜", "|").split("|"):
                    part = part.strip()
                    for pfx in ("测点编号：", "设备编号：", "设备编码："):
                        if part.startswith(pfx):
                            meta["asset_id"] = part.replace(pfx, "").strip()
                    if part.startswith("测点位置："):
                        meta["point_name"] = part.replace("测点位置：", "").strip()
            if meta["asset_id"] == "UNKNOWN":
                m_id = _re.search(r"([A-Z]{2}\d{6,})", joined)
                if m_id:
                    meta["asset_id"] = m_id.group(1)
            if not meta["point_name"]:
                m_pt = _re.search(r"(电机自由端|电机负载端|电机非负载端|泵端|叶轮端|压缩机输入端)", joined)
                if m_pt:
                    meta["point_name"] = m_pt.group(1)

            if any(
                v in ("时间戳", "采集时间", "采样时间")
                or v.startswith("时间戳")
                or v.startswith("采集时间")
                for v in row_vals
            ):
                target_sheet = sh
                header_row_idx = r_idx
                found_ts_header = True
                break
        if found_ts_header:
            break

    df = xl.parse(target_sheet, header=header_row_idx)

    def _axis_of(c_clean: str) -> Optional[str]:
        if any(tok in c_clean for tok in ("-V", "垂直V", "V(", "V（")):
            return "v"
        if any(tok in c_clean for tok in ("-H", "水平H", "H(", "H（")):
            return "h"
        if any(tok in c_clean for tok in ("-A", "轴向A", "A(", "A（")):
            return "a"
        return None

    col_map: Dict[str, str] = {}
    for col in df.columns:
        c_clean = str(col).replace("\n", "").replace(" ", "").strip()
        if any(k in c_clean for k in ("时间戳", "采集时间", "采样时间")):
            col_map["ts"] = col
        elif "ts" not in col_map and "时间" in c_clean and not any(k in c_clean for k in ("上报", "接收")):
            col_map["ts"] = col
        elif "测点编号" in c_clean or "设备编号" in c_clean:
            col_map["point_id"] = col
        elif "温度" in c_clean or "Temperature" in c_clean:
            col_map["temp_c"] = col
            if not meta["point_name"]:
                prefix = c_clean.split("温度")[0].replace("设备", "").strip()
                if prefix:
                    meta["point_name"] = prefix
        elif "高频加速度" in c_clean or "Acceleration" in c_clean or "HFAccel" in c_clean:
            ax = _axis_of(c_clean)
            if ax:
                col_map[f"hf_acc_{ax}"] = col
        elif "速度" in c_clean or "Speed" in c_clean:
            ax = _axis_of(c_clean)
            if ax:
                col_map[f"vel_{ax}"] = col
        elif "倾角" in c_clean or "Inclination" in c_clean:
            ax = _axis_of(c_clean)
            if ax:
                col_map[f"inc_{ax}"] = col

    if not meta["point_name"]:
        meta["point_name"] = "监测测点"

    def _flt(row: pd.Series, key: str) -> Optional[float]:
        if key not in col_map:
            return None
        val = row[col_map[key]]
        if pd.isna(val):
            return None
        try:
            return float(val)
        except (ValueError, TypeError):
            return None

    snapshots: List[SnapshotPoint] = []
    for _, row in df.iterrows():
        if "ts" not in col_map or pd.isna(row[col_map["ts"]]):
            continue
        ts_str = str(row[col_map["ts"]]).strip()
        if not ts_str or ts_str in ("时间戳", "采集时间"):
            continue
        try:
            _parse_ts(ts_str)
        except Exception:
            continue
        if meta["asset_id"] == "UNKNOWN" and "point_id" in col_map and pd.notna(row[col_map["point_id"]]):
            meta["asset_id"] = str(row[col_map["point_id"]]).strip()
        snapshots.append(SnapshotPoint(
            timestamp=ts_str,
            vel_v=_flt(row, "vel_v"),
            vel_h=_flt(row, "vel_h"),
            vel_a=_flt(row, "vel_a"),
            hf_acc_v=_flt(row, "hf_acc_v"),
            hf_acc_h=_flt(row, "hf_acc_h"),
            hf_acc_a=_flt(row, "hf_acc_a"),
            temp_c=_flt(row, "temp_c"),
            inc_v=_flt(row, "inc_v"),
            inc_h=_flt(row, "inc_h"),
            inc_a=_flt(row, "inc_a"),
        ))
    snapshots.sort(key=lambda point: _parse_ts(point.timestamp))
    return snapshots, meta


def match_waveform_to_snapshot(
    snapshots: Sequence[SnapshotPoint],
    sentinel_result: SnapshotSentinelResult,
    axis_vel_rms: Dict[str, float],
    axis_acc_rms: Dict[str, float],
    *,
    waveform_timestamp: Optional[str] = None,
    allowed_time_tolerance_min: float = 15.0,
    expected_trend_interval_min: float = 10.0,
    require_clock: bool = False,
) -> Dict[str, Any]:
    """
    [v3.6 升级] 优先按可信采集时间戳 + 工况匹配 32K 波形与 10 分钟趋势快照；
    缺可信时间戳时退回数值相似度辅助匹配并显式标注不确定性（数值偏差不代表时钟同步精度）。
    自动检测跨启停/多候选冲突并输出允许容差、时间差与匹配方式。
    """
    if not snapshots:
        return {"matched": False, "match_method": "unmatched", "reason": "无快照序列可供对齐"}

    parsed = sorted([(_parse_ts(p.timestamp), p) for p in snapshots], key=lambda item: item[0])
    ts_arr = [t for t, _ in parsed]
    pts = [p for _, p in parsed]
    states = sentinel_result.point_states if len(sentinel_result.point_states) == len(pts) else ["unknown"] * len(pts)

    def _val_err(p: SnapshotPoint) -> float:
        errs: List[float] = []
        for ax, p_vel, p_acc in [
            ("V", p.vel_v, p.hf_acc_v),
            ("H", p.vel_h, p.hf_acc_h),
            ("A", p.vel_a, p.hf_acc_a),
        ]:
            if ax in axis_vel_rms and p_vel is not None and np.isfinite(p_vel):
                errs.append(abs(axis_vel_rms[ax] - float(p_vel)) / max(float(p_vel), 0.1))
            if not require_clock and ax in axis_acc_rms and p_acc is not None and np.isfinite(p_acc):
                errs.append(abs(axis_acc_rms[ax] - float(p_acc)) / max(float(p_acc), 0.5))
        return float(np.mean(errs)) if errs else float("inf")

    best_idx = -1
    best_score = float("inf")
    match_method = "unmatched"
    time_diff_sec: Optional[float] = None
    uncertainty_notes: List[str] = []
    cross_regime_conflict = False

    # 1. 优先按可信时间戳对齐
    if waveform_timestamp:
        try:
            wf_ts_sec = _parse_ts(waveform_timestamp)
            diffs = [abs(t - wf_ts_sec) for t in ts_arr]
            min_i = int(np.argmin(diffs))
            min_dt = float(diffs[min_i])
            time_diff_sec = round(min_dt, 1)
            if min_dt <= allowed_time_tolerance_min * 60.0:
                best_idx = min_i
                best_score = _val_err(pts[min_i])
                match_method = "timestamp_exact" if min_dt <= 60.0 else "timestamp_window"
                # 检查邻近点是否存在跨启停/工况切换
                nbr_states = {states[j] for j in range(max(0, min_i - 1), min(len(pts), min_i + 2))}
                has_off = any(s.startswith("off") for s in nbr_states)
                has_run = any(s in ("running_steady", "cold_start_ramp") for s in nbr_states)
                if has_off and has_run:
                    cross_regime_conflict = True
                    uncertainty_notes.append("波形采集时刻邻近启停切换窗口，存在跨工况冲突风险。")
                # 检查波形速度是否与配对快照明显背离（如停机态却有高振波形）
                max_wf_vel = max(axis_vel_rms.values()) if axis_vel_rms else 0.0
                if states[min_i].startswith("off") and max_wf_vel >= 0.8:
                    cross_regime_conflict = True
                    uncertainty_notes.append(f"配对趋势快照为停机态({states[min_i]})，但波形速度达 {max_wf_vel:.2f} mm/s，工况冲突。")
            else:
                return {
                    "matched": False,
                    "match_method": "timestamp_out_of_tolerance",
                    "waveform_timestamp": waveform_timestamp,
                    "nearest_snapshot_timestamp": pts[min_i].timestamp,
                    "time_diff_sec": time_diff_sec,
                    "allowed_tolerance_min": allowed_time_tolerance_min,
                    "cross_regime_conflict": False,
                    "reason": f"波形采集时刻 {waveform_timestamp} 与最近趋势快照 {pts[min_i].timestamp} 相差 {min_dt/60.0:.1f} 分钟，超出允许容差 {allowed_time_tolerance_min:.0f} 分钟。",
                }
        except Exception:
            uncertainty_notes.append("波形时间戳格式无法解析，退回数值相似度辅助匹配。")

    # 2. 缺可信时间戳时，退回数值相似度辅助匹配并标注不确定性
    if best_idx < 0:
        cand_scores: List[Tuple[float, int]] = []
        for idx, p in enumerate(pts):
            sc = _val_err(p)
            if np.isfinite(sc):
                cand_scores.append((sc, idx))
        if not cand_scores:
            return {"matched": False, "match_method": "unmatched", "reason": "未找到有效匹配点"}
        cand_scores.sort(key=lambda x: x[0])
        best_score, best_idx = cand_scores[0]
        match_method = "value_similarity_fallback"
        uncertainty_notes.append(
            f"未提供可信波形采集时钟，当前仅按数值相似度辅助匹配（平均相对偏差 {best_score*100:.2f}% 不代表时钟同步精度）。"
        )
        if require_clock:
            candidates = [{"timestamp":pts[i].timestamp,"snapshot_index":i,"state":states[i],
                           "velocity_deviation_pct":round(100*sc,2)} for sc,i in cand_scores[:3]]
            times = "、".join(f"{r['timestamp']}（{r['velocity_deviation_pct']:.2f}%）" for r in candidates)
            note = f"波形缺可信绝对时钟。按同轴速度相似度得到候选快照：{times}。候选未作为采集时刻或工况归属。"
            return {"matched":False, "match_method":"value_similarity_candidates", "timestamp":None,
                    "waveform_timestamp":None,"candidates":candidates,"reason":note,"alignment_note":note,
                    "allowed_tolerance_min":allowed_time_tolerance_min,"cross_regime_conflict":False,
                    "uncertainty_notes":[note]}
        # 检查是否存在多个相近候选
        close_cands = [i for sc, i in cand_scores[1:6] if (sc - best_score) <= 0.02]
        if close_cands:
            uncertainty_notes.append(f"趋势中存在 {len(close_cands)+1} 个数值相近的候选时刻，匹配存在时段不确定性。")

    mp = pts[best_idx]
    m_state = states[best_idx]
    state_zh_map = {
        "cold_start_ramp": "冷机启机热爬坡瞬态",
        "running_steady": "热平衡稳态运行",
        "running_unverified": "运行证据待补",
        "standby_valley": "低速停机或待机谷值",
        "thermal_transition": "温度过渡",
        "off_ambient": "停机冷态基线",
        "off_heat_soak": "停机余热反扑态",
        "off_cooling": "停机自然冷却态",
        "unknown": "过渡/未定态",
    }
    steady_axial = sentinel_result.triaxial_diagnosis.get("axial_to_radial_ratio")
    ramp_corr = sentinel_result.steady_summary.get("ramp_temp_hf_corr")

    if match_method.startswith("timestamp"):
        align_prefix = (
            f"32K 波形按采集时间对齐至快照 #{best_idx} [{mp.timestamp}]"
            f"（时间差 {time_diff_sec:.0f}s，允许容差 {allowed_time_tolerance_min:.0f}min，工况：{state_zh_map.get(m_state, m_state)}，机温={mp.temp_c}°C）。"
        )
    else:
        align_prefix = (
            f"32K 波形按数值相似度辅助匹配至快照 #{best_idx} [{mp.timestamp}]"
            f"（工况：{state_zh_map.get(m_state, m_state)}，机温={mp.temp_c}°C，指标平均偏差 {best_score*100:.2f}%，仅作辅助匹配不代表时钟精度）。"
        )

    return {
        "matched": True,
        "match_method": match_method,
        "waveform_timestamp": waveform_timestamp,
        "snapshot_index": best_idx,
        "timestamp": mp.timestamp,
        "time_diff_sec": time_diff_sec,
        "trend_interval_min": expected_trend_interval_min,
        "allowed_tolerance_min": allowed_time_tolerance_min,
        "cross_regime_conflict": cross_regime_conflict,
        "uncertainty_notes": uncertainty_notes,
        "point_state": m_state,
        "point_state_zh": state_zh_map.get(m_state, m_state),
        "temp_c": mp.temp_c,
        "snapshot_vel_mm_s": {"V": mp.vel_v, "H": mp.vel_h, "A": mp.vel_a},
        "snapshot_hf_acc_m_s2": {"V": mp.hf_acc_v, "H": mp.hf_acc_h, "A": mp.hf_acc_a},
        "waveform_vel_mm_s": {k: round(v, 4) for k, v in axis_vel_rms.items()},
        "waveform_acc_m_s2": {k: round(v, 4) for k, v in axis_acc_rms.items()},
        "mean_relative_diff_pct": round(best_score * 100.0, 2) if np.isfinite(best_score) else None,
        "captured_during_cold_ramp": m_state == "cold_start_ramp",
        "ramp_temp_hf_corr": ramp_corr,
        "steady_axial_to_radial_ratio": steady_axial,
        "steady_dominant_axis": sentinel_result.triaxial_diagnosis.get("dominant_axis"),
        "alignment_note": (
            align_prefix
            + (
                f"注意：该波形抓拍于冷机启机热爬坡峰值期，随升温高频加速度显著回落（温-振相关系数 r={ramp_corr:.3f}）；"
                if (m_state == "cold_start_ramp" and ramp_corr is not None) else ""
            )
            + (
                f"热平衡稳态期轴向速度比升至 A/max(V,H)={steady_axial:.3f}（主轴转为 {sentinel_result.triaxial_diagnosis.get('dominant_axis')}）。"
                if (steady_axial is not None and steady_axial >= 0.65) else ""
            )
        ),
    }


def evaluate_discrete_snapshots(
    snapshots: Sequence[SnapshotPoint],
    *,
    asset_id: str = "UNKNOWN",
    point_name: str = "电机负载端",
    config: Optional[SentinelConfig] = None,
    engine_version: Optional[str] = None,
) -> SnapshotSentinelResult:
    """
    执行第一层 10 分钟离散快照温振三轴哨兵分析（V3.3 增强版）。
    严禁输出故障百分比；所有状态切换与异常触发均执行多点防抖。
    """
    cfg = config or SentinelConfig()
    current = engine_version in VISUAL_ENGINES
    audit: List[str] = []

    if not snapshots:
        return SnapshotSentinelResult(
            asset_id=asset_id,
            point_name=point_name,
            total_snapshots=0,
            valid_snapshots=0,
            data_gap_count=0,
            sync_rejected_count=0,
            ambient_temp_c=None,
            state_counts={},
            point_states=[],
            steady_summary={},
            triaxial_diagnosis={},
            thermal_vib_quadrant="INSUFFICIENT_DATA",
            quadrant_label_zh="数据不足（无有效快照）",
            trigger_layer2=False,
            recommended_layer2_ops=[],
            evidence_level="L0/L1 筛查级（10分钟离散快照）",
            summary_text="未收到有效 10 分钟离散快照，无法执行哨兵筛查。",
            next_checks=["核查 CMS 10 分钟温振数据导出或接口推送状态"],
            audit_trail=["输入快照列表为空"],
            inclination_diagnosis={},
        )

    # 1. 按时间排序并检查通信断层、批次对齐
    parsed = sorted(
        [(_parse_ts(p.timestamp), p) for p in snapshots],
        key=lambda item: item[0],
    )
    times_sec = np.array([t for t, _ in parsed], dtype=float)
    pts = [p for _, p in parsed]
    n = len(pts)

    gap_flags = np.zeros(n, dtype=bool)
    for i in range(1, n):
        dt_min = (times_sec[i] - times_sec[i - 1]) / 60.0
        if dt_min > cfg.max_gap_min:
            gap_flags[i] = True
    gap_count = int(np.sum(gap_flags))
    if gap_count > 0:
        audit.append(f"检测到 {gap_count} 处超过 {cfg.max_gap_min:.0f} 分钟的通信/采集断层，断层后重新计数防抖窗口。")

    sync_rejected = 0
    vel_max = np.full(n, np.nan)
    hf_max = np.full(n, np.nan)
    temps = np.full(n, np.nan)
    valid_mask = np.zeros(n, dtype=bool)

    for i, p in enumerate(pts):
        if abs(p.axis_sync_skew_sec) > cfg.axis_sync_tolerance_sec:
            sync_rejected += 1
            continue
        vmax = _max_valid([p.vel_v, p.vel_h, p.vel_a])
        hmax = _max_valid([p.hf_acc_v, p.hf_acc_h, p.hf_acc_a])
        if vmax is None and hmax is None:
            continue
        valid_mask[i] = True
        if vmax is not None:
            vel_max[i] = vmax
        if hmax is not None:
            hf_max[i] = hmax
        if p.temp_c is not None and np.isfinite(p.temp_c):
            temps[i] = float(p.temp_c)

    valid_count = int(np.sum(valid_mask))
    if sync_rejected > 0:
        audit.append(f"拦截 {sync_rejected} 条三轴/温度时间戳偏差超过 {cfg.axis_sync_tolerance_sec:.0f}s 的异步快照。")

    # 2. 离散多点工况状态机（V3.3.2 P0：高频加速度 + 速度双特征联合判别，抗多泵房邻机串振误判）
    valid_hf = hf_max[valid_mask & np.isfinite(hf_max)]
    bimodal_hf_standby = False
    hf_standby_cap = 0.8
    if len(valid_hf) >= 10:
        hf_p10 = float(np.percentile(valid_hf, 10))
        hf_p90 = float(np.percentile(valid_hf, 90))
        if hf_p90 >= 2.5 and hf_p10 <= 0.65 and (hf_p90 / max(hf_p10, 0.05)) >= 4.0:
            bimodal_hf_standby = True
            hf_standby_cap = min(0.85, max(0.50, 0.20 * hf_p90))

    raw_low = np.zeros(n, dtype=bool)
    cross_vib_standby_cnt = 0
    for i in range(n):
        if not valid_mask[i]:
            continue
        v_low = (not np.isfinite(vel_max[i])) or (vel_max[i] <= cfg.off_vel_threshold)
        h_low = (not np.isfinite(hf_max[i])) or (hf_max[i] <= cfg.off_hf_acc_threshold)
        if v_low and h_low:
            raw_low[i] = True
        elif (
            bimodal_hf_standby
            and np.isfinite(hf_max[i])
            and hf_max[i] <= hf_standby_cap
            and ((not np.isfinite(vel_max[i])) or vel_max[i] <= 1.2)
        ):
            raw_low[i] = True
            cross_vib_standby_cnt += 1
    if cross_vib_standby_cnt > 0:
        audit.append(
            f"[P0双特征停机判别] 检测到高频加速度双峰分布，将 {cross_vib_standby_cnt} 条高频 <= {hf_standby_cap:.2f} m/s² "
            "的低频串振快照准确归类为停机待命，避免邻机地面串振污染稳态评估。"
        )

    if current:
        valleys, standby_gate = standby_valleys(vel_max, valid_mask)
        raw_low |= valleys
    # 预估停机冷态参考温度下限 t_low_ref（用于防止停机余热反扑和冷却段混入 off_ambient）
    low_vib_temps = temps[valid_mask & raw_low & np.isfinite(temps)]
    t_low_ref = float(np.percentile(low_vib_temps, 20)) if len(low_vib_temps) > 0 else None

    states: List[str] = ["unknown"] * n
    i = 0
    while i < n:
        if not valid_mask[i]:
            states[i] = "data_gap"
            i += 1
            continue
        if raw_low[i]:
            j = i
            while j < n and valid_mask[j] and raw_low[j] and (j == i or not gap_flags[j]):
                j += 1
            seg_len = j - i
            if seg_len >= cfg.min_confirm_points:
                followed_running = (i > 0) and valid_mask[i - 1] and (not raw_low[i - 1])
                pre_stop_temp = float(temps[i - 1]) if (followed_running and np.isfinite(temps[i - 1])) else None
                for k in range(i, j):
                    w_start = max(i, k - cfg.thermal_ramp_window_pts + 1)
                    seg_t = temps[w_start : k + 1]
                    seg_t = seg_t[np.isfinite(seg_t)]
                    tk = float(temps[k]) if np.isfinite(temps[k]) else None
                    dt_back = (seg_t[-1] - seg_t[0]) if len(seg_t) >= 2 else 0.0

                    # [v3.3 新增] 判定刚停机后的“余热反扑态 (off_heat_soak)”
                    is_heat_soak = False
                    if followed_running and tk is not None:
                        if pre_stop_temp is not None and tk >= pre_stop_temp - 0.5 and dt_back >= -1.0:
                            is_heat_soak = True
                        elif t_low_ref is not None and tk >= t_low_ref + 25.0 and dt_back > -1.5 and (k - i) <= 8:
                            is_heat_soak = True

                    if is_heat_soak:
                        states[k] = "off_heat_soak"
                    elif dt_back <= -1.5 or (followed_running and tk is not None and t_low_ref is not None and tk > t_low_ref + 3.5):
                        states[k] = "off_cooling"
                    else:
                        states[k] = "off_ambient"
            else:
                for k in range(i, j):
                    states[k] = "standby_valley" if current and valleys[k] else "unknown"
            i = j
        else:
            j = i
            while j < n and valid_mask[j] and (not raw_low[j]) and (j == i or not gap_flags[j]):
                j += 1
            seg_len = j - i
            if seg_len < cfg.min_confirm_points:
                for k in range(i, j):
                    states[k] = "unknown"
            else:
                # [v3.3.3 修正] 仅当运行段前方存在真实停机段 (followed_stop) 时才允许判定开机冷爬坡，避免连续运行窗口的昼夜温波误判为 cold_start_ramp
                followed_stop = ((i > 0) and valid_mask[i - 1] and raw_low[i - 1]
                                 and (not current or states[i - 1].startswith("off_")))
                if not followed_stop:
                    for k in range(i, j):
                        states[k] = "running_steady"
                    i = j
                    continue
                seg_start_temp = float(temps[i]) if np.isfinite(temps[i]) else (t_low_ref if t_low_ref is not None else 25.0)
                entered_steady = False
                for k in range(i, j):
                    if entered_steady:
                        states[k] = "running_steady"
                        continue
                    w_back_start = max(i, k - cfg.thermal_ramp_window_pts + 1)
                    w_fwd_end = min(j, k + cfg.thermal_ramp_window_pts)
                    t_back = temps[w_back_start : k + 1]
                    t_back = t_back[np.isfinite(t_back)]
                    t_fwd = temps[k:w_fwd_end]
                    t_fwd = t_fwd[np.isfinite(t_fwd)]

                    rising_back = len(t_back) >= 2 and (t_back[-1] - t_back[0]) >= cfg.thermal_ramp_delta_c
                    rising_fwd = len(t_fwd) >= 2 and (t_fwd[-1] - t_fwd[0]) >= cfg.thermal_ramp_delta_c
                    # 若开机已连续运行 >= 90 分钟 (9个点)、累计温升 >= 24°C 且前向窗口不再单调大幅爬升（温差属加卸载周期波动），则判定已进入热平衡稳态
                    reached_thermal_plateau = (
                        (k - i) >= 9
                        and np.isfinite(temps[k])
                        and (float(temps[k]) - seg_start_temp) >= 24.0
                        and len(t_fwd) >= 3
                        and (float(t_fwd[-1]) - float(t_fwd[0])) <= 5.5
                    )
                    if (rising_back or rising_fwd) and not reached_thermal_plateau:
                        states[k] = "cold_start_ramp"
                    else:
                        states[k] = "running_steady"
                        settled = current and len(t_back) >= cfg.thermal_ramp_window_pts and np.ptp(t_back) < cfg.thermal_ramp_delta_c
                        if settled or (np.isfinite(temps[k]) and (float(temps[k]) - seg_start_temp) >= 15.0):
                            entered_steady = True
            i = j

    intermittent = {}
    if current:
        qualify_steady_temperatures(states, temps, vel_max, gap_flags, cfg)
        intermittent = intermittent_facts(pts, states, valleys, standby_gate, hf_max, valid_mask, gap_flags)
        audit.append(f"速度门限筛除 {intermittent['standby_valley_points']} 个谷值点，"
                     f"涉及 {intermittent['standby_valley_episodes']} 段。稳态还需满足相邻温度稳定条件。")

    state_counts: Dict[str, int] = {}
    for st in states:
        state_counts[st] = state_counts.get(st, 0) + 1

    # 自动标定停机环境温度基线 T_env
    off_amb_temps = [temps[idx] for idx, st in enumerate(states) if st == "off_ambient" and np.isfinite(temps[idx])]
    ambient_temp_c = float(np.median(off_amb_temps)) if off_amb_temps else None
    if ambient_temp_c is not None:
        audit.append(f"由 {len(off_amb_temps)} 个停机基线快照自动标定环境温度 T_env = {ambient_temp_c:.1f}°C。")
    else:
        audit.append("本次窗口未观测到停机环境温基线，温升评估退回绝对温度与稳态爬坡斜率。")

    heat_soak_cnt = state_counts.get("off_heat_soak", 0)
    if heat_soak_cnt > 0:
        soak_temps = [temps[idx] for idx, st in enumerate(states) if st == "off_heat_soak" and np.isfinite(temps[idx])]
        max_soak_t = max(soak_temps) if soak_temps else float("nan")
        audit.append(
            f"识别并隔离 {heat_soak_cnt} 个停机余热反扑快照（停机后风扇停转最高反扑至 {max_soak_t:.1f}°C），防止污染室温基线 T_env。"
        )

    cold_ramp_cnt = state_counts.get("cold_start_ramp", 0)
    ramp_temp_hf_corr: Optional[float] = None
    if cold_ramp_cnt > 0:
        ramp_idx = [idx for idx, st in enumerate(states) if st == "cold_start_ramp" and np.isfinite(hf_max[idx]) and np.isfinite(temps[idx])]
        ramp_hf = [hf_max[idx] for idx in ramp_idx]
        peak_ramp_hf = max(ramp_hf) if ramp_hf else float("nan")
        if len(ramp_idx) >= 4:
            t_arr = np.array([temps[idx] for idx in ramp_idx], dtype=float)
            h_arr = np.array([hf_max[idx] for idx in ramp_idx], dtype=float)
            if np.std(t_arr) > 0.5 and np.std(h_arr) > 0.5:
                ramp_temp_hf_corr = round(float(np.corrcoef(t_arr, h_arr)[0, 1]), 3)
        corr_note = (
            f"，且爬坡期机温与高频加速度呈强负相关 (r={ramp_temp_hf_corr:.2f}，随升温单调收敛)"
            if (ramp_temp_hf_corr is not None and ramp_temp_hf_corr <= -0.60) else ""
        )
        audit.append(
            f"识别并屏蔽 {cold_ramp_cnt} 个冷机启机热爬坡快照（期间高频峰值 {peak_ramp_hf:.2f} m/s²{corr_note}），避免开机冷态瞬态误报。"
        )

    # [v3.3 新增] 三轴倾角传感器姿态与热膨胀位移诊断
    inclination_diagnosis: Dict[str, Any] = {"has_inclination_data": False}
    inc_axes: Dict[str, List[Tuple[int, float]]] = {"H": [], "V": [], "A": []}
    for idx, p in enumerate(pts):
        if not valid_mask[idx]:
            continue
        if p.inc_h is not None and np.isfinite(p.inc_h):
            inc_axes["H"].append((idx, float(p.inc_h)))
        if p.inc_v is not None and np.isfinite(p.inc_v):
            inc_axes["V"].append((idx, float(p.inc_v)))
        if p.inc_a is not None and np.isfinite(p.inc_a):
            inc_axes["A"].append((idx, float(p.inc_a)))

    if any(len(v) >= 2 for v in inc_axes.values()):
        inclination_diagnosis["has_inclination_data"] = True
        axis_stats: Dict[str, Any] = {}
        sensor_looseness_risk = False
        thermal_shift_events: List[str] = []
        for ax_name, series in inc_axes.items():
            if len(series) < 2:
                continue
            vals = np.array([v for _, v in series], dtype=float)
            diffs = np.diff(vals)
            max_step_i = int(np.argmax(np.abs(diffs)))
            max_step = float(diffs[max_step_i])
            step_pt_idx = series[max_step_i + 1][0]
            total_span = float(np.max(vals) - np.min(vals))
            axis_stats[ax_name] = {
                "min_deg": round(float(np.min(vals)), 4),
                "max_deg": round(float(np.max(vals)), 4),
                "span_deg": round(total_span, 4),
                "max_step_deg": round(max_step, 4),
                "max_step_timestamp": pts[step_pt_idx].timestamp,
                "max_step_temp_c": pts[step_pt_idx].temp_c,
            }
            if total_span >= cfg.inclination_looseness_deg or abs(max_step) >= cfg.inclination_looseness_deg:
                sensor_looseness_risk = True
            elif abs(max_step) >= cfg.inclination_thermal_shift_deg:
                thermal_shift_events.append(
                    f"倾角-{ax_name} 在 {pts[step_pt_idx].timestamp} (T={pts[step_pt_idx].temp_c}°C) 发生 {series[max_step_i][1]:.3f}°→{series[max_step_i+1][1]:.3f}° ({max_step:+.3f}°) 热膨胀微位移"
                )
        inclination_diagnosis["axes"] = axis_stats
        inclination_diagnosis["sensor_looseness_risk"] = sensor_looseness_risk
        inclination_diagnosis["thermal_shift_events"] = thermal_shift_events
        if sensor_looseness_risk:
            audit.append("【姿态告警】三轴倾角变化超过 0.50°，高度疑似传感器磁座/螺柱松动或移位！")
        elif thermal_shift_events:
            audit.append("【姿态监测】传感器安装稳固（无松动脱落），检出温升阶段的微幅热膨胀倾角阶跃：" + "；".join(thermal_shift_events) + "。")

    # 3. 稳态运行段长窗统计分层（下台阶 P25 近似卸载，上台阶 P75 近似加载）与慢劣化趋势
    steady_idx = [idx for idx, st in enumerate(states) if st == "running_steady"]
    if len(steady_idx) < cfg.min_confirm_points:
        return SnapshotSentinelResult(
            asset_id=asset_id,
            point_name=point_name,
            total_snapshots=n,
            valid_snapshots=valid_count,
            data_gap_count=gap_count,
            sync_rejected_count=sync_rejected,
            ambient_temp_c=round(ambient_temp_c, 2) if ambient_temp_c is not None else None,
            state_counts=state_counts,
            point_states=states,
            steady_summary={"steady_points": len(steady_idx), "ramp_temp_hf_corr": ramp_temp_hf_corr},
            triaxial_diagnosis={},
            thermal_vib_quadrant="INSUFFICIENT_DATA",
            quadrant_label_zh="热平衡稳态点不足（多为停机/冷机爬坡/通信缺口）",
            trigger_layer2=False,
            recommended_layer2_ops=[],
            evidence_level="L0/L1 筛查级（10分钟离散快照）",
            summary_text=f"有效热平衡稳态快照仅 {len(steady_idx)} 个，暂不触发二层波形精诊，待设备进入持续稳态运行后复核。",
            next_checks=["待设备连续稳态运行 >= 1 小时后重新拉取 10 分钟快照评估"],
            audit_trail=audit,
            inclination_diagnosis=inclination_diagnosis,
            intermittent=intermittent,
        )

    st_times_days = (times_sec[steady_idx] - times_sec[steady_idx[0]]) / 86400.0
    st_vel = vel_max[steady_idx]
    st_hf = hf_max[steady_idx]
    st_temp = temps[steady_idx]

    vel_valid = st_vel[np.isfinite(st_vel)]
    hf_valid = st_hf[np.isfinite(st_hf)]
    temp_valid = st_temp[np.isfinite(st_temp)]

    vel_p25, vel_p50, vel_p75 = (
        (float(np.percentile(vel_valid, 25)), float(np.percentile(vel_valid, 50)), float(np.percentile(vel_valid, 75)))
        if len(vel_valid) > 0 else (None, None, None)
    )
    hf_p50 = float(np.median(hf_valid)) if len(hf_valid) > 0 else None
    hf_p75 = float(np.percentile(hf_valid, 75)) if len(hf_valid) > 0 else None
    temp_p50 = float(np.median(temp_valid)) if len(temp_valid) > 0 else None
    temp_p90 = float(np.percentile(temp_valid, 90)) if len(temp_valid) > 0 else None
    net_temp_rise = (temp_p50 - ambient_temp_c) if (temp_p50 is not None and ambient_temp_c is not None) else None

    # 检测是否存在显著双台阶（如螺杆空压机加载/卸载交替：P75/P25 >= 1.35）
    dual_band_detected = bool(
        vel_p25 is not None and vel_p75 is not None and vel_p25 > 0.3 and (vel_p75 / vel_p25) >= 1.35
    )

    def _safe_slope(days_arr: np.ndarray, val_arr: np.ndarray) -> Optional[float]:
        mask = np.isfinite(days_arr) & np.isfinite(val_arr)
        x, y = days_arr[mask], val_arr[mask]
        if len(x) < 6 or (x[-1] - x[0]) < 0.25:
            return None
        return float(stats.theilslopes(y, x).slope)

    vel_slope_day = _safe_slope(st_times_days, st_vel)
    hf_slope_day = _safe_slope(st_times_days, st_hf)
    temp_slope_day = _safe_slope(st_times_days, st_temp)

    upper_vel_slope = None
    lower_vel_slope = None
    if dual_band_detected and vel_p50 is not None:
        up_m = np.isfinite(st_vel) & (st_vel >= vel_p50)
        lo_m = np.isfinite(st_vel) & (st_vel < vel_p50)
        upper_vel_slope = _safe_slope(st_times_days[up_m], st_vel[up_m])
        lower_vel_slope = _safe_slope(st_times_days[lo_m], st_vel[lo_m])
        audit.append(
            f"检测到稳态速度双台阶分布（下平台 P25={vel_p25:.2f} mm/s ≈卸载，上平台 P75={vel_p75:.2f} mm/s ≈加载），已拆分为上下包络分别评估趋势。"
        )

    steady_summary: Dict[str, Any] = {
        "steady_points": len(steady_idx),
        "steady_span_hours": round(float((times_sec[steady_idx[-1]] - times_sec[steady_idx[0]]) / 3600.0), 2),
        "vel_p25_mm_s": round(vel_p25, 3) if vel_p25 is not None else None,
        "vel_p50_mm_s": round(vel_p50, 3) if vel_p50 is not None else None,
        "vel_p75_mm_s": round(vel_p75, 3) if vel_p75 is not None else None,
        "dual_band_load_unload": dual_band_detected,
        "hf_acc_p50_m_s2": round(hf_p50, 3) if hf_p50 is not None else None,
        "hf_acc_p75_m_s2": round(hf_p75, 3) if hf_p75 is not None else None,
        "temp_p50_c": round(temp_p50, 2) if temp_p50 is not None else None,
        "temp_p90_c": round(temp_p90, 2) if temp_p90 is not None else None,
        "net_temp_rise_c": round(net_temp_rise, 2) if net_temp_rise is not None else None,
        "ramp_temp_hf_corr": ramp_temp_hf_corr,
        "vel_slope_per_day": round(vel_slope_day, 4) if vel_slope_day is not None else None,
        "upper_vel_slope_per_day": round(upper_vel_slope, 4) if upper_vel_slope is not None else None,
        "lower_vel_slope_per_day": round(lower_vel_slope, 4) if lower_vel_slope is not None else None,
        "hf_acc_slope_per_day": round(hf_slope_day, 4) if hf_slope_day is not None else None,
        "temp_slope_c_per_day": round(temp_slope_day, 4) if temp_slope_day is not None else None,
    }

    # 4. 三轴方向比分析（同时统计全稳态中位数与上台阶加载态方向比）
    vv = [pts[idx].vel_v for idx in steady_idx if pts[idx].vel_v is not None and np.isfinite(pts[idx].vel_v)]
    vh = [pts[idx].vel_h for idx in steady_idx if pts[idx].vel_h is not None and np.isfinite(pts[idx].vel_h)]
    va = [pts[idx].vel_a for idx in steady_idx if pts[idx].vel_a is not None and np.isfinite(pts[idx].vel_a)]

    med_v = float(np.median(vv)) if vv else None
    med_h = float(np.median(vh)) if vh else None
    med_a = float(np.median(va)) if va else None

    # 计算加载态（上平台 P75）轴向比，防止卸载态拉低中位数掩盖加载态轴向冲击
    p75_v = float(np.percentile(vv, 75)) if vv else None
    p75_h = float(np.percentile(vh, 75)) if vh else None
    p75_a = float(np.percentile(va, 75)) if va else None
    loaded_axial_ratio = (
        p75_a / max(p75_v, p75_h, 1e-9)
        if (p75_v is not None and p75_h is not None and p75_a is not None) else None
    )

    axial_ratio = None
    vh_ratio = None
    dominant_axis = "单一轴向（缺三轴完整数据）"
    direction_clue = "仅采集到单向振动，建议补齐 V/H/A 三轴快照以实现方向粗定位。"

    if med_v is not None and med_h is not None and med_a is not None:
        rad_max = max(med_v, med_h, 1e-9)
        axial_ratio = med_a / rad_max
        if dual_band_detected and loaded_axial_ratio is not None and loaded_axial_ratio > axial_ratio:
            # 在加卸载双台阶下，若加载上平台轴向主导更突出，取加载态与稳态中位数的较大者体现真实带载应力
            axial_ratio = max(axial_ratio, loaded_axial_ratio)
        vh_ratio = med_v / max(med_h, 1e-9)
        axes_map = {"V(垂直)": max(med_v, p75_v or 0.0), "H(水平)": max(med_h, p75_h or 0.0), "A(轴向)": max(med_a, p75_a or 0.0)}
        dominant_axis = max(axes_map, key=axes_map.get)

        if axial_ratio >= cfg.axial_ratio_warn:
            direction_clue = (
                f"轴向占比显著（A/max(V,H)={axial_ratio:.2f} >= {cfg.axial_ratio_warn}），"
                "筛查线索偏向：轴系角向/综合不对中、联轴器卡滞或轴向推力负荷偏大。"
            )
        elif vh_ratio >= cfg.radial_anisotropy_warn:
            direction_clue = (
                f"垂直向显著高于水平向（V/H={vh_ratio:.2f} >= {cfg.radial_anisotropy_warn}），"
                "筛查线索偏向：底脚螺栓松动、机座垂直支撑刚度劣化或局部结构共振。"
            )
        elif (1.0 / max(vh_ratio, 1e-9)) >= cfg.radial_anisotropy_warn:
            direction_clue = (
                f"水平向显著高于垂直向（H/V={1.0/vh_ratio:.2f} >= {cfg.radial_anisotropy_warn}），"
                "筛查线索偏向：转子径向不平衡或水平向支撑刚度偏弱。"
            )
        else:
            direction_clue = f"三轴分布相对均衡（A/径向={axial_ratio:.2f}, V/H={vh_ratio:.2f}），未见单一方向极端畸变。"

    if med_a is not None and med_h is not None and med_v is not None and max(med_h,med_v)>0:
        direction_clue += f" 运行窗各轴中位数之比 {med_a/max(med_h,med_v):.2f}；各轴 P75 之比 {loaded_axial_ratio:.2f}，加载状态待独立核实。"
    hf_medians = [
        [getattr(pts[idx], f"hf_acc_{axis}") for idx in steady_idx] for axis in "vah"
    ]
    hf_v, hf_a, hf_h = [
        float(np.median(valid)) if (valid := [v for v in group if v is not None and np.isfinite(v)]) else None
        for group in hf_medians
    ]
    triaxial_diagnosis = {
        "median_vel_v_mm_s": round(med_v, 3) if med_v is not None else None,
        "median_vel_h_mm_s": round(med_h, 3) if med_h is not None else None,
        "median_vel_a_mm_s": round(med_a, 3) if med_a is not None else None,
        "loaded_p75_vel_v_mm_s": round(p75_v, 3) if p75_v is not None else None,
        "loaded_p75_vel_h_mm_s": round(p75_h, 3) if p75_h is not None else None,
        "loaded_p75_vel_a_mm_s": round(p75_a, 3) if p75_a is not None else None,
        "axial_to_radial_ratio": round(axial_ratio, 3) if axial_ratio is not None else None,
        "loaded_axial_to_radial_ratio": round(loaded_axial_ratio, 3) if loaded_axial_ratio is not None else None,
        "v_to_h_ratio": round(vh_ratio, 3) if vh_ratio is not None else None,
        "hf_axial_to_radial_ratio": round(hf_a / max(hf_v, hf_h), 3)
        if None not in (hf_a, hf_v, hf_h) and max(hf_v, hf_h) > 1e-9 else None,
        "hf_v_to_h_ratio": round(hf_v / hf_h, 3)
        if hf_v is not None and hf_h is not None and hf_h > 1e-9 else None,
        "dominant_axis": dominant_axis,
        "direction_clue": direction_clue,
    }

    # 5. 温振四象限耦合判定 + 多点持续性防抖
    recent_k = min(len(steady_idx), max(cfg.min_confirm_points, 6))
    recent_vel = st_vel[-recent_k:]
    recent_hf = st_hf[-recent_k:]
    recent_temp = st_temp[-recent_k:]

    vel_high_sustained = int(np.sum(np.isfinite(recent_vel) & (recent_vel >= cfg.vel_alert_mm_s))) >= cfg.min_confirm_points
    hf_high_sustained = int(np.sum(np.isfinite(recent_hf) & (recent_hf >= cfg.hf_acc_alert_m_s2))) >= cfg.min_confirm_points

    temp_high_sustained = False
    if np.any(np.isfinite(recent_temp)):
        abs_over = int(np.sum(np.isfinite(recent_temp) & (recent_temp >= cfg.temp_abs_warn_c))) >= cfg.min_confirm_points
        rise_over = (
            ambient_temp_c is not None
            and int(np.sum(np.isfinite(recent_temp) & ((recent_temp - ambient_temp_c) >= cfg.net_temp_rise_warn_c))) >= cfg.min_confirm_points
        )
        slope_over = temp_slope_day is not None and temp_slope_day >= cfg.temp_slope_warn_c_per_day
        temp_high_sustained = abs_over or rise_over or slope_over

    recommended_ops: List[str] = []
    next_checks: List[str] = []

    if hf_high_sustained and temp_high_sustained:
        quadrant = "Q1_THERMAL_HF_COUPLED"
        quad_zh = "Q1 · 高频冲击与温升同步异常（高优先热机耦合风险）"
        trigger_l2 = True
        recommended_ops = ["L1_无型号盲包络筛查", "算子04_倒谱边带盲检", "算子05_跨测点幅值比"]
        next_checks = [
            "高优拉取 32K 高频加速度波形执行无型号盲包络与倒谱边带精诊",
            "现场优先核查该测点润滑状态、油脂劣化/干磨与轴承座实际温升",
            "点检时顺手记录该位置轴承型号与实测转速，便于升级 L2 精确复核",
        ]
    elif hf_high_sustained and not temp_high_sustained:
        quadrant = "Q2_HF_THERMAL_STABLE"
        quad_zh = "Q2 · 高频加速度偏高但热平衡温度稳定（疑似早期冲击或结构/啮合背景）"
        trigger_l2 = True
        recommended_ops = ["L1_无型号盲包络筛查", "算子04_倒谱边带盲检", "算子06_同工况劣化趋势"]
        next_checks = [
            "拉取 32K 高频波形区分周期性轴承冲击与固定啮合/气流宽带背景",
            "保持 10 分钟温振跟踪，重点观察后续净温升与高频斜率是否抬头",
        ]
    elif vel_high_sustained and not temp_high_sustained:
        quadrant = "Q3_VEL_THERMAL_STABLE"
        quad_zh = "Q3 · 中低频速度偏高但温度平稳（偏向机械不平衡/不对中/松动/共振）"
        trigger_l2 = True
        recommended_ops = ["L1_额定转速滑差窗候选阶次", "算子05_跨测点幅值比", "算子06_同工况劣化趋势"]
        next_checks = [
            "拉取 8K 速度波形结合额定转速（限工频机）筛查 1X/2X/3X 候选阶次",
            f"结合三轴线索核查现场机械状态：{direction_clue}",
        ]
    elif temp_high_sustained and not (hf_high_sustained or vel_high_sustained):
        quadrant = "Q4_THERMAL_ONLY"
        quad_zh = "Q4 · 温度持续偏高/爬坡但振动平稳（偏向散热/冷却/油路/电气过载）"
        trigger_l2 = False
        recommended_ops = []
        next_checks = [
            "暂不优先拆检轴承，先排查冷却风道/冷却水路、润滑油循环与电机电流负载",
            "对比同车间同类运行设备环境温与散热工况",
        ]
    else:
        quadrant = "NORMAL"
        quad_zh = "Normal · 热平衡稳态正常（温振均未触发持续超标）"
        trigger_l2 = False
        recommended_ops = []
        next_checks = ["维持 10 分钟离散快照常规哨兵巡检，暂无需拉取大体积原始波形"]

    if axial_ratio is not None and axial_ratio >= cfg.axial_ratio_warn and not trigger_l2:
        next_checks.append("虽然综合振值未超绝对阈值，但轴向比例偏高，建议下次点检关注对中与联轴器状态")

    summary_text = (
        f"[{asset_id} / {point_name}] 共分析 {n} 条 10 分钟离散快照（有效 {valid_count} 条，热平衡稳态 {len(steady_idx)} 条，"
        f"屏蔽冷机爬坡 {cold_ramp_cnt} 条"
        + (f"，隔离停机余热反扑 {heat_soak_cnt} 条" if heat_soak_cnt > 0 else "")
        + f"）。稳态速度中位 {f'{vel_p50:.2f}' if vel_p50 is not None else '缺失'} mm/s、"
        f"高频中位 {f'{hf_p50:.2f}' if hf_p50 is not None else '缺失'} m/s²、"
        f"温度中位 {f'{temp_p50:.1f}' if temp_p50 is not None else '缺失'}°C"
        + (f"（净温升 ΔT={net_temp_rise:.1f}°C）" if net_temp_rise is not None else "")
        + f"。判定象限：{quad_zh}；是否触发二层波形精诊：{'是' if trigger_l2 else '否'}。"
    )

    return SnapshotSentinelResult(
        asset_id=asset_id,
        point_name=point_name,
        total_snapshots=n,
        valid_snapshots=valid_count,
        data_gap_count=gap_count,
        sync_rejected_count=sync_rejected,
        ambient_temp_c=round(ambient_temp_c, 2) if ambient_temp_c is not None else None,
        state_counts=state_counts,
        point_states=states,
        steady_summary=steady_summary,
        triaxial_diagnosis=triaxial_diagnosis,
        thermal_vib_quadrant=quadrant,
        quadrant_label_zh=quad_zh,
        trigger_layer2=trigger_l2,
        recommended_layer2_ops=recommended_ops,
        evidence_level="L0/L1 筛查级（10分钟离散快照）",
        summary_text=summary_text,
        next_checks=next_checks,
        audit_trail=audit,
        inclination_diagnosis=inclination_diagnosis,
        intermittent=intermittent,
    )
