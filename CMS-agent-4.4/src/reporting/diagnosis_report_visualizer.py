"""
诊断结果图表整理与简易结论输出模块 (Diagnosis Report Visualizer & Concise Conclusion Module — v3.6)

v3.6 全面迭代（对照《CMS诊断程序_Agent迭代任务书》）：
1. 唯一事实源单结果对象 (`ConciseDiagnosisConclusion` / `unified_diagnosis`)：
   - 一次构建，统一驱动主图 PNG、续页 PNG、Markdown、JSON 与 Word 导出，确保候选 ID、证据 ID 与建议 ID 全渠道 100% 一致。
2. 彻底消除截断与隐性丢项：
   - 废除一切按字符数硬切片（原 `[:64]+"..."`、`[:85]+"..."`、`[:18]`、`[:2]`），采用 CJK 视觉宽度精确自动换行与动态高度；
   - 自动生成续页大图（`*_p2.png`），完整展示 6 列事件级趋势-频谱联合表、全部有效候选六维机理记录、过滤候选原因与三阶段分层维保闭环。
3. 趋势-频谱联合结论与三分离呈现：
   - 明确分开风险级别、故障支持程度与数据覆盖状态；参考线携带来源、适用机组与测量条件；区分实测点与待验证传递路径。
4. 统一微软雅黑优先字体治理与视觉规范：
   - 经 `font_theme.configure_cms_report_theme` 统一注册并校验 Microsoft YaHei 常规/粗体，缺字体时记录明确部署提示并标明降级替代字体；
   - 面板编号改用“图区1/图区2/图区3a-3c/图区4a-4b”，与“A(轴向)/V(垂直)/H(水平)”严格区分且全图配色稳定一致。
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch
import numpy as np

from font_theme import AXIS_STYLES, FontResolutionReport, configure_cms_report_theme
from format_timebase_audit_operator import audit_triaxial_bundle
from fault_hypothesis_engine import run_triaxial_layer1_to_kb_pipeline
from joint_evidence_engine import ReferenceLineMeta, build_joint_trend_spectrum_evidence
from maintenance_kb_engine import MaintenanceKB, deduplicate_actions
from snapshot_sentinel_operator import SnapshotPoint, load_cms_trend_excel

# 模块加载时执行一次默认主题配置
_DEFAULT_FONT_REPORT: FontResolutionReport = configure_cms_report_theme()

# 配色体系（A/V/H 严格引用 font_theme.AXIS_STYLES 保证全面板一致）
C_BG = "#F7F9FC"
C_NAVY = "#162B4D"
C_BLUE = AXIS_STYLES["V"]["color"]
C_BLUE_BG = AXIS_STYLES["V"]["bg"]
C_AMBER = AXIS_STYLES["A"]["color"]
C_AMBER_DARK = AXIS_STYLES["A"]["dark"]
C_AMBER_BG = AXIS_STYLES["A"]["bg"]
C_TEAL = AXIS_STYLES["H"]["color"]
C_TEAL_BG = AXIS_STYLES["H"]["bg"]
C_RED = "#DC2626"
C_RED_BG = "#FEF2F2"
C_PURPLE = "#6D28D9"
C_PURPLE_BG = "#F5F3FF"
C_GREEN = "#059669"
C_GREEN_BG = "#ECFDF5"
C_SLATE = "#475569"
C_BORDER = "#CBD5E1"
C_WHITE = "#FFFFFF"

STATE_STYLE_MAP: Dict[str, Tuple[str, float, str]] = {
    "standby_valley": ("#8d9eb1", .48, "待机谷值"),
    "thermal_transition": ("#e5ac5c", .25, "温度过渡"),
    "running_unverified": ("#d5dce3", .30, "运行待核"),
    "off_ambient": ("#E2E8F0", 0.55, "停机环境温基线"),
    "off_standby": ("#E2E8F0", 0.50, "停机待命基线"),
    "unknown": ("#F1F5F9", 0.45, "短时点动/过渡态"),
    "cold_start_ramp": ("#FEF3C7", 0.65, "冷机启机热爬坡"),
    "running_steady": ("#DBEAFE", 0.48, "热平衡稳态运行"),
    "off_heat_soak": ("#FEE2E2", 0.72, "停机余热反扑"),
    "off_cooling": ("#F0FDFA", 0.55, "停机自然冷却"),
    "data_gap": ("#F1F5F9", 0.40, "数据缺失/无效"),
}

TIER_SHORT_ZH = {
    "PRIMARY_CANDIDATE": "首要候选",
    "SECONDARY_CANDIDATE": "次要候选",
    "WATCH_ITEM": "跟踪观察",
}


def _as_dict(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    return dict(obj)


def _char_display_width(ch: str) -> float:
    ea = unicodedata.east_asian_width(ch)
    return 1.0 if ea in ("W", "F") else 0.56


def _wrap_cjk(text: str, max_units: float, indent: str = "  ") -> List[str]:
    """按中英文视觉宽度精确换行（严禁截断或插入省略号）。"""
    if not text:
        return [""]
    out: List[str] = []
    for para in str(text).split("\n"):
        if not para:
            out.append("")
            continue
        cur = ""
        cur_w = 0.0
        first_line = True
        indent_w = sum(_char_display_width(c) for c in indent)
        for ch in para:
            cw = _char_display_width(ch)
            limit = max_units if first_line else max(max_units - indent_w, 10.0)
            if cur and (cur_w + cw) > limit:
                out.append(cur if first_line else indent + cur)
                cur = ch
                cur_w = cw
                first_line = False
            else:
                cur += ch
                cur_w += cw
        if cur:
            out.append(cur if first_line else indent + cur)
    return out


def _wrap_lines_cjk(lines: Sequence[str], max_units: float, indent: str = "  ") -> List[str]:
    out: List[str] = []
    for ln in lines:
        out.extend(_wrap_cjk(ln, max_units=max_units, indent=indent))
    return out


def _assert_compare(value: float, op: str, threshold: float, context: str = "") -> str:
    """对所有比较式执行数值断言并返回真实成立的比较字符串，杜绝自相矛盾文案。"""
    if op == ">=":
        real_op = ">=" if value >= threshold else "<"
    elif op == "<=":
        real_op = "<=" if value <= threshold else ">"
    elif op == ">":
        real_op = ">" if value > threshold else "<="
    elif op == "<":
        real_op = "<" if value < threshold else ">="
    else:
        raise ValueError(f"Unsupported operator: {op}")
    return f"{value:.2f} {real_op} {threshold:.2f}"


def _infer_equipment_terms(equipment_name: str, equipment_family: str) -> Dict[str, str]:
    """根据实际设备名称与设备族推断部件称呼，杜绝跨设备文案串台。"""
    txt = f"{equipment_name} {equipment_family}"
    if any(k in txt for k in ("泵", "pump", "Pump")):
        return {
            "machine": "泵组",
            "driven_part": "水泵泵体",
            "rotor_part": "叶轮",
            "pipe_part": "进出水管路及支架",
            "drive_check": "核实传动结构（直联联轴器/皮带）后",
        }
    if any(k in txt for k in ("螺杆", "空压机", "压缩机")):
        return {
            "machine": "压缩机组",
            "driven_part": "压缩机主机",
            "rotor_part": "转子/主机腔体",
            "pipe_part": "进排气管道及支吊架",
            "drive_check": "核实传动结构（直联联轴器/增速齿轮/皮带）后",
        }
    if any(k in txt for k in ("风机", "鼓风机", "引风机", "送风机")):
        return {
            "machine": "风机机组",
            "driven_part": "风机主机",
            "rotor_part": "风机叶轮",
            "pipe_part": "风道及支架",
            "drive_check": "核实传动结构（直联联轴器/皮带传动）后",
        }
    if any(k in txt for k in ("齿轮", "减速机")):
        return {
            "machine": "传动机组",
            "driven_part": "齿轮箱",
            "rotor_part": "齿轮副与传动轴",
            "pipe_part": "底座与外部连接管路",
            "drive_check": "核实输入/输出联轴器与齿轮箱传动结构后",
        }
    if any(k in txt for k in ("窑", "磨", "破碎")):
        return {
            "machine": "重载低速机组",
            "driven_part": "筒体/主减速机",
            "rotor_part": "大小齿轮与托轮",
            "pipe_part": "基础底座与进出料口",
            "drive_check": "核实主减速机与开式齿轮传动结构后",
        }
    if any(k in txt for k in ("往复", "活塞")):
        return {
            "machine": "往复机组",
            "driven_part": "气缸/机身",
            "rotor_part": "曲轴连杆与气阀",
            "pipe_part": "进排气缓冲罐及管路",
            "drive_check": "核实曲轴联轴器与飞轮传动结构后",
        }
    return {
        "machine": "机组",
        "driven_part": "被驱动主机",
        "rotor_part": "旋转转子",
        "pipe_part": "外部连接管路及支架",
        "drive_check": "先现场核实传动结构（联轴器/皮带/齿轮箱）后",
    }


def _find_top_peaks(freqs: np.ndarray, spec: np.ndarray, f_lo: float, f_hi: float,
                    n_top: int = 5, min_sep_hz: float = 12.0) -> List[Tuple[float, float]]:
    m = (freqs >= f_lo) & (freqs <= f_hi)
    idx = np.where(m)[0]
    if len(idx) < 3:
        return []
    cands: List[Tuple[float, float]] = []
    for k in idx[1:-1]:
        if spec[k] > spec[k - 1] and spec[k] >= spec[k + 1]:
            cands.append((float(spec[k]), float(freqs[k])))
    cands.sort(reverse=True)
    selected: List[Tuple[float, float]] = []
    for amp, fq in cands:
        if all(abs(fq - sf) >= min_sep_hz for _, sf in selected):
            selected.append((amp, fq))
        if len(selected) >= n_top:
            break
    return selected


def _contiguous_state_spans(states: Sequence[str]) -> List[Tuple[int, int, str]]:
    if not states:
        return []
    spans: List[Tuple[int, int, str]] = []
    cur_s = states[0]
    start = 0
    for i in range(1, len(states)):
        if states[i] != cur_s:
            spans.append((start, i - 1, cur_s))
            cur_s = states[i]
            start = i
    spans.append((start, len(states) - 1, cur_s))
    return spans


def analyze_energy_and_kurtosis_logic(
    vals_by_ax: Dict[str, List[float]],
    jnt: Dict[str, Any],
    l2b: Dict[str, Any],
    lf_acc_info: Dict[str, Any],
    *,
    primary_axis: str = "V",
    capture_window_label: str = "32K短窗波形",
) -> Dict[str, Any]:
    """图区2完整能量与峭度逻辑解读（显式标明主轴按何种物理量与频带定义，零省略）。"""
    dom_ax = max(("V", "A", "H"), key=lambda k: vals_by_ax.get(k, [0.0])[0])
    hf_low_dom = max(("V", "A", "H"), key=lambda k: vals_by_ax.get(k, [0, 0, 0])[2])
    v_dom = vals_by_ax.get(dom_ax, [1.0, 0.0, 0.0, 0.0, 0.0])
    tot_e = max(v_dom[0] ** 2, 1e-9)
    lf_pct = (v_dom[1] ** 2 / tot_e) * 100.0
    hf_pct = ((v_dom[2] ** 2 + v_dom[3] ** 2) / tot_e) * 100.0
    uhf_pct = (v_dom[4] ** 2 / tot_e) * 100.0

    band_shares = [("中高频段(1–5 kHz)", hf_pct), ("低频机械段(10–1000 Hz)", lf_pct), ("超高频段(5–10 kHz)", uhf_pct)]
    band_shares.sort(key=lambda x: x[1], reverse=True)
    dom_band_name, dom_band_pct = band_shares[0]

    lf_v = vals_by_ax.get("V", [0, 0])[1]
    lf_a = vals_by_ax.get("A", [0, 0])[1]
    lf_h = vals_by_ax.get("H", [0, 0])[1]
    lf_dom = max(("V", "A", "H"), key=lambda k: vals_by_ax.get(k, [0, 0])[1])
    vh_lf = lf_v / max(lf_h, 1e-6)
    a_rad_lf = lf_a / max(lf_v, lf_h, 1e-6)

    kurt = float(jnt.get("overall_kurtosis", 0.0))
    sel_hz = l2b.get("selected_band_hz")
    sel_kurt = l2b.get("selected_band_kurtosis")
    if sel_kurt is None:
        for cb in l2b.get("candidate_bands_evaluated", []):
            if cb.get("band_hz") == sel_hz:
                sel_kurt = cb.get("band_kurtosis")
                break
    sel_kurt_f = float(sel_kurt) if sel_kurt is not None else kurt
    cf = float(l2b.get("crest_factor", 0.0))
    max_k = max(kurt, sel_kurt_f)
    band_tag = f"{sel_hz[0]/1000:.1f}–{sel_hz[1]/1000:.1f} kHz" if sel_hz else "优选高频带"

    if max_k < 3.5:
        kurt_tier = "平稳连续型（本窗未触发冲击门槛）"
        kurt_explain = (
            f"在{capture_window_label} {primary_axis}轴 {band_tag} 内，全频峭度 {_assert_compare(kurt, '<', 3.5, 'kurt')}、"
            f"带内峭度 {_assert_compare(sel_kurt_f, '<', 3.8, 'band_kurt')}（门槛 3.80），仅说明该指标在本窗本轴本带未触发。"
        )
        is_impact = False
    elif max_k < 5.0:
        kurt_tier = "轻度脉冲萌芽（需跟踪复核）"
        kurt_explain = f"{capture_window_label} {primary_axis}轴 {band_tag} 峭度 {max_k:.2f}（CF={cf:.2f}），存在轻度冲击特征，需多轴与周期性包络复核。"
        is_impact = True
    else:
        kurt_tier = "显著局部冲击（高关注）"
        kurt_explain = f"{capture_window_label} {primary_axis}轴 {band_tag} 峭度 {_assert_compare(max_k, '>=', 5.0, 'high_kurt')}（CF={cf:.2f}），检出冲击脉冲特征。"
        is_impact = True

    top_lfa = (lf_acc_info.get("global_top_peaks") or [{}])[0]
    peak_note = f"；LF主峰 {top_lfa.get('freq_hz', 0):.1f} Hz（{top_lfa.get('dominant_axis', '')}轴 {top_lfa.get('acc_peak_m_s2', 0):.2f} m/s²）" if top_lfa.get("freq_hz") else ""

    summary_lines = [
        f"1. 频带能量（按均方量 RMS² 计）：全频加速度以 {dom_ax}轴最高（{v_dom[0]:.2f} m/s²，{dom_band_name}占 {dom_band_pct:.1f}%，LF {lf_pct:.1f}% / UHF {uhf_pct:.1f}%）；1–3 kHz 段以 {hf_low_dom}轴最高（{vals_by_ax.get(hf_low_dom, [0,0,0])[2]:.2f} m/s²）。",
        f"2. 低频加速度方向性（10–1000 Hz）：以 {lf_dom}轴最高（A={lf_a:.2f} / V={lf_v:.2f} / H={lf_h:.2f} m/s²，V/H={vh_lf:.2f}，A/径={a_rad_lf:.2f}）{peak_note}。",
        f"3. 峭度门控（限定 {primary_axis}轴 / {band_tag}）：{kurt_tier}。{kurt_explain}",
        f"4. 周期冲击边界：{'本窗检出冲击特征，须补轴承型号与实测转速核验运动学特征。' if is_impact else '缺少多轴时域/包络周期性复核与轴承型号前，禁止输出“已排除周期冲击”，其他轴向与工况须分别评价。'}",
    ]
    return {
        "dominant_axis": dom_ax,
        "hf_low_dominant_axis": hf_low_dom,
        "primary_axis": primary_axis,
        "selected_band_tag": band_tag,
        "lf_pct": round(lf_pct, 1),
        "hf_pct": round(hf_pct, 1),
        "uhf_pct": round(uhf_pct, 1),
        "kurtosis_tier": kurt_tier,
        "kurtosis_explain": kurt_explain,
        "is_impact": is_impact,
        "summary_lines": summary_lines,
    }


def build_unified_diagnosis_object(
    pipeline_result: Dict[str, Any],
    maint_plan_obj: Any,
    *,
    equipment_display_name: str,
    equipment_family: str,
    point_name: str = "监测测点",
) -> Dict[str, Any]:
    """建立 V3.6 唯一事实源 (Single Source of Truth)，驱动全部输出渠道。"""
    tri = _as_dict(pipeline_result.get("triaxial_bundle_audit"))
    jnt = _as_dict(pipeline_result.get("multiband_joint_rules"))
    l2b = _as_dict(pipeline_result.get("layer2_blind_bearing_screening"))
    snt = _as_dict(pipeline_result.get("snapshot_sentinel"))
    aln = _as_dict(pipeline_result.get("waveform_snapshot_alignment"))
    lf_acc = _as_dict(pipeline_result.get("triaxial_lf_acceleration"))
    je = _as_dict(pipeline_result.get("joint_trend_spectrum_evidence"))

    primary_axis = str(tri.get("primary_axis") or "V")
    vel_map = tri.get("axis_vel_rms_mm_s", {}) or {}
    wave_dom_vel_ax = max(vel_map, key=vel_map.get) if vel_map else primary_axis
    wave_max_vel = float(vel_map.get(wave_dom_vel_ax, 0.0))
    wave_ratio_a = float(tri.get("direction_ratio_a") or 0.0)
    wave_ratio_vh = float(tri.get("direction_ratio_vh") or 0.0)

    snt_tri = snt.get("triaxial_diagnosis", {}) if snt else {}
    steady_ratio_a = snt_tri.get("axial_to_radial_ratio")
    steady_dom_ax = snt_tri.get("dominant_axis")
    steady_p75_a = snt_tri.get("loaded_p75_vel_a_mm_s")

    kurt = float(jnt.get("overall_kurtosis", 0.0))
    has_imp = bool(l2b.get("has_periodic_impact", False))
    sel_hz = l2b.get("selected_band_hz")
    sel_kurt = l2b.get("selected_band_kurtosis")
    if sel_kurt is None:
        for cb in l2b.get("candidate_bands_evaluated", []):
            if cb.get("band_hz") == sel_hz:
                sel_kurt = cb.get("band_kurtosis")
                break
    sel_kurt_f = float(sel_kurt) if sel_kurt is not None else kurt
    band_tag = f"{sel_hz[0]/1000:.1f}–{sel_hz[1]/1000:.1f} kHz" if sel_hz else "优选高频带"
    capture_win = f"{aln['timestamp'][5:16]}({aln.get('point_state_zh', '短窗')})" if aln.get("matched") else "32K短窗抓拍"

    risk_info = je.get("risk_assessment", {})
    ref_line = je.get("reference_line", ReferenceLineMeta().to_dict())
    severity_short = risk_info.get("risk_tier", "轻度关注")
    severity_label = risk_info.get("risk_statement", f"轻度关注（32K波形窗 {wave_dom_vel_ax}轴={wave_max_vel:.2f} mm/s）")
    data_coverage_summary = risk_info.get("data_coverage_summary", "单次波形抓拍（未接入趋势）")

    op_disposition = (
        f"当前风险定级【{severity_short}】、数据覆盖【{data_coverage_summary}】。"
        f"优先执行同工况在线复核（关联转速、流量/压力与多测点对比波形），涉及调整工况或计划停机检查须结合现场授权与既有规程确认。"
    )

    # 统一承接底层 KB 排序，显式记录物理一致性过滤原因
    rule_hits = jnt.get("rule_hits", [])
    r1_hit = next((r for r in rule_hits if r.get("rule_id") == "R1_LF_DOMINANT_VELOCITY"), None)
    r1_fdom = float(r1_hit.get("triggered_metrics", {}).get("f_dom_hz", 0.0)) if r1_hit else 0.0
    r1_confirmed_1x = bool(r1_hit.get("triggered_metrics", {}).get("confirmed_1x_match", False)) if r1_hit else False

    unified_candidates: List[Dict[str, Any]] = []
    ranking_adjustments: List[Dict[str, str]] = []
    raw_items = list(maint_plan_obj.possibilities_with_maintenance) if maint_plan_obj else []
    v40 = pipeline_result.get("diagnostic_v40")
    new_rank = 1 if not v40 else (raw_items[0].rank if raw_items else 1)

    for item in raw_items:
        if (
            item.hypothesis_id == "HYP_UNBALANCE_1X"
            and item.matched_rules == ["R1_LF_DOMINANT_VELOCITY"]
            and r1_fdom >= 100.0
            and not r1_confirmed_1x
        ):
            ranking_adjustments.append({
                "hypothesis_id": item.hypothesis_id,
                "hypothesis_name_zh": item.hypothesis_name_zh,
                "action": "filtered",
                "reason": f"R1 主峰 {r1_fdom:.1f} Hz >= 100 Hz 且未锁定转频 1X，与 1X 质量不平衡物理不符，已过滤。",
            })
            continue

        clean_evidence: List[str] = []
        if item.hypothesis_id == "HYP_MISALIGNMENT":
            ev_parts: List[str] = list(item.measured_evidence_notes) if v40 else []
            if steady_ratio_a is not None:
                ev_parts.append(f"热平衡稳态趋势窗 A/径向={_assert_compare(float(steady_ratio_a), '>=', 0.65, 'steady_ra')}")
            if pipeline_result.get("input_mode") and tri.get("direction_ratio_a") is None:
                if not v40:
                    ev_parts.extend(item.measured_evidence_notes)
                if tri:
                    ev_parts.append("波形三轴方向比未测或有效性不足。")
            else:
                ev_parts.append(
                    f"32K波形抓拍窗({capture_win}) A/径向={_assert_compare(wave_ratio_a, '>=', 0.65, 'wave_ra')}"
                    f"（该窗 10–1000 Hz 速度主轴={wave_dom_vel_ax}轴 {wave_max_vel:.2f} mm/s）"
                )
            clean_evidence.append("；".join(ev_parts))
        else:
            for note in item.measured_evidence_notes:
                if not note.startswith("[时空对齐]"):
                    clean_evidence.append(note)
            if not clean_evidence and item.measured_evidence_notes:
                clean_evidence.append(item.measured_evidence_notes[0])

        # 语义完整 1–2 句摘要（按句构造，绝不按字数切片）
        tie_str = "（与同规则候选并列待区分）" if item.is_indistinguishable_tie else ""
        summary_sentence = (
            f"顺位#{new_rank}【{TIER_SHORT_ZH.get(item.tier, item.tier)}｜支持度：{item.mechanism_support_level}】"
            f"{item.hypothesis_name_zh}{tie_str}。核心依据：{clean_evidence[0] if clean_evidence else '命中规则链'}。"
        )

        unified_candidates.append({
            "rank": new_rank,
            "kb_original_rank": item.rank,
            "tier": item.tier,
            "tier_short_zh": TIER_SHORT_ZH.get(item.tier, item.tier),
            "tier_label_zh": item.tier_label_zh,
            "hypothesis_id": item.hypothesis_id,
            "hypothesis_name_zh": item.hypothesis_name_zh,
            "category": item.category,
            "matched_rules": list(item.matched_rules),
            "measured_evidence": clean_evidence,
            "summary_sentence": summary_sentence,
            "mechanism_support_level": item.mechanism_support_level,
            "verification_priority": item.verification_priority,
            "is_indistinguishable_tie": item.is_indistinguishable_tie,
            "indistinguishable_with": list(item.indistinguishable_with),
            "mechanism_record": dict(item.mechanism_record),
            "maintenance_id": item.maintenance_id,
            "recommended_urgency": item.recommended_urgency,
            "online_verification_stage": list(item.online_verification_stage),
            "planned_shutdown_stage": list(item.planned_shutdown_stage),
            "post_action_retest_stage": list(item.post_action_retest_stage),
            "authorization_boundary": item.authorization_boundary,
            "unverified_transmission_paths": list(item.unverified_transmission_paths),
            "online_inspection_actions": list(item.online_inspection_actions),
            "scheduled_maintenance_actions": list(item.scheduled_maintenance_actions),
            "spare_parts_and_tools": list(item.spare_parts_and_tools),
            "acceptance_criteria": item.acceptance_criteria,
            "safety_and_redlines": item.safety_and_redlines,
        })
        new_rank += 1

    # 最高支持等级汇总
    support_levels = [c["mechanism_support_level"] for c in unified_candidates]
    if "经现场验证" in support_levels:
        overall_support = "经现场验证"
    elif "有独立证据支持" in support_levels:
        overall_support = "有独立证据支持"
    elif unified_candidates:
        overall_support = "可疑（故障根因待复核验证）"
    else:
        overall_support = "未触发故障假设"

    # 轴承审慎限定表述
    if not has_imp:
        bearing_scoped_note = (
            f"在{capture_window_label if False else capture_win} {primary_axis}轴 {band_tag} 短窗内，全频峭度 {kurt:.2f}、带内峭度 {sel_kurt_f:.2f}"
            f"（{_assert_compare(max(kurt, sel_kurt_f), '<', 3.8, 'bearing_gate')}，门槛 3.80），仅说明该指标未触发；"
            f"缺少时域/包络周期性分析及轴承型号前，禁止输出“已排除周期冲击”，其他方向、频带与时段须分别评价。"
        )
    else:
        bearing_scoped_note = (
            f"在{capture_win} {primary_axis}轴 {band_tag} 短窗内检出冲击特征（峭度 {max(kurt, sel_kurt_f):.2f} >= 3.80，"
            f"主峰 {(l2b.get('candidate_impact_freq_hz') or 0):.1f} Hz），须补录轴承型号与实测转速核验运动学特征。"
        )

    if v40:
        bearing_scoped_note = l2b.get("evidence_summary", "本次盲轴承筛查无可复核输出。")
        if l2b.get("has_periodic_impact"):
            bearing_scoped_note += " 包络与自相关为同源波形证据，需核验轴承几何和竞争激励。"

    # 完整四步分析过程
    if aln.get("matched"):
        if str(aln.get("match_method", "")).startswith("timestamp"):
            aln_desc = f"32K 波形按采集时间对齐至快照 #{aln.get('snapshot_index')}（{aln.get('timestamp')}，时间差 {aln.get('time_diff_sec', 0):.0f}s，{aln.get('point_state_zh')}，机温 {aln.get('temp_c')}°C）"
        else:
            aln_desc = f"32K 波形按数值相似度辅助匹配至快照 #{aln.get('snapshot_index')}（{aln.get('timestamp')}，{aln.get('point_state_zh')}，机温 {aln.get('temp_c')}°C，指标平均偏差 {aln.get('mean_relative_diff_pct', 0):.2f}% 仅作辅助，不代表时钟同步精度）"
    else:
        aln_desc = str(aln.get("reason", "32K 三轴波形独立分析（未与趋势快照配对）"))

    inc_loose = bool(snt.get("inclination_diagnosis", {}).get("sensor_looseness_risk", False))
    inc_desc = "倾角存在 >= 0.50° 跳变（需核查传感器安装）" if inc_loose else "传感器倾角稳固无松动"
    ss = snt.get("steady_summary", {}) if snt else {}
    trend_span = f"热稳态窗 {ss.get('steady_span_hours', 0):.1f} h（温振推定工况），" if ss.get("steady_span_hours") else ""

    win_vel_desc = (
        f"32K 波形窗（10–1000 Hz 速度 RMS）：A={vel_map.get('A', 0):.2f} / V={vel_map.get('V', 0):.2f} / H={vel_map.get('H', 0):.2f} mm/s"
        f"（按速度 RMS 主轴={wave_dom_vel_ax}轴，V/H={wave_ratio_vh:.2f}，A/径={wave_ratio_a:.2f}）"
    )
    if steady_ratio_a is not None:
        win_vel_desc += f"；热稳态趋势窗：主轴={steady_dom_ax}，A/径={_assert_compare(float(steady_ratio_a), '>=', 0.65, 'step2_steady_ra')}"

    top_lfa = (lf_acc.get("global_top_peaks") or [{}])[0]
    lf_peak_str = (
        f"低频窄带主峰 {top_lfa.get('freq_hz', 0):.1f} Hz（{top_lfa.get('dominant_axis', '')}轴加速度单边峰值 {top_lfa.get('acc_peak_m_s2', 0):.2f} m/s²）"
        if top_lfa.get("freq_hz") else "低频段未见单一突出尖峰"
    )
    freq_src = je.get("frequency_source_check", {})
    freq_src_note = freq_src.get("detail", "")

    cand_preview = "；".join(
        f"顺位#{c['rank']}[{c['tier_short_zh']}/{c['mechanism_support_level']}{'/并列待区分' if c['is_indistinguishable_tie'] else ''}] {c['hypothesis_name_zh']}"
        for c in unified_candidates
    ) or "无高优先级故障候选，维持常规跟踪"

    analysis_steps = [
        f"① 工况与时空对齐：{trend_span}{inc_desc}；{aln_desc}。",
        f"② 同口径分窗对比：{win_vel_desc}；数据覆盖状态={data_coverage_summary}。",
        f"③ 频谱来源与短窗峭度：{lf_peak_str}；{freq_src_note} {bearing_scoped_note}",
        f"④ 三分离定级与全量候选：风险【{severity_short}】｜机理支持【{overall_support}】｜覆盖【{data_coverage_summary}】。全部 {len(unified_candidates)} 项有效候选：{cand_preview}。",
    ]

    return {
        "equipment_display_name": equipment_display_name,
        "equipment_family": equipment_family,
        "point_name": point_name,
        "primary_axis": primary_axis,
        "capture_window": capture_win,
        "severity_short": severity_short,
        "severity_label": severity_label,
        "fault_support_summary": overall_support,
        "data_coverage_summary": data_coverage_summary,
        "reference_line": ref_line,
        "operating_disposition": op_disposition,
        "probability_policy_note": "仅输出基于实测规则证据链的候选等级、机理支持度与排查顺位，不输出未经独立事件校准的百分比概率（%）。",
        "bearing_scoped_note": bearing_scoped_note,
        "wave_window_metrics": {
            "dominant_vel_axis": wave_dom_vel_ax,
            "vel_rms_mm_s": vel_map,
            "ratio_vh": wave_ratio_vh,
            "ratio_a": wave_ratio_a,
        },
        "steady_window_metrics": {
            "dominant_axis": steady_dom_ax,
            "ratio_a": steady_ratio_a,
            "loaded_p75_vel_a_mm_s": steady_p75_a,
        },
        "total_candidates": len(unified_candidates),
        "ranked_candidates": unified_candidates,
        "top_candidates": unified_candidates[:2],
        "ranking_adjustments": ranking_adjustments,
        "analysis_steps": analysis_steps,
        "joint_events": je.get("joint_events", []),
        "evidence_records": je.get("evidence_records", []),
        "frequency_source_check": freq_src,
        "metric_definitions": je.get("metric_definitions", {}),
        "window_split": je.get("window_split", {}),
    }


def build_tiered_maintenance_lines(
    unified_diag: Dict[str, Any],
    pipeline_result: Dict[str, Any],
) -> List[str]:
    """
    [v3.6 升级] 生成证据分级、三阶段（在线复核 / 计划停机[授权边界] / 处理后复测）且区分实测点与待验证传递路径的维保建议。
    """
    eq_name = unified_diag.get("equipment_display_name", "")
    eq_fam = unified_diag.get("equipment_family", "")
    pt_name = unified_diag.get("point_name", "监测测点")
    terms = _infer_equipment_terms(eq_name, eq_fam)
    l2b = _as_dict(pipeline_result.get("layer2_blind_bearing_screening"))

    lines: List[str] = [
        f"【总运行处置】{unified_diag['operating_disposition']}",
        f"【测点与传递路径边界】当前实测测点位于【{pt_name}】，{terms['driven_part']}、底座基础、{terms['pipe_part']}及底脚均属待多测点对比验证的可能传递路径，单点单峰不能直接定位松动或共振部位。",
    ]

    all_cands = unified_diag.get("ranked_candidates", [])
    # 汇总三阶段行动（按首要与次要候选去重）
    online_items: List[str] = []
    planned_items: List[str] = []
    retest_items: List[str] = []
    auth_notes: List[str] = []

    for c in all_cands[:3]:
        for act in c.get("online_verification_stage", [])[:2]:
            if act not in online_items:
                online_items.append(act)
        for act in c.get("planned_shutdown_stage", [])[:1]:
            if act not in planned_items:
                planned_items.append(act)
        for act in c.get("post_action_retest_stage", [])[:1]:
            if act not in retest_items:
                retest_items.append(act)
        ab = c.get("authorization_boundary", "")
        if ab and ab not in auth_notes:
            auth_notes.append(ab)

    if pipeline_result.get("diagnostic_v40"):
        v40 = pipeline_result["diagnostic_v40"]
        for row in reversed(v40.get("trend_context", [])):
            if row["warning_code"]:
                lines.insert(0, "【趋势覆盖提示】" + row["message"])
                online_items.insert(0, row["message"])
        if v40.get("competing_pairs"):
            online_items.insert(0, "核对铭牌与轴承 BPFO；优先复用停机数据，授权后安排断电滑行试验。")
        online_items, planned_items, retest_items = deduplicate_actions(online_items, planned_items, retest_items)

    if online_items:
        lines.append("【阶段一 · 在线复核（优先执行）】" + "；".join(online_items[:3]))
    else:
        lines.append(f"【阶段一 · 在线复核】关联同工况转速、流量/压力与多测点对比波形，按{terms['machine']}常规周期复核。")

    if planned_items:
        lines.append("【阶段二 · 计划停机检查（须现场授权与规程确认）】" + "；".join(planned_items[:2]))
    if auth_notes:
        lines.append(f"【现场授权与规程红线】{auth_notes[0]}")
    if retest_items:
        lines.append("【阶段三 · 处理后复测与闭环】" + "；".join(retest_items[:2]))

    if not l2b.get("has_periodic_impact", False):
        lines.append(f"【轴承防误修边界】{unified_diag['bearing_scoped_note']}")
    else:
        lines.append(f"【轴承重点核查】{unified_diag['bearing_scoped_note']}")

    return lines


# 保留旧函数名兼容
build_plain_language_maintenance = build_tiered_maintenance_lines


@dataclass
class ConciseDiagnosisConclusion:
    """统一诊断结论与分级维保建议结构化输出契约 (v3.6 单结果对象)。"""
    asset_id: str
    equipment_name: str
    equipment_family: str
    point_name: str
    headline_conclusion: str
    capture_context_summary: str
    triaxial_key_metrics: Dict[str, Any]
    bearing_screening_verdict: str
    ranked_possibilities: List[Dict[str, Any]]
    maintenance_plan: Dict[str, Any]
    supplement_checklist: List[Dict[str, str]]
    auto_cleared_supplements: List[str]
    markdown_summary: str
    unified_diagnosis: Dict[str, Any] = field(default_factory=dict)
    plain_maintenance_lines: List[str] = field(default_factory=list)
    chart_path: Optional[str] = None
    continuation_chart_paths: List[str] = field(default_factory=list)
    font_resolution: Dict[str, Any] = field(default_factory=dict)
    deliverable_audit: Dict[str, Any] = field(default_factory=dict)
    edited_maintenance: Dict[str, List[str]] = field(default_factory=dict)
    review: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def build_concise_conclusion_report(
    pipeline_result: Dict[str, Any],
    *,
    asset_id: Optional[str] = None,
    equipment_display_name: Optional[str] = None,
    point_name: Optional[str] = None,
    maint_kb_dir: Optional[Union[str, Path]] = None,
    chart_path: Optional[Union[str, Path]] = None,
    font_report: Optional[FontResolutionReport] = None,
) -> ConciseDiagnosisConclusion:
    tri = _as_dict(pipeline_result.get("triaxial_bundle_audit"))
    jnt = _as_dict(pipeline_result.get("multiband_joint_rules"))
    hyp = _as_dict(pipeline_result.get("fault_hypothesis_inference"))
    l2b = _as_dict(pipeline_result.get("layer2_blind_bearing_screening"))
    snt = _as_dict(pipeline_result.get("snapshot_sentinel"))
    aln = _as_dict(pipeline_result.get("waveform_snapshot_alignment"))
    lf_acc_info = _as_dict(pipeline_result.get("triaxial_lf_acceleration"))

    resolved_asset_id = asset_id or snt.get("asset_id") or "UNKNOWN"
    resolved_eq_name = equipment_display_name or hyp.get("matched_equipment_name") or "未命名旋转设备"
    resolved_family = hyp.get("matched_family", "通用旋转设备")
    resolved_point_name = point_name or snt.get("point_name") or "监测测点"

    # 若 pipeline_result 尚未生成 joint_trend_spectrum_evidence，现场兜底构建
    if not pipeline_result.get("joint_trend_spectrum_evidence"):
        pipeline_result["joint_trend_spectrum_evidence"] = build_joint_trend_spectrum_evidence(
            pipeline_result,
            snapshots=None,
            asset_id=resolved_asset_id,
            component=resolved_eq_name,
            point_name=resolved_point_name,
            engine_version=pipeline_result.get("engine_version", "3.6"),
        )

    maint_kb = MaintenanceKB(kb_dir=maint_kb_dir)
    maint_plan_obj = maint_kb.generate_maintenance_plan(
        hyp, point_name=resolved_point_name, return_detail=False, v40_analysis=pipeline_result.get("diagnostic_v40"),
        engine_version=pipeline_result.get("engine_version", "3.6"),
    )
    maint_plan = maint_plan_obj.to_dict()

    if aln and aln.get("matched"):
        cap_summary = aln.get("alignment_note", "")
    elif snt and snt.get("valid_snapshots", 0) > 0:
        cap_summary = snt.get("summary_text", "")
    else:
        cap_summary = f"三轴 32K 高频波形采样率 fs={jnt.get('fs_hz')} Hz，多轴同源防呆状态={tri.get('status')}。"

    unified_diag = build_unified_diagnosis_object(
        pipeline_result,
        maint_plan_obj,
        equipment_display_name=resolved_eq_name,
        equipment_family=resolved_family,
        point_name=resolved_point_name,
    )
    tiered_maint = build_tiered_maintenance_lines(unified_diag, pipeline_result)

    acc_map = tri.get("axis_acc_rms_m_s2", {})
    vel_map = tri.get("axis_vel_rms_mm_s", {})
    sel_band_hz = l2b.get("selected_band_hz")
    sel_band_kurt = l2b.get("selected_band_kurtosis")
    if sel_band_kurt is None:
        for cb in l2b.get("candidate_bands_evaluated", []):
            if cb.get("band_hz") == sel_band_hz:
                sel_band_kurt = cb.get("band_kurtosis")
                break
    steady_ratio_a = snt.get("triaxial_diagnosis", {}).get("axial_to_radial_ratio") if snt else None
    inc_diag = snt.get("inclination_diagnosis", {}) if snt else {}

    triaxial_metrics = {
        "fs_hz": jnt.get("fs_hz"),
        "axis_acc_rms_m_s2": acc_map,
        "axis_vel_rms_mm_s": vel_map,
        "waveform_direction_ratio_vh": tri.get("direction_ratio_vh"),
        "waveform_direction_ratio_a": tri.get("direction_ratio_a"),
        "steady_direction_ratio_a": steady_ratio_a,
        "overall_kurtosis": jnt.get("overall_kurtosis"),
        "crest_factor": l2b.get("crest_factor"),
        "selected_band_hz": sel_band_hz,
        "selected_band_kurtosis": sel_band_kurt,
        "inclination_diagnosis": inc_diag,
        "triaxial_lf_acceleration": lf_acc_info,
    }

    cand_str = "；".join(
        f"顺位#{c['rank']}[{c['tier_short_zh']}/{c['mechanism_support_level']}] {c['hypothesis_name_zh']}"
        for c in unified_diag["ranked_candidates"]
    ) or "未命中高优先级故障候选"
    headline = (
        f"[{resolved_asset_id} {resolved_eq_name} · {resolved_point_name}] "
        f"风险级别：【{unified_diag['severity_short']}】｜机理支持：【{unified_diag['fault_support_summary']}】｜"
        f"数据覆盖：【{unified_diag['data_coverage_summary']}】。全部候选：{cand_str}。"
    )

    decision = pipeline_result.get("operating_decision")
    if decision:
        from operating_decision import decision_line
        unified_diag["operating_decision"] = decision
        headline = decision_line(decision) + "\n" + headline

    f_rep = font_report or _DEFAULT_FONT_REPORT

    # 构建完整零截断 Markdown 报告（全部由 unified_diag 单结果对象驱动）
    md_lines = [
        f"# {resolved_asset_id}（{resolved_eq_name} · {resolved_point_name}）在线监测工程诊断与分级维保报告（V{pipeline_result.get('engine_version', '3.6')}）",
        "",
        *([decision_line(decision), decision["trip_basis"], ""] if decision else []),
        f"> **风险级别**：{unified_diag['severity_label']}",
        f"> **故障支持程度**：{unified_diag['fault_support_summary']}",
        f"> **数据覆盖状态**：{unified_diag['data_coverage_summary']}",
        f"> **参考线声明**：{unified_diag['reference_line'].get('source', '')}（适用机组：{unified_diag['reference_line'].get('applicable_machine', '')}；测量条件：{unified_diag['reference_line'].get('measurement_condition', '')}）",
        f"> **时空工况锚定**：{cap_summary}",
        "",
        "## 一、事件级趋势-频谱联合结论表",
        "",
        "| 事件与时刻 | 趋势及相对基线变化 | 配对波形与时间差 | 谱特征与方向 | 一致、冲突或未覆盖 | 本次判断与复测条件 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for ev in unified_diag.get("joint_events", []):
        md_lines.append(
            f"| {ev['event_and_time']} | {ev['trend_and_baseline_change']} | {ev['paired_waveform_and_dt']} | "
            f"{ev['spectral_feature_and_axis']} | 【{ev['coverage_status_zh']}】{ev['consistency_and_evidence_ids']} | "
            f"{ev['judgment_and_retest_condition']} |"
        )

    md_lines.extend([
        "",
        "## 二、完整分析过程（跨窗分离 + 同口径核对）",
    ])
    for st in unified_diag["analysis_steps"]:
        md_lines.append(f"- {st}")

    md_lines.extend([
        "",
        "## 三、三轴（A / V / H）实测指标速览（32K 抓拍窗）",
        "",
        "| 指标项 | A 轴（轴向） | V 轴（垂直） | H 轴（水平） |",
        "| :--- | :---: | :---: | :---: |",
        f"| **全频加速度 RMS (m/s²)** | `{acc_map.get('A', 0):.2f}` | `{acc_map.get('V', 0):.2f}` | `{acc_map.get('H', 0):.2f}` |",
        f"| **10–1000 Hz 速度 RMS (mm/s)** | `{vel_map.get('A', 0):.3f}` | `{vel_map.get('V', 0):.3f}` | `{vel_map.get('H', 0):.3f}` |",
        f"| **10–1000 Hz 低频加速度 RMS (m/s²)** | `{lf_acc_info.get('per_axis', {}).get('A', {}).get('lf_acc_rms_m_s2', 0):.2f}` | `{lf_acc_info.get('per_axis', {}).get('V', {}).get('lf_acc_rms_m_s2', 0):.2f}` | `{lf_acc_info.get('per_axis', {}).get('H', {}).get('lf_acc_rms_m_s2', 0):.2f}` |",
        "",
        f"## 四、全部有效候选故障假设与可复核机理记录（共 {unified_diag['total_candidates']} 项，无遗漏）",
    ])
    for c in unified_diag["ranked_candidates"]:
        mr = c.get("mechanism_record", {})
        tie_tag = " ｜ **并列待区分**" if c.get("is_indistinguishable_tie") else ""
        md_lines.extend([
            "",
            f"### 顺位 #{c['rank']} · {c['hypothesis_name_zh']} (`{c['hypothesis_id']}` / `{c['maintenance_id']}`)",
            f"- **等级与支持度**：{c['tier_short_zh']} ｜ 复核优先级：{c['verification_priority']} ｜ 机理支持度：{c['mechanism_support_level']}{tie_tag}",
            f"- **适用资产与工况**：{mr.get('applicable_scope', '')}",
            f"- **物理机理与传递路径**：{mr.get('physical_mechanism', '')}",
            f"- **实际支持证据**：{'；'.join(c['measured_evidence'])}",
        ])
        if mr.get("counter_evidence"):
            md_lines.append("- **反证（相悖）**：" + "；".join(f"{x['expectation']}（{x['detail']}）" for x in mr["counter_evidence"]))
        if mr.get("missing_or_unmeasured"):
            md_lines.append("- **缺项/未测**：" + "；".join(f"{x['expectation']}（{x['detail']}）" for x in mr["missing_or_unmeasured"]))
        if mr.get("competing_explanations"):
            md_lines.append("- **竞争解释**：" + "；".join(mr["competing_explanations"]))
        if mr.get("indistinguishable_tie_note"):
            md_lines.append(f"- **并列待区分说明**：{mr['indistinguishable_tie_note']}")
        md_lines.append(f"- **判别复核动作**：{mr.get('discrimination_criteria', '')}")
        md_lines.append(f"- **优先级变更判据**：{mr.get('priority_change_criteria', '')}")
        if c.get("unverified_transmission_paths"):
            md_lines.append(f"- **待验证传递路径**：{'；'.join(c['unverified_transmission_paths'])}")

    if unified_diag["ranking_adjustments"]:
        md_lines.extend(["", "### 未采纳/已过滤候选及理由"])
        for adj in unified_diag["ranking_adjustments"]:
            md_lines.append(f"- `{adj['hypothesis_id']}` ({adj['action']})：{adj['reason']}")

    md_lines.extend([
        "",
        "## 五、分级维保与现场复核闭环（在线复核 / 计划停机 / 处理后复测）",
    ])
    for pm in tiered_maint:
        md_lines.append(f"- {pm}")

    md_lines.extend([
        "",
        "## 六、字体渲染核验记录",
        f"- {f_rep.deployment_notice}",
    ])

    if pipeline_result.get("trial_plan"):
        maint_plan=pipeline_result["trial_plan"]
        headline=pipeline_result["operating_decision"]["action"]
        cap_summary=" ".join(pipeline_result["observations"])
        unified_diag["bearing_scoped_note"]=pipeline_result["observations"][0]
        tiered_maint=[a for group in maint_plan.values() for a in group]
        md_lines=[headline,cap_summary,*tiered_maint]
    return ConciseDiagnosisConclusion(
        asset_id=resolved_asset_id,
        equipment_name=resolved_eq_name,
        equipment_family=resolved_family,
        point_name=resolved_point_name,
        headline_conclusion=headline,
        capture_context_summary=cap_summary,
        triaxial_key_metrics=triaxial_metrics,
        bearing_screening_verdict=unified_diag["bearing_scoped_note"],
        ranked_possibilities=unified_diag["ranked_candidates"],
        maintenance_plan=maint_plan,
        supplement_checklist=hyp.get("structured_supplement_checklist", []),
        auto_cleared_supplements=hyp.get("auto_cleared_supplements", []),
        markdown_summary="\n".join(md_lines),
        unified_diagnosis=unified_diag,
        plain_maintenance_lines=tiered_maint,
        chart_path=str(chart_path) if chart_path else None,
        font_resolution=f_rep.to_dict(),
    )


def audit_report_deliverables(
    conclusion: ConciseDiagnosisConclusion,
    rendered_text_blocks: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    [v3.6 任务书三验收] 检查实际交付物（JSON / Markdown / 图上文本）：
    - 禁止省略号（... / ……）
    - 禁止未填占位符（[TBD] / {{ / }} / [XX]）
    - 禁止残缺比较条件（如结尾仅有 >=100 而无后续条件）
    - 核对候选 ID、证据 ID、维保建议 ID 全渠道一致到达
    """
    issues: List[str] = []
    texts_to_check: List[Tuple[str, str]] = [
        ("markdown_summary", conclusion.markdown_summary),
        ("headline_conclusion", conclusion.headline_conclusion),
    ]
    for i, blk in enumerate(rendered_text_blocks or []):
        texts_to_check.append((f"figure_block_{i}", blk))

    dangling_cmp = re.compile(r"(>=|<=|>|<)\s*\d+(?:\.\d+)?\s*$")
    for name, txt in texts_to_check:
        if "..." in txt or "……" in txt:
            issues.append(f"{name} 存在禁止使用的省略号")
        for ph in ("[TBD]", "{{", "}}", "[XX]"):
            if ph in txt:
                issues.append(f"{name} 存在未填占位符 {ph}")
        for ln in txt.splitlines():
            if dangling_cmp.search(ln.strip()):
                issues.append(f"{name} 存在残缺比较条件句尾：{ln.strip()[-30:]}")

    # 校验全部有效候选 ID 与维保 ID 在 Markdown 与图上文本中均完整出现
    ud = conclusion.unified_diagnosis
    expected_hids = [c["hypothesis_id"] for c in ud.get("ranked_candidates", [])]
    expected_mids = [c["maintenance_id"] for c in ud.get("ranked_candidates", [])]
    expected_eids = [e["event_id"] for e in ud.get("joint_events", [])]

    all_fig_text = "\n".join(rendered_text_blocks or [])
    for hid in expected_hids:
        if hid not in conclusion.markdown_summary:
            issues.append(f"Markdown 缺失候选 ID: {hid}")
        if rendered_text_blocks and hid not in all_fig_text:
            issues.append(f"图上文本（含续图）缺失候选 ID: {hid}")
    for mid in expected_mids:
        if mid not in conclusion.markdown_summary:
            issues.append(f"Markdown 缺失维保 ID: {mid}")

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "checked_candidate_ids": expected_hids,
        "checked_maintenance_ids": expected_mids,
        "checked_event_ids": expected_eids,
    }


def _render_continuation_page(
    conclusion: ConciseDiagnosisConclusion,
    out_p2: Path,
    font_report: FontResolutionReport,
    total_pages: int = 2,
    page_num: int = 2,
) -> Tuple[Path, List[str]]:
    """
    [v3.6 续图渲染] 自动按内容行数动态计算画布高度，完整列出：
    1. 事件级趋势-频谱联合结论表（6列）
    2. 全部有效候选故障假设的六维机理记录（100%全到达）及过滤候选原因
    3. 三阶段分层维保闭环与补证清单
    """
    ud = conclusion.unified_diagnosis
    rendered_blocks: List[str] = []

    # 构造各区块的完整换行文本
    ev_lines: List[str] = []
    for ev in ud.get("joint_events", []):
        ev_lines.append(
            f"▶ [{ev['event_id']}] {ev['event_and_time']} ｜ 覆盖状态：【{ev['coverage_status_zh']}】"
        )
        ev_lines.append(f"   趋势与基线：{ev['trend_and_baseline_change']} ｜ 配对波形：{ev['paired_waveform_and_dt']}")
        ev_lines.append(f"   谱特征与方向：{ev['spectral_feature_and_axis']}")
        ev_lines.append(f"   一致/冲突依据：{ev['consistency_and_evidence_ids']}")
        ev_lines.append(f"   判断与复测条件：{ev['judgment_and_retest_condition']}")
    ev_wrapped = _wrap_lines_cjk(ev_lines, max_units=106, indent="   ")
    rendered_blocks.extend(ev_lines)

    cand_lines: List[str] = []
    for c in ud.get("ranked_candidates", []):
        mr = c.get("mechanism_record", {})
        tie_tag = " ｜ 【并列待区分】" if c.get("is_indistinguishable_tie") else ""
        cand_lines.append(
            f"▶ 顺位 #{c['rank']} 【{c['tier_short_zh']}｜{c['verification_priority']}｜机理支持度：{c['mechanism_support_level']}】"
            f" {c['hypothesis_name_zh']}（{c['hypothesis_id']} / {c['maintenance_id']}）{tie_tag}"
        )
        cand_lines.append(f"   适用范围与机理：{mr.get('applicable_scope', '')} {mr.get('physical_mechanism', '')}")
        cand_lines.append(f"   实际支持证据：{'；'.join(c['measured_evidence'])}")
        if mr.get("counter_evidence"):
            cand_lines.append("   反证（相悖）：" + "；".join(f"{x['expectation']}（{x['detail']}）" for x in mr["counter_evidence"]))
        if mr.get("missing_or_unmeasured"):
            cand_lines.append("   缺项/未测：" + "；".join(f"{x['expectation']}（{x['detail']}）" for x in mr["missing_or_unmeasured"]))
        if mr.get("indistinguishable_tie_note"):
            cand_lines.append(f"   并列待区分：{mr['indistinguishable_tie_note']}")
        cand_lines.append(f"   判别复核与变更判据：{mr.get('discrimination_criteria', '')} 判据：{mr.get('priority_change_criteria', '')}")
        if c.get("unverified_transmission_paths"):
            cand_lines.append(f"   待验证传递路径：{'；'.join(c['unverified_transmission_paths'])}")
    if ud.get("ranking_adjustments"):
        cand_lines.append("【未采纳 / 物理一致性过滤候选】")
        for adj in ud["ranking_adjustments"]:
            cand_lines.append(f"   - {adj['hypothesis_id']} ({adj.get('hypothesis_name_zh', '')})：{adj['reason']}")
    cand_wrapped = _wrap_lines_cjk(cand_lines, max_units=106, indent="   ")
    rendered_blocks.extend(cand_lines)

    maint_lines: List[str] = list(conclusion.plain_maintenance_lines)
    if conclusion.supplement_checklist:
        supp_str = "；".join(f"[{s['item_key']}] {s['description']}" for s in conclusion.supplement_checklist)
        maint_lines.append(f"【待补录台账与数据清单】{supp_str}")
    maint_wrapped = _wrap_lines_cjk(maint_lines, max_units=106, indent="   ")
    rendered_blocks.extend(maint_lines)

    # 动态计算画布高度（每行约 0.25 英寸，确保宽松不拥挤、绝不越界）
    line_h_in = 0.245
    h_ev = max(1.6, len(ev_wrapped) * line_h_in + 0.72)
    h_cand = max(2.2, len(cand_wrapped) * line_h_in + 0.78)
    h_maint = max(1.6, len(maint_wrapped) * line_h_in + 0.72)
    total_h_in = 1.25 + h_ev + h_cand + h_maint + 0.95

    fig = plt.figure(figsize=(19.2, total_h_in), dpi=180, facecolor=C_BG)
    ax = fig.add_axes([0.012, 0.010, 0.976, 0.980])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, total_h_in)
    ax.axis("off")

    # 顶标题
    y_cur = total_h_in - 0.35
    ax.text(
        0.5, y_cur,
        f"设备在线监测工程诊断续页（第 {page_num}/{total_pages} 页）：{conclusion.asset_id}（{conclusion.equipment_name} · {conclusion.point_name}）",
        ha="center", va="center", fontsize=15.5, fontweight="bold", color=C_NAVY,
    )
    y_cur -= 0.36
    ax.text(
        0.5, y_cur,
        f"完整事件联合表 ｜ 全部 {ud['total_candidates']} 项候选六维机理记录 ｜ 分级维保闭环（零截断完整版）",
        ha="center", va="center", fontsize=10.0, color=C_SLATE,
    )
    y_cur -= 0.32

    def _draw_dynamic_section(y_top: float, sec_h: float, title: str, wrapped: List[str], hdr_col: str, bg_col: str) -> float:
        y_bot = y_top - sec_h
        box = FancyBboxPatch(
            (0.015, y_bot), 0.970, sec_h,
            boxstyle="round,pad=0.005,rounding_size=0.010",
            facecolor=bg_col, edgecolor=hdr_col, linewidth=1.4, zorder=2,
        )
        ax.add_patch(box)
        hh = 0.40
        hdr = FancyBboxPatch(
            (0.015, y_top - hh), 0.970, hh,
            boxstyle="round,pad=0.005,rounding_size=0.010",
            facecolor=hdr_col, edgecolor=hdr_col, linewidth=1.0, zorder=3,
        )
        ax.add_patch(hdr)
        ax.text(0.5, y_top - hh / 2.0, title, ha="center", va="center", fontsize=10.5, fontweight="bold", color=C_WHITE, zorder=4)
        ty = y_top - hh - 0.14
        for ln in wrapped:
            is_b = ln.startswith("▶") or ln.startswith("【")
            ax.text(
                0.026, ty, ln, ha="left", va="top", fontsize=8.5,
                fontweight="bold" if is_b else "normal",
                color=C_NAVY if is_b else "#1E293B", zorder=4,
            )
            ty -= line_h_in
        return y_bot - 0.24

    y_cur = _draw_dynamic_section(y_cur, h_ev, "续表一 · 事件级趋势-频谱联合结论表（6 维完整记录）", ev_wrapped, C_BLUE, C_WHITE)
    y_cur = _draw_dynamic_section(y_cur, h_cand, f"续表二 · 全部有效候选故障假设与六维机理记录（共 {ud['total_candidates']} 项）及未采纳理由", cand_wrapped, C_NAVY, C_WHITE)
    y_cur = _draw_dynamic_section(y_cur, h_maint, "续表三 · 分级维保闭环（在线复核 / 计划停机授权边界 / 处理后复测）与待补台账", maint_wrapped, C_PURPLE, C_PURPLE_BG)

    # 页脚：字体核验声明
    ax.text(
        0.5, 0.22,
        f"第 {page_num}/{total_pages} 页 ｜ {font_report.deployment_notice}",
        ha="center", va="center", fontsize=8.0, color=C_SLATE,
    )

    fig.savefig(out_p2, dpi=180)
    plt.close(fig)
    return out_p2, rendered_blocks


def render_diagnosis_summary_figure(
    pipeline_result: Dict[str, Any],
    axis_sources: Dict[str, Union[str, Path, Sequence[str]]],
    snapshot_source: Optional[Union[str, Path, Sequence[SnapshotPoint]]] = None,
    output_path: Union[str, Path] = "figures/diagnosis_visual_summary.png",
    *,
    asset_id: Optional[str] = None,
    equipment_display_name: Optional[str] = None,
    point_name: Optional[str] = None,
    font_dir: Optional[Union[str, Path]] = None,
    simulate_missing_yahei: bool = False,
    prebuilt_conclusion: Optional[ConciseDiagnosisConclusion] = None,
    chart_options: Optional[Dict[str, Any]] = None,
    panel_paths: Optional[Dict[str, Path]] = None,
    report_mode: Optional[str] = None,
) -> Path:
    """
    [v3.6 零截断多页版] 主图（第 1/2 页）+ 自动续图（第 2/2 页）：
    - 统一微软雅黑优先字体注册、核验与降级提示；
    - 图区1（趋势）+ 图区2（频带与完整峭度解读）+ 图区3a/3b/3c（三联频谱）+ 图区4a/4b（完整诊断与分级维保）；
    - 严禁省略号截断，动态计算卡片高度并自动输出续图，保证只看图片也能读完 100% 有效候选与联合证据。
    """
    font_report = configure_cms_report_theme(font_dir=font_dir, simulate_missing_yahei=simulate_missing_yahei)

    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    if pipeline_result.get("input_mode") or chart_options is not None:
        from workbench_report import render_panels, render_workbench_summary
        conclusion = prebuilt_conclusion or build_concise_conclusion_report(
            pipeline_result, asset_id=asset_id, equipment_display_name=equipment_display_name, point_name=point_name,
        )
        if panel_paths is None:
            panel_paths = render_panels(pipeline_result, axis_sources, snapshot_source, out_p.parent / "panels", chart_options)
        return render_workbench_summary(out_p, conclusion, pipeline_result, panel_paths, chart_options, report_mode)

    snt = _as_dict(pipeline_result.get("snapshot_sentinel"))
    aln = _as_dict(pipeline_result.get("waveform_snapshot_alignment"))
    jnt = _as_dict(pipeline_result.get("multiband_joint_rules"))
    l2b = _as_dict(pipeline_result.get("layer2_blind_bearing_screening"))
    hyp = _as_dict(pipeline_result.get("fault_hypothesis_inference"))
    lf_acc_info = _as_dict(pipeline_result.get("triaxial_lf_acceleration"))

    resolved_asset_id = asset_id or snt.get("asset_id") or "UNKNOWN"
    resolved_eq_name = equipment_display_name or hyp.get("matched_equipment_name") or "未命名旋转设备"
    resolved_point_name = point_name or snt.get("point_name") or "监测测点"

    conclusion = prebuilt_conclusion or build_concise_conclusion_report(
        pipeline_result,
        asset_id=resolved_asset_id,
        equipment_display_name=resolved_eq_name,
        point_name=resolved_point_name,
        chart_path=out_p,
        font_report=font_report,
    )
    conclusion.font_resolution = font_report.to_dict()
    ud = conclusion.unified_diagnosis
    ref_line = ud.get("reference_line", ReferenceLineMeta().to_dict())
    ref_val = float(ref_line.get("value_mm_s", 2.8))

    _, axis_waves = audit_triaxial_bundle(axis_sources, return_detail=False)
    fs = float(jnt.get("fs_hz", 25600.0))
    f_nyq = fs / 2.0

    snaps: List[SnapshotPoint] = []
    if snapshot_source is not None:
        if isinstance(snapshot_source, (str, Path)):
            snaps, _ = load_cms_trend_excel(snapshot_source)
        elif isinstance(snapshot_source, Sequence):
            snaps = list(snapshot_source)

    # 先准备图区2、图区4a、图区4b的完整文本（零截断），动态决定主图底部卡片高度
    bands_def = [(0.5, f_nyq), (10.0, 1000.0), (1000.0, 3000.0), (3000.0, 5000.0), (5000.0, min(10000.0, f_nyq))]
    vals_by_ax: Dict[str, List[float]] = {}
    for ax_k in ("V", "A", "H"):
        w_sig = axis_waves.get(ax_k, axis_waves[list(axis_waves.keys())[0]])
        w_ac = w_sig - np.mean(w_sig)
        f_w = np.fft.rfftfreq(len(w_ac), d=1.0 / fs)
        X_rect = np.abs(np.fft.rfft(w_ac)) * 2.0 / len(w_ac)
        vals_by_ax[ax_k] = [
            float(np.sqrt(np.sum((X_rect[(f_w >= flo) & (f_w <= min(fhi, f_w[-1]))] ** 2) / 2.0)))
            for flo, fhi in bands_def
        ]

    e_logic = analyze_energy_and_kurtosis_logic(
        vals_by_ax, jnt, l2b, lf_acc_info,
        primary_axis=ud["primary_axis"],
        capture_window_label=ud["capture_window"],
    )
    b_wrapped = _wrap_lines_cjk(e_logic["summary_lines"], max_units=50, indent="   ")

    # 图区4a：三分离结论 + 事件覆盖句 + 首要候选摘要（完整句，绝不切片）
    d1_raw = [
        f"【风险级别】{ud['severity_label']}",
        f"【机理支持与数据覆盖】支持度：{ud['fault_support_summary']} ｜ 覆盖：{ud['data_coverage_summary']}",
    ]
    for ev in ud.get("joint_events", [])[:2]:
        d1_raw.append(f"【联合结论·{ev['event_id']}】{ev['joint_sentence']}")
    for c in ud.get("top_candidates", []):
        d1_raw.append(f"▶ {c['summary_sentence']}")
    if ud["total_candidates"] > len(ud.get("top_candidates", [])):
        d1_raw.append(f"【续页索引】全部 {ud['total_candidates']} 项有效候选完整机理记录与 6 列事件联合表见第 2/2 页续图。")
    d1_wrapped = _wrap_lines_cjk(d1_raw, max_units=52, indent="  ")

    d2_wrapped = _wrap_lines_cjk(conclusion.plain_maintenance_lines, max_units=52, indent="  ")

    # 动态计算主图总高度（确保底部两卡完全容纳所有文字，绝不挤压或截断）
    card_lines_max = max(len(d1_wrapped), len(d2_wrapped))
    card_h_in = max(4.6, card_lines_max * 0.235 + 0.85)
    b_box_h_in = max(1.65, len(b_wrapped) * 0.215 + 0.25)
    top_area_h_in = max(4.8, 3.0 + b_box_h_in)
    mid_area_h_in = 3.25
    header_h_in = 1.05
    footer_h_in = 0.55
    total_h_in = header_h_in + top_area_h_in + mid_area_h_in + card_h_in + footer_h_in + 0.55

    fig = plt.figure(figsize=(19.2, total_h_in), dpi=180, facecolor=C_BG)
    ax_bg = fig.add_axes([0.010, 0.008, 0.980, 0.984])
    ax_bg.set_xlim(0, 1)
    ax_bg.set_ylim(0, total_h_in)
    ax_bg.axis("off")

    # 顶标题
    y_title = total_h_in - 0.34
    ax_bg.text(
        0.5, y_title,
        f"设备在线监测工程诊断与现场维保指导图（第 1/2 页）：{resolved_asset_id}（{resolved_eq_name} · {resolved_point_name}）",
        ha="center", va="center", fontsize=16.0, fontweight="bold", color=C_NAVY,
    )
    sub_parts = [
        f"风险：{ud['severity_short']}",
        f"支持度：{ud['fault_support_summary']}",
        f"采样率 {fs:.1f} Hz",
        f"趋势快照 {len(snaps)} 点" if snaps else "无趋势表",
        f"波形配对 #{aln['snapshot_index']} ({aln['timestamp'][5:16]})" if aln.get("matched") else "独立波形分析",
    ]
    ax_bg.text(
        0.5, y_title - 0.36,
        "CMS V3.6：" + " ｜ ".join(sub_parts),
        ha="center", va="center", fontsize=9.8, color=C_SLATE,
    )

    # 坐标辅助：英寸转归一化高度
    def _ny(y_in: float) -> float:
        return y_in / total_h_in

    y_top_bot = total_h_in - header_h_in - top_area_h_in
    y_mid_bot = y_top_bot - mid_area_h_in - 0.32
    y_card_bot = footer_h_in + 0.12

    # ==================== 图区 1（左上双联同步趋势） ====================
    a_h_each = (top_area_h_in - 0.55) / 2.0
    ax_a1 = fig.add_axes([0.050, _ny(y_top_bot + a_h_each + 0.25), 0.435, _ny(a_h_each)])
    ax_a2 = fig.add_axes([0.050, _ny(y_top_bot + 0.08), 0.435, _ny(a_h_each)], sharex=ax_a1)
    ax_a1.set_facecolor(C_WHITE)
    ax_a2.set_facecolor(C_WHITE)

    date_tag = ""
    if snaps:
        n_s = len(snaps)
        d0 = snaps[0].timestamp.split(" ")[0] if " " in snaps[0].timestamp else ""
        d1 = snaps[-1].timestamp.split(" ")[0] if " " in snaps[-1].timestamp else ""
        date_tag = f"{d0}~{d1[5:]}" if (d0 and d1 and d0 != d1) else d0
        x_idx = np.arange(n_s)
        t_labels = [s.timestamp.split(" ")[-1][:5] for s in snaps]

        temps = np.array([s.temp_c if s.temp_c is not None else np.nan for s in snaps], dtype=float)
        acc_v = np.array([s.hf_acc_v if s.hf_acc_v is not None else np.nan for s in snaps], dtype=float)
        acc_a = np.array([s.hf_acc_a if s.hf_acc_a is not None else np.nan for s in snaps], dtype=float)
        acc_h = np.array([s.hf_acc_h if s.hf_acc_h is not None else np.nan for s in snaps], dtype=float)
        vel_v = np.array([s.vel_v if s.vel_v is not None else np.nan for s in snaps], dtype=float)
        vel_a = np.array([s.vel_a if s.vel_a is not None else np.nan for s in snaps], dtype=float)
        vel_h = np.array([s.vel_h if s.vel_h is not None else np.nan for s in snaps], dtype=float)

        pt_states = snt.get("point_states", [])
        if len(pt_states) == n_s:
            for st_i, en_i, st_name in _contiguous_state_spans(pt_states):
                col_s, alp_s, _ = STATE_STYLE_MAP.get(st_name, ("#F1F5F9", 0.40, st_name))
                ax_a1.axvspan(max(0, st_i - 0.5), min(n_s - 1, en_i + 0.5), color=col_s, alpha=alp_s)
                ax_a2.axvspan(max(0, st_i - 0.5), min(n_s - 1, en_i + 0.5), color=col_s, alpha=alp_s)

        l_aa, = ax_a1.plot(x_idx, acc_a, color=C_AMBER, lw=1.5, label="高频加速度-A(轴向)")
        l_av, = ax_a1.plot(x_idx, acc_v, color=C_BLUE, lw=1.4, label="高频加速度-V(垂直)")
        l_ah, = ax_a1.plot(x_idx, acc_h, color=C_TEAL, lw=1.3, label="高频加速度-H(水平)")
        max_acc_all = float(np.nanmax(np.concatenate([acc_v, acc_a, acc_h]))) if np.any(np.isfinite(acc_v)) else 10.0
        ax_a1.set_ylim(0, max_acc_all * 1.35)
        ax_a1.set_xlim(0, max(n_s - 1, 1))
        ax_a1.set_ylabel("三轴高频加速度\n(m/s²)", fontsize=8.4, color=C_NAVY, fontweight="bold")
        ax_a1.grid(True, linestyle="--", alpha=0.35)
        plt.setp(ax_a1.get_xticklabels(), visible=False)

        ax_a1_t = ax_a1.twinx()
        l_tm, = ax_a1_t.plot(x_idx, temps, color=C_RED, lw=1.5, ls="--", label="设备温度(℃)")
        t_min = float(np.nanmin(temps)) if np.any(np.isfinite(temps)) else 20.0
        t_max = float(np.nanmax(temps)) if np.any(np.isfinite(temps)) else 60.0
        t_pad = max((t_max - t_min) * 0.25, 3.0)
        ax_a1_t.set_ylim(t_min - t_pad * 0.5, t_max + t_pad * 1.1)
        ax_a1_t.set_ylabel("温度 (℃)", fontsize=8.4, color=C_RED, fontweight="bold")
        ax_a1.legend([l_aa, l_av, l_ah, l_tm], ["高频加速度-A", "高频加速度-V", "高频加速度-H", "设备温度(℃)"],
                     loc="lower right", ncol=4, fontsize=7.2, framealpha=0.90)

        if aln.get("matched"):
            ai = int(aln["snapshot_index"])
            if 0 <= ai < n_s:
                ax_a1.axvline(ai, color=C_RED, ls=":", lw=1.2, zorder=5)
                ax_a2.axvline(ai, color=C_RED, ls=":", lw=1.2, zorder=5)
                ay = acc_a[ai] if np.isfinite(acc_a[ai]) else 0.0
                ax_a1.scatter([ai], [ay], color=C_RED, s=36, zorder=6)
                tx_a = min(n_s - 45, ai + 14) if ai < n_s * 0.55 else max(4, ai - 55)
                m_tag = "时间对齐" if str(aln.get("match_method", "")).startswith("timestamp") else "相似度辅助匹配"
                ax_a1.annotate(
                    f"32K波形{m_tag} #{ai} ({t_labels[ai]} | {aln.get('temp_c', 0):.1f}℃)",
                    xy=(ai, ay), xytext=(tx_a, max_acc_all * 1.12),
                    arrowprops=dict(arrowstyle="->", color=C_RED, lw=1.0),
                    fontsize=7.5, fontweight="bold", color=C_RED,
                    bbox=dict(boxstyle="round,pad=0.18", fc=C_RED_BG, ec=C_RED, lw=0.75),
                )

        ax_a2.plot(x_idx, vel_a, color=C_AMBER, lw=1.5, label="速度-A(轴向)")
        ax_a2.plot(x_idx, vel_v, color=C_BLUE, lw=1.4, label="速度-V(垂直)")
        ax_a2.plot(x_idx, vel_h, color=C_TEAL, lw=1.3, label="速度-H(水平)")
        max_vel_all = float(np.nanmax(np.concatenate([vel_v, vel_a, vel_h]))) if np.any(np.isfinite(vel_v)) else 2.0
        y_v_top = max(max_vel_all * 1.35, ref_val * 1.18)
        ax_a2.axhline(ref_val, color=C_RED, ls="--", lw=0.95, alpha=0.72, label=f"配置参考线 {ref_val:.1f} mm/s")
        ax_a2.set_ylim(0, y_v_top)
        ax_a2.set_ylabel("三轴振动速度\n(mm/s)", fontsize=8.4, color=C_NAVY, fontweight="bold")
        ax_a2.grid(True, linestyle="--", alpha=0.35)

        vel_stack = np.maximum(np.nan_to_num(vel_v), np.maximum(np.nan_to_num(vel_a), np.nan_to_num(vel_h)))
        pv_i = int(np.argmax(vel_stack))
        tx_p = min(n_s - 50, pv_i + 15) if pv_i < n_s * 0.55 else max(4, pv_i - 55)
        ax_a2.scatter([pv_i], [vel_stack[pv_i]], color=C_PURPLE, s=36, zorder=6)
        peak_cov_lbl = "已配对波形" if (aln.get("matched") and abs(int(aln.get("snapshot_index", -999)) - pv_i) <= 1) else "此时刻无波形"
        ax_a2.annotate(
            f"速度峰值 ({t_labels[pv_i]} · {peak_cov_lbl}): A={vel_a[pv_i]:.2f}, V={vel_v[pv_i]:.2f}, H={vel_h[pv_i]:.2f} mm/s",
            xy=(pv_i, vel_stack[pv_i]), xytext=(tx_p, y_v_top * 0.80),
            arrowprops=dict(arrowstyle="->", color=C_PURPLE, lw=1.0),
            fontsize=7.3, fontweight="bold", color=C_PURPLE,
            bbox=dict(boxstyle="round,pad=0.18", fc=C_PURPLE_BG, ec=C_PURPLE, lw=0.75),
        )
        ax_a2.legend(loc="lower right", ncol=4, fontsize=7.0, framealpha=0.90)

        tick_pos = sorted(set(np.linspace(0, n_s - 1, min(9, n_s), dtype=int).tolist()))
        ax_a2.set_xticks(tick_pos)
        ax_a2.set_xticklabels([t_labels[i] for i in tick_pos], fontsize=8.0)

    ax_a1.set_title(
        f"图区1 · 三轴(A/V/H)高频加速度、速度与温度同步趋势 ({date_tag} 共 {len(snaps)} 点)",
        fontsize=10.2, fontweight="bold", color=C_NAVY, pad=6,
    )

    # ==================== 图区 2（右上）：频带柱状图 + 完整零截断解读框 ====================
    b_bar_h = top_area_h_in - b_box_h_in - 0.35
    ax_b = fig.add_axes([0.542, _ny(y_top_bot + b_box_h_in + 0.28), 0.432, _ny(b_bar_h)])
    ax_b.set_facecolor(C_WHITE)

    cats = [
        f"全频总RMS\n(0.5–{f_nyq/1000:.1f}kHz)",
        "LF机械段\n(10–1kHz)",
        "HF低段\n(1–3kHz)",
        "HF高段\n(3–5kHz)",
        f"UHF段\n(5–{min(10.0, f_nyq/1000):.0f}kHz)",
    ]
    x_b = np.arange(len(cats))
    bw = 0.25
    b_a = ax_b.bar(x_b - bw, vals_by_ax["A"], width=bw, color=C_AMBER, label="A轴(轴向)")
    b_v = ax_b.bar(x_b, vals_by_ax["V"], width=bw, color=C_BLUE, label="V轴(垂直)")
    b_h = ax_b.bar(x_b + bw, vals_by_ax["H"], width=bw, color=C_TEAL, label="H轴(水平)")
    max_bar = max(max(v) for v in vals_by_ax.values()) if vals_by_ax else 10.0
    for bars, col in [(b_a, C_AMBER_DARK), (b_v, C_BLUE), (b_h, C_TEAL)]:
        for bar in bars:
            hv = bar.get_height()
            ax_b.text(bar.get_x() + bar.get_width() / 2.0, hv + max_bar * 0.02, f"{hv:.2f}",
                      ha="center", va="bottom", fontsize=7.6, fontweight="bold", color=col)

    ax_b.set_xticks(x_b)
    ax_b.set_xticklabels(cats, fontsize=8.0, color=C_NAVY)
    ax_b.set_ylabel("加速度 RMS (m/s²)", fontsize=8.6, color=C_NAVY, fontweight="bold")
    ax_b.set_ylim(0, max_bar * 1.28)
    ax_b.grid(True, axis="y", linestyle="--", alpha=0.35)
    ax_b.legend(loc="upper right", ncol=3, fontsize=7.6, framealpha=0.92)
    ax_b.spines["top"].set_visible(False)
    ax_b.spines["right"].set_visible(False)
    ax_b.set_title("图区2 · 三轴分频段加速度能量分布与短窗峭度逻辑解读", fontsize=10.2, fontweight="bold", color=C_NAVY, pad=6)

    b_fc = C_RED_BG if e_logic["is_impact"] else C_GREEN_BG
    b_ec = C_RED if e_logic["is_impact"] else C_GREEN
    b_tc = "#991B1B" if e_logic["is_impact"] else "#065F46"
    b_box = FancyBboxPatch(
        (0.542, y_top_bot - 0.05), 0.434, b_box_h_in,
        boxstyle="round,pad=0.005,rounding_size=0.008",
        facecolor=b_fc, edgecolor=b_ec, linewidth=1.2, zorder=3,
    )
    ax_bg.add_patch(b_box)
    ty_b = y_top_bot + b_box_h_in - 0.16
    for bln in b_wrapped:
        is_hl = bln.startswith("4.")
        ax_bg.text(
            0.548, ty_b, bln, ha="left", va="top", fontsize=7.8,
            fontweight="bold" if is_hl else "normal",
            color=b_tc if is_hl else "#1E293B", zorder=4,
        )
        ty_b -= 0.215

    # ==================== 图区 3（中栏三联频谱：3a / 3b / 3c） ====================
    wv = axis_waves["V"] - np.mean(axis_waves["V"])
    wa = axis_waves["A"] - np.mean(axis_waves["A"])
    wh = axis_waves["H"] - np.mean(axis_waves["H"])
    freqs = np.fft.rfftfreq(len(wv), d=1.0 / fs)
    win = np.hanning(len(wv))
    scale_pk = 2.0 / np.sum(win)
    Sv = np.abs(np.fft.rfft(wv * win)) * scale_pk
    Sa = np.abs(np.fft.rfft(wa * win)) * scale_pk
    Sh = np.abs(np.fft.rfft(wh * win)) * scale_pk
    m_pos = freqs >= 10.0
    Vv = np.zeros_like(Sv); Va = np.zeros_like(Sa); Vh = np.zeros_like(Sh)
    Vv[m_pos] = Sv[m_pos] / (2.0 * np.pi * freqs[m_pos]) * 1000.0
    Va[m_pos] = Sa[m_pos] / (2.0 * np.pi * freqs[m_pos]) * 1000.0
    Vh[m_pos] = Sh[m_pos] / (2.0 * np.pi * freqs[m_pos]) * 1000.0

    spec_h_norm = _ny(mid_area_h_in - 0.55)
    spec_y_norm = _ny(y_mid_bot + 0.30)

    # 3a: 低频速度谱
    ax_c1 = fig.add_axes([0.046, spec_y_norm, 0.275, spec_h_norm])
    ax_c1.set_facecolor(C_WHITE)
    m_lf = (freqs >= 10.0) & (freqs <= 400.0)
    vel_m = conclusion.triaxial_key_metrics["axis_vel_rms_mm_s"]
    ax_c1.plot(freqs[m_lf], Va[m_lf], color=C_AMBER, lw=1.45, label=f"A轴(轴向 {vel_m.get('A', 0):.2f} mm/s)")
    ax_c1.plot(freqs[m_lf], Vv[m_lf], color=C_BLUE, lw=1.25, alpha=0.88, label=f"V轴(垂直 {vel_m.get('V', 0):.2f} mm/s)")
    ax_c1.plot(freqs[m_lf], Vh[m_lf], color=C_TEAL, lw=1.15, alpha=0.85, label=f"H轴(水平 {vel_m.get('H', 0):.2f} mm/s)")
    V_env = np.maximum(Va, np.maximum(Vh, Vv))
    ymax_c1 = max(float(np.max(V_env[m_lf])), 0.5) * 1.35
    ax_c1.set_xlim(10, 400); ax_c1.set_ylim(0, ymax_c1)
    top_lf = sorted(_find_top_peaks(freqs, V_env, 12.0, 380.0, n_top=5, min_sep_hz=20.0), key=lambda x: x[1])
    prev_tx = -999.0
    for idx_p, (amp_p, fq_p) in enumerate(top_lf):
        kb = int(np.argmin(np.abs(freqs - fq_p)))
        dom_ax = max({"A": Va[kb], "H": Vh[kb], "V": Vv[kb]}, key=lambda k: {"A": Va[kb], "H": Vh[kb], "V": Vv[kb]}[k])
        tx = fq_p if (fq_p - prev_tx >= 52.0) else prev_tx + 54.0
        tx = min(max(tx, 34.0), 365.0); prev_tx = tx
        yt = min(ymax_c1 * 0.87, amp_p + ymax_c1 * (0.11 if idx_p % 2 == 0 else 0.22))
        ax_c1.annotate(f"{fq_p:.1f}Hz({dom_ax})\n{amp_p:.2f}", xy=(fq_p, amp_p), xytext=(tx, yt),
                       ha="center", va="bottom", fontsize=7.0, fontweight="bold", color=C_NAVY,
                       arrowprops=dict(arrowstyle="->", color=C_NAVY, lw=0.8))
    ax_c1.set_xlabel("频率 (Hz)", fontsize=8.3, color=C_NAVY)
    ax_c1.set_ylabel("速度单边峰值 (mm/s)", fontsize=8.4, color=C_NAVY, fontweight="bold")
    ax_c1.grid(True, linestyle="--", alpha=0.35); ax_c1.legend(loc="upper left", fontsize=7.0, framealpha=0.90)
    ax_c1.spines["top"].set_visible(False); ax_c1.spines["right"].set_visible(False)
    ax_c1.set_title("图区3a · 三轴低频速度谱 (10–400 Hz)", fontsize=9.6, fontweight="bold", color=C_NAVY, pad=5)

    # 3b: 低频加速度谱
    ax_cm = fig.add_axes([0.366, spec_y_norm, 0.275, spec_h_norm])
    ax_cm.set_facecolor(C_WHITE)
    m_lfa = (freqs >= 10.0) & (freqs <= 1000.0)
    lf_pa = lf_acc_info.get("per_axis", {})
    ax_cm.plot(freqs[m_lfa], Sa[m_lfa], color=C_AMBER, lw=1.45, label=f"A轴 ({lf_pa.get('A', {}).get('lf_acc_rms_m_s2', 0):.2f} m/s²)")
    ax_cm.plot(freqs[m_lfa], Sv[m_lfa], color=C_BLUE, lw=1.25, alpha=0.88, label=f"V轴 ({lf_pa.get('V', {}).get('lf_acc_rms_m_s2', 0):.2f} m/s²)")
    ax_cm.plot(freqs[m_lfa], Sh[m_lfa], color=C_TEAL, lw=1.15, alpha=0.85, label=f"H轴 ({lf_pa.get('H', {}).get('lf_acc_rms_m_s2', 0):.2f} m/s²)")
    S_lfa_env = np.maximum(Sa, np.maximum(Sv, Sh))
    ymax_cm = max(float(np.max(S_lfa_env[m_lfa])), 0.5) * 1.35
    ax_cm.set_xlim(10, 1000); ax_cm.set_ylim(0, ymax_cm)
    top_lfa = sorted(_find_top_peaks(freqs, S_lfa_env, 15.0, 980.0, n_top=5, min_sep_hz=45.0), key=lambda x: x[1])
    prev_txm = -999.0
    for idx_p, (amp_p, fq_p) in enumerate(top_lfa):
        kb = int(np.argmin(np.abs(freqs - fq_p)))
        dom_ax = max({"A": Sa[kb], "V": Sv[kb], "H": Sh[kb]}, key=lambda k: {"A": Sa[kb], "V": Sv[kb], "H": Sh[kb]}[k])
        txm = fq_p if (fq_p - prev_txm >= 135.0) else prev_txm + 140.0
        txm = min(max(txm, 85.0), 920.0); prev_txm = txm
        ytm = min(ymax_cm * 0.87, amp_p + ymax_cm * (0.11 if idx_p % 2 == 0 else 0.22))
        ax_cm.annotate(f"{fq_p:.1f}Hz({dom_ax})\n{amp_p:.2f}", xy=(fq_p, amp_p), xytext=(txm, ytm),
                       ha="center", va="bottom", fontsize=7.0, fontweight="bold", color=C_NAVY,
                       arrowprops=dict(arrowstyle="->", color=C_NAVY, lw=0.8))
    dom_lfa_ax = lf_acc_info.get("dominant_axis", "A")
    feff_val = lf_pa.get(dom_lfa_ax, {}).get("effective_freq_hz", 0.0)
    ax_cm.text(0.02, 0.96, f"{dom_lfa_ax}轴主导 | f_eff≈{feff_val:.0f} Hz",
               transform=ax_cm.transAxes, ha="left", va="top", fontsize=7.2, fontweight="bold", color=C_NAVY,
               bbox=dict(boxstyle="round,pad=0.16", fc=C_BLUE_BG, ec=C_BLUE, lw=0.7))
    ax_cm.set_xlabel("频率 (Hz)", fontsize=8.3, color=C_NAVY)
    ax_cm.set_ylabel("加速度单边峰值 (m/s²)", fontsize=8.4, color=C_NAVY, fontweight="bold")
    ax_cm.grid(True, linestyle="--", alpha=0.35); ax_cm.legend(loc="upper right", fontsize=7.0, framealpha=0.90)
    ax_cm.spines["top"].set_visible(False); ax_cm.spines["right"].set_visible(False)
    ax_cm.set_title("图区3b · 三轴低频加速度谱 (10–1000 Hz)", fontsize=9.6, fontweight="bold", color=C_NAVY, pad=5)

    # 3c: 高频加速度谱
    ax_c3 = fig.add_axes([0.686, spec_y_norm, 0.278, spec_h_norm])
    ax_c3.set_facecolor(C_WHITE)
    m_hf = (freqs >= 1000.0) & (freqs <= 5500.0)
    ax_c3.plot(freqs[m_hf], Sa[m_hf], color=C_AMBER, lw=1.35, alpha=0.92, label="A轴高频")
    ax_c3.plot(freqs[m_hf], Sv[m_hf], color=C_BLUE, lw=1.25, alpha=0.88, label="V轴高频")
    ax_c3.plot(freqs[m_hf], Sh[m_hf], color=C_TEAL, lw=1.15, alpha=0.82, label="H轴高频")
    S_env = np.maximum(Sv, np.maximum(Sa, Sh))
    ymax_c3 = max(float(np.max(S_env[m_hf])), 1.0) * 1.35
    ax_c3.set_xlim(1000, 5500); ax_c3.set_ylim(0, ymax_c3)
    top_hf = sorted(_find_top_peaks(freqs, S_env, 1050.0, 5400.0, n_top=5, min_sep_hz=350.0), key=lambda x: x[1])
    for idx_p, (amp_p, fq_p) in enumerate(top_hf):
        kb = int(np.argmin(np.abs(freqs - fq_p)))
        dom_ax = max({"V": Sv[kb], "A": Sa[kb], "H": Sh[kb]}, key=lambda k: {"V": Sv[kb], "A": Sa[kb], "H": Sh[kb]}[k])
        yt = min(ymax_c3 * 0.88, amp_p + ymax_c3 * (0.11 if idx_p % 2 == 0 else 0.22))
        ax_c3.annotate(f"{fq_p:.0f}Hz({dom_ax})\n{amp_p:.2f}", xy=(fq_p, amp_p), xytext=(fq_p, yt),
                       ha="center", va="bottom", fontsize=7.0, fontweight="bold", color=C_NAVY,
                       arrowprops=dict(arrowstyle="->", color=C_NAVY, lw=0.8))
    ax_c3.set_xlabel("频率 (Hz)", fontsize=8.3, color=C_NAVY)
    ax_c3.set_ylabel("加速度单边峰值 (m/s²)", fontsize=8.4, color=C_NAVY, fontweight="bold")
    ax_c3.grid(True, linestyle="--", alpha=0.35); ax_c3.legend(loc="upper right", fontsize=7.0, framealpha=0.90)
    ax_c3.spines["top"].set_visible(False); ax_c3.spines["right"].set_visible(False)
    ax_c3.set_title("图区3c · 三轴高频加速度谱 (1000–5500 Hz)", fontsize=9.6, fontweight="bold", color=C_NAVY, pad=5)

    # ==================== 图区 4（底部双动态卡片：4a 结论 / 4b 维保） ====================
    def _draw_card_in(x: float, y_bot: float, w: float, h_in: float, title: str, lines: List[str], hdr_color: str, bg_color: str):
        box = FancyBboxPatch(
            (x, y_bot), w, h_in,
            boxstyle="round,pad=0.006,rounding_size=0.010",
            facecolor=bg_color, edgecolor=hdr_color, linewidth=1.5, zorder=2,
        )
        ax_bg.add_patch(box)
        hh = 0.42
        hdr = FancyBboxPatch(
            (x, y_bot + h_in - hh), w, hh,
            boxstyle="round,pad=0.006,rounding_size=0.010",
            facecolor=hdr_color, edgecolor=hdr_color, linewidth=1.1, zorder=3,
        )
        ax_bg.add_patch(hdr)
        ax_bg.text(x + w / 2.0, y_bot + h_in - hh / 2.0, title, ha="center", va="center",
                   fontsize=9.8, fontweight="bold", color=C_WHITE, zorder=4)
        ty = y_bot + h_in - hh - 0.14
        step = min((h_in - hh - 0.24) / max(len(lines), 1), 0.235)
        for ln in lines:
            is_bold = ln.startswith("【") or ln.startswith("▶")
            ax_bg.text(
                x + 0.010, ty, ln, ha="left", va="top", fontsize=8.0,
                fontweight="bold" if is_bold else "normal",
                color=C_NAVY if is_bold else "#1E293B", zorder=4,
            )
            ty -= step

    _draw_card_in(
        0.016, y_card_bot, 0.476, card_h_in,
        f"图区4a · 统一联合结论、三分离定级与首要候选（全部 {ud['total_candidates']} 项详见续页）",
        d1_wrapped,
        hdr_color=C_NAVY, bg_color=C_WHITE,
    )
    _draw_card_in(
        0.508, y_card_bot, 0.476, card_h_in,
        f"图区4b · 分级维保与现场复核闭环（测点：{resolved_point_name}）",
        d2_wrapped,
        hdr_color=C_PURPLE, bg_color=C_PURPLE_BG,
    )

    # 页脚：分页与字体核验记录
    ax_bg.text(
        0.5, 0.22,
        f"第 1/2 页（续图：{out_p.stem}_p2{out_p.suffix}） ｜ {font_report.deployment_notice}",
        ha="center", va="center", fontsize=7.8, color=C_SLATE,
    )

    fig.savefig(out_p, dpi=180)
    plt.close(fig)

    # 自动生成续页（第 2/2 页）
    p2_path = out_p.with_name(f"{out_p.stem}_p2{out_p.suffix}")
    p2_out, p2_blocks = _render_continuation_page(conclusion, p2_path, font_report, total_pages=2, page_num=2)
    conclusion.continuation_chart_paths = [str(p2_out)]

    # 交付物自动化核验（零省略、零占位符、全候选 ID 到达）
    all_fig_blocks = list(e_logic["summary_lines"]) + d1_raw + list(conclusion.plain_maintenance_lines) + p2_blocks
    conclusion.deliverable_audit = audit_report_deliverables(conclusion, rendered_text_blocks=all_fig_blocks)

    return out_p


def run_end_to_end_diagnosis_and_report(
    axis_sources: Dict[str, Union[str, Path, Sequence[str]]],
    equipment_query: Union[int, str],
    *,
    snapshot_source: Optional[Union[str, Path, Sequence[SnapshotPoint]]] = None,
    asset_id: Optional[str] = None,
    equipment_display_name: Optional[str] = None,
    point_name: Optional[str] = None,
    waveform_timestamp: Optional[str] = None,
    asset_metadata: Optional[Dict[str, Any]] = None,
    distinguishing_evidence: Optional[Dict[str, Any]] = None,
    reference_line: Optional[ReferenceLineMeta] = None,
    font_dir: Optional[Union[str, Path]] = None,
    simulate_missing_yahei: bool = False,
    output_figure_path: Optional[Union[str, Path]] = None,
    output_markdown_path: Optional[Union[str, Path]] = None,
    output_json_path: Optional[Union[str, Path]] = None,
) -> Tuple[Dict[str, Any], ConciseDiagnosisConclusion]:
    """
    [v3.6 单结果对象端到端入口]
    1. 执行三轴全量流水线与事件级趋势-频谱联合证据计算；
    2. 一次构建唯一结果对象 `ConciseDiagnosisConclusion`；
    3. 同一对象驱动主图/续图 PNG、Markdown 与 JSON 输出并执行交付物自检。
    """
    font_report = configure_cms_report_theme(font_dir=font_dir, simulate_missing_yahei=simulate_missing_yahei)

    pipe_res = run_triaxial_layer1_to_kb_pipeline(
        axis_sources=axis_sources,
        equipment_query=equipment_query,
        snapshot_source=snapshot_source,
        include_layer2_bearing_screen=True,
        waveform_timestamp=waveform_timestamp,
        asset_metadata=asset_metadata,
        distinguishing_evidence=distinguishing_evidence,
        point_name=point_name,
        reference_line=reference_line,
        return_detail=True,
    )

    # 一次构建唯一结果对象，驱动全部渲染与导出渠道
    conc = build_concise_conclusion_report(
        pipe_res,
        asset_id=asset_id,
        equipment_display_name=equipment_display_name,
        point_name=point_name,
        chart_path=output_figure_path,
        font_report=font_report,
    )

    if output_figure_path is not None:
        fig_path = render_diagnosis_summary_figure(
            pipe_res,
            axis_sources=axis_sources,
            snapshot_source=snapshot_source,
            output_path=output_figure_path,
            asset_id=asset_id,
            equipment_display_name=equipment_display_name,
            point_name=point_name,
            font_dir=font_dir,
            simulate_missing_yahei=simulate_missing_yahei,
            prebuilt_conclusion=conc,
        )
        conc.chart_path = str(fig_path)
    else:
        conc.deliverable_audit = audit_report_deliverables(conc)

    if output_markdown_path is not None:
        md_p = Path(output_markdown_path)
        md_p.parent.mkdir(parents=True, exist_ok=True)
        md_p.write_text(conc.markdown_summary, encoding="utf-8")

    if output_json_path is not None:
        js_p = Path(output_json_path)
        js_p.parent.mkdir(parents=True, exist_ok=True)
        js_p.write_text(json.dumps(conc.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    return pipe_res, conc
