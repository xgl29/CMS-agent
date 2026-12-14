"""按原 V3.6 模板和知识库追加可审计的 V4.0 条目。"""
from copy import deepcopy
import json
from pathlib import Path

from build_maintenance_kb import prepare_builtin_maintenance_entry
from maintenance_kb_engine import catalog_action_metadata
from v40_equipment import BASE_BEARING, VERIFIED_OUTER, EDM, VFD, default_profile_v40

CATALOG = "fault_hypothesis_kb/hypotheses_catalog.json"
PROFILES = "fault_hypothesis_kb/equipment_122_profiles.json"
MAINTENANCE = "maintenance_kb/maintenance_recommendations_catalog.json"
ASSETS = "equipment_kb/equipment_assets.json"

CARD = {
    "action_key": "verify_bpfo_vs_electric_2fl",
    "title": "铭牌核对与经许可的断电滑行试验",
    "prerequisites": "先核对电机极数、轴承型号／厂家 BPFO 与同窗变频输出电频。滑行仅使用批准的计划停机，按现场许可与运行规程组织。",
    "steps": ["优先复用已有停机记录；同步记录转速、输出电频与高频波形。",
              "对比输出解除前后同阶次包络、载波能量及两侧轴承座振动。"],
    "electrical_expected": "电频或载波分量随输出解除显著衰减，支持电磁／PWM 分支。",
    "mechanical_expected": "轴承特征阶次在机械滑降阶段连续可辨，提升机械分支支持度。",
    "closure": "信号低于噪声、制动改变工况或测点不同均作待补证，按同速同负载复测。",
}

MECHANISMS = {
    BASE_BEARING: {
        "name": "滚动轴承外圈损伤／电蚀（竞争待辨）", "category": "高频机械冲击",
        "rules": ["R9_DEVELOPED_ENVELOPE_PERIODICITY"],
        "scope": "已确认或疑似滚动轴承支承的旋转测点，适用电机、泵风机、齿轮箱、传动轴等。",
        "path": "周期性接触刚度变化激发轴承座与端盖的高频响应，分布式损伤时相邻响应可能重叠。",
        "competes": ["VFD 电频与 PWM 调制", "齿轮／螺杆啮合与工艺周期冲击"],
        "check": ["高频能量、包络谐波簇和周期自相关", "按测点确认滚动轴承、厂商 BPFO 与实时电频"],
        "online": ["核对该测点轴承形式、型号、厂家 BPFO 与实测轴转速", "同步对比轴承座温度、高频 RMS 与包络阶次"],
        "shutdown": ["经许可检查外圈滚道与润滑状态，核查磨粒、剥落或电蚀痕迹"],
        "retest": "同轴、同速同负荷复测包络阶次和带宽 RMS，记录拆检证据及复测值。",
    },
    VERIFIED_OUTER: {
        "name": "滚动轴承外圈特征频吻合", "category": "轴承运动学",
        "rules": ["R9_BPFO_GEOMETRY_MATCH"],
        "scope": "具可追溯厂家 BPFO 或完整轴承几何，且已测得该轴实测转速的滚动轴承测点。",
        "path": "滚动体跨越外圈局部缺陷，在特征间隔内激发重复冲击。",
        "competes": ["与 BPFO 偶合的电磁阶次", "异轴传振"],
        "check": ["BPFO 理论值与包络基频在 ±1.5% 内吻合", "跨转速复测特征阶次，现场检修结果闭环"],
        "online": ["在稳定转速下复测目标轴 BPFO 与倍频"],
        "shutdown": ["有独立证据且批准停机时核验外圈滚道表面"],
        "retest": "复测 BPFO 基频、倍频及同窗对照轴振动。",
    },
    EDM: {
        "name": "轴承电蚀搓衣板纹（现场证据支持）", "category": "电气与机械耦合",
        "rules": ["R9_EDM_FIELD_EVIDENCE"],
        "scope": "滚动轴承存在现场轴电压、电流或电蚀纹独立检查记录。",
        "path": "轴承电流可能在油膜击穿时留下点蚀，重复放电可形成滚道波纹并增强共振带能量。",
        "competes": ["普通机械剥落", "润滑不足及外部电磁调制"],
        "check": ["查证独立电蚀证据", "对比接地通路与轴承座包络"],
        "online": ["由电气人员核验轴接地状态及已有轴电流记录"],
        "shutdown": ["经许可检查滚道电蚀形貌、轴接地部件及轴承选型"],
        "retest": "复测轴电流及同工况高频带 RMS，保留拆检影像与数据。",
    },
    VFD: {
        "name": "4 极变频电机 2fL／动态气隙偏心", "category": "电磁竞争机理",
        "rules": ["R9_4POLE_2FL_COMPETITION"],
        "scope": "变频电机侧测点，疑似或已确认 4 极电机且存在约 4X 包络阶次。",
        "path": "电磁力随定子供电频率变化，气隙偏心可调制电磁力并激发结构响应。",
        "competes": ["滚动轴承外圈损伤", "滚道电蚀与机械冲击"],
        "check": ["在同一工况对比 VFD 输出电频 2fL 与包络基频", "对照许可停机记录与实测转速"],
        "online": ["核对铭牌极数与变频器输出电频，核查同窗包络对应关系"],
        "shutdown": ["由电气专业按规程核查接地、屏蔽、轴电流和气隙相关迹象"],
        "retest": "同工况复查 2fL、载波及包络峰，开展同速对比。",
    },
}


def upgrade(sections):
    records = deepcopy(sections)
    cat, prof, maint = (records[key] for key in (CATALOG, PROFILES, MAINTENANCE))
    families = sorted({row["family"] for row in prof["profiles"]})
    known_hids = {row["hypothesis_id"] for row in cat["hypotheses"]}
    known_maintenance = {row["hypothesis_id"] for row in maint["entries"]}
    for hid, definition in MECHANISMS.items():
        if hid not in known_hids:
            cat["hypotheses"].append({
                "hypothesis_id": hid, "name_zh": definition["name"], "category": definition["category"],
                "applicable_families": families, "trigger_rules": definition["rules"],
                "evidence_checklist": definition["check"], "required_supplements": definition["check"],
                "field_inspection_actions": definition["online"],
                "anti_false_positive_notes": "只给出可复核候选。未核实轴承类型、轴系与同工况前，保留竞争解释。",
                "mechanism_template": {
                    "applicable_scope": definition["scope"], "excitation_and_path": definition["path"],
                    "expected_signatures": [{"id": f"{hid}_signal", "desc": definition["check"][0], "check_key": "rule_matched"}],
                    "competing_hypotheses": definition["competes"], "discrimination_tests": "；".join(definition["check"]),
                    "priority_change_criteria": "用独立台账、变速追踪或现场复测改变候选顺位，记录反证。",
                },
            })
        if hid not in known_maintenance:
            maint["entries"].append(prepare_builtin_maintenance_entry({
                "maintenance_id": hid.replace("HYP_", "MAINT_"), "hypothesis_id": hid,
                "name_zh": definition["name"] + "专项判别规程", "category": definition["category"],
                "urgency_by_tier": {"PRIMARY_CANDIDATE": "结合运行风险优先排程复核",
                                    "SECONDARY_CANDIDATE": "按工况安排计划复测", "WATCH_ITEM": "记录趋势并跟踪"},
                "possibility_basis_guide": definition["scope"], "online_inspection_actions": definition["online"],
                "scheduled_maintenance_actions": definition["shutdown"],
                "spare_parts_and_tools": ["校准三轴振动采集", "转速与电频记录", "轴承厂家台账"],
                "acceptance_criteria": definition["retest"],
                "safety_and_redlines": "由现场人员核查停机、能量隔离和复测条件。短窗吻合不作为拆检指令。",
                "decisive_test_card": deepcopy(CARD),
            }))
    for row in maint["entries"]:
        if "maintenance_actions" not in row:
            row["maintenance_actions"] = catalog_action_metadata(
                row.get("online_inspection_actions", []), row.get("scheduled_maintenance_actions", []),
            )
    for row in prof["profiles"]:
        for key, value in default_profile_v40(row).items():
            row.setdefault(key, value)
        row["applicable_hypothesis_ids"] = list(dict.fromkeys([*row["applicable_hypothesis_ids"], *MECHANISMS]))
    cat.update(total_hypotheses=len(cat["hypotheses"]), evidence_version="4.0")
    prof.update(total_equipment_templates=len(prof["profiles"]), evidence_version="4.0")
    maint.update(total_maintenance_entries=len(maint["entries"]), evidence_version="4.0")
    return records


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1] / "data"
    before = {name: json.loads((root / name).read_text(encoding="utf-8")) for name in (PROFILES, CATALOG, MAINTENANCE)}
    for name, value in upgrade(before).items():
        (root / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("V4.0 设备画像、诊断机理及维保规程同步完成。")
