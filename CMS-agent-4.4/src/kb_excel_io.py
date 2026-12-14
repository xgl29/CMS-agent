"""
故障假设知识库 & 维保建议知识库 Excel 双向导入/导出模块 (v3.3.2)

支持功能：
1. 导出标准可编辑 Excel 模板（`templates/故障假设知识库_导入模板.xlsx`、`templates/维保建议知识库_导入模板.xlsx`），
   包含《填写说明》页与带完整预置数据的格式化业务页；
2. 校验并导入用户修改后的 Excel 文件，自动写回 `data/fault_hypothesis_kb/` 与 `data/maintenance_kb/` 标准 JSON 知识库；
3. 支持多值字段使用换行符（Alt+Enter）或竖线（`|` / `｜`）分隔，便于工程人员在 Excel 中直接维护。

命令行用法：
    # 1) 导出/刷新两份标准 Excel 导入模板
    python3 src/kb_excel_io.py export

    # 2) 从 Excel 导入故障假设知识库与维保建议知识库
    python3 src/kb_excel_io.py import \
        --fault-xlsx templates/故障假设知识库_导入模板.xlsx \
        --maint-xlsx templates/维保建议知识库_导入模板.xlsx
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from maintenance_kb_engine import catalog_action_metadata, parse_action_metadata

MECHANISM_FIELDS = (
    "applicable_scope", "excitation_and_path", "expected_signatures",
    "competing_hypotheses", "discrimination_tests", "priority_change_criteria",
)

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_FAULT_KB_DIR = ROOT_DIR / "data" / "fault_hypothesis_kb"
DEFAULT_MAINT_KB_DIR = ROOT_DIR / "data" / "maintenance_kb"
DEFAULT_TEMPLATE_DIR = ROOT_DIR / "templates"

NAVY_FILL = PatternFill("solid", fgColor="162B4D")
SUB_FILL = PatternFill("solid", fgColor="E8EFF7")
ALT_FILL = PatternFill("solid", fgColor="F8FAFC")
HDR_FONT = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="Microsoft YaHei", size=10, bold=False, color="1F2937")
BOLD_FONT = Font(name="Microsoft YaHei", size=10, bold=True, color="162B4D")
THIN_SIDE = Side(style="thin", color="CBD5E1")
CELL_BORDER = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)


def _join_list(items: Optional[List[Any]], sep: str = "\n") -> str:
    if not items:
        return ""
    return sep.join(str(x).strip() for x in items if str(x).strip())


def _split_list(val: Any) -> List[str]:
    if val is None:
        return []
    s = str(val).strip()
    if not s or s.lower() == "nan":
        return []
    # 同时支持换行符与竖线分隔
    out: List[str] = []
    for line in s.replace("｜", "|").splitlines():
        for part in line.split("|"):
            p = part.strip()
            if p:
                out.append(p)
    return out


def _as_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    return s in ("true", "1", "是", "yes", "y", "开启")


def _style_sheet(ws, col_widths: List[int], freeze_cell: str = "A2") -> None:
    ws.freeze_panes = freeze_cell
    ws.auto_filter.ref = ws.dimensions
    for c_idx, width in enumerate(col_widths, 1):
        ws.column_dimensions[get_column_letter(c_idx)].width = width
    for r_idx, row in enumerate(ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=len(col_widths)), 1):
        for c_idx, cell in enumerate(row, 1):
            cell.border = CELL_BORDER
            if r_idx == 1:
                cell.fill = NAVY_FILL
                cell.font = HDR_FONT
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            else:
                if r_idx % 2 == 1:
                    cell.fill = ALT_FILL
                cell.font = BOLD_FONT if c_idx == 1 else BODY_FONT
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        ws.row_dimensions[r_idx].height = 26 if r_idx == 1 else None


def export_fault_kb_to_excel(
    out_xlsx: Union[str, Path] = DEFAULT_TEMPLATE_DIR / "故障假设知识库_导入模板.xlsx",
    kb_dir: Union[str, Path] = DEFAULT_FAULT_KB_DIR,
) -> Path:
    """将当前故障假设库 JSON 导出为带填写说明的标准 Excel 模板。"""
    kb_p = Path(kb_dir)
    cat_data = json.loads((kb_p / "hypotheses_catalog.json").read_text(encoding="utf-8"))
    prof_data = json.loads((kb_p / "equipment_122_profiles.json").read_text(encoding="utf-8"))

    wb = openpyxl.Workbook()

    # Sheet 1: 填写说明
    ws_guide = wb.active
    ws_guide.title = "填写说明"
    ws_guide.append(["工作表名称", "用途说明", "关键字段与填写规范"])
    ws_guide.append([
        "故障机理词典",
        "维护全部标准故障假设（当前预置 22 条，可新增或修订）",
        "1. hypothesis_id 须唯一且建议以 HYP_ 开头；\n"
        "2. 多值列（适用设备族、触发规则、证据核对项、必补证项、现场检查动作）支持用“换行(Alt+Enter)”或“|”分隔；\n"
        "3. 严禁修改第一行英文/规范表头名称。"
    ])
    ws_guide.append([
        "122类设备画像",
        "维护各设备模板的别名、适用故障假设与缺失先验字段",
        "1. template_id 须为正整数；\n"
        "2. applicable_hypothesis_ids 中填写的每个 ID 必须存在于《故障机理词典》表中，导入时会自动校验；\n"
        "3. enabled_default 填写 TRUE/FALSE 或 是/否。"
    ])
    ws_guide.append([
        "导入命令",
        "修改并保存本 Excel 后执行导入命令即可生效",
        "python3 src/kb_excel_io.py import --fault-xlsx templates/故障假设知识库_导入模板.xlsx"
    ])
    _style_sheet(ws_guide, [22, 38, 72])

    # Sheet 2: 故障机理词典
    ws_hyp = wb.create_sheet("故障机理词典")
    hyp_headers = [
        "hypothesis_id", "name_zh", "category", "applicable_families",
        "trigger_rules", "evidence_checklist", "required_supplements",
        "field_inspection_actions", "anti_false_positive_notes",
    ]
    ws_hyp.append(hyp_headers + list(MECHANISM_FIELDS))
    for h in cat_data.get("hypotheses", []):
        mechanism = h.get("mechanism_template", {})
        ws_hyp.append([
            h.get("hypothesis_id", ""),
            h.get("name_zh", ""),
            h.get("category", ""),
            _join_list(h.get("applicable_families"), " | "),
            _join_list(h.get("trigger_rules"), " | "),
            _join_list(h.get("evidence_checklist"), "\n"),
            _join_list(h.get("required_supplements"), "\n"),
            _join_list(h.get("field_inspection_actions"), "\n"),
            h.get("anti_false_positive_notes", ""),
            mechanism.get("applicable_scope", ""),
            mechanism.get("excitation_and_path", ""),
            json.dumps(mechanism.get("expected_signatures", []), ensure_ascii=False),
            _join_list(mechanism.get("competing_hypotheses"), "\n"),
            mechanism.get("discrimination_tests", ""),
            mechanism.get("priority_change_criteria", ""),
        ])
    _style_sheet(ws_hyp, [26, 30, 14, 34, 28, 44, 40, 42, 42] + [42] * 6)

    # Sheet 3: 122类设备画像
    ws_prof = wb.create_sheet("122类设备画像")
    prof_headers = [
        "template_id", "raw_type", "normalized_type", "family",
        "template_points", "enabled_default", "sub_domain_tags",
        "aliases", "applicable_hypothesis_ids", "key_missing_prior_fields",
        "template_risk_flags",
    ]
    ws_prof.append(prof_headers)
    for pr in prof_data.get("profiles", []):
        ws_prof.append([
            int(pr.get("template_id", 0)),
            pr.get("raw_type", ""),
            pr.get("normalized_type", ""),
            pr.get("family", ""),
            int(pr.get("template_points", 0)),
            bool(pr.get("enabled_default", False)),
            _join_list(pr.get("sub_domain_tags"), " | "),
            _join_list(pr.get("aliases"), " | "),
            _join_list(pr.get("applicable_hypothesis_ids"), " | "),
            _join_list(pr.get("key_missing_prior_fields"), "\n"),
            _join_list(pr.get("template_risk_flags"), " | "),
        ])
    _style_sheet(ws_prof, [14, 26, 26, 22, 16, 16, 24, 24, 48, 42, 24])

    out_p = Path(out_xlsx)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_p)
    return out_p


def export_maintenance_kb_to_excel(
    out_xlsx: Union[str, Path] = DEFAULT_TEMPLATE_DIR / "维保建议知识库_导入模板.xlsx",
    kb_dir: Union[str, Path] = DEFAULT_MAINT_KB_DIR,
) -> Path:
    """将当前维保建议库 JSON 导出为带填写说明的标准 Excel 模板。"""
    kb_p = Path(kb_dir)
    m_data = json.loads((kb_p / "maintenance_recommendations_catalog.json").read_text(encoding="utf-8"))

    wb = openpyxl.Workbook()

    # Sheet 1: 填写说明
    ws_guide = wb.active
    ws_guide.title = "填写说明"
    ws_guide.append(["工作表名称", "用途说明", "关键字段与填写规范"])
    ws_guide.append([
        "维保规程条目",
        "维护每条故障假设对应的分级响应时效、在线复核、计划停机维保、备件工具与防误修红线",
        "1. maintenance_id 须唯一（建议以 MAINT_ 开头），hypothesis_id 须与故障假设库对应；\n"
        "2. urgency_primary / urgency_secondary / urgency_watch 分别对应首要可能/次要可能/跟踪观察三级时效；\n"
        "3. 多条动作或备件支持用“换行(Alt+Enter)”或“|”分隔。"
    ])
    ws_guide.append([
        "设备族群维保指南",
        "维护 6 大设备族群的通用点检关注点与预防性维护周期",
        "1. family 名称须与故障假设库中的设备族群名称保持一致；\n"
        "2. covered_equipment_examples 支持用“|”或换行分隔。"
    ])
    ws_guide.append([
        "导入命令",
        "修改并保存本 Excel 后执行导入命令即可生效",
        "python3 src/kb_excel_io.py import --maint-xlsx templates/维保建议知识库_导入模板.xlsx"
    ])
    _style_sheet(ws_guide, [22, 38, 72])

    # Sheet 2: 维保规程条目
    ws_ent = wb.create_sheet("维保规程条目")
    ent_headers = [
        "maintenance_id", "hypothesis_id", "name_zh", "category",
        "urgency_primary", "urgency_secondary", "urgency_watch",
        "possibility_basis_guide", "online_inspection_actions",
        "scheduled_maintenance_actions", "spare_parts_and_tools",
        "acceptance_criteria", "safety_and_redlines", "maintenance_actions",
    ]
    ws_ent.append(ent_headers)
    for e in m_data.get("entries", []):
        urg = e.get("urgency_by_tier", {})
        ws_ent.append([
            e.get("maintenance_id", ""),
            e.get("hypothesis_id", ""),
            e.get("name_zh", ""),
            e.get("category", ""),
            urg.get("PRIMARY_CANDIDATE", ""),
            urg.get("SECONDARY_CANDIDATE", ""),
            urg.get("WATCH_ITEM", ""),
            e.get("possibility_basis_guide", ""),
            _join_list(e.get("online_inspection_actions"), "\n"),
            _join_list(e.get("scheduled_maintenance_actions"), "\n"),
            _join_list(e.get("spare_parts_and_tools"), "\n"),
            e.get("acceptance_criteria", ""),
            e.get("safety_and_redlines", ""),
            json.dumps(e.get("maintenance_actions", []), ensure_ascii=False),
        ])
    _style_sheet(ws_ent, [28, 26, 32, 14, 28, 28, 28, 40, 46, 46, 36, 42, 44, 44])

    # Sheet 3: 设备族群维保指南
    ws_fam = wb.create_sheet("设备族群维保指南")
    fam_headers = ["family", "covered_equipment_examples", "key_focus_points", "routine_pm_interval"]
    ws_fam.append(fam_headers)
    for fam_k, fg in m_data.get("family_guides", {}).items():
        ws_fam.append([
            fg.get("family", fam_k),
            _join_list(fg.get("covered_equipment_examples"), " | "),
            fg.get("key_focus_points", ""),
            fg.get("routine_pm_interval", ""),
        ])
    _style_sheet(ws_fam, [24, 40, 52, 40])

    out_p = Path(out_xlsx)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_p)
    return out_p


def _read_sheet_dicts(wb: openpyxl.Workbook, sheet_name: str, required_cols: List[str]) -> List[Dict[str, Any]]:
    if sheet_name not in wb.sheetnames:
        raise ValueError(f"Excel 缺少必需工作表：{sheet_name}（当前包含：{wb.sheetnames}）")
    ws = wb[sheet_name]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ValueError(f"工作表 {sheet_name} 为空")
    headers = [str(h).strip() if h is not None else "" for h in rows[0]]
    missing = [c for c in required_cols if c not in headers]
    if missing:
        raise ValueError(f"工作表 {sheet_name} 缺少必需列：{missing}")
    col_idx = {h: i for i, h in enumerate(headers) if h}
    records: List[Dict[str, Any]] = []
    for r_num, r in enumerate(rows[1:], start=2):
        if all(v is None or str(v).strip() == "" for v in r):
            continue
        rec = {h: (r[i] if i < len(r) else None) for h, i in col_idx.items()}
        rec["_row_num"] = r_num
        records.append(rec)
    return records


def import_fault_kb_from_excel(
    xlsx_path: Union[str, Path],
    kb_dir: Union[str, Path] = DEFAULT_FAULT_KB_DIR,
) -> Tuple[int, int]:
    """校验并从 Excel 导入故障机理词典与设备画像至 data/fault_hypothesis_kb/。"""
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    hyp_rows = _read_sheet_dicts(wb, "故障机理词典", ["hypothesis_id", "name_zh", "category"])
    prof_rows = _read_sheet_dicts(wb, "122类设备画像", ["template_id", "raw_type", "normalized_type", "family"])

    existing_path = Path(kb_dir) / "hypotheses_catalog.json"
    existing = json.loads(existing_path.read_text(encoding="utf-8")) if existing_path.exists() else {}
    previous_mechanisms = {h["hypothesis_id"]: h.get("mechanism_template", {}) for h in existing.get("hypotheses", [])}
    hypotheses: List[Dict[str, Any]] = []
    seen_hids = set()
    for rec in hyp_rows:
        hid = str(rec.get("hypothesis_id") or "").strip()
        if not hid:
            raise ValueError(f"《故障机理词典》第 {rec['_row_num']} 行 hypothesis_id 不能为空")
        if hid in seen_hids:
            raise ValueError(f"《故障机理词典》第 {rec['_row_num']} 行存在重复 hypothesis_id：{hid}")
        seen_hids.add(hid)
        mechanism = dict(previous_mechanisms.get(hid, {}))
        for field in MECHANISM_FIELDS:
            if field not in rec:
                continue
            value = rec[field]
            if field == "expected_signatures":
                try:
                    signatures = json.loads(str(value)) if value else []
                    if not isinstance(signatures, list) or any(
                        not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k].strip()
                            for k in ("id", "desc", "check_key")) for item in signatures
                    ):
                        raise ValueError("须含 id、desc、check_key")
                    mechanism[field] = signatures
                except ValueError as exc:
                    raise ValueError(f"《故障机理词典》第 {rec['_row_num']} 行 expected_signatures：{exc}") from exc
            elif field == "competing_hypotheses":
                mechanism[field] = _split_list(value)
            else:
                mechanism[field] = str(value or "").strip()
        hypotheses.append({
            "hypothesis_id": hid,
            "name_zh": str(rec.get("name_zh") or "").strip(),
            "category": str(rec.get("category") or "").strip(),
            "applicable_families": _split_list(rec.get("applicable_families")),
            "trigger_rules": _split_list(rec.get("trigger_rules")),
            "evidence_checklist": _split_list(rec.get("evidence_checklist")),
            "required_supplements": _split_list(rec.get("required_supplements")),
            "field_inspection_actions": _split_list(rec.get("field_inspection_actions")),
            "anti_false_positive_notes": str(rec.get("anti_false_positive_notes") or "").strip(),
            "mechanism_template": mechanism,
        })

    profiles: List[Dict[str, Any]] = []
    for rec in prof_rows:
        tid_raw = rec.get("template_id")
        if tid_raw is None or str(tid_raw).strip() == "":
            raise ValueError(f"《122类设备画像》第 {rec['_row_num']} 行 template_id 不能为空")
        app_hids = _split_list(rec.get("applicable_hypothesis_ids"))
        unknown = [h for h in app_hids if h not in seen_hids]
        if unknown:
            raise ValueError(f"《122类设备画像》第 {rec['_row_num']} 行引用了未定义的 hypothesis_id：{unknown}")
        pts_raw = rec.get("template_points")
        profiles.append({
            "template_id": int(float(tid_raw)),
            "raw_type": str(rec.get("raw_type") or "").strip(),
            "normalized_type": str(rec.get("normalized_type") or "").strip(),
            "family": str(rec.get("family") or "").strip(),
            "template_points": int(float(pts_raw)) if (pts_raw is not None and str(pts_raw).strip() != "") else 0,
            "enabled_default": _as_bool(rec.get("enabled_default")),
            "sub_domain_tags": _split_list(rec.get("sub_domain_tags")),
            "aliases": _split_list(rec.get("aliases")),
            "applicable_hypothesis_ids": app_hids,
            "key_missing_prior_fields": _split_list(rec.get("key_missing_prior_fields")),
            "template_risk_flags": _split_list(rec.get("template_risk_flags")),
        })

    out_dir = Path(kb_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "hypotheses_catalog.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "policy": "deterministic_evidence_ranked_no_fake_probabilities",
                "source_excel": Path(xlsx_path).name,
                "total_hypotheses": len(hypotheses),
                "hypotheses": hypotheses,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (out_dir / "equipment_122_profiles.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "source_excel": Path(xlsx_path).name,
                "total_equipment_templates": len(profiles),
                "profiles": profiles,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return len(hypotheses), len(profiles)


def import_maintenance_kb_from_excel(
    xlsx_path: Union[str, Path],
    kb_dir: Union[str, Path] = DEFAULT_MAINT_KB_DIR,
) -> Tuple[int, int]:
    """校验并从 Excel 导入维保规程条目与设备族群指南至 data/maintenance_kb/。"""
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    ent_rows = _read_sheet_dicts(wb, "维保规程条目", ["maintenance_id", "hypothesis_id", "name_zh"])
    fam_rows = _read_sheet_dicts(wb, "设备族群维保指南", ["family", "key_focus_points"])

    entries: List[Dict[str, Any]] = []
    seen_mids = set()
    for rec in ent_rows:
        mid = str(rec.get("maintenance_id") or "").strip()
        hid = str(rec.get("hypothesis_id") or "").strip()
        if not mid or not hid:
            raise ValueError(f"《维保规程条目》第 {rec['_row_num']} 行 maintenance_id 与 hypothesis_id 不能为空")
        if mid in seen_mids:
            raise ValueError(f"《维保规程条目》第 {rec['_row_num']} 行存在重复 maintenance_id：{mid}")
        seen_mids.add(mid)
        online = _split_list(rec.get("online_inspection_actions"))
        shutdown = _split_list(rec.get("scheduled_maintenance_actions"))
        entries.append({
            "maintenance_id": mid,
            "hypothesis_id": hid,
            "name_zh": str(rec.get("name_zh") or "").strip(),
            "category": str(rec.get("category") or "").strip(),
            "urgency_by_tier": {
                "PRIMARY_CANDIDATE": str(rec.get("urgency_primary") or "").strip(),
                "SECONDARY_CANDIDATE": str(rec.get("urgency_secondary") or "").strip(),
                "WATCH_ITEM": str(rec.get("urgency_watch") or "").strip(),
            },
            "possibility_basis_guide": str(rec.get("possibility_basis_guide") or "").strip(),
            "online_inspection_actions": online,
            "scheduled_maintenance_actions": shutdown,
            "maintenance_actions": catalog_action_metadata(online, shutdown, parse_action_metadata(rec.get("maintenance_actions"))),
            "spare_parts_and_tools": _split_list(rec.get("spare_parts_and_tools")),
            "acceptance_criteria": str(rec.get("acceptance_criteria") or "").strip(),
            "safety_and_redlines": str(rec.get("safety_and_redlines") or "").strip(),
        })

    family_guides: Dict[str, Dict[str, Any]] = {}
    for rec in fam_rows:
        fam = str(rec.get("family") or "").strip()
        if not fam:
            continue
        family_guides[fam] = {
            "family": fam,
            "covered_equipment_examples": _split_list(rec.get("covered_equipment_examples")),
            "key_focus_points": str(rec.get("key_focus_points") or "").strip(),
            "routine_pm_interval": str(rec.get("routine_pm_interval") or "").strip(),
        }

    out_dir = Path(kb_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "maintenance_recommendations_catalog.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "policy": "deterministic_evidence_ranked_maintenance_no_fake_probabilities",
                "source_excel": Path(xlsx_path).name,
                "total_maintenance_entries": len(entries),
                "total_family_guides": len(family_guides),
                "entries": entries,
                "family_guides": family_guides,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return len(entries), len(family_guides)


def main() -> None:
    parser = argparse.ArgumentParser(description="故障假设知识库与维保建议知识库 Excel 双向导入/导出工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_exp = sub.add_parser("export", help="将当前 JSON 知识库导出为标准可编辑 Excel 模板")
    p_exp.add_argument("--out-dir", default=str(DEFAULT_TEMPLATE_DIR), help="模板输出目录（默认 templates/）")

    p_imp = sub.add_parser("import", help="校验并将 Excel 模板导入至 data/ JSON 知识库")
    p_imp.add_argument("--fault-xlsx", default=None, help="故障假设知识库 Excel 路径")
    p_imp.add_argument("--maint-xlsx", default=None, help="维保建议知识库 Excel 路径")

    args = parser.parse_args()
    if args.cmd == "export":
        out_d = Path(args.out_dir)
        f_p = export_fault_kb_to_excel(out_d / "故障假设知识库_导入模板.xlsx")
        m_p = export_maintenance_kb_to_excel(out_d / "维保建议知识库_导入模板.xlsx")
        print(f"已导出故障假设知识库模板：{f_p}")
        print(f"已导出维保建议知识库模板：{m_p}")
    elif args.cmd == "import":
        if not args.fault_xlsx and not args.maint_xlsx:
            parser.error("请至少指定 --fault-xlsx 或 --maint-xlsx 之一")
        if args.fault_xlsx:
            nh, np_ = import_fault_kb_from_excel(args.fault_xlsx)
            print(f"已校验并导入故障假设知识库：{nh} 条故障机理 + {np_} 类设备画像")
        if args.maint_xlsx:
            ne, nf = import_maintenance_kb_from_excel(args.maint_xlsx)
            print(f"已校验并导入维保建议知识库：{ne} 条维保规程 + {nf} 类设备族群指南")


if __name__ == "__main__":
    main()
