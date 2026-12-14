"""
122 类 CMS 设备本地故障假设库调用引擎 (Fault Hypothesis KB Engine — v3.3)

特性：
1. 纯本地 JSON 知识库驱动（data/fault_hypothesis_kb/），零外部依赖、可直接本地加载与热更新；
2. 完整适配 CMS 全部 122 种设备模板（含 6 大族群、别名模糊匹配、单电机残缺与模板借用风险预警）；
3. [v3.3 全面升级]：
   - 接入 `R7_HARMONIC_COMB_MESH`（多阶机械啮合谐波梳）与 `R6_DIRECTION_ANISOTROPY`（冷/热态三轴方向比融合）；
   - 三轴流水线 `run_triaxial_layer1_to_kb_pipeline` 对 V/H/A 三轴全量执行多频段频谱与谐波梳提取，并做可审计并集融合（不再丢弃 H/A 轴频谱特征）；
   - 支持直接传入 10 分钟温振趋势 Excel 或 `SnapshotSentinelResult`（`snapshot_source`），自动执行“32K 波形 → 10 分钟快照时间戳与工况对齐 (`match_waveform_to_snapshot`)”；
   - 补证清单新增 `NEED_ROTOR_TEETH_AND_LOAD_STATE`、`NEED_SAME_REGIME_TREND`、`NEED_GEAR_TEETH_AND_RATIO` 语义归并规则，消除 `CUSTOM::` 重复项。
"""

from __future__ import annotations

import json
from core.physical_evidence_v43 import AXIAL_HYPOTHESIS, AXIAL_LABEL, AXIAL_RULE, GOVERNANCE_CATEGORY
from engine_versions import VISUAL_ENGINES, PHYSICAL_EVIDENCE_ENGINES, POLICY_ENGINES, SIGNAL_ENGINES
from multiband_joint_rules_operator import analyze_triaxial_lf_acceleration
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from format_timebase_audit_operator import (
    FormatTimebaseAuditResult,
    TriaxialBundleAuditResult,
    audit_waveform_csv,
    audit_triaxial_bundle,
)
from multiband_joint_rules_operator import JointRuleHit, MultibandJointResult, evaluate_multiband_joint_rules
from weak_prior_screening_operator import blind_bearing_screening
from joint_evidence_engine import ReferenceLineMeta, build_joint_trend_spectrum_evidence
from snapshot_sentinel_operator import (
    SnapshotPoint,
    SnapshotSentinelResult,
    evaluate_discrete_snapshots,
    load_cms_trend_excel,
    match_waveform_to_snapshot,
)

DEFAULT_KB_DIR = Path(__file__).resolve().parents[2] / "data" / "fault_hypothesis_kb"


def _evidence_channel(rules):
    if "R11_RADIAL_1X_ENERGY_DOMINANT" in rules or AXIAL_RULE in rules:
        return "low_frequency"
    if any(rule.startswith(("R3_", "R4_", "R5_", "R7_", "R8_", "R9_", "R12_")) for rule in rules):
        return "mid_high_frequency"
    if any(rule.startswith(("R1_", "R2_", "R6_", "R10_", "R13_")) for rule in rules):
        return "low_frequency"
    return "observation"


def _fuse_evidence_channels(scored, analysis):
    """Keep up to two independently ranked candidates per spectral channel."""
    pools = {channel: [] for channel in ("low_frequency", "mid_high_frequency", "observation")}
    screened = []
    for row in scored:
        ranking = row[5]["v40_ranking"]
        if ranking["first_candidate_blocked"] or ranking.get("observation_only") or row[0] <= 0:
            screened.append({"hypothesis_id": row[1], **ranking})
        else:
            pools[ranking["channel"]].append(row)
    low, high = pools["low_frequency"][:2], pools["mid_high_frequency"][:2]
    if analysis and analysis.get("engine_version") in PHYSICAL_EVIDENCE_ENGINES:
        confirmed_pair = next((row for row in analysis.get("competing_pairs", ())
                               if row.get("pair_id") == "ELECTRIC_2FL_VS_BEARING"), None)
        if confirmed_pair:
            pair_ids = {confirmed_pair.get("primary_hypothesis"), confirmed_pair.get("competing_hypothesis")}
            paired = [row for row in pools["mid_high_frequency"] if row[1] in pair_ids]
            if len(paired) == 2:
                high = paired
    fused = sorted([*low, *high], key=lambda row: (-row[0], row[1]))
    if low and "R11_RADIAL_1X_ENERGY_DOMINANT" in low[0][2] and (
        not analysis or analysis.get("engine_version") not in VISUAL_ENGINES
    ):
        fused.remove(low[0])
        fused.insert(0, low[0])
    if not fused:
        fused = pools["observation"][:2]
    if analysis is not None:
        analysis["ranking_channels"] = {
            "low_frequency": [row[1] for row in low], "mid_high_frequency": [row[1] for row in high],
            "selected": [row[1] for row in fused], "screened_or_observed": screened,
        }
    return fused


# 结构化补证项归并规则：(item_key, 触发关键词列表, 规范化中文表述)
_SUPPLEMENT_CANONICAL_RULES: List[Tuple[str, Tuple[str, ...], str]] = [
    (
        "NEED_TRIAXIAL_WAVE",
        ("三轴", "H（水平）", "水平）同步波形", "方向刚度比"),
        "同测点 H（水平）/ V（垂直）/ A（轴向）独立三轴同步波形（用于计算 V/H 与轴向比）",
    ),
    (
        "NEED_SHAFT_SPEED_AND_POLES",
        ("额定转速", "极数", "实测转速", "主峰是否等于 1X"),
        "电机铭牌额定转速、极数（2/4/6极）及各轴实测转速（用于锁定 1X 及双轴归属）",
    ),
    (
        "NEED_VFD_AND_CARRIER_PARAMS",
        ("变频器", "PWM", "载波", "三相电流", "接地碳刷"),
        "变频器运行频率、PWM 载波频率及电机三相电流/轴电流接地状态",
    ),
    (
        "NEED_ROTOR_TEETH_AND_LOAD_STATE",
        ("阴阳转子", "转子齿数", "4:6", "5:6", "加/卸载", "加卸载", "排气压力"),
        "螺杆阴阳转子齿数（如 4:6 或 5:6）、内置增速齿轮齿数比及加/卸载排气压力状态",
    ),
    (
        "NEED_GEAR_TEETH_AND_RATIO",
        ("各级齿数", "齿轮箱传动比", "啮合频率 GMF"),
        "齿轮箱各级齿轮齿数 Z1/Z2 与额定传动比（用于核对啮合频率 GMF）",
    ),
    (
        "NEED_GEAR_LUBE_AND_CHIP_CHECK",
        ("磁堵铁屑", "齿轮箱润滑油", "油位与磁堵"),
        "齿轮箱/主机润滑油油温、油位与磁性螺堵铁屑检查记录",
    ),
    (
        "NEED_SAME_REGIME_TREND",
        ("同工况", "纯加载态"),
        "同工况（纯加载态 vs 纯卸载态）跨日历史趋势对比",
    ),
    (
        "NEED_COUPLING_AND_ALIGNMENT_RECORD",
        ("联轴器类型", "对中记录", "冷态对中", "轴向窜量"),
        "联轴器类型（膜片/弹性柱销/齿式）、最近一次对中记录及热态轴向间隙",
    ),
    (
        "NEED_TRANSMISSION_TOPOLOGY",
        ("传动方式", "皮带", "节圆直径", "速比"),
        "确认传动拓扑（直驱 vs 齿轮增速 vs 皮带轮）及主/从动轮速比",
    ),
    (
        "NEED_IMPELLER_AND_PROCESS_LOAD",
        ("叶片数", "导叶", "风门开度", "进出口压差"),
        "叶轮叶片数 Z、导叶数及报警时刻阀门/风门开度、进出口压差与运行电流",
    ),
    (
        "NEED_CROSS_POINT_WAVE",
        ("非负载端", "相邻轴承端", "叶轮端 vs 电机端", "跨测点", "相邻测点", "负载侧 A（轴向）同步波形"),
        "同机跨测点同步波形（如电机自由端与负载侧/泵端对比传递衰减）",
    ),
    (
        "NEED_10MIN_TREND_HISTORY",
        ("10 分钟", "10分钟", "温振趋势", "瀑布图", "启停机"),
        "近 14~30 天 10 分钟宏观温振趋势（速度/高频加速度/设备温度）或启停机瀑布图",
    ),
    (
        "NEED_BEARING_MODEL_AND_LUBE",
        ("润滑脂", "油脂", "补脂", "轴承型号"),
        "轴承型号及润滑脂牌号/最近补脂周期记录",
    ),
    (
        "NEED_STRUCTURAL_MODAL_CHECK",
        ("敲击模态", "基础巡检"),
        "机座/基础地脚螺栓松动巡检及必要时的敲击模态复核",
    ),
    (
        "NEED_BACKGROUND_STOP_SPECTRUM",
        ("停机态背景", "邻近", "相邻运行机组"),
        "本机停机态背景振动频谱与相邻运行机组转速列表（排除外部振源传入）",
    ),
    (
        "NEED_EXPORT_SCHEMA_FIX",
        ("采样时钟", "导出脚本", "Schema"),
        "向 CMS 厂商确认硬件真实采样时钟并修复 CSV 导出表头/通道切换缺陷",
    ),
]


def _classify_supplement(raw_text: str) -> Tuple[str, str]:
    for key, keywords, canonical in _SUPPLEMENT_CANONICAL_RULES:
        if any(kw in raw_text for kw in keywords):
            return key, canonical
    return f"CUSTOM::{raw_text}", raw_text


@dataclass
class RankedHypothesis:
    """单条命中故障假设的分级推理结果与可复核机理记录（v3.6，无伪造概率 %）。"""
    rank: int
    tier: str                           # "PRIMARY_CANDIDATE" | "SECONDARY_CANDIDATE" | "WATCH_ITEM"
    hypothesis_id: str
    name_zh: str
    category: str
    matched_rules: List[str]
    evidence_notes: List[str]
    required_supplements: List[str]
    field_inspection_actions: List[str]
    anti_false_positive_notes: str
    # v3.6 新增：独立严重度、复核优先级、机理支持度、同源组数、并列待区分与六维机理记录
    severity: str = "轻度关注"
    verification_priority: str = "P2_常规复核"
    mechanism_support_level: str = "可疑"        # "可疑" | "有独立证据支持" | "经现场验证"
    is_indistinguishable_tie: bool = False
    indistinguishable_with: List[str] = field(default_factory=list)
    independent_source_groups: int = 1
    mechanism_record: Dict[str, Any] = field(default_factory=dict)
    change_reason: str = ""


@dataclass
class HypothesisInferenceResult:
    """本地故障假设库推理总输出契约。"""
    query_equipment: str
    matched_template_id: Optional[int]
    matched_equipment_name: str
    matched_family: str
    match_mode: str                     # "exact_id" | "exact_name" | "alias" | "fuzzy_substring" | "fallback_generic"
    template_risk_flags: List[str]
    audit_status: Optional[str]
    recommended_fs_hz: Optional[float]
    audit_warnings: List[str]
    ranked_hypotheses: List[RankedHypothesis]
    merged_supplement_checklist: List[str]
    merged_field_actions: List[str]
    structured_supplement_checklist: List[Dict[str, str]] = field(default_factory=list)
    auto_cleared_supplements: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class FaultHypothesisKB:
    """本地 122 类 CMS 设备故障假设库检索与推理引擎 (v3.3)。"""

    def __init__(self, kb_dir: Optional[Union[str, Path]] = None) -> None:
        self.kb_dir = Path(kb_dir) if kb_dir else DEFAULT_KB_DIR
        cat_path = self.kb_dir / "hypotheses_catalog.json"
        prof_path = self.kb_dir / "equipment_122_profiles.json"
        if not cat_path.exists() or not prof_path.exists():
            try:
                from kb_bootstrap import ensure_local_kbs
                ensure_local_kbs(self.kb_dir.parent.parent)
            except Exception:
                pass
        if not cat_path.exists() or not prof_path.exists():
            raise FileNotFoundError(
                f"未找到本地故障假设库文件，请先运行 src/build_fault_hypothesis_kb.py：{self.kb_dir}"
            )
        with open(cat_path, "r", encoding="utf-8") as f:
            self._cat_raw = json.load(f)
        with open(prof_path, "r", encoding="utf-8") as f:
            self._prof_raw = json.load(f)

        self.hypotheses: Dict[str, Dict[str, Any]] = {
            h["hypothesis_id"]: h for h in self._cat_raw["hypotheses"]
        }
        self.profiles: List[Dict[str, Any]] = self._prof_raw["profiles"]
        self._by_id: Dict[int, Dict[str, Any]] = {p["template_id"]: p for p in self.profiles}

    @property
    def total_templates(self) -> int:
        return len(self.profiles)

    @property
    def total_hypotheses(self) -> int:
        return len(self.hypotheses)

    def list_families(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for p in self.profiles:
            counts[p["family"]] = counts.get(p["family"], 0) + 1
        return counts

    def lookup_equipment(self, query: Union[int, str]) -> Tuple[Optional[Dict[str, Any]], str]:
        """按模板 ID、精确名称、别名或关键词匹配 122 种 CMS 设备画像。"""
        if isinstance(query, int) or (isinstance(query, str) and query.strip().isdigit()):
            tid = int(query)
            if tid in self._by_id:
                return self._by_id[tid], "exact_id"

        q = str(query).strip()
        for p in self.profiles:
            if q == p["raw_type"] or q == p["normalized_type"]:
                return p, "exact_name"
        for p in self.profiles:
            if q in p.get("aliases", []):
                return p, "alias"
        candidates: List[Tuple[int, Dict[str, Any]]] = []
        for p in self.profiles:
            names = [p["raw_type"], p["normalized_type"]] + p.get("aliases", [])
            for nm in names:
                if q in nm or nm in q:
                    overlap = min(len(q), len(nm))
                    candidates.append((overlap, p))
                    break
        if candidates:
            candidates.sort(key=lambda x: x[0], reverse=True)
            return candidates[0][1], "fuzzy_substring"

        return None, "fallback_generic"

    def infer_hypotheses(
        self,
        equipment_query: Union[int, str],
        joint_result: Optional[MultibandJointResult] = None,
        audit_result: Optional[FormatTimebaseAuditResult] = None,
        triaxial_audit: Optional[TriaxialBundleAuditResult] = None,
        known_shaft_freqs: Optional[Dict[str, float]] = None,
        sentinel_quadrant: Optional[str] = None,
        extra_rule_ids: Optional[Sequence[str]] = None,
        waveform_snapshot_alignment: Optional[Dict[str, Any]] = None,
        asset_metadata: Optional[Dict[str, Any]] = None,
        distinguishing_evidence: Optional[Dict[str, Any]] = None,
        point_name: str = "监测测点",
        joint_evidence: Optional[Dict[str, Any]] = None,
        return_detail: bool = False,
    ) -> Union[HypothesisInferenceResult, Dict[str, Any]]:
        """
        基于匹配到的设备画像与 Layer 1 自检/联合规则命中，输出分级故障假设与结构化消项后的补证清单。
        """
        profile, match_mode = self.lookup_equipment(equipment_query)
        if profile is not None:
            tpl_id = profile["template_id"]
            eq_name = profile["normalized_type"]
            family = profile["family"]
            allowed_hyps = set(profile["applicable_hypothesis_ids"])
            risk_flags = list(profile.get("template_risk_flags", []))
            base_supplements = list(profile.get("key_missing_prior_fields", []))
        else:
            tpl_id = None
            eq_name = str(equipment_query)
            family = "通用旋转设备（未命中122模板）"
            allowed_hyps = set(self.hypotheses.keys())
            risk_flags = ["unmapped_equipment_template"]
            base_supplements = [
                "核对设备在 CMS 122 类模板中的标准设备类型",
                "电机铭牌额定转速、极数及传动方式",
            ]

        hit_rule_map: Dict[str, List[str]] = {}
        direct_rec_hyps: Dict[str, List[str]] = {}
        confirmed_1x_match = False
        extreme_hf_vfd_carrier = False
        if joint_result is not None:
            for rh in joint_result.rule_hits:
                hit_rule_map.setdefault(rh.rule_id, []).append(f"[{rh.severity}] {rh.evidence_summary}")
                for hid in rh.candidate_hypothesis_ids:
                    direct_rec_hyps.setdefault(hid, []).append(rh.rule_id)
                if rh.rule_id == "R1_LF_DOMINANT_VELOCITY" and rh.triggered_metrics.get("confirmed_1x_match"):
                    confirmed_1x_match = True
                if rh.rule_id == "R3_HF_PWM_OR_EM_COMB" and rh.triggered_metrics.get("hf_share_pct", 0) >= 85.0:
                    extreme_hf_vfd_carrier = True

        audit_warnings: List[str] = []
        audit_status: Optional[str] = None
        rec_fs: Optional[float] = None
        if audit_result is not None:
            audit_status = audit_result.status
            rec_fs = audit_result.recommended_fs_hz
            audit_warnings.extend(audit_result.issues)
            if audit_result.header_mismatch or audit_result.timebase_conflict or audit_result.unit_missing_in_header:
                hit_rule_map.setdefault("R0_FORMAT_TIMEBASE_AUDIT", []).extend(audit_result.issues)
                direct_rec_hyps.setdefault("HYP_DATA_TIMEBASE_UNIT_CORRUPTION", []).append("R0_FORMAT_TIMEBASE_AUDIT")

        if triaxial_audit is not None:
            audit_status = triaxial_audit.status
            prim = triaxial_audit.axis_audits.get(triaxial_audit.primary_axis)
            if prim is not None and rec_fs is None:
                rec_fs = prim.recommended_fs_hz
            for w in triaxial_audit.issues:
                if w not in audit_warnings:
                    audit_warnings.append(w)
            if triaxial_audit.duplicate_channels_detected:
                hit_rule_map.setdefault("R0_TRIAXIAL_DUPLICATE_CHANNEL", []).append(
                    f"三轴通道同源重复 ({triaxial_audit.duplicate_pairs})，已阻断 R6 方向比融合"
                )
                direct_rec_hyps.setdefault("HYP_DATA_TIMEBASE_UNIT_CORRUPTION", []).append("R0_TRIAXIAL_DUPLICATE_CHANNEL")

        for rule, evidence in (distinguishing_evidence or {}).get("trend_rule_evidence", {}).items():
            hit_rule_map.setdefault(rule, []).append(evidence)

        if extra_rule_ids:
            for rid in extra_rule_ids:
                hit_rule_map.setdefault(rid, []).append(f"外部传入触发规则 {rid}")

        meta = dict(asset_metadata or {})
        dist_ev = dict(distinguishing_evidence or {})
        field_verified_set = set(dist_ev.get("field_verified_hypotheses", []))
        v40 = dist_ev.get("v40_analysis")
        current = (v40 or {}).get("engine_version", dist_ev.get("engine_version")) in VISUAL_ENGINES
        axial_rule = next((rule for rule in (v40 or {}).get("rule_hits", ()) if rule["rule_id"] == AXIAL_RULE), None)
        if (v40 or {}).get("engine_version")=="4.4":
            from core.trial import electric_allowed
            if electric_allowed(meta) and any(x["rule_id"]=="R9_ELECTRIC_2FL_VS_BEARING" for x in v40["rule_hits"]):
                allowed_hyps.add("HYP_MOTOR_AIRGAP_ECCENTRICITY")
            if meta.get("drive_type")=="belt":
                allowed_hyps.add("HYP_BELT_SLIP_ECCENTRIC")
        if current and axial_rule:
            allowed_hyps.add(AXIAL_HYPOTHESIS)
        policy = (v40 or {}).get("family_policy") or dist_ev.get("family_policy")
        secondary_qualified = bool(v40 and any(
            rule["rule_id"] == "R10_NONSYNCHRONOUS_SHAFT_CANDIDATE"
            and not rule["triggered_metrics"].get("observation_only") for rule in v40["rule_hits"]
        ))
        v40_weights: Dict[str, int] = {}
        for rule in (v40 or {}).get("rule_hits", []):
            for hypothesis_id, weight in rule["priority_weights"].items():
                if v40.get("engine_version")=="4.4" and rule["rule_id"].split("_")[0] in {"R1","R6","R11","R13"}:
                    v40_weights[hypothesis_id] = max(v40_weights.get(hypothesis_id,0),weight)
                else:
                    v40_weights[hypothesis_id] = v40_weights.get(hypothesis_id, 0) + weight


        # 提取 R1 主峰特征用于机理预期核验（区分激励来源与结构放大，以及高阶单峰 vs 松动谐波族）
        r1_hit_obj = next((rh for rh in (joint_result.rule_hits if joint_result else []) if rh.rule_id == "R1_LF_DOMINANT_VELOCITY"), None)
        r1_fdom = float(r1_hit_obj.triggered_metrics.get("f_dom_hz", 0.0)) if r1_hit_obj else 0.0
        r1_axis = str(r1_hit_obj.triggered_metrics.get("axis", "")) if r1_hit_obj else ""
        r1_vel = float(r1_hit_obj.triggered_metrics.get("vel_rms", 0.0)) if r1_hit_obj else 0.0
        has_harmonic_family = bool(dist_ev.get("harmonic_family_detected", False))
        has_soft_foot_rel = bool(dist_ev.get("soft_foot_relative_vib", False))
        has_speed_sweep_amp = bool(dist_ev.get("speed_sweep_amplification", False))
        has_multipoint_struct = bool(dist_ev.get("multipoint_structural_amp", False))
        has_bpf_match = bool(dist_ev.get("bpf_order_matched", False))
        has_flow_sens = bool(dist_ev.get("flow_pressure_sensitive", False))
        has_coupling_phase = bool(dist_ev.get("coupling_phase_opposite", False))
        has_axial_1x2x = bool(dist_ev.get("axial_1x2x_dominant", False))
        has_quality_issue = bool(triaxial_audit and triaxial_audit.duplicate_channels_detected)

        # 如果传入了实测转速和叶片数，自动核验叶频 BPF 匹配（无需外部手动标记）
        if not has_bpf_match and meta.get("measured_rpm") and meta.get("blade_count") and r1_fdom > 0:
            fr_calc = float(meta["measured_rpm"]) / 60.0
            bpf_calc = int(meta["blade_count"]) * fr_calc
            tol_bpf = max(3.0, 0.025 * bpf_calc)
            if abs(r1_fdom - bpf_calc) <= tol_bpf or abs(r1_fdom - 2.0 * bpf_calc) <= 1.5 * tol_bpf:
                has_bpf_match = True

        # 自动检查是否存在同源独立证据组（波形类算 1 组，趋势/稳态方向比算 1 组，现场区分复测算 1 组）
        def _build_mechanism_record(
            hid: str,
            hdef: Dict[str, Any],
            m_rules: List[str],
            ev_notes: List[str],
        ) -> Tuple[Dict[str, Any], int, str, int, str]:
            tmpl = hdef.get("mechanism_template", {})
            exp_list = tmpl.get("expected_signatures", [])
            supporting: List[Dict[str, str]] = []
            counter_ev: List[Dict[str, str]] = []
            missing_ev: List[Dict[str, str]] = []
            distinguishing_bonus = 0
            change_reasons: List[str] = []

            # 独立证据组统计（同源波形内的速度谱与加速度谱仅计 1 组）
            src_groups = set()
            if any(r in m_rules for r in ("R1_LF_DOMINANT_VELOCITY", "R2_DUAL_LF_NON_INTEGER_PEAKS", "R3_HF_PWM_OR_EM_COMB", "R4_UHF_SYNC_RUB_OR_LUBE", "R5_UHF_ASYNC_BEARING_IMPACT", "R7_HARMONIC_COMB_MESH", "R8_CHAIN_DRIVE_WEAR_OR_LUBE", "R11_RADIAL_1X_ENERGY_DOMINANT", "R12_MIDHIGH_COMPONENT_ROUTE", AXIAL_RULE)):
                src_groups.add("SRC_WAVEFORM_SINGLE_WINDOW")
            if "R6_DIRECTION_ANISOTROPY" in m_rules or "R6_SENTINEL_WAVEFORM_FUSION" in m_rules:
                src_groups.add("SRC_TREND_DIRECTION_RATIO")

            for exp in exp_list:
                ck = exp.get("check_key", "")
                desc = exp.get("desc", "")
                status = "未测"
                detail = "当前采集仅含单测点单窗数据，该项尚未测量。"

                if has_quality_issue:
                    status = "质量不足"
                    detail = "三轴存在同源重复通道，数据质量不足以核验该项。"
                elif dist_ev.get("trend_only") and ck not in ("rule_matched", "field_corroborated"):
                    detail = "本次仅含温振快照，该项需补采波形或现场复测。"
                elif ck == "has_lf_narrowband":
                    if "R1_LF_DOMINANT_VELOCITY" in m_rules:
                        status = "支持"
                        detail = f"测得 {r1_axis or '主'}轴 {r1_fdom:.1f} Hz 窄带主峰（10–1000 Hz 速度 RMS={r1_vel:.2f} mm/s）。"
                    else:
                        status = "相悖"
                        detail = "低频段未检出突出窄带主峰。"
                elif ck == "speed_sweep_amplification":
                    if has_speed_sweep_amp:
                        status = "支持"
                        detail = "补入跨转速/变负荷实测：窄带幅值在特定频率区间显著放大且伴相位翻转。"
                        src_groups.add("SRC_DIST_SPEED_SWEEP")
                        distinguishing_bonus += 16
                        change_reasons.append("补入跨转速窄带放大区分证据，提升结构共振优先级")
                    elif dist_ev.get("speed_sweep_amplification") is False:
                        status = "相悖"
                        detail = "跨转速实测幅值平缓无放大尖峰，不支持共振放大。"
                        distinguishing_bonus -= 10
                        change_reasons.append("跨转速复测无共振放大，下调结构共振优先级")
                elif ck == "multipoint_structural_amp":
                    if has_multipoint_struct:
                        status = "支持"
                        detail = "补入多测点同频对比：底座/管路/机座同频幅值高于轴承座，证实结构传递放大。"
                        src_groups.add("SRC_DIST_MULTIPOINT")
                        distinguishing_bonus += 14
                        change_reasons.append("补入多测点同频放大区分证据，提升结构共振优先级")
                    else:
                        status = "未测"
                        detail = f"当前仅测得 {point_name} 单点，机座、基础、管路及支架均为待验证传递路径。"
                elif ck == "has_lf_velocity":
                    if "R1_LF_DOMINANT_VELOCITY" in m_rules:
                        status = "支持"
                        detail = f"测得 {r1_axis or '主'}轴 10–1000 Hz 速度 RMS={r1_vel:.2f} mm/s（与共振放大共用同一 R1 低频规则，不能单独区分）。"
                    else:
                        status = "相悖"
                        detail = "低频速度未触发显著异常。"
                elif ck == "harmonic_family_detected":
                    if has_harmonic_family:
                        status = "支持"
                        detail = "补入频谱复核：检出显著 1×/2×/3× 多阶谐波族及重复冲击特征。"
                        src_groups.add("SRC_DIST_HARMONICS")
                        distinguishing_bonus += 16
                        change_reasons.append("补入多阶谐波族与冲击区分证据，提升机械松动优先级")
                    elif r1_fdom >= 100.0 and not confirmed_1x_match:
                        status = "未测"
                        detail = f"本窗仅突出 {r1_fdom:.1f} Hz 单一窄带峰，未见明确 1×/2×/3× 松动谐波族（且缺实测转速核验）。"
                elif ck == "soft_foot_relative_vib":
                    if has_soft_foot_rel:
                        status = "支持"
                        detail = "补入底脚与底座相对振动/塞尺复核：证实存在结合面相对运动或软脚间隙。"
                        src_groups.add("SRC_DIST_SOFTFOOT")
                        distinguishing_bonus += 16
                        change_reasons.append("补入底脚相对振动/软脚实测区分证据，提升机械松动优先级")
                    else:
                        status = "未测"
                        detail = f"当前测点位于 {point_name}，未测底脚与底座相对振动及轴承座结合面松动。"
                elif ck == "has_high_order_lf_peak":
                    if v40 and has_bpf_match:
                        status = "支持"
                        detail = "已知叶片数与实测转速符合叶频关系；以对应阶次核验优先。"
                    elif v40 and r1_hit_obj is None:
                        detail = "当前缺可用于核对的低频主峰。"
                    elif r1_fdom >= 100.0:
                        status = "支持"
                        detail = f"测得 {r1_axis or '主'}轴 {r1_fdom:.1f} Hz（>=100 Hz）窄带主峰。"
                    else:
                        status = "相悖"
                        detail = f"主峰 {r1_fdom:.1f} Hz < 100 Hz。"
                elif ck == "bpf_order_matched":
                    if has_bpf_match:
                        status = "支持"
                        detail = "结合实测转速与叶片数核验，主峰频率落入 1×/2× 叶频 (BPF) 容差内。"
                        src_groups.add("SRC_DIST_BPF_ORDER")
                        distinguishing_bonus += 16
                        change_reasons.append("补入实测转速与叶片数并吻合叶频(BPF)，提升水力/气动激励优先级")
                    elif meta.get("measured_rpm") and meta.get("blade_count"):
                        status = "相悖"
                        detail = "结合实测转速与叶片数核验，主峰频率偏离 1×/2× 叶频 (BPF)。"
                        distinguishing_bonus -= 8
                        change_reasons.append("主峰与实测叶频不吻合，下调叶频激励优先级")
                    else:
                        status = "未测"
                        detail = "缺失实测转速或叶轮叶片数台账，暂无法核验主峰是否等于叶频（不代填额定转速）。"
                elif ck == "flow_pressure_sensitive":
                    if has_flow_sens:
                        status = "支持"
                        detail = "补入工艺工况关联：主峰幅值随流量/压差显著变化。"
                        src_groups.add("SRC_DIST_PROCESS")
                        distinguishing_bonus += 12
                        change_reasons.append("补入流量/压差敏感性证据，提升水力/气动激励优先级")
                elif ck == "has_axial_dominance":
                    if AXIAL_RULE in m_rules:
                        status = "支持"
                        detail = axial_rule["evidence_summary"]
                    elif "R6_MISALIGNMENT_PHASE_OR_2X" in m_rules:
                        status = "支持"
                        detail = "工况稳态分段后存在轴向倍频或径向定向响应。"
                        src_groups.add("SRC_WAVEFORM_SINGLE_WINDOW")
                    elif "R6_DIRECTION_ANISOTROPY" in m_rules or "R6_SENTINEL_WAVEFORM_FUSION" in m_rules:
                        status = "支持"
                        detail = "热平衡稳态或短窗测得轴向速度占比显著（A/max(V,H) >= 0.65）。"
                    else:
                        status = "未测"
                elif ck == "axial_1x2x_dominant":
                    if AXIAL_RULE in m_rules:
                        status = "支持"
                        detail = "同窗轴向 1X 达到幅值与方向门槛，传递路径待跨点复测。"
                    elif v40 and "R6_MISALIGNMENT_PHASE_OR_2X" in m_rules:
                        status = "支持"
                        detail = "同一稳态窗的轴向 2X／1X 或同步径向相位满足复核门槛，仍需独立现场证据。"
                        src_groups.add("SRC_WAVEFORM_SINGLE_WINDOW")
                    elif has_axial_1x2x:
                        status = "支持"
                        detail = "轴向频谱以 1×/2× 转频为主导。"
                        src_groups.add("SRC_DIST_AXIAL_1X2X")
                        distinguishing_bonus += 12
                        change_reasons.append("补入轴向 1×/2× 主导证据，提升不对中优先级")
                    elif r1_fdom >= 100.0:
                        status = "相悖"
                        detail = f"当前轴向主导峰为 {r1_fdom:.1f} Hz 高阶窄带而非 1×/2× 转频，削弱纯不对中解释。"
                elif ck == "coupling_phase_opposite":
                    if has_coupling_phase:
                        status = "支持"
                        detail = "跨联轴器两侧测点轴向呈 180° 反相。"
                        src_groups.add("SRC_DIST_PHASE")
                        distinguishing_bonus += 14
                        change_reasons.append("补入跨联轴器反相证据，提升不对中优先级")
                elif ck == "rule_matched":
                    status = "支持"
                    detail = ev_notes[0] if ev_notes else f"命中规则 {', '.join(m_rules)}。"
                elif ck == "field_corroborated":
                    if hid in field_verified_set:
                        status = "支持"
                        detail = "现场复核已确认该机理。"
                        src_groups.add("SRC_FIELD_VERIFIED")
                        distinguishing_bonus += 20
                        change_reasons.append("现场复核已确认，升级为经现场验证")

                entry = {"expectation_id": exp.get("id", ""), "expectation": desc, "status": status, "detail": detail}
                if status == "支持":
                    supporting.append(entry)
                elif status == "相悖":
                    counter_ev.append(entry)
                else:
                    missing_ev.append(entry)

            # 判定机理支持等级（可疑 / 有独立证据支持 / 经现场验证）
            n_groups = max(1, len(src_groups))
            if hid in field_verified_set:
                support_lvl = "经现场验证"
            elif n_groups >= 2 and distinguishing_bonus > 0:
                support_lvl = "有独立证据支持"
            else:
                support_lvl = "可疑"

            mech_rec = {
                "applicable_scope": tmpl.get("applicable_scope", f"适用于 {eq_name}（当前测点：{point_name}）"),
                "physical_mechanism": tmpl.get("excitation_and_path", hdef["name_zh"]),
                "supporting_evidence": supporting,
                "counter_evidence": counter_ev,
                "missing_or_unmeasured": missing_ev,
                "competing_explanations": tmpl.get("competing_hypotheses", []),
                "discrimination_criteria": tmpl.get("discrimination_tests", ""),
                "priority_change_criteria": tmpl.get("priority_change_criteria", ""),
                "current_support_level": support_lvl,
                "independent_source_groups": n_groups,
                "verification_closure": {
                    "target_points": f"以当前实测点（{point_name}）为基准，扩展对比负载端、被驱动端轴承座及底座/管路",
                    "required_condition": "同负荷/同转速稳态及变转速对比工况",
                    "closure_status": "已闭环验证" if hid in field_verified_set else "待现场复核闭环",
                    "retest_value": dist_ev.get("retest_values", {}).get(hid, "待复测录入"),
                    "field_conclusion": dist_ev.get("field_conclusions", {}).get(hid, "待现场复核后填写"),
                },
            }
            return mech_rec, distinguishing_bonus, support_lvl, n_groups, "；".join(change_reasons)

        scored: List[Tuple[int, str, List[str], List[str], Dict[str, Any], Dict[str, Any], str, int, str]] = []
        governance_supplements = []
        for hid in allowed_hyps:
            hdef = self.hypotheses.get(hid)
            if hdef is None:
                continue
            if policy and hid in policy["blocked_hypotheses"]:
                continue
            if (v40 and hid == "HYP_BELT_SLIP_ECCENTRIC"
                    and (not v40["component_routing"].get("belt_source_allowed")
                         or current and v40["component_routing"].get("drive_type") != "belt")):
                continue
            if v40 and hid.startswith("HYP_VFD_") and (asset_metadata or {}).get("motor_drive")=="fixed":
                continue
            if v40 and hid.startswith("HYP_BEARING_") and not v40["component_routing"].get("bearing_allowed"):
                continue
            matched_rules = sorted(
                set(direct_rec_hyps.get(hid, []))
                | (set(hdef.get("trigger_rules", [])) & set(hit_rule_map.keys()))
            )
            if hid == "HYP_SINGLE_MOTOR_TEMPLATE_GAP" and "single_motor_incomplete_template" in risk_flags:
                matched_rules.append("TEMPLATE_RISK_SINGLE_MOTOR")
            if hid == "HYP_TEMPLATE_BORROWING_MISMATCH" and "field_template_borrowing_risk" in risk_flags:
                matched_rules.append("TEMPLATE_RISK_BORROWING")

            if not matched_rules:
                continue
            if current and hdef["category"] == GOVERNANCE_CATEGORY:
                governance_supplements.extend(hdef["required_supplements"])
                continue

            ev_notes: List[str] = []
            priority_score = 0
            ordered_rules = sorted(
                matched_rules,
                key=lambda r: (0 if (hid in ("HYP_SCREW_ROTOR_MESH", "HYP_GEAR_MESH_MODULATION") and r == "R7_HARMONIC_COMB_MESH") else 1, r),
            )
            for rid in ordered_rules:
                if rid in hit_rule_map:
                    for note in hit_rule_map[rid]:
                        if note not in ev_notes:
                            ev_notes.append(note)
                if rid == "R1_LF_DOMINANT_VELOCITY":
                    priority_score += 30
                elif rid in ("R3_HF_PWM_OR_EM_COMB", "R4_UHF_SYNC_RUB_OR_LUBE", "R5_UHF_ASYNC_BEARING_IMPACT"):
                    priority_score += 20
                elif rid == "R7_HARMONIC_COMB_MESH":
                    priority_score += 22
                elif rid == "R2_DUAL_LF_NON_INTEGER_PEAKS":
                    priority_score += 18 if not policy or secondary_qualified else 0
                elif rid == "R6_DIRECTION_ANISOTROPY":
                    priority_score += 14
                elif rid in ("R0_FORMAT_TIMEBASE_AUDIT", "R0_TRIAXIAL_DUPLICATE_CHANNEL"):
                    priority_score += 15
                else:
                    priority_score += 0 if policy and rid == "R10_NONSYNCHRONOUS_SHAFT_CANDIDATE" else 10

            if confirmed_1x_match and hid == "HYP_UNBALANCE_1X":
                priority_score += 25
            if extreme_hf_vfd_carrier and hid == "HYP_VFD_PWM_EM_HARMONIC" and "R1_LF_DOMINANT_VELOCITY" not in hit_rule_map:
                priority_score += 28
            if not policy and "螺杆" in eq_name and hid == "HYP_SCREW_ROTOR_MESH":
                priority_score += 4
            elif not policy and "螺杆" in eq_name and hid == "HYP_GEAR_MESH_MODULATION":
                priority_score -= 15
            # 注意 [v3.6]：移除对 HYP_STRUCTURAL_RESONANCE 的无依据 +3 加分，防止仅凭共用 R1 规则与竞争候选人为拉开排序！
            if hid == "HYP_UNBALANCE_1X" and confirmed_1x_match:
                priority_score += 3
            if hid == "HYP_VFD_PWM_EM_HARMONIC" and extreme_hf_vfd_carrier:
                priority_score += 3

            if waveform_snapshot_alignment and waveform_snapshot_alignment.get("matched"):
                al_note = waveform_snapshot_alignment.get("alignment_note")
                if al_note and hid in ("HYP_VFD_PWM_EM_HARMONIC", "HYP_SCREW_ROTOR_MESH", "HYP_MISALIGNMENT"):
                    ev_notes.append(f"[时空对齐] {al_note}")

            mech_rec, dist_bonus, support_lvl, n_groups, chg_reason = _build_mechanism_record(
                hid, hdef, matched_rules, ev_notes
            )
            priority_score += dist_bonus
            if v40 is not None or policy:
                weight = v40_weights.get(hid, 0)
                contradiction = bool(mech_rec["counter_evidence"])
                unresolved_modulation = (hid == "HYP_BEARING_OUTER_OR_EDM" and
                            (v40 or {}).get("bearing_geometry_check",{}).get("attribution")=="当前仅支持周期调制")
                priority_score += weight - (35 if contradiction else 0)
                weak_secondary = bool(policy and not secondary_qualified and set(matched_rules) <= {
                    "R2_DUAL_LF_NON_INTEGER_PEAKS", "R10_NONSYNCHRONOUS_SHAFT_CANDIDATE",
                })
                if weak_secondary:
                    priority_score = min(priority_score, 6)
                mech_rec["v40_ranking"] = {
                    "evidence_score": priority_score, "feature_adjustment": weight,
                    "counter_penalty": -35 if contradiction else 0,
                    "first_candidate_blocked": contradiction or unresolved_modulation, "basis": "证据排序分值，不表示概率",
                }
                if policy:
                    mech_rec["v40_ranking"].update(channel=_evidence_channel(matched_rules), observation_only=weak_secondary)
                if contradiction:
                    chg_reason = "；".join(filter(None, (chg_reason, "有明确反证，扣 35 分并限制首位与首要等级")))
            scored.append((priority_score, hid, matched_rules, ev_notes, hdef, mech_rec, support_lvl, n_groups, chg_reason))

        scored.sort(key=lambda x: (bool(x[5].get("v40_ranking", {}).get("first_candidate_blocked")), -x[0], x[1]))
        if (v40 or {}).get("engine_version")=="4.4":
            from core.trial import exclusion
            accepted=[]
            v40["preselection"]=[]
            for row in scored:
                reason=exclusion(row[1],v40,meta)
                if row[5].get("v40_ranking",{}).get("observation_only"):
                    reason=reason or "次峰未满足独立机理准入，仅保留观测"
                if reason:
                    v40["preselection"].append(dict(id=row[1],hit=row[2],allowed=False,rank=None,
                        excluded=reason,scores=row[5].get("v40_ranking",{})))
                else:
                    accepted.append(row)
            scored=accepted
        if policy:
            scored = _fuse_evidence_channels(scored, v40)

        # 检测共享同一证据且无区分依据的并列待区分候选组
        rule_sig_groups: Dict[Tuple[int, Tuple[str, ...]], List[str]] = {}
        for sc_val, hid, m_rules, _, _, _, _, _, chg_r in scored:
            if not chg_r:
                sig = (sc_val, tuple(sorted(m_rules)))
                rule_sig_groups.setdefault(sig, []).append(hid)

        ranked: List[RankedHypothesis] = []
        raw_supplements_acc: List[str] = [*base_supplements, *governance_supplements]
        actions_acc: List[str] = []

        # 全局运行严重度参考（与机理支持度解耦）
        global_sev = "中度关注" if r1_vel >= 2.8 else ("轻度关注" if r1_vel >= 1.5 else "常规跟踪")

        start_rank = 2 if not current and scored and all(
            x[5].get("v40_ranking", {}).get("first_candidate_blocked") for x in scored
        ) else 1
        for idx, (score, hid, m_rules, ev_notes, hdef, mech_rec, support_lvl, n_groups, chg_reason) in enumerate(scored, start=start_rank):
            blocked = mech_rec.get("v40_ranking", {}).get("first_candidate_blocked")
            if blocked:
                tier = "SECONDARY_CANDIDATE" if score >= 18 else "WATCH_ITEM"
                v_prio = "有反证 · 补充鉴别"
            elif (v40 and hid == "HYP_VFD_2FL_EM_ECCENTRICITY"
                  and v40["bearing_geometry_check"].get("electric_2fl_match") is not True):
                tier = "SECONDARY_CANDIDATE"
                v_prio = "竞争解释 · 优先鉴别"
            elif v40 and m_rules == ["R1_LF_DOMINANT_VELOCITY"] and not chg_reason and not confirmed_1x_match:
                tier = "SECONDARY_CANDIDATE"
                v_prio = "共用频谱 · 等待独立证据"
            elif score >= 30:
                tier = "PRIMARY_CANDIDATE"
                v_prio = "P1_高优复核"
            elif score >= 18:
                tier = "SECONDARY_CANDIDATE"
                v_prio = "P2_常规复核"
            else:
                tier = "WATCH_ITEM"
                v_prio = "P3_跟踪观察"

            sig = (score, tuple(sorted(m_rules)))
            peers = [p for p in rule_sig_groups.get(sig, []) if p != hid] if not chg_reason else []
            is_tie = len(peers) > 0
            peer_names = [f"{self.hypotheses[p]['name_zh']}({p})" for p in peers]
            if is_tie:
                mech_rec["indistinguishable_tie_note"] = (
                    f"与 {'、'.join(peer_names)} 共用相同触发规则（{', '.join(m_rules)}）且缺少区分证据，当前并列待区分；"
                    f"请优先执行：{mech_rec.get('discrimination_criteria', '跨工况与多测点复测')}。"
                )

            ranked.append(RankedHypothesis(
                rank=idx,
                tier=tier,
                hypothesis_id=hid,
                name_zh=AXIAL_LABEL if hid == AXIAL_HYPOTHESIS and AXIAL_RULE in m_rules else hdef["name_zh"],
                category=hdef["category"],
                matched_rules=m_rules,
                evidence_notes=ev_notes or hdef["evidence_checklist"][:2],
                required_supplements=hdef["required_supplements"],
                field_inspection_actions=hdef["field_inspection_actions"],
                anti_false_positive_notes=hdef["anti_false_positive_notes"],
                severity=global_sev,
                verification_priority=v_prio,
                mechanism_support_level=support_lvl,
                is_indistinguishable_tie=is_tie,
                indistinguishable_with=peers,
                independent_source_groups=n_groups,
                mechanism_record=mech_rec,
                change_reason=chg_reason,
            ))
            raw_supplements_acc.extend(hdef["required_supplements"])
            actions_acc.extend(hdef["field_inspection_actions"])

        if audit_result is not None:
            actions_acc.extend(audit_result.recommendations)
        if triaxial_audit is not None:
            actions_acc.extend(triaxial_audit.recommendations)

        # 结构化补证清单去重 + 上下文自动消项
        canonical_map: Dict[str, str] = {}
        for raw_s in raw_supplements_acc:
            k, label = _classify_supplement(raw_s)
            if k not in canonical_map:
                canonical_map[k] = label

        auto_cleared: List[str] = []
        if triaxial_audit is not None:
            if triaxial_audit.direction_ratios_valid and "NEED_TRIAXIAL_WAVE" in canonical_map:
                canonical_map.pop("NEED_TRIAXIAL_WAVE")
                auto_cleared.append("NEED_TRIAXIAL_WAVE（已提供独立有效的三轴波形并完成方向比计算）")
            elif triaxial_audit.duplicate_channels_detected:
                canonical_map["NEED_TRIAXIAL_WAVE"] = (
                    f"重新分别导出真实的独立 A/H/V 三轴波形（本次通道对 {triaxial_audit.duplicate_pairs} 同源重复）"
                )

        if known_shaft_freqs and len(known_shaft_freqs) > 0:
            has_motor = any("motor" in k.lower() or "电机" in k for k in known_shaft_freqs)
            if confirmed_1x_match and has_motor and "NEED_SHAFT_SPEED_AND_POLES" in canonical_map:
                canonical_map.pop("NEED_SHAFT_SPEED_AND_POLES")
                auto_cleared.append("NEED_SHAFT_SPEED_AND_POLES（已提供电机与从动轴已知转频并锁定 1X）")
            elif confirmed_1x_match and "NEED_SHAFT_SPEED_AND_POLES" in canonical_map:
                canonical_map["NEED_SHAFT_SPEED_AND_POLES"] = (
                    "已锁定风机 1X 转频，仅需补充电机铭牌额定转速/极数以确认双轴传动比"
                )
                auto_cleared.append("已消去“核实主峰是否等于 1X”（已由已知转频锁定）")

        if sentinel_quadrant and "NEED_10MIN_TREND_HISTORY" in canonical_map:
            canonical_map.pop("NEED_10MIN_TREND_HISTORY")
            auto_cleared.append(f"NEED_10MIN_TREND_HISTORY（已接入 10 分钟宏观温振象限 {sentinel_quadrant}）")

        if waveform_snapshot_alignment and waveform_snapshot_alignment.get("matched"):
            ts_m = waveform_snapshot_alignment.get("timestamp")
            st_m = waveform_snapshot_alignment.get("point_state_zh")
            auto_cleared.append(f"WAVEFORM_SNAPSHOT_ALIGNMENT（已完成 32K 波形与当日 10 分钟快照 [{ts_m} · {st_m}] 自动时空对齐）")

        structured_supps = [{"item_key": k, "description": v} for k, v in canonical_map.items()]
        merged_supps = [item["description"] for item in structured_supps]

        res = HypothesisInferenceResult(
            query_equipment=str(equipment_query),
            matched_template_id=tpl_id,
            matched_equipment_name=eq_name,
            matched_family=family,
            match_mode=match_mode,
            template_risk_flags=risk_flags,
            audit_status=audit_status,
            recommended_fs_hz=rec_fs,
            audit_warnings=audit_warnings,
            ranked_hypotheses=ranked,
            merged_supplement_checklist=merged_supps,
            merged_field_actions=list(dict.fromkeys(actions_acc)),
            structured_supplement_checklist=structured_supps,
            auto_cleared_supplements=auto_cleared,
        )
        return res.to_dict() if return_detail else res


def run_layer1_to_kb_pipeline(
    csv_path: Union[str, Path],
    equipment_query: Union[int, str],
    alarm_velocity_rms_mm_s: Optional[float] = None,
    sentinel_quadrant: Optional[str] = None,
    known_shaft_freqs: Optional[Dict[str, float]] = None,
    include_layer2_bearing_screen: bool = True,
    kb_dir: Optional[Union[str, Path]] = None,
    waveform_timestamp: Optional[str] = None,
    asset_metadata: Optional[Dict[str, Any]] = None,
    distinguishing_evidence: Optional[Dict[str, Any]] = None,
    point_name: Optional[str] = None,
    reference_line: Optional[ReferenceLineMeta] = None,
    return_detail: bool = False,
) -> Dict[str, Any]:
    """
    一键本地单通道流水线：
    CSV 格式与时基自检 -> 多频段联合诊断规则 -> [可选]Layer 2 电磁屏蔽盲轴承筛查 -> 122 类设备本地故障假设库推理。
    """
    audit_res, amp_ac = audit_waveform_csv(
        csv_path,
        alarm_velocity_rms_mm_s=alarm_velocity_rms_mm_s,
        return_detail=False,
    )
    joint_res = evaluate_multiband_joint_rules(
        amp_ac,
        fs=audit_res.recommended_fs_hz,
        sentinel_quadrant=sentinel_quadrant,
        known_shaft_freqs=known_shaft_freqs,
        return_detail=False,
    )
    kb = FaultHypothesisKB(kb_dir=kb_dir)
    hyp_res = kb.infer_hypotheses(
        equipment_query=equipment_query,
        joint_result=joint_res,
        audit_result=audit_res,
        known_shaft_freqs=known_shaft_freqs,
        sentinel_quadrant=sentinel_quadrant,
        return_detail=False,
    )

    l2_bearing = None
    if include_layer2_bearing_screen:
        dom_match = joint_res.known_shaft_matches.get("dominant_peak")
        known_fr = dom_match["known_hz"] if dom_match else (
            next(iter(known_shaft_freqs.values())) if known_shaft_freqs else None
        )
        l2_bearing = blind_bearing_screening(
            amp_ac,
            fs=audit_res.recommended_fs_hz,
            unit=audit_res.inferred_unit if audit_res.inferred_unit == "m/s²" else "m/s²",
            em_excluded_bands_hz=[tuple(b) for b in joint_res.em_contaminated_bands_hz],
            em_modulation_freqs_hz=joint_res.em_modulation_freqs_hz,
            known_fr_hz=known_fr,
        )

    if return_detail:
        out: Dict[str, Any] = {
            "format_timebase_audit": audit_res.to_dict(),
            "multiband_joint_rules": joint_res.to_dict(),
            "fault_hypothesis_inference": hyp_res.to_dict(),
        }
        if l2_bearing is not None:
            out["layer2_blind_bearing_screening"] = l2_bearing.to_dict()
        return out

    out_obj: Dict[str, Any] = {
        "format_timebase_audit": audit_res,
        "multiband_joint_rules": joint_res,
        "fault_hypothesis_inference": hyp_res,
        "joint_trend_spectrum_evidence": joint_evidence,
    }
    if l2_bearing is not None:
        out_obj["layer2_blind_bearing_screening"] = l2_bearing
    return out_obj


def run_triaxial_layer1_to_kb_pipeline(
    axis_sources: Dict[str, Union[str, Path, Sequence[str]]],
    equipment_query: Union[int, str],
    alarm_velocity_rms_mm_s: Optional[float] = None,
    sentinel_quadrant: Optional[str] = None,
    known_shaft_freqs: Optional[Dict[str, float]] = None,
    snapshot_source: Optional[Union[str, Path, Sequence[SnapshotPoint], SnapshotSentinelResult]] = None,
    include_layer2_bearing_screen: bool = True,
    kb_dir: Optional[Union[str, Path]] = None,
    waveform_timestamp: Optional[str] = None,
    asset_metadata: Optional[Dict[str, Any]] = None,
    distinguishing_evidence: Optional[Dict[str, Any]] = None,
    point_name: Optional[str] = None,
    reference_line: Optional[ReferenceLineMeta] = None,
    return_detail: bool = False,
    *,
    _flexible: bool = False,
    engine_version: str | None = None,
    include_v40_plot_series: bool = True,
) -> Dict[str, Any]:
    """
    [v3.3 全面升级] 一键三轴联合诊断流水线：
    1. 多轴同源防呆自检 (`audit_triaxial_bundle`)；
    2. [可选] 自动解析 10 分钟温振趋势 Excel / 快照并完成 32K 波形与快照时间戳对齐 (`match_waveform_to_snapshot`)；
    3. 对 V/H/A 三轴全量执行多频段规则与高阶机械啮合谐波梳提取，并做可审计并集融合；
    4. Layer 2 电磁屏蔽 + 峭度硬门控盲轴承筛查 (`blind_bearing_screening`)；
    5. KB122 本地故障假设分级推理。
    """
    if engine_version is None:
        import warnings
        warnings.warn("旧三轴接口沿用 3.6，新增调用请使用 run_flexible_diagnosis_pipeline 或显式指定版本。",
                      DeprecationWarning,stacklevel=2)
        engine_version="3.6"
    if not _flexible and engine_version == "4.4":
        return run_flexible_diagnosis_pipeline(axis_sources,equipment_query,snapshot_source=snapshot_source,
            known_shaft_freqs=known_shaft_freqs,include_layer2_bearing_screen=include_layer2_bearing_screen,
            kb_dir=kb_dir,waveform_timestamp=waveform_timestamp,asset_metadata=asset_metadata,point_name=point_name,
            reference_line=reference_line,alarm_velocity_rms_mm_s=alarm_velocity_rms_mm_s,
            engine_version=engine_version,include_v40_plot_series=include_v40_plot_series)
    metadata = dict(asset_metadata or {})
    kb = FaultHypothesisKB(kb_dir=kb_dir)
    profile, _ = kb.lookup_equipment(equipment_query)
    audit_settings, joint_settings = {}, {}
    if engine_version in PHYSICAL_EVIDENCE_ENGINES:
        from family_policy import resolve_family_policy
        from format_timebase_audit_operator import FormatAuditConfig
        from multiband_joint_rules_operator import MultibandThresholds
        from physical_evidence_v421 import mains_frequency
        from v40_equipment import component_context

        component = component_context(profile, metadata, point_name or "")
        policy = resolve_family_policy(profile, metadata, component, engine_version=engine_version)
        grid = mains_frequency(metadata)
        audit_settings["config"] = FormatAuditConfig(grid_hz=grid, structured_saturation=True)
        joint_settings["trial"] = engine_version=="4.4"
        joint_settings["config"] = MultibandThresholds(
            grid_hz=grid, vel_warn_mm_s=policy.vel_bands_mm_s[1],
            vel_alarm_mm_s=policy.velocity_high_alert_mm_s, vel_severe_mm_s=policy.velocity_critical_floor_mm_s,
        )
    tri_audit, axis_waves = audit_triaxial_bundle(
        axis_sources,
        alarm_velocity_rms_mm_s=alarm_velocity_rms_mm_s,
        return_detail=False,
        acceleration_si=_flexible or engine_version in SIGNAL_ENGINES,
        **audit_settings,
    )
    if (_flexible or engine_version in SIGNAL_ENGINES) and any(a.status == "BLOCK_INVALID" for a in tri_audit.axis_audits.values()):
        raise ValueError("波形自检未通过：" + "；".join(tri_audit.issues))
    flexible_guards = _flexible or engine_version in SIGNAL_ENGINES
    use_direction = not flexible_guards or len(axis_waves) == 3
    if flexible_guards and use_direction:
        rates = [item.recommended_fs_hz for item in tri_audit.axis_audits.values()]
        durations = [item.n_samples / item.recommended_fs_hz for item in tri_audit.axis_audits.values()]
        use_direction = max(rates) / min(rates) <= 1.02 and max(durations) / min(durations) <= 1.02
        if not use_direction:
            tri_audit.issues.append("各轴采样率或窗口时长不一致，已停用 R6 三轴方向比。")
    if not use_direction:
        tri_audit.direction_ratios_valid = False
        tri_audit.direction_ratio_vh = None
        tri_audit.direction_ratio_a = None
    prim_ax = tri_audit.primary_axis
    prim_audit = tri_audit.axis_audits[prim_ax]
    prim_wave = axis_waves[prim_ax]

    # 解析可选的 10 分钟温振快照并执行波形-快照时空对齐
    sentinel_res: Optional[SnapshotSentinelResult] = None
    snaps_list: List[SnapshotPoint] = []
    waveform_alignment: Optional[Dict[str, Any]] = None

    if snapshot_source is not None:
        if isinstance(snapshot_source, SnapshotSentinelResult):
            sentinel_res = snapshot_source
        elif isinstance(snapshot_source, (str, Path)):
            snaps_list, meta = load_cms_trend_excel(snapshot_source)
            if _flexible and not snaps_list:
                raise ValueError("温振趋势没有可用快照。")
            sentinel_res = evaluate_discrete_snapshots(
                snaps_list,
                asset_id=metadata.get("asset_id") or meta.get("asset_id", "UNKNOWN"),
                point_name=point_name or meta.get("point_name", "电机负载端"),
                engine_version=engine_version,
            )
        elif isinstance(snapshot_source, Sequence):
            snaps_list = list(snapshot_source)
            if _flexible:
                sentinel_res = evaluate_discrete_snapshots(
                    snaps_list, asset_id=(asset_metadata or {}).get("asset_id") or "UNKNOWN",
                    point_name=point_name or "监测测点",
                    engine_version=engine_version,
                )
            else:
                sentinel_res = evaluate_discrete_snapshots(snaps_list, engine_version=engine_version)

        if sentinel_res is not None:
            if not sentinel_quadrant:
                sentinel_quadrant = sentinel_res.thermal_vib_quadrant
            if snaps_list:
                waveform_alignment = match_waveform_to_snapshot(
                    snaps_list,
                    sentinel_res,
                    tri_audit.axis_vel_rms_mm_s,
                    tri_audit.axis_acc_rms_m_s2,
                    waveform_timestamp=waveform_timestamp,
                    require_clock=engine_version in SIGNAL_ENGINES,
                )

    steady_ratio_a = (
        sentinel_res.triaxial_diagnosis.get("axial_to_radial_ratio")
        if sentinel_res is not None and use_direction else None
    )
    ramp_corr = (
        sentinel_res.steady_summary.get("ramp_temp_hf_corr")
        if sentinel_res is not None else None
    )

    # [v3.6] 若三轴独立有效，以低频速度 RMS 最大轴作为 R1 主评估轴（确保报告中引用的速度与主峰方向一致），同时保留全部三轴明细
    vel_dom_ax = (
        max(tri_audit.axis_vel_rms_mm_s, key=tri_audit.axis_vel_rms_mm_s.get)
        if (not tri_audit.duplicate_channels_detected and tri_audit.axis_vel_rms_mm_s)
        else prim_ax
    )
    eval_ax = vel_dom_ax if vel_dom_ax in axis_waves else prim_ax
    eval_wave = axis_waves[eval_ax]
    eval_audit = tri_audit.axis_audits[eval_ax]

    joint_res = evaluate_multiband_joint_rules(
        eval_wave,
        fs=eval_audit.recommended_fs_hz,
        sentinel_quadrant=sentinel_quadrant,
        direction_ratio_vh=tri_audit.direction_ratio_vh,
        direction_ratio_a=tri_audit.direction_ratio_a,
        known_shaft_freqs=known_shaft_freqs,
        triaxial_audit_status=tri_audit.status,
        steady_direction_ratio_a=steady_ratio_a,
        ramp_temp_hf_corr=ramp_corr,
        axis_label=eval_ax,
        return_detail=False,
        **joint_settings,
    )

    # [v3.3 P1 新增] 对其余独立轴（如 H/A 轴）并行执行多频段与谐波梳提取，并做并集融合
    per_axis_multiband: Dict[str, Any] = {eval_ax: joint_res.to_dict()}
    if not tri_audit.duplicate_channels_detected:
        existing_rule_ids = {h.rule_id for h in joint_res.rule_hits}
        existing_comb_f0s = [c["fundamental_hz"] for c in joint_res.harmonic_combs]

        for ax_name, ax_wave in axis_waves.items():
            if ax_name == eval_ax:
                continue
            ax_audit = tri_audit.axis_audits[ax_name]
            ax_jnt = evaluate_multiband_joint_rules(
                ax_wave,
                fs=ax_audit.recommended_fs_hz,
                sentinel_quadrant=sentinel_quadrant,
                known_shaft_freqs=known_shaft_freqs,
                triaxial_audit_status=tri_audit.status,
                axis_label=ax_name,
                return_detail=False,
                **joint_settings,
            )
            per_axis_multiband[ax_name] = ax_jnt.to_dict()

            # 合并电磁调制频率
            for f_em in ax_jnt.em_modulation_freqs_hz:
                if f_em not in joint_res.em_modulation_freqs_hz:
                    joint_res.em_modulation_freqs_hz.append(f_em)
            joint_res.em_modulation_freqs_hz.sort()

            # 合并机械啮合谐波梳（排除 1x/2x/0.5x 同源倍频重复）
            for comb in ax_jnt.harmonic_combs:
                f0 = comb["fundamental_hz"]
                is_dup_comb = False
                for ef in existing_comb_f0s:
                    rat = max(f0, ef) / max(min(f0, ef), 1e-9)
                    if abs(rat - 1.0) < 0.02 or abs(rat - 2.0) < 0.02:
                        is_dup_comb = True
                        break
                if not is_dup_comb:
                    comb_copy = dict(comb)
                    comb_copy["detected_on_axis"] = ax_name
                    joint_res.harmonic_combs.append(comb_copy)
                    existing_comb_f0s.append(f0)

            # 合并主轴未触发但辅轴显著触发的规则（如 H/A 轴主导的 R7_HARMONIC_COMB_MESH 或 R1）
            for rh in ax_jnt.rule_hits:
                if rh.rule_id not in existing_rule_ids:
                    from copy import deepcopy
                    rh_copy = deepcopy(rh)
                    rh_copy.evidence_summary = f"[{ax_name}轴协同检出] {rh_copy.evidence_summary}"
                    joint_res.rule_hits.append(rh_copy)
                    existing_rule_ids.add(rh.rule_id)
                    for hid in rh.candidate_hypothesis_ids:
                        if hid not in joint_res.recommended_hypothesis_ids:
                            joint_res.recommended_hypothesis_ids.append(hid)
                elif rh.rule_id == "R7_HARMONIC_COMB_MESH":
                    # 将辅轴检出的更强双谐波梳证据追加到主轴 R7 描述中
                    prim_r7 = next((h for h in joint_res.rule_hits if h.rule_id == "R7_HARMONIC_COMB_MESH"), None)
                    if prim_r7 is not None and f"[{ax_name}轴" not in prim_r7.evidence_summary:
                        prim_r7.evidence_summary += f"；[{ax_name}轴补充] {rh.evidence_summary}"

    v40_analysis = None
    distinguishing = dict(distinguishing_evidence or {})
    resolved_point = point_name or (sentinel_res.point_name if sentinel_res else "监测测点")
    if engine_version in SIGNAL_ENGINES:
        from chain_drive_evidence import CHAIN_RULE, assess_chain_drive
        from diagnostics_v40 import analyze_signals
        from family_policy import resolve_family_policy
        from v40_equipment import BASE_BEARING
        from v40_reasoning import attach_reasoning
        blocked = (resolve_family_policy(profile, metadata, engine_version=engine_version).blocked_hypotheses
                   if engine_version in POLICY_ENGINES else ())
        v40_analysis = analyze_signals(
            axis_waves, tri_audit, metadata, known_shaft_freqs,
            include_bearing=include_layer2_bearing_screen and BASE_BEARING not in blocked,
            include_series=include_v40_plot_series, engine_version="4.1" if engine_version == "4.0" else engine_version,
            profile=profile,
        )
        attach_reasoning(v40_analysis, profile, metadata, resolved_point,
                         tri_audit.axis_vel_rms_mm_s, snaps_list, waveform_alignment,
                         sentinel=sentinel_res)
        if "chain" in v40_analysis.get("family_policy", {}).get("scope_tags", ()):
            chain_hypotheses = [hid for hid in (profile or {}).get("applicable_hypothesis_ids", ())
                                if CHAIN_RULE in kb.hypotheses.get(hid, {}).get("trigger_rules", ())]
            v40_analysis["chain_evidence"] = assess_chain_drive(v40_analysis, metadata, axis_waves, tri_audit,
                                                               chain_hypotheses)
        for rule in v40_analysis["rule_hits"]:
            joint_res.rule_hits.append(JointRuleHit(
                rule_id=rule["rule_id"], title=rule["rule_id"], severity="WATCH",
                evidence_summary=rule["evidence_summary"], triggered_metrics=rule["triggered_metrics"],
                candidate_hypothesis_ids=rule["candidate_hypothesis_ids"],
            ))
            for hypothesis_id in rule["candidate_hypothesis_ids"]:
                if hypothesis_id not in joint_res.recommended_hypothesis_ids:
                    joint_res.recommended_hypothesis_ids.append(hypothesis_id)
        distinguishing["v40_analysis"] = v40_analysis
    hyp_res = kb.infer_hypotheses(
        equipment_query=equipment_query,
        joint_result=joint_res,
        audit_result=prim_audit,
        triaxial_audit=tri_audit,
        known_shaft_freqs=known_shaft_freqs,
        sentinel_quadrant=sentinel_quadrant,
        waveform_snapshot_alignment=waveform_alignment,
        asset_metadata=asset_metadata,
        distinguishing_evidence=distinguishing,
        point_name=resolved_point,
        return_detail=False,
    )

    if v40_analysis:
        from evidence_v41 import chain_review_section, detail_sections, synthesis
        v40_analysis["detail_sections"] = detail_sections(v40_analysis)
        if v40_analysis.get("chain_evidence"):
            v40_analysis["detail_sections"].append(chain_review_section(v40_analysis["chain_evidence"]))
        v40_analysis["detail_sections"].append(synthesis(v40_analysis,hyp_res.ranked_hypotheses,waveform_alignment))
    l2_bearing = None
    bearing_by_axis = {}
    if v40_analysis is not None and include_layer2_bearing_screen:
        l2_bearing = v40_analysis["blind_bearing"]
        bearing_by_axis = l2_bearing["axis_results"]
    elif include_layer2_bearing_screen:
        dom_match = joint_res.known_shaft_matches.get("dominant_peak")
        known_fr = dom_match["known_hz"] if dom_match else (
            next(iter(known_shaft_freqs.values())) if known_shaft_freqs else None
        )
        l2_bearing = blind_bearing_screening(
            prim_wave,
            fs=prim_audit.recommended_fs_hz,
            unit=prim_audit.inferred_unit if prim_audit.inferred_unit == "m/s²" else "m/s²",
            em_excluded_bands_hz=[tuple(b) for b in joint_res.em_contaminated_bands_hz],
            em_modulation_freqs_hz=joint_res.em_modulation_freqs_hz,
            known_fr_hz=known_fr,
        )

        if _flexible:
            bearing_by_axis[prim_ax] = l2_bearing.to_dict()
            if not tri_audit.duplicate_channels_detected:
                for axis, wave in axis_waves.items():
                    if axis == prim_ax:
                        continue
                    rules = per_axis_multiband[axis]
                    bearing_by_axis[axis] = blind_bearing_screening(
                        wave, fs=tri_audit.axis_audits[axis].recommended_fs_hz,
                        em_excluded_bands_hz=[tuple(v) for v in rules["em_contaminated_bands_hz"]],
                        em_modulation_freqs_hz=rules["em_modulation_freqs_hz"],
                        known_fr_hz=known_fr,
                    ).to_dict()

    if _flexible or engine_version in SIGNAL_ENGINES:
        rates = {axis: aud.recommended_fs_hz for axis, aud in tri_audit.axis_audits.items()}
        tri_lf_acc = analyze_triaxial_lf_acceleration(axis_waves, fs_hz=joint_res.fs_hz, axis_rates=rates)
    else:
        tri_lf_acc = analyze_triaxial_lf_acceleration(axis_waves, fs_hz=joint_res.fs_hz)
    l2_data = l2_bearing.to_dict() if hasattr(l2_bearing, "to_dict") else l2_bearing
    _tmp_pipe = {
        "triaxial_bundle_audit": tri_audit.to_dict(),
        "multiband_joint_rules": joint_res.to_dict(),
        "triaxial_lf_acceleration": tri_lf_acc,
        "per_axis_multiband_rules": per_axis_multiband,
        "fault_hypothesis_inference": hyp_res.to_dict(),
        "snapshot_sentinel": sentinel_res.to_dict() if sentinel_res is not None else None,
        "waveform_snapshot_alignment": waveform_alignment,
        "layer2_blind_bearing_screening": l2_data,
    }
    if v40_analysis is not None:
        from evidence_v41 import velocity_band
        top = next(iter(tri_lf_acc.get("global_top_peaks", [])), {})
        axis = top.get("dominant_axis")
        band = velocity_band(axis_waves[axis], rates[axis], top["freq_hz"]) if axis in axis_waves else None
        _tmp_pipe["component_routing"] = v40_analysis["component_routing"]
        _tmp_pipe["diagnostic_v40"] = v40_analysis
        _tmp_pipe["peak_velocity_band"] = band
        v40_analysis["peak_velocity_band"] = dict(band,axis=axis,peak_hz=top["freq_hz"]) if band else None
    joint_evidence = build_joint_trend_spectrum_evidence(
        _tmp_pipe,
        snapshots=snaps_list,
        asset_id=(sentinel_res.asset_id if sentinel_res else (asset_metadata or {}).get("asset_id", "UNKNOWN")),
        component=hyp_res.matched_equipment_name,
        point_name=point_name or (sentinel_res.point_name if sentinel_res else "监测测点"),
        reference_line=reference_line,
        asset_metadata=asset_metadata,
        family_policy=(v40_analysis or {}).get("family_policy"),
        engine_version=engine_version,
    )

    if return_detail:
        out: Dict[str, Any] = {
            "triaxial_bundle_audit": tri_audit.to_dict(),
            "multiband_joint_rules": joint_res.to_dict(),
            "triaxial_lf_acceleration": tri_lf_acc,
            "per_axis_multiband_rules": per_axis_multiband,
            "fault_hypothesis_inference": hyp_res.to_dict(),
            "joint_trend_spectrum_evidence": joint_evidence,
        }
        if v40_analysis is not None:
            out["diagnostic_v40"] = v40_analysis
            out["engine_version"] = v40_analysis["engine_version"]
        if sentinel_res is not None:
            out["snapshot_sentinel"] = sentinel_res.to_dict()
        if waveform_alignment is not None:
            out["waveform_snapshot_alignment"] = waveform_alignment
        if l2_bearing is not None:
            out["layer2_blind_bearing_screening"] = l2_data
            if _flexible:
                out["bearing_screening_by_axis"] = bearing_by_axis
        if engine_version == "4.4":
            out["_points"] = snaps_list
        return out

    out_obj: Dict[str, Any] = {
        "triaxial_bundle_audit": tri_audit,
        "multiband_joint_rules": joint_res,
        "per_axis_multiband_rules": per_axis_multiband,
        "fault_hypothesis_inference": hyp_res,
    }
    if sentinel_res is not None:
        out_obj["snapshot_sentinel"] = sentinel_res
    if waveform_alignment is not None:
        out_obj["waveform_snapshot_alignment"] = waveform_alignment
    if l2_bearing is not None:
        out_obj["layer2_blind_bearing_screening"] = l2_bearing
    if v40_analysis is not None:
        out_obj["diagnostic_v40"] = v40_analysis
        out_obj["engine_version"] = v40_analysis["engine_version"]
    return out_obj


def run_flexible_diagnosis_pipeline(
    axis_sources: Optional[Dict[str, Any]] = None,
    equipment_query: Union[int, str] = "",
    *,
    snapshot_source=None,
    known_shaft_freqs=None,
    include_layer2_bearing_screen: bool = True,
    kb_dir=None,
    waveform_timestamp=None,
    asset_metadata=None,
    point_name=None,
    reference_line=None,
    alarm_velocity_rms_mm_s=None,
    engine_version: str | None = None,
    include_v40_plot_series: bool = True,
) -> Dict[str, Any]:
    """按实际输入选择算子。保持传统 CLI 调用独立兼容。"""
    from engine_versions import resolve_engine
    requested = engine_version
    engine_version = resolve_engine(engine_version)
    if engine_version not in SIGNAL_ENGINES | {"3.6"}:
        raise ValueError("请选择受支持的诊断版本。")
    if engine_version == "4.0":
        engine_version = "4.1"  # 接受上一版客户端配置，在结果中记录实际引擎。
    sources = {str(axis).upper(): value for axis, value in (axis_sources or {}).items() if value is not None}
    if set(sources) - {"V", "A", "H"}:
        raise ValueError("波形通道须为 V、A 或 H。")
    has_trend = snapshot_source is not None
    if not sources and not has_trend:
        raise ValueError("请至少提供一项数据。")

    missing = []
    if not has_trend:
        input_mode = "WAVEFORM_ONLY"
        missing.append("无温振趋势，跳过启停五态机与温振四象限。")
    elif not sources:
        input_mode = "TREND_ONLY"
        missing.append("无振动加速度波形，跳过频谱谐波与盲轴承包络筛查。")
    elif len(sources) < 3:
        input_mode = "PARTIAL_WAVEFORM"
    else:
        input_mode = "FULL_TRIAXIAL"
    if 0 < len(sources) < 3:
        missing.append("波形轴不完整，R6 三轴方向比为未测。")
    if sources and not include_layer2_bearing_screen:
        missing.append("本次关闭 Layer2 盲轴承筛查。")

    metadata = dict(asset_metadata or {})
    if sources:
        result = run_triaxial_layer1_to_kb_pipeline(
            sources, equipment_query, snapshot_source=snapshot_source,
            known_shaft_freqs=known_shaft_freqs, waveform_timestamp=waveform_timestamp,
            include_layer2_bearing_screen=include_layer2_bearing_screen, kb_dir=kb_dir,
            asset_metadata=metadata, point_name=point_name, reference_line=reference_line,
            alarm_velocity_rms_mm_s=alarm_velocity_rms_mm_s, return_detail=True, _flexible=True,
            engine_version=engine_version, include_v40_plot_series=include_v40_plot_series,
        )
        audit = result["triaxial_bundle_audit"]
        if audit["duplicate_channels_detected"]:
            missing.append("检出疑似重复轴，关闭 R6 与多轴联合推理，盲轴承筛查限主轴。")
        elif len(sources) == 3 and not audit["direction_ratios_valid"]:
            missing.append("三轴波形方向比不可用，请核对采样率、窗口时长和各轴有效振幅。")
    else:
        if isinstance(snapshot_source, SnapshotSentinelResult):
            sentinel = snapshot_source
            points = []
        else:
            points, trend_meta = (
                load_cms_trend_excel(snapshot_source)
                if isinstance(snapshot_source, (str, Path)) else (list(snapshot_source), {})
            )
            if not points:
                raise ValueError("温振趋势没有可用快照。")
            sentinel = evaluate_discrete_snapshots(
                points, asset_id=metadata.get("asset_id") or trend_meta.get("asset_id", "UNKNOWN"),
                point_name=point_name or trend_meta.get("point_name", "监测测点"),
                engine_version=engine_version,
            )
        quadrant = sentinel.thermal_vib_quadrant
        direction = sentinel.triaxial_diagnosis
        trend_rules = {}
        # 趋势规则使用独立 ID，避免将快照推断计作频谱命中。
        if quadrant.startswith(("Q1", "Q2", "Q3", "Q4")):
            trend_rules["TREND_" + quadrant[:2]] = sentinel.quadrant_label_zh
        if (direction.get("axial_to_radial_ratio") or 0) >= 0.65:
            trend_rules["TREND_AXIAL"] = direction["direction_clue"]
        radial = direction.get("v_to_h_ratio")
        if radial is not None and (radial >= 2.0 or radial <= 0.5):
            trend_rules["TREND_RADIAL"] = direction["direction_clue"]
        if sentinel.inclination_diagnosis.get("sensor_looseness_risk"):
            trend_rules["TREND_SENSOR"] = "倾角出现跳变，优先检查传感器安装及测点基座。"

        kb = FaultHypothesisKB(kb_dir)
        mappings = {
            "TREND_Q1": ("HYP_BEARING_EARLY_LUBE_RUB", "HYP_COOLING_OR_ELECTRICAL_THERMAL"),
            "TREND_Q2": ("HYP_BEARING_EARLY_LUBE_RUB", "HYP_EXTERNAL_TRANSMISSION"),
            "TREND_Q3": ("HYP_UNBALANCE_1X", "HYP_MISALIGNMENT", "HYP_LOOSENESS_SOFTFOOT", "HYP_STRUCTURAL_RESONANCE"),
            "TREND_Q4": ("HYP_COOLING_OR_ELECTRICAL_THERMAL",),
            "TREND_AXIAL": ("HYP_MISALIGNMENT",),
            "TREND_RADIAL": ("HYP_LOOSENESS_SOFTFOOT", "HYP_STRUCTURAL_RESONANCE"),
            "TREND_SENSOR": ("HYP_DATA_TIMEBASE_UNIT_CORRUPTION",),
        }
        for rule in trend_rules:
            for hid in mappings[rule]:
                if hid in kb.hypotheses:
                    definition = dict(kb.hypotheses[hid])
                    definition["trigger_rules"] = [*definition.get("trigger_rules", []), rule]
                    kb.hypotheses[hid] = definition
        distinguishing = {"trend_only": True, "trend_rule_evidence": trend_rules, "engine_version": engine_version}
        if engine_version in POLICY_ENGINES:
            from family_policy import resolve_family_policy
            from v40_equipment import component_context
            profile, _ = kb.lookup_equipment(equipment_query)
            ctx = component_context(profile, metadata, point_name or sentinel.point_name)
            distinguishing["family_policy"] = resolve_family_policy(profile, metadata, ctx, engine_version=engine_version).to_dict()
        inference = kb.infer_hypotheses(
            equipment_query, sentinel_quadrant=quadrant, point_name=point_name or sentinel.point_name,
            asset_metadata=metadata, distinguishing_evidence=distinguishing,
            return_detail=True,
        )
        result = {"snapshot_sentinel": sentinel.to_dict(), "fault_hypothesis_inference": inference}
        result["joint_trend_spectrum_evidence"] = build_joint_trend_spectrum_evidence(
            result, snapshots=points, asset_id=sentinel.asset_id, point_name=point_name or sentinel.point_name,
            component=inference.get("matched_equipment_name", ""), reference_line=reference_line,
            asset_metadata=metadata,
            family_policy=distinguishing.get("family_policy"),
            engine_version=engine_version,
        )
    if has_trend:
        sentinel = result.get("snapshot_sentinel", {})
        quadrant = sentinel.get("thermal_vib_quadrant", "")
        risk = result["joint_trend_spectrum_evidence"]["risk_assessment"]
        if quadrant.startswith(("Q1", "Q2", "Q4")) and risk["risk_tier"] in {"常规跟踪", "轻度关注"}:
            risk["risk_tier"] = "中度关注"
            risk["risk_statement"] = sentinel["quadrant_label_zh"] + "，建议按同工况优先复核温振异常。"
        if not sources:
            risk["data_coverage_summary"] = "仅有温振快照，频谱与盲轴承未测。"
            if engine_version not in POLICY_ENGINES and not quadrant.startswith(("Q1", "Q2", "Q4")):
                risk["risk_statement"] = sentinel.get("quadrant_label_zh", "")
    if engine_version in SIGNAL_ENGINES and not has_trend:
        evidence = result["joint_trend_spectrum_evidence"]
        evidence["risk_assessment"]["data_coverage_summary"] = "仅有本次抓拍波形，历史和峰值工况未经数值趋势核验。"
    result.update(input_mode=input_mode, engine_version=engine_version,
                  available_channels={"trend": has_trend, **{axis: axis in sources for axis in "VAH"}},
                  degraded_capabilities=missing)
    from operating_decision import operating_decision
    result["operating_decision"] = operating_decision(result, metadata)
    if engine_version in VISUAL_ENGINES:
        from core.trend_windows import trend_evidence

        bundle = result.get("diagnostic_v40", {}).get("visual_evidence_bundle", {})
        visual = trend_evidence(result) if has_trend else None
        if visual:
            bundle["chart_4"] = visual
        result["visual_evidence_bundle"] = bundle
    result.update(requested_engine=requested, effective_engine=engine_version, plugin_version=None)
    if engine_version == "4.4":
        from core.trial import finalize
        finalize(result, metadata, result.pop("_points", None) if sources else points,
                 waveform_timestamp, kb_dir, equipment_query, known_shaft_freqs)
    return result
