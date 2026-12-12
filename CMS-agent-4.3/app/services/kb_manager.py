"""三大知识库的记录校验、独立 Excel 入口及持久化。"""
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import re
from threading import RLock
from uuid import uuid4

import openpyxl

from app import config
from app.services.equipment_kb_io import ledger_assets
from app.services.storage import read_json, timestamp, write_json
from kb_excel_io import _style_sheet
from build_v40_kbs import upgrade
from maintenance_kb_engine import catalog_action_metadata, parse_action_metadata
from v40_equipment import COMPONENT_ROLES, DRIVE_TYPES, SCOPE_NAMES, default_profile_v40

MECHANISM = (
    "applicable_scope", "excitation_and_path", "expected_signatures",
    "competing_hypotheses", "discrimination_tests", "priority_change_criteria",
)
URGENCIES = {
    "urgency_primary": "PRIMARY_CANDIDATE", "urgency_secondary": "SECONDARY_CANDIDATE", "urgency_watch": "WATCH_ITEM",
}
KB_NAMES = {"equipment": "设备库", "fault": "诊断知识库", "maintenance": "维保建议库"}


@dataclass(frozen=True)
class Sheet:
    name: str
    document: str
    collection: str
    fields: tuple[str, ...]
    required: tuple[str, ...]
    lists: frozenset[str] = frozenset()

    @property
    def key(self):
        return self.fields[0]


def fields(text):
    return tuple(text.split())


PROFILES = Sheet("122类设备模板画像", "fault_hypothesis_kb/equipment_122_profiles.json", "profiles",
    fields("template_id raw_type normalized_type family template_points enabled_default sub_domain_tags aliases applicable_hypothesis_ids key_missing_prior_fields template_risk_flags v40_component_scopes v40_evidence_focus v40_prior_fields v40_scope_note drive_type"),
    fields("template_id raw_type normalized_type family"), frozenset(fields("sub_domain_tags aliases applicable_hypothesis_ids key_missing_prior_fields template_risk_flags v40_component_scopes v40_evidence_focus v40_prior_fields")))
ASSETS = Sheet("现场设备台账实例", "equipment_kb/equipment_assets.json", "assets",
    fields("asset_id asset_name template_id point_name rated_rpm blade_count bearing_model location notes component_role motor_drive motor_poles bearing_type bearing_bpfo_order gear_teeth drive_type"),
    fields("asset_id asset_name template_id"))
FAULTS = Sheet("故障机理词典", "fault_hypothesis_kb/hypotheses_catalog.json", "hypotheses",
    fields("hypothesis_id name_zh category applicable_families trigger_rules evidence_checklist required_supplements field_inspection_actions anti_false_positive_notes") + MECHANISM,
    fields("hypothesis_id name_zh category"), frozenset(fields("applicable_families trigger_rules evidence_checklist required_supplements field_inspection_actions competing_hypotheses")))
MAINT = Sheet("维保规程条目", "maintenance_kb/maintenance_recommendations_catalog.json", "entries",
    fields("maintenance_id hypothesis_id name_zh category urgency_primary urgency_secondary urgency_watch possibility_basis_guide online_inspection_actions scheduled_maintenance_actions spare_parts_and_tools acceptance_criteria safety_and_redlines decisive_test_card maintenance_actions"),
    fields("maintenance_id hypothesis_id name_zh category"),
    frozenset(fields("online_inspection_actions scheduled_maintenance_actions spare_parts_and_tools")))
GUIDES = Sheet("设备族群维保指南", MAINT.document, "family_guides",
    fields("family covered_equipment_examples key_focus_points routine_pm_interval"), ("family",), frozenset(["covered_equipment_examples"]))
ALL_SHEETS = (PROFILES, ASSETS, FAULTS, MAINT, GUIDES)
KB_SHEETS = {"equipment": (PROFILES, ASSETS), "fault": (FAULTS,), "maintenance": (MAINT, GUIDES)}
DOCS = frozenset(s.document for s in ALL_SHEETS)
COUNT_KEYS = {"profiles": "total_equipment_templates", "hypotheses": "total_hypotheses",
              "entries": "total_maintenance_entries", "family_guides": "total_family_guides", "assets": "total_assets"}


def flatten(sheet, value):
    row = {key: value[key] for key in sheet.fields if key in value}
    if sheet is FAULTS:
        row.update(value.get("mechanism_template", {}))
    if sheet is MAINT:
        row.update({field: value.get("urgency_by_tier", {}).get(tier, "") for field, tier in URGENCIES.items()})
    return row


def string_list(value):
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [s.strip() for s in re.split(r"[\n|]", str(value or "")) if s.strip()]


def field_value(sheet, key, value):
    if key in sheet.lists:
        result = string_list(value)
        if key == "v40_component_scopes" and any(scope not in SCOPE_NAMES for scope in result):
            raise ValueError("测点范围使用规范部件编码：" + "、".join(SCOPE_NAMES))
        return result
    if key == "decisive_test_card":
        if not value:
            return {}
        card = value if isinstance(value, dict) else json.loads(str(value))
        required = ("action_key", "title", "prerequisites", "electrical_expected", "mechanical_expected", "closure")
        if card == {}:
            return {}
        if (not isinstance(card, dict) or not all(isinstance(card.get(k), str) and card[k].strip() for k in required)
                or not isinstance(card.get("steps"), list) or not all(isinstance(row, str) for row in card["steps"])):
            raise ValueError("判别卡须采用规范 JSON 对象，包含动作键、标题、前提、步骤、两类预期与闭环。")
        return card
    if key == "maintenance_actions":
        return parse_action_metadata(value)
    if key == "expected_signatures":
        if not value:
            return []
        rows = value if isinstance(value, list) else json.loads(str(value))
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip()
                for k in ("id", "desc", "check_key")) for row in rows
        ):
            raise ValueError("须为 JSON 数组，每项含 id、desc、check_key")
        return rows
    if key in {"template_id", "template_points", "rated_rpm", "blade_count", "motor_poles", "bearing_bpfo_order", "gear_teeth"}:
        if value is None or value == "":
            return 0 if key == "template_points" else None
        number = float(value)
        continuous = key in ("rated_rpm", "bearing_bpfo_order")
        minimum = 0 if key == "template_points" else .001 if continuous else 1
        if not math.isfinite(number) or number < minimum or not continuous and not number.is_integer():
            raise ValueError("须填写有效正数" if continuous else "须填写有效整数")
        if key == "motor_poles" and (number < 2 or number > 48 or number % 2):
            raise ValueError("电机极数须填写 2–48 的偶数")
        if key == "bearing_bpfo_order" and number > 60:
            raise ValueError("BPFO 阶次须不超过 60")
        if key == "gear_teeth" and number > 5000:
            raise ValueError("齿数须不超过 5000")
        return number if continuous else int(number)
    if key == "enabled_default":
        low = str(value or "").strip().lower()
        if low not in {"", "true", "false", "0", "1", "是", "否", "yes", "no", "y", "n"}:
            raise ValueError("须填写是/否或 TRUE/FALSE")
        return low in {"true", "1", "是", "yes", "y"}
    result = str(value if value is not None else "").strip()
    if result and key == "drive_type":
        drive = DRIVE_TYPES.get(result.lower(), result.lower())
        if drive not in {*DRIVE_TYPES.values(), "unknown"}:
            raise ValueError("传动型式可选：" + "、".join(sorted({*DRIVE_TYPES.values(), "unknown"})))
        return drive
    choices = {"component_role": COMPONENT_ROLES, "motor_drive": {"unknown", "vfd", "fixed"},
               "bearing_type": {"unknown", "rolling", "fluid_film", "none"}}
    if result and key in choices and result not in choices[key]:
        raise ValueError("可选值：" + "、".join(sorted(choices[key])))
    if key in {"hypothesis_id", "maintenance_id"} and result:
        pattern = r"HYP_[A-Z0-9_]+" if key == "hypothesis_id" else r"MAINT_[A-Z0-9_]+"
        if not re.fullmatch(pattern, result):
            raise ValueError("编码须以 HYP_ 或 MAINT_ 开头并使用大写字母、数字和下划线")
    return result


def normalized(sheet, values, previous=None):
    value = deepcopy(previous) if previous else {}
    flat = flatten(sheet, value)
    for key in sheet.fields:
        if key in values or key not in flat:
            try:
                flat[key] = field_value(sheet, key, values.get(key))
            except (ValueError, TypeError, OverflowError) as exc:
                raise ValueError(f"{key}：{exc}") from exc
    for key in sheet.required:
        if flat.get(key) in (None, ""):
            raise ValueError(f"{key} 不能为空")
    if sheet is FAULTS:
        value["mechanism_template"] = {key: flat.pop(key) for key in MECHANISM}
    if sheet is MAINT:
        value["urgency_by_tier"] = {tier: flat.pop(key) for key, tier in URGENCIES.items()}
        if not flat.get("decisive_test_card") and not (previous or {}).get("decisive_test_card"):
            flat.pop("decisive_test_card", None)
        flat["maintenance_actions"] = catalog_action_metadata(
            flat["online_inspection_actions"], flat["scheduled_maintenance_actions"],
            flat["maintenance_actions"],
        )
    if sheet is ASSETS:
        for key in ("component_role", "motor_drive", "motor_poles", "bearing_type", "bearing_bpfo_order", "gear_teeth"):
            if flat.get(key) in (None, "") and key not in (previous or {}):
                flat.pop(key, None)
    if sheet in (PROFILES, ASSETS) and not flat.get("drive_type") and "drive_type" not in (previous or {}):
        flat.pop("drive_type", None)
    value.update(flat)
    if sheet is PROFILES:
        for key, default in default_profile_v40(value).items():
            if not value.get(key):
                value[key] = default
    return value


def error(sheet, row, message):
    return {"sheet": sheet, "row": row, "message": message}


class KBManager:
    def __init__(self, data=None, design=None):
        self.data = Path(data or config.DATA)
        self.design = Path(design or config.DESIGN)
        self.backups = self.data / "kb_backups"
        self.journal = self.backups / ".pending.json"
        self.lock = RLock()
        with self.lock:
            self._recover()
            path = self.data / ASSETS.document
            if not path.exists():
                write_json(path, {"schema_version": "3.6", "assets": [], "total_assets": 0})
            current = self._state()
            if any(current[sheet.document].get("evidence_version") != "4.0" for sheet in (PROFILES, FAULTS, MAINT)):
                self._commit("migration", current, upgrade(current), "V3.6 至 V4.0 机理库迁移")

    def _recover(self):
        if self.journal.exists():
            for doc, data in read_json(self.journal).items():
                if doc in DOCS:
                    write_json(self.data / doc, data)
            self.journal.unlink()

    def _state(self):
        self._recover()
        return {doc: read_json(self.data / doc) for doc in DOCS}

    @staticmethod
    def rows(state, sheet):
        collection = state[sheet.document][sheet.collection]
        values = collection.values() if isinstance(collection, dict) else collection
        return {value[sheet.key]: value for value in values}

    @staticmethod
    def _set(state, sheet, rows):
        doc = state[sheet.document]
        doc[sheet.collection] = rows if sheet is GUIDES else list(rows.values())
        doc[COUNT_KEYS[sheet.collection]] = len(rows)

    def describe(self, kind, sub_type):
        sheets = KB_SHEETS[kind]
        return next((s for s in sheets if s.collection == sub_type), sheets[0])

    def list(self, kind, sub_type=None, q="", family="", page=1, size=25):
        sheet = self.describe(kind, sub_type)
        with self.lock:
            state = self._state()
            records = self.rows(state, sheet)
            profiles = self.rows(state, PROFILES)
            matched = []
            for value in records.values():
                row = flatten(sheet, value)
                profile = profiles.get(row.get("template_id"), {})
                current_family = row.get("family") or profile.get("family", "")
                families = row.get("applicable_families") or ([current_family] if current_family else [])
                search_values = [*row.values(), *[profile.get(k, "") for k in ("raw_type", "normalized_type")]]
                if (not family or family in families) and (not q or q.casefold() in str(search_values).casefold()):
                    matched.append(row)
            return {
                "sheet": sheet.name, "key": sheet.key, "fields": sheet.fields, "required": sheet.required,
                "list_fields": sorted(sheet.lists), "total": len(matched), "page": page, "size": size,
                "items": matched[(page - 1) * size:page * size],
                "sub_types": [{"key": s.collection, "name": s.name} for s in KB_SHEETS[kind]],
                "families": sorted({profile["family"] for profile in profiles.values()}),
            }

    def choices(self, q=""):
        with self.lock:
            state = self._state()
            profiles = self.rows(state, PROFILES)
            result = []
            for asset in self.rows(state, ASSETS).values():
                profile = profiles.get(asset["template_id"], {})
                result.append({**asset, "template_name": profile.get("normalized_type", ""), "kind": "asset"})
            result.extend({"template_id": p["template_id"], "template_name": p["normalized_type"],
                           "asset_name": p["normalized_type"], "aliases": p.get("aliases", []), "kind": "template"}
                          for p in profiles.values())
            return [r for r in result if q.casefold() in str(r).casefold()]

    def excel(self, kind, template=False):
        with self.lock:
            state = self._state()
        wb = openpyxl.Workbook()
        guide = wb.active
        guide.title = "填写说明"
        guide.append(["工作表", "主键", "填写方法"])
        guide.append(["导入方式", "追加／更新", "空白工作表不会清空知识库。要删除记录，请在该行 operation 列填写 删除。"])
        guide.append(["多值字段", "换行／竖线", "按换行或 | 分隔。expected_signatures 填 JSON 数组，每项含 id、desc、check_key。"])
        if kind == "maintenance":
            guide.append(["动作执行方式", "maintenance_actions", "可选 JSON 数组，每项含 text 与 execution_safety_mode。旧模板继续可用。"])
        for sheet in KB_SHEETS[kind]:
            guide.append([sheet.name, sheet.key, "保留英文列标题。主键不可留空。每行一条记录。"])
            ws = wb.create_sheet(sheet.name)
            ws.append([*sheet.fields, "operation"])
            if not template:
                for value in self.rows(state, sheet).values():
                    row = flatten(sheet, value)
                    values = []
                    for key in sheet.fields:
                        field = row.get(key)
                        if key in {"expected_signatures", "decisive_test_card", "maintenance_actions"}:
                            field = json.dumps(field or ({} if key == "decisive_test_card" else []), ensure_ascii=False)
                        elif isinstance(field, list):
                            field = "\n".join(map(str, field))
                        values.append(field)
                    ws.append([*values, ""])
                    for cell in ws[ws.max_row]:
                        if cell.data_type == "f":
                            cell.data_type = "s"
            _style_sheet(ws, [24 if i < 4 else 36 for i in range(len(sheet.fields) + 1)])
            ws.auto_filter.ref = ws.dimensions
        _style_sheet(guide, [25, 30, 75])
        out = BytesIO()
        wb.save(out)
        return out.getvalue()

    def _relationships(self, state, origins):
        faults = self.rows(state, FAULTS)
        profiles = self.rows(state, PROFILES)
        issues = []
        def check(sheet, record, field, invalid):
            if not invalid:
                return
            key = record[sheet.key]
            origin = origins.get((sheet.collection, key))
            if origin is None:
                origin = next((origins[c] for c in invalid if c in origins), (sheet.name, 0))
            issues.append(error(*origin, f"{sheet.name}记录 {key} 的 {field} 引用不存在："
                                + "、".join(str(c[1]) for c in invalid)))
        for v in profiles.values():
            check(PROFILES, v, "applicable_hypothesis_ids",
                  [(FAULTS.collection, h) for h in v.get("applicable_hypothesis_ids", []) if h not in faults])
        for v in self.rows(state, ASSETS).values():
            check(ASSETS, v, "template_id", [(PROFILES.collection, v["template_id"])] if v["template_id"] not in profiles else [])
        maint_hints = {}
        for v in self.rows(state, MAINT).values():
            hid = v["hypothesis_id"]
            check(MAINT, v, "hypothesis_id", [(FAULTS.collection, hid)] if hid not in faults else [])
            if hid in maint_hints:
                key = v[MAINT.key]
                location = origins.get((MAINT.collection, key), origins.get((MAINT.collection, maint_hints[hid]), (MAINT.name, 0)))
                issues.append(error(*location, f"故障机理 {hid} 已关联维保规程 {maint_hints[hid]}。"))
            maint_hints[hid] = v[MAINT.key]
        return issues

    def _commit(self, kind, before, after, label):
        changed = {doc: old for doc, old in before.items() if old != after[doc]}
        if not changed:
            return
        identifier = timestamp().replace(":", "") + "-" + uuid4().hex[:8]
        backup = {"at": timestamp(), "label": label, "documents": changed,
                  "after": {doc: after[doc] for doc in changed}}
        archive = self.backups / kind / f"{identifier}.json"
        write_json(self.journal, changed)
        try:
            for doc in changed:
                write_json(self.data / doc, after[doc])
            write_json(archive, backup)
            self.journal.unlink()
        except BaseException:
            self._recover()
            archive.unlink(missing_ok=True)
            raise

    def import_excel(self, kind, blob, dry_run=True, token=None):
        if len(blob) > 24 * 1024 * 1024:
            raise ValueError("知识库工作簿须小于 24 MB。")
        book = openpyxl.load_workbook(BytesIO(blob), read_only=True, data_only=False)
        try:
            with self.lock:
                before = self._state()
                after = deepcopy(before)
                issues, origins = [], {}
                summary = {"added": 0, "updated": 0, "deleted": 0, "unchanged": 0}
                parsed = 0
                sheets = KB_SHEETS[kind]
                if kind == "fault" and "122类设备画像" in book.sheetnames:
                    sheets += (PROFILES,)
                for sheet in sheets:
                    name = sheet.name
                    if sheet is PROFILES and "122类设备画像" in book.sheetnames and name not in book.sheetnames:
                        name = "122类设备画像"
                    if name not in book.sheetnames:
                        continue
                    parsed += 1
                    ws = book[name]
                    rows = ws.iter_rows()
                    header = [str(c.value or "").strip() for c in next(rows, [])]
                    if any(header.count(k) != 1 for k in sheet.required):
                        issues.append(error(name, 1, "必填表头缺失或重复：" + "、".join(sheet.required)))
                        continue
                    old = self.rows(before, sheet)
                    current = dict(old)
                    used = set()
                    for row_no, row in enumerate(rows, 2):
                        if not any(c.value is not None for c in row):
                            continue
                        if any(c.data_type == "f" for c in row):
                            issues.append(error(name, row_no, "请将公式转换为数值或文本再导入。"))
                            continue
                        raw = {k: c.value for k, c in zip(header, row) if k}
                        try:
                            key = field_value(sheet, sheet.key, raw.get(sheet.key))
                            if key in (None, ""):
                                raise ValueError(f"{sheet.key} 不能为空")
                            if key in used:
                                raise ValueError(f"主键重复：{key}")
                            used.add(key)
                            origins[(sheet.collection, key)] = (name, row_no)
                            action = str(raw.pop("operation", "") or "").strip().lower()
                            if action in {"删除", "delete"}:
                                if key not in current:
                                    raise ValueError(f"待删除记录不存在：{key}")
                                del current[key]
                                summary["deleted"] += 1
                            else:
                                if action and action not in {"新增", "更新", "upsert"}:
                                    raise ValueError("operation 可填写 新增、更新、删除 或留空。")
                                value = normalized(sheet, raw, old.get(key))
                                change = "added" if key not in old else ("updated" if value != old[key] else "unchanged")
                                summary[change] += 1
                                current[key] = value
                        except ValueError as exc:
                            issues.append(error(name, row_no, str(exc)))
                    self._set(after, sheet, current)
                if not parsed:
                    issues.append(error("工作簿", 1, "找不到该知识库的工作表。"))
                issues.extend(self._relationships(after, origins))
                fingerprint = sha256(blob + json.dumps(before, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                if not dry_run and not issues:
                    if token != fingerprint:
                        issues.append(error("工作簿", 0, "库版本或文件已有变化，请重新预校验。"))
                    else:
                        self._commit(kind, before, after, "Excel 导入")
                return {**summary, "errors": issues, "token": fingerprint, "applied": not dry_run and not issues}
        finally:
            book.close()

    def item(self, kind, operation, sub_type, values):
        sheet = self.describe(kind, sub_type)
        with self.lock:
            before = self._state()
            after = deepcopy(before)
            rows = self.rows(after, sheet)
            key = field_value(sheet, sheet.key, values.get(sheet.key))
            if key in (None, ""):
                raise ValueError(f"{sheet.key} 不能为空。")
            if operation == "POST" and key in rows:
                raise ValueError(f"已存在主键 {key}。")
            if operation != "POST" and key not in rows:
                raise ValueError(f"记录 {key} 不存在。")
            if operation == "DELETE":
                del rows[key]
                result = {"deleted": key}
            else:
                value = normalized(sheet, values, rows.get(key))
                rows[key] = value
                result = flatten(sheet, value)
            self._set(after, sheet, rows)
            issues = self._relationships(after, {(sheet.collection, key): (sheet.name, 0)})
            if issues:
                raise ValueError(issues[0]["message"])
            self._commit(kind, before, after, "单条维护")
            return result

    def rollback(self, kind):
        with self.lock:
            backups = sorted((self.backups / kind).glob("*.json"), reverse=True)
            if not backups:
                raise ValueError("当前没有可回滚的版本。")
            backup = read_json(backups[0])
            before = self._state()
            if any(before[doc] != data for doc, data in backup["after"].items()):
                raise ValueError("相关知识库已发生后续变更，请先回滚相应版本。")
            after = {**before, **backup["documents"]}
            issues = self._relationships(after, {})
            if issues:
                raise ValueError(issues[0]["message"])
            changed = {doc: before[doc] for doc in backup["documents"]}
            write_json(self.journal, changed)
            try:
                for doc in changed:
                    write_json(self.data / doc, after[doc])
                backups[0].rename(backups[0].with_suffix(".restored"))
                self.journal.unlink()
            except BaseException:
                self._recover()
                raise
            return {"restored": backup["at"], "label": backup["label"]}

    def initialize_equipment(self, dry_run):
        with self.lock:
            before = self._state()
            after = deepcopy(before)
            items, errors = ledger_assets(self.design / "工程台账与设备映射.xlsx", self.rows(before, PROFILES).values())
            rows = self.rows(after, ASSETS)
            imported = [item for item in items if item["asset_id"] not in rows]
            rows.update({item["asset_id"]: item for item in imported})
            self._set(after, ASSETS, rows)
            if not dry_run:
                self._commit("equipment", before, after, "原工程台账初始化")
            return {"added": len(imported), "unchanged": len(items) - len(imported), "errors": errors, "applied": not dry_run}
