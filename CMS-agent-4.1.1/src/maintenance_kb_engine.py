"""
独立维保建议知识库调用引擎 (Maintenance Recommendation KB Engine — v3.3)

职责：
1. 纯本地加载 `data/maintenance_kb/maintenance_recommendations_catalog.json`（覆盖全部 22 条标准故障假设与 6 大设备族群）；
2. 接收 `FaultHypothesisKB.infer_hypotheses` 输出的分级故障假设列表（`RankedHypothesis`），
   按 `PRIMARY_CANDIDATE`（首要可能）、`SECONDARY_CANDIDATE`（次要可能）、`WATCH_ITEM`（跟踪观察）
   自动匹配对应的响应时效、不停机在线复核动作、计划停机维保措施、备件与专用工具、验收标准及防过度维修红线；
3. 严守 V3 零伪造概率（%）红线，所有输出均为可审计分级结论。
"""

from __future__ import annotations

import re
import unicodedata

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

DEFAULT_MAINT_KB_DIR = Path(__file__).resolve().parent.parent / "data" / "maintenance_kb"

TIER_LABEL_ZH = {
    "PRIMARY_CANDIDATE": "首要可能（PRIMARY_CANDIDATE）",
    "SECONDARY_CANDIDATE": "次要可能（SECONDARY_CANDIDATE）",
    "WATCH_ITEM": "跟踪观察（WATCH_ITEM）",
}


@dataclass
class EnrichedMaintenanceItem:
    """单条故障可能性关联的结构化维保建议。"""
    rank: int
    tier: str
    tier_label_zh: str
    hypothesis_id: str
    hypothesis_name_zh: str
    maintenance_id: str
    maintenance_title_zh: str
    category: str
    matched_rules: List[str]
    measured_evidence_notes: List[str]
    recommended_urgency: str
    possibility_basis_guide: str
    online_inspection_actions: List[str]
    scheduled_maintenance_actions: List[str]
    spare_parts_and_tools: List[str]
    acceptance_criteria: str
    safety_and_redlines: str
    # v3.6 新增：证据等级绑定、三阶段分层处置与授权红线、待验证传递路径
    mechanism_support_level: str = "可疑"
    verification_priority: str = "P2_常规复核"
    is_indistinguishable_tie: bool = False
    indistinguishable_with: List[str] = field(default_factory=list)
    mechanism_record: Dict[str, Any] = field(default_factory=dict)
    online_verification_stage: List[str] = field(default_factory=list)
    planned_shutdown_stage: List[str] = field(default_factory=list)
    post_action_retest_stage: List[str] = field(default_factory=list)
    authorization_boundary: str = ""
    unverified_transmission_paths: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MaintenanceRecommendationPlan:
    """针对单次诊断结果的完整维保建议方案输出契约。"""
    equipment_name: str
    equipment_family: str
    total_possibilities: int
    family_maintenance_guide: Dict[str, Any]
    possibilities_with_maintenance: List[EnrichedMaintenanceItem]
    consolidated_online_checks: List[str]
    consolidated_scheduled_actions: List[str]
    consolidated_spare_parts_and_tools: List[str]
    anti_over_maintenance_redlines: List[str] = field(default_factory=list)
    decisive_test_cards: List[Dict[str, Any]] = field(default_factory=list)
    consolidated_retest: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def action_key(text):
    """忽略阶段标记与排版差异，确保同一动作只进入一个阶段。"""
    plain = re.sub(r"^\s*\[须现场授权与规程确认\]\s*", "", text)
    return "".join(ch.casefold() for ch in unicodedata.normalize("NFKC", plain)
                   if ch.isalnum())


def deduplicate_actions(*stages):
    seen = set()
    result = []
    for stage in stages:
        retained = []
        for action in stage:
            key = action_key(action)
            if key and key not in seen:
                retained.append(action)
                seen.add(key)
        result.append(retained)
    return result


class MaintenanceKB:
    """本地独立维保建议知识库检索与组装引擎 (v3.3)。"""

    def __init__(self, kb_dir: Optional[Union[str, Path]] = None) -> None:
        self.kb_dir = Path(kb_dir) if kb_dir else DEFAULT_MAINT_KB_DIR
        cat_path = self.kb_dir / "maintenance_recommendations_catalog.json"
        if not cat_path.exists():
            try:
                from kb_bootstrap import ensure_local_kbs
                ensure_local_kbs(self.kb_dir.parent.parent)
            except Exception:
                pass
        if not cat_path.exists():
            raise FileNotFoundError(
                f"未找到本地维保建议知识库文件，请先运行 src/build_maintenance_kb.py：{cat_path}"
            )
        with open(cat_path, "r", encoding="utf-8") as f:
            self._raw = json.load(f)

        self.entries_by_hyp: Dict[str, Dict[str, Any]] = {
            e["hypothesis_id"]: e for e in self._raw.get("entries", [])
        }
        self.entries_by_id: Dict[str, Dict[str, Any]] = {
            e["maintenance_id"]: e for e in self._raw.get("entries", [])
        }
        self.family_guides: Dict[str, Dict[str, Any]] = self._raw.get("family_guides", {})

    @property
    def total_entries(self) -> int:
        return len(self.entries_by_hyp)

    @property
    def total_family_guides(self) -> int:
        return len(self.family_guides)

    def lookup_by_hypothesis(self, hypothesis_id: str) -> Optional[Dict[str, Any]]:
        return self.entries_by_hyp.get(hypothesis_id)

    def lookup_family_guide(self, family_name: str) -> Dict[str, Any]:
        return self.family_guides.get(family_name, {
            "family": family_name,
            "covered_equipment_examples": [],
            "key_focus_points": "按旋转机械通用标准区分电磁激励、机械阶次与高频冲击特征。",
            "routine_pm_interval": "每 10 分钟温振哨兵跟踪，按周/月开展常规点检。",
        })

    def generate_maintenance_plan(
        self,
        hypothesis_inference: Union[Any, Dict[str, Any]],
        *,
        point_name: str = "监测测点",
        return_detail: bool = False,
        v40_analysis: Optional[Dict[str, Any]] = None,
    ) -> Union[MaintenanceRecommendationPlan, Dict[str, Any]]:
        """
        根据 `HypothesisInferenceResult`（或其 dict 形式）自动检索并组装分级维保建议方案。
        """
        if hasattr(hypothesis_inference, "to_dict"):
            inf_dict = hypothesis_inference.to_dict()
        else:
            inf_dict = dict(hypothesis_inference)

        eq_name = inf_dict.get("matched_equipment_name", "未知设备")
        fam_name = inf_dict.get("matched_family", "通用旋转设备")
        ranked_hyps = inf_dict.get("ranked_hypotheses", [])
        fam_guide = self.lookup_family_guide(fam_name)

        enriched_list: List[EnrichedMaintenanceItem] = []
        online_acc: List[str] = []
        sched_acc: List[str] = []
        tools_acc: List[str] = []
        redlines_acc: List[str] = []
        retest_acc: List[str] = []

        for rh in ranked_hyps:
            hid = rh["hypothesis_id"]
            tier = rh["tier"]
            m_entry = self.lookup_by_hypothesis(hid)
            if m_entry is None:
                m_id = hid.replace("HYP_", "MAINT_")
                m_title = f"{rh['name_zh']}维保规程"
                urgency = "结合计划点检窗口复核"
                basis = "基于多频段规则命中的候选机理假设"
                online_acts = list(rh.get("field_inspection_actions", []))
                sched_acts = list(rh.get("field_inspection_actions", []))
                tools = ["便携式测振仪", "红外测温仪"]
                accept = "复测相关特征频段幅值回归历史稳态基线。"
                redline = rh.get("anti_false_positive_notes", "")
            else:
                m_id = m_entry["maintenance_id"]
                m_title = m_entry["name_zh"]
                urgency = m_entry.get("urgency_by_tier", {}).get(tier, "按计划点检周期复核")
                basis = m_entry.get("possibility_basis_guide", "")
                online_acts = list(m_entry.get("online_inspection_actions", []))
                sched_acts = list(m_entry.get("scheduled_maintenance_actions", []))
                tools = list(m_entry.get("spare_parts_and_tools", []))
                accept = m_entry.get("acceptance_criteria", "")
                redline = m_entry.get("safety_and_redlines", "")

            support_lvl = rh.get("mechanism_support_level", "可疑")
            v_prio = rh.get("verification_priority", "P2_常规复核")
            is_tie = bool(rh.get("is_indistinguishable_tie", False))
            tie_peers = list(rh.get("indistinguishable_with", []))
            mech_rec = dict(rh.get("mechanism_record", {}))

            if v40_analysis and support_lvl == "可疑":
                # 工单与采购入口必须区分“待验证假设”和已确认故障。
                condition = "候选经独立复核并得到现场许可后，按本机厂家规程"
                sched_acts = [condition+"："+action for action in sched_acts]
                accept = "按本机厂家限值与同工况基线复测，记录幅值、阶次、负载和独立复核依据。"
                if hid.startswith("HYP_VFD_") and not v40_analysis.get("component_routing",{}).get("vfd_confirmed"):
                    online_acts = ["先核实本机驱动型式；确认变频后对照同窗输出电频、载波设定和电流。"]
                    sched_acts = []
                    tools = ["驱动台账与同窗电气运行记录"]
            # 根据实测测点区分待验证传递路径
            unverified_paths: List[str] = []
            if hid in ("HYP_STRUCTURAL_RESONANCE", "HYP_LOOSENESS_SOFTFOOT"):
                unverified_paths = [
                    f"当前实测测点为【{point_name}】，机座、基础、进出口管路及支架、底脚/软脚及被驱动端轴承座均属于待多测点对比验证的可能传递路径，单测点不可直接定位具体松动或共振部位。"
                ]
            elif hid == "HYP_MISALIGNMENT":
                unverified_paths = [
                    f"当前实测测点为【{point_name}】，联轴器两侧（电机负载端与被驱动主机端）同频相位与热态对中状态尚待跨点验证。"
                ]

            # 三阶段分层维保：在线复核 / 计划停机检查（附授权红线） / 处理后复测
            disc_test = mech_rec.get("discrimination_criteria", "")
            prio_crit = mech_rec.get("priority_change_criteria", "")
            online_stage = list(online_acts)
            if disc_test and disc_test not in online_stage:
                online_stage.insert(0, f"判别性在线复核：{disc_test}")
            if prio_crit:
                online_stage.append(f"改变判断判据：{prio_crit}")

            auth_boundary = (
                "涉及调整运行工况（如变频微调）、紧固/调频或计划停机拆检的动作，须结合现场运行授权与既有检修规程评估后执行，不得凭单测点【可疑】候选直接触发。"
                if support_lvl == "可疑" else
                "已具独立证据支持或现场验证，执行停机检查与处理前仍须遵守现场作业许可与安全规程。"
            )
            planned_stage = [f"[须现场授权与规程确认] {a}" for a in sched_acts] if support_lvl == "可疑" else list(sched_acts)
            retest_stage = [
                f"复测点位与工况：在【{point_name}】及复核扩展测点于相同负荷/转速热平衡稳态下复采三轴 32K 波形与趋势。",
                f"验收标准：{accept}",
                "闭环记录：将复测幅值、主频变化与现场检查结论回填至该假设机理闭环记录。",
            ]

            item = EnrichedMaintenanceItem(
                rank=int(rh["rank"]),
                tier=tier,
                tier_label_zh=TIER_LABEL_ZH.get(tier, tier),
                hypothesis_id=hid,
                hypothesis_name_zh=rh["name_zh"],
                maintenance_id=m_id,
                maintenance_title_zh=m_title,
                category=rh.get("category", ""),
                matched_rules=list(rh.get("matched_rules", [])),
                measured_evidence_notes=list(rh.get("evidence_notes", [])),
                recommended_urgency=urgency,
                possibility_basis_guide=basis,
                online_inspection_actions=online_acts,
                scheduled_maintenance_actions=sched_acts,
                spare_parts_and_tools=tools,
                acceptance_criteria=accept,
                safety_and_redlines=redline,
                mechanism_support_level=support_lvl,
                verification_priority=v_prio,
                is_indistinguishable_tie=is_tie,
                indistinguishable_with=tie_peers,
                mechanism_record=mech_rec,
                online_verification_stage=online_stage,
                planned_shutdown_stage=planned_stage,
                post_action_retest_stage=retest_stage,
                authorization_boundary=auth_boundary,
                unverified_transmission_paths=unverified_paths,
            )
            enriched_list.append(item)

            for a in online_acts:
                if a not in online_acc:
                    online_acc.append(a)
            for a in sched_acts:
                if a not in sched_acc:
                    sched_acc.append(a)
            for t in tools:
                if t not in tools_acc:
                    tools_acc.append(t)
            if redline and redline not in redlines_acc:
                redlines_acc.append(redline)
            if not rh.get("mechanism_record", {}).get("v40_ranking", {}).get("first_candidate_blocked"):
                retest_acc.extend(retest_stage)

        cards = []
        if v40_analysis:
            for pair in v40_analysis.get("competing_pairs", []):
                entry = self.lookup_by_hypothesis(pair["primary_hypothesis"]) or {}
                card = entry.get("decisive_test_card")
                if card and all(row.get("action_key") != card["action_key"] for row in cards):
                    cards.append(card)
            first = []
            for card in cards:
                first.extend([card["title"] + "。 " + card["prerequisites"], *card["steps"],
                              card["electrical_expected"], card["mechanical_expected"]])
                retest_acc.insert(0, card["closure"])
            first.extend(row["message"] for row in v40_analysis.get("trend_context", []) if row["warning_code"])
            if any(rule["rule_id"] == "R6_MISALIGNMENT_PHASE_OR_2X" for rule in v40_analysis["rule_hits"]):
                first.append("同工况复测联轴器两侧轴向 1X/2X，并在许可条件下核验热态对中与软脚。")
            if v40_analysis.get("component_routing", {}).get("unresolved_shaft_note"):
                first.append(v40_analysis["component_routing"]["unresolved_shaft_note"])
            online_acc, sched_acc, retest_acc = deduplicate_actions([*first, *online_acc], sched_acc, retest_acc)
        else:
            retest_acc = []

        plan = MaintenanceRecommendationPlan(
            equipment_name=eq_name,
            equipment_family=fam_name,
            total_possibilities=len(enriched_list),
            family_maintenance_guide=fam_guide,
            possibilities_with_maintenance=enriched_list,
            consolidated_online_checks=online_acc,
            consolidated_scheduled_actions=sched_acc,
            consolidated_spare_parts_and_tools=tools_acc,
            anti_over_maintenance_redlines=redlines_acc, decisive_test_cards=cards,
            consolidated_retest=retest_acc,
        )
        return plan.to_dict() if return_detail else plan
