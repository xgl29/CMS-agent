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

import json
import re
import unicodedata
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

DEFAULT_MAINT_KB_DIR = Path(__file__).resolve().parents[2] / "data" / "maintenance_kb"

TIER_LABEL_ZH = {
    "PRIMARY_CANDIDATE": "首要可能（PRIMARY_CANDIDATE）",
    "SECONDARY_CANDIDATE": "次要可能（SECONDARY_CANDIDATE）",
    "WATCH_ITEM": "跟踪观察（WATCH_ITEM）",
}

ONLINE_NON_CONTACT = "online_non_contact"
SHUTDOWN_LOTO_ONLY = "shutdown_loto_only"
SHUTDOWN_LOTO_NOTICE = (
    "现场复核并批准后，按本机规程组织计划停机。拆罩、接触、测隙、紧固或开柜前，"
    "隔离全部危险能源、挂牌上锁、验证零能量，并确认转动件已完全停稳。"
)
DRIVE_CHECK = "核实本机驱动/传动型式，查阅设备台账与传动图。"
COASTDOWN_ACTION = (
    "断电滑行同步录波：优先复用既有批准停机记录；确需补录时，由授权运行与电气人员按批准试验方案"
    "同步记录驱动输出状态、转速与固定测点波形，录波期间人员留在安全区。"
)
AUTHORIZED_VFD_JUMP = (
    "经现场批准且工艺允许时，由授权运行人员按既定方案实施受控变频跳频，"
    "保持保护有效并读取既有监测记录。"
)
TRANSMISSION_DRIVES = {
    "HYP_BELT_SLIP_ECCENTRIC": {"belt"},
    "HYP_GEAR_MESH_MODULATION": {"gear"},
    "HYP_KILN_MILL_LOW_SPEED_IMPACT": {"gear"},
    "HYP_MAGNETIC_COUPLING_SLIP": {"magnetic", "hydraulic"},
}
COASTDOWN_PAIR_IDS = {"BPFO_VS_4POLE_2FL", "ELECTRIC_2FL_VS_BEARING"}
COASTDOWN_CARD = {
    "action_key": "verify_2fl_vs_bearing_coastdown",
    "title": "断电滑行同步录波",
    "execution_safety_mode": SHUTDOWN_LOTO_ONLY,
    "prerequisites": (
        "优先复用已有记录。新试验须有现场书面许可，核实停车方式、允许滑行时间和防护；"
        "布设或接触传感器前执行危险能量隔离和挂牌上锁，录波期间人员远离运动部件。"
    ),
    "steps": ["比较驱动输出解除前后同测点、可比转速和负载下的包络与载波特征，并核对轴承型号及厂家特征阶次。"],
    "electrical_expected": "可比转速下目标特征随输出解除显著衰减，支持电磁或电源调制分支。",
    "mechanical_expected": "转子仍滑行时目标特征随转速持续可辨，支持机械分支，轴承局部损伤需独立核实。",
    "closure": "信号低于噪声、制动改变工况或转速不可比时，保留竞争解释。",
}

# Online actions must have a recognizable read-only/non-contact purpose. A mixed
# instruction is rejected as a whole even when introduced by a safe verb.
_CONTACT_OR_CONTROL = re.compile(
    r"张力计|对中仪|槽底|听音棒|测振笔|塞尺|压铅|百分表|绝缘电阻测试|互感器|钳表|"
    r"拆|揭开|开罩|打开|开启护罩|开启电柜|开盖|开柜|盘车|清灰|清扫|清理|清洗|清洁|擦拭|吹扫|"
    r"紧固|松开|复紧|加固|对中校准|找正|顶升|焊|润滑脂|注脂|补脂|注油|放油|取样|"
    r"开门|扳手|螺丝刀|取下|取出|撬|拧|上紧|卸掉|伸手|伸入|用手|"
    r"加装|移除|接线|拔线|触碰|触摸|(?<!非)接触|敲击|锤击|手持测振|手动转动|"
    r"旁路|解除保护|启停机|停机|复机|断电|"
    r"更换|调节|调频|调整参数|变频跳频|微调|修改参数|调速|改变转速|排气|排液|试车|加配重|"
    r"probe alignment|tension meter|tension gauge|dial gauge|feeler gauge|"
    r"remove|open (?:the )?guard|tighten|retorque|replace|repack|grease|strip down|shutdown|lockout",
    re.IGNORECASE,
)
_NON_CONTACT_PURPOSE = re.compile(
    r"台账|图纸|档案|数据|记录|既有|已有|趋势|波形|谱|频率|阶次|幅值|包络|"
    r"油位视镜|压力|压差|温度|温升|温振|转速|运行面板|"
    r"红外|非接触|目视|超声|听音|声学成像|激光转速|固定(?:测点|传感器)|"
    r"非接触式测振|铭牌|风门开度|标签|受控条件"
)
_READ_ONLY_VERB = re.compile(
    r"核实|核查|核对|核验|读取|读数|查阅|对照|对比|比对|查看|记录|复测|测温|监测|"
    r"观测|观察|听音|测量|采集|复核|复采|跟踪|补齐|补录|反馈"
)
_ENERGIZED_WORK = re.compile(r"带电(?:进行|作业|拆|开柜)|运行中|运行时|运转时|在线(?:拆|紧固|盘车|补脂|更换)")


def _online_non_contact(action: str) -> bool:
    if action in {AUTHORIZED_VFD_JUMP, "人工复核动作"}:
        return True
    normalized = unicodedata.normalize("NFKC", action).strip()
    return bool(normalized and not _CONTACT_OR_CONTROL.search(normalized)
                and _READ_ONLY_VERB.search(normalized) and _NON_CONTACT_PURPOSE.search(normalized))


def safe_online_actions(actions: Sequence[Union[str, Dict[str, Any]]], *, shutdown_actions=()) -> List[str]:
    """Validate visible online instructions, including edited and legacy text."""
    shutdown_keys = {action_key(action) for action in shutdown_actions if isinstance(action, str)}
    filtered = []
    for action in actions:
        if isinstance(action, dict):
            if action.get("execution_safety_mode") != ONLINE_NON_CONTACT:
                continue
            action = action.get("text", "")
        if (isinstance(action, str) and action_key(action) not in shutdown_keys
                and _online_non_contact(action.strip())):
            filtered.append(action.strip())
    return deduplicate_actions(filtered)[0]


def safe_shutdown_actions(actions: Sequence[str]) -> List[str]:
    """Keep instructions consistent with the physical isolation prerequisite."""
    return deduplicate_actions([
        action.strip() for action in actions
        if isinstance(action, str) and action.strip() and not _ENERGIZED_WORK.search(action)
    ])[0]


def catalog_action_metadata(online, shutdown, explicit=(), *, retest=()):
    """Annotate current string lists while honoring item-level shutdown metadata."""
    declared_shutdown = {
        action_key(action["text"]) for action in explicit
        if isinstance(action, dict) and isinstance(action.get("text"), str)
        and action.get("execution_safety_mode") == SHUTDOWN_LOTO_ONLY
    }
    records = []
    for stage, actions in (("online", online), ("shutdown", shutdown), ("retest", retest)):
        for item in actions:
            action = item.get("text") if isinstance(item, dict) else item
            if not isinstance(action, str) or not action.strip():
                continue
            if isinstance(item, dict) and item.get("execution_safety_mode") != ONLINE_NON_CONTACT:
                mode = SHUTDOWN_LOTO_ONLY
            elif stage != "shutdown" and action_key(action) not in declared_shutdown and _online_non_contact(action):
                mode = ONLINE_NON_CONTACT
            else:
                mode = SHUTDOWN_LOTO_ONLY
            records.append({"text": action, "stage": stage, "execution_safety_mode": mode})
    return records


def parse_action_metadata(value):
    """Read the optional workbook annotation without requiring it in older files."""
    if not value:
        return []
    records = json.loads(value) if isinstance(value, str) else value
    valid_modes = {ONLINE_NON_CONTACT, SHUTDOWN_LOTO_ONLY}
    if not isinstance(records, list) or any(
        not isinstance(record, dict)
        or not isinstance(record.get("text"), str) or not record["text"].strip()
        or record.get("execution_safety_mode") not in valid_modes
        for record in records
    ):
        raise ValueError("维保动作须为包含 text 和规范 execution_safety_mode 的 JSON 数组。")
    return records


def _candidate_supports_transmission(candidate) -> bool:
    evidence = candidate.get("mechanism_record", {}).get("v40_ranking", {})
    score = evidence.get("evidence_score", 0)
    return (candidate.get("tier") in {"PRIMARY_CANDIDATE", "SECONDARY_CANDIDATE"}
            and bool(candidate.get("matched_rules"))
            and isinstance(score, (int, float)) and score > 6
            and not evidence.get("observation_only") and not evidence.get("first_candidate_blocked")
            and evidence.get("counter_penalty", 0) >= 0)


def _kurtosis_redline(envelope):
    local = envelope.get("band_kurtosis")
    if local is None:
        local = envelope.get("local_kurtosis")
    full = envelope.get("full_window_kurtosis")
    highest = envelope.get("highest_local_kurtosis") or {}
    high_local = highest.get("kurtosis", local)
    if "dynamic_redline" in envelope:
        code = envelope["dynamic_redline"]
    else:
        code = None
        if (isinstance(full, (float, int)) and isinstance(local, (float, int))
                and 0 < full < 2.5 and 0 < local < 2.5):
            code = "BOTH_KURTOSIS_BELOW_2_5"
        elif (isinstance(high_local, (float, int)) and high_local > 6
              and (envelope.get("electrical_competition") or {}).get("active")):
            code = "HIGH_LOCAL_KURTOSIS_WITH_COMPETITION"
    if code == "NO_PERIODIC_BEARING_IMPACT" and isinstance(local, (int, float)):
        band = envelope["band_hz"]
        return (f"{envelope['selected_axis']} 轴 {band[0]:g}–{band[1]:g} Hz 带内峭度 {local:.2f}，"
                f"归一化自相关峰值 {envelope['autocorr_max']:.2f}。本窗包络未检出显著周期冲击。"
                "轴承拆换须以独立故障证据及本机检修规程为依据。")
    if code == "BOTH_KURTOSIS_BELOW_2_5":
        if isinstance(full, (int, float)) and isinstance(local, (int, float)) and full > 0 and local > 0:
            low_limit = (envelope.get("kurtosis_thresholds") or {}).get("low_kurtosis", 2.5)
            criterion = f"均小于 {low_limit:g}" if max(full, local) < low_limit else "均低于模型筛查参考"
            return f"同轴全窗及选定高频带内峭度{criterion}。现有波形不能支持仅凭高频窄峰拆换轴承。"
    if code == "HIGH_LOCAL_KURTOSIS_WITH_COMPETITION" and isinstance(high_local, (int, float)) and high_local > 0:
        band = highest.get("band_hz") or envelope.get("band_hz") or ()
        axis = highest.get("axis") or envelope.get("selected_axis")
        observed = (
            f"{axis} 轴 {band[0] / 1000:g}–{band[1] / 1000:g} kHz 带内峭度 {high_local:.2f}"
            if axis and len(band) == 2 else f"高频带内峭度 {high_local:.2f}"
        )
        return (f"{observed}，存在电磁或 PWM 竞争解释。未完成断电滑行录波或轴承型号与厂家 "
                "BPFO/BPFI 核对前，严禁仅凭高频包络峰盲目拆换轴承。")
    return ""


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
    maintenance_actions: List[Dict[str, str]] = field(default_factory=list)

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
    maintenance_actions: List[Dict[str, str]] = field(default_factory=list)
    shutdown_loto_notice: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def action_key(text):
    """忽略阶段标记与排版差异，确保同一动作只进入一个阶段。"""
    plain = re.sub(
        r"^\s*(?:(?:\[须现场授权与规程确认\]|候选经独立复核并得到现场许可后，按本机厂家规程[：:])\s*)+",
        "", text,
    )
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
        engine_version: Optional[str] = None,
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
        diagnostic = v40_analysis or {}
        from core.physical_evidence_v43 import AXIAL_HYPOTHESIS, AXIAL_RULE, SIDEBAND_RULE

        version = str(engine_version or diagnostic.get("engine_version") or "4.2.1")
        from engine_versions import VISUAL_ENGINES

        gated_safety = version not in {"3.6", "4.0", "4.1", "4.2"}
        routing = diagnostic.get("component_routing") or {}
        envelope = (diagnostic.get("visual_evidence_bundle") or {}).get("envelope") or {}
        competing_pairs = diagnostic.get("competing_pairs") or []
        coastdown_required = gated_safety and (
            (envelope.get("electrical_competition") or {}).get("active")
            or any(pair.get("pair_id") in COASTDOWN_PAIR_IDS for pair in competing_pairs)
        )
        verify_drive = False
        if gated_safety:
            eligible = []
            drive = routing.get("drive_type") or "unknown"
            for candidate in ranked_hyps:
                supported_drives = TRANSMISSION_DRIVES.get(candidate["hypothesis_id"])
                if supported_drives:
                    strong = _candidate_supports_transmission(candidate)
                    if drive == "unknown" or not strong:
                        verify_drive = True
                    if drive not in supported_drives or not strong:
                        continue
                eligible.append(candidate)
            ranked_hyps = eligible

        compact = bool(diagnostic.get("family_policy") or any(
            "channel" in row.get("mechanism_record", {}).get("v40_ranking", {}) for row in ranked_hyps
        ))
        if compact:
            eligible = []
            for candidate in ranked_hyps:
                details = candidate.get("mechanism_record", {}).get("v40_ranking", {})
                if (details.get("evidence_score", 0) > 0 and not details.get("first_candidate_blocked")
                        and details.get("counter_penalty", 0) >= 0 and not details.get("observation_only")):
                    eligible.append(candidate)
            ranked_hyps = eligible[:4]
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

            if v40_analysis and support_lvl == "可疑" and not gated_safety:
                # 工单与采购入口必须区分“待验证假设”和已确认故障。
                condition = "候选经独立复核并得到现场许可后，按本机厂家规程"
                sched_acts = [condition+"："+action for action in sched_acts]
                accept = "按本机厂家限值与同工况基线复测，记录幅值、阶次、负载和独立复核依据。"
                if hid.startswith("HYP_VFD_") and not v40_analysis.get("component_routing",{}).get("vfd_confirmed"):
                    online_acts = ["先核实本机驱动型式；确认变频后对照同窗输出电频、载波设定和电流。"]
                    sched_acts = []
                    tools = ["驱动台账与同窗电气运行记录"]
            if gated_safety:
                urgency = {
                    "PRIMARY_CANDIDATE": "结合运行风险优先排程现场复核。",
                    "SECONDARY_CANDIDATE": "安排同工况复测，并按现场许可组织专项核查。",
                    "WATCH_ITEM": "记录同工况趋势，在例行点检时复核。",
                }.get(tier, "按计划点检周期复核。")
                if hid.startswith("HYP_VFD_") and not routing.get("vfd_confirmed"):
                    online_acts = ["核实本机供电和驱动台账，核对已有同窗电频与电流记录。"]
                    sched_acts = []
                    tools = ["驱动台账与同窗电气运行记录"]
                if hid == "HYP_STRUCTURAL_RESONANCE" and routing.get("vfd_confirmed"):
                    online_acts.append(AUTHORIZED_VFD_JUMP)
                axial_evidence = hid == AXIAL_HYPOTHESIS and AXIAL_RULE in rh.get("matched_rules", ())
                if axial_evidence:
                    online_acts = ["对比固定测点的轴向 1X、2X、3X 幅值及同步相位，核对实际轴系布置和安装面。"]
                    sched_acts = ["按本机规程复核轴向对中与安装面。确认装有联轴器时复核两侧对中。"
                                  "如有悬臂转盘、法兰或叶轮，测量端面跳动和轴向窜动。"]
                    tools = ["轴向对中仪、百分表及厂家装配公差资料"]
                    accept = "按厂家对中、端面跳动和轴向窜动公差验收。记录同工况轴向各阶幅值与同步相位。"
                    redline = "处置前核对实际装配结构及厂家要求。以跨测点、同工况结果验证轴向响应来源。"
                if (coastdown_required and hid.startswith("HYP_BEARING_")
                        and not (diagnostic.get("bearing_geometry_check") or {}).get("independent_support")
                        and support_lvl != "经现场验证"):
                    sched_acts = []
                    tools = ["轴承型号与厂家几何台账", "固定振动监测记录"]
                    accept = "按本机规程，对照同工况基线复测并记录独立区分证据。"
                if re.search(r"峭度.*(?:[<>≤≥]|[小大]于)\s*2\.5", redline):
                    redline = ""
                action_metadata = catalog_action_metadata(online_acts, sched_acts, (m_entry or {}).get("maintenance_actions", []))
                sched_acts = safe_shutdown_actions([a["text"] for a in action_metadata if a["stage"] == "shutdown"])
                online_acts = safe_online_actions(
                    [a for a in action_metadata if a["stage"] == "online"], shutdown_actions=sched_acts,
                )
                online_acts, sched_acts = deduplicate_actions(online_acts, sched_acts)
            # 根据实测测点区分待验证传递路径
            unverified_paths: List[str] = []
            if hid in ("HYP_STRUCTURAL_RESONANCE", "HYP_LOOSENESS_SOFTFOOT"):
                unverified_paths = [
                    f"当前实测测点为【{point_name}】，机座、基础、进出口管路及支架、底脚/软脚及被驱动端轴承座均属于待多测点对比验证的可能传递路径，单测点不可直接定位具体松动或共振部位。"
                ]
            elif hid == AXIAL_HYPOTHESIS and AXIAL_RULE in rh.get("matched_rules", ()):
                unverified_paths = [f"以【{point_name}】为起点，核对驱动两侧、轴承座及安装面的同频幅相和装配结构。"]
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
            if gated_safety:
                online_stage, planned_stage, retest_stage = deduplicate_actions(
                    safe_online_actions(online_stage, shutdown_actions=sched_acts), sched_acts, retest_stage,
                )
                auth_boundary = SHUTDOWN_LOTO_NOTICE if planned_stage else ""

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
                maintenance_actions=(
                    catalog_action_metadata(online_stage, planned_stage, retest=retest_stage) if gated_safety else []
                ),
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
            first = []
            if gated_safety:
                if coastdown_required:
                    cards.append(dict(COASTDOWN_CARD))
                    sched_acc.insert(0, COASTDOWN_ACTION)
                    retest_acc.insert(0, COASTDOWN_CARD["closure"])
                dynamic_redline = _kurtosis_redline(envelope)
                if dynamic_redline:
                    redlines_acc.insert(0, dynamic_redline)
                sideband = next((rule for rule in diagnostic.get("rule_hits", ()) if rule["rule_id"] == SIDEBAND_RULE), None)
                if sideband:
                    f = sideband["triggered_metrics"]["frequency_hz"]
                    order = sideband["triggered_metrics"]["shaft_order"]
                    first.append(f"核对 {f:.2f} Hz（{order:.2f}X）相关的传动齿数、电机槽数或工艺工位节拍，"
                                 "对照同工况实测转速与既有振动记录。")
            else:
                for pair in competing_pairs:
                    if compact and pair["primary_hypothesis"] not in {row["hypothesis_id"] for row in ranked_hyps}:
                        continue
                    entry = self.lookup_by_hypothesis(pair["primary_hypothesis"]) or {}
                    card = entry.get("decisive_test_card")
                    if card and all(row.get("action_key") != card["action_key"] for row in cards):
                        cards.append(card)
                for card in cards:
                    first.extend([card["title"] + "。 " + card["prerequisites"], *card["steps"],
                                  card["electrical_expected"], card["mechanical_expected"]])
                    retest_acc.insert(0, card["closure"])
            trend_warnings = [row for row in v40_analysis.get("trend_context", []) if row["warning_code"]]
            if version in VISUAL_ENGINES and len(trend_warnings) > 1:
                axes = "/".join(row["axis"] for row in trend_warnings)
                first.append(f"对照 {axes} 轴趋势高值段复采同测点、同口径波形，记录同窗转速和负载。")
            else:
                first.extend(row["message"] for row in trend_warnings)
            if any(rule["rule_id"] == "R6_MISALIGNMENT_PHASE_OR_2X" for rule in diagnostic.get("rule_hits", [])):
                first.append("用固定传感器复核联轴器两侧同工况轴向 1X/2X 幅值及相位记录。" if gated_safety
                             else "同工况复测联轴器两侧轴向 1X/2X，并在许可条件下核验热态对中与软脚。")
            if v40_analysis.get("component_routing", {}).get("unresolved_shaft_note"):
                first.append(v40_analysis["component_routing"]["unresolved_shaft_note"])
            online_acc = [*first, *online_acc]
            if not gated_safety:
                online_acc, sched_acc, retest_acc = deduplicate_actions(online_acc, sched_acc, retest_acc)
        else:
            retest_acc = []
        if gated_safety:
            online_acc = safe_online_actions(online_acc, shutdown_actions=sched_acc)
            if verify_drive:
                online_acc.insert(0, DRIVE_CHECK)
            online_acc, sched_acc, retest_acc = deduplicate_actions(online_acc, sched_acc, retest_acc)
        if compact:
            online_acc, sched_acc, retest_acc = deduplicate_actions(online_acc, sched_acc, retest_acc)
            online_acc, sched_acc, retest_acc = online_acc[:6], sched_acc[:6], retest_acc[:2]
            redlines_acc = redlines_acc[:2]
            for item in enriched_list:
                item.online_inspection_actions = item.online_inspection_actions[:6]
                item.scheduled_maintenance_actions = item.scheduled_maintenance_actions[:6]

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
            maintenance_actions=catalog_action_metadata(online_acc, sched_acc, retest=retest_acc) if gated_safety else [],
            shutdown_loto_notice=SHUTDOWN_LOTO_NOTICE if gated_safety and sched_acc else "",
        )
        return plan.to_dict() if return_detail else plan
