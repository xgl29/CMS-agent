"""SQLite 案例索引与可独立搬迁的案例文件仓。"""
from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import sqlite3
from threading import RLock
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import openpyxl

from app import config
from app.services.storage import read_json, timestamp, write_json

SCHEMA = """
CREATE TABLE IF NOT EXISTS fault_cases (
    case_id TEXT PRIMARY KEY, title TEXT NOT NULL, asset_id TEXT, equipment_name TEXT NOT NULL,
    template_id INTEGER, point_name TEXT, input_mode TEXT NOT NULL,
    primary_hypothesis_id TEXT, primary_hypothesis_name TEXT, severity TEXT, reviewer TEXT NOT NULL,
    review_status TEXT NOT NULL, confirmed_at TEXT NOT NULL, is_classic INTEGER NOT NULL DEFAULT 0,
    tags_json TEXT NOT NULL DEFAULT '[]', edit_diff_summary TEXT, files_dir TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cases_equipment ON fault_cases(equipment_name);
CREATE INDEX IF NOT EXISTS idx_cases_hypothesis ON fault_cases(primary_hypothesis_id);
CREATE INDEX IF NOT EXISTS idx_cases_classic ON fault_cases(is_classic);
CREATE TABLE IF NOT EXISTS case_sources (
    session_id TEXT NOT NULL, revision INTEGER NOT NULL, case_id TEXT NOT NULL REFERENCES fault_cases(case_id) ON DELETE CASCADE,
    PRIMARY KEY (session_id, revision)
);
"""
EXPORT_FIELDS = {
    "case_id": "案例编号", "title": "标题", "asset_id": "设备编码", "equipment_name": "设备名称",
    "template_id": "模板编号", "point_name": "测点", "input_mode": "输入模式",
    "primary_hypothesis_name": "首位候选机理", "severity": "风险级别", "reviewer": "复核人",
    "review_status": "复核状态", "confirmed_at": "确认时间", "is_classic": "经典案例",
    "tags": "标签", "edit_diff_summary": "人工修订摘要",
}


def edit_diff(before, after, path=()):
    if before == after:
        return []
    if isinstance(before, dict) and isinstance(after, dict):
        return [change for key in dict.fromkeys([*before, *after])
                for change in edit_diff(before.get(key), after.get(key), (*path, key))]
    return [{"path": list(path), "before": before, "after": after,
             "op": "新增" if before is None else "删除" if after is None else "修改"}]


def _case_id(identifier):
    if not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise FileNotFoundError("案例编号无效。")
    return identifier


def _public(row):
    record = dict(row)
    record.pop("files_dir", None)
    record["is_classic"] = bool(record["is_classic"])
    record["tags"] = json.loads(record.pop("tags_json"))
    return record


def _tags(values):
    return json.dumps(list(dict.fromkeys(t.strip() for t in values if t.strip())), ensure_ascii=False)


class CaseRepository:
    def __init__(self, base=None):
        self.base = Path(base or config.DATA / "case_assets")
        self.base.mkdir(parents=True, exist_ok=True)
        self.files = self.base / "files"
        self.files.mkdir(exist_ok=True)
        self.lock = RLock()
        with self.db() as db:
            db.executescript(SCHEMA)
            # 恢复删除时数据库尚未提交的文件目录。
            for pending in self.files.glob(".remove-*"):
                destination = self.files / pending.name.removeprefix(".remove-")
                exists = db.execute("SELECT 1 FROM fault_cases WHERE case_id=?", (destination.name,)).fetchone()
                if exists and not destination.exists():
                    pending.replace(destination)
                elif not exists:
                    shutil.rmtree(pending)

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.base / "cases.sqlite", timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _row(db, identifier):
        row = db.execute("SELECT * FROM fault_cases WHERE case_id=?", (_case_id(identifier),)).fetchone()
        if row is None:
            raise FileNotFoundError("未找到案例。")
        return row

    def archive(self, source, title, reviewer, tags=(), is_classic=False):
        draft = source["confirmed_report"]
        metadata = source["metadata"]
        revision = source["revision"]
        session_id = source["session_id"]
        with self.lock:
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                existing = db.execute("SELECT case_id FROM case_sources WHERE session_id=? AND revision=?",
                                      (session_id, revision)).fetchone()
                if existing:
                    return _public(self._row(db, existing["case_id"]))
                identifier = uuid4().hex
                temporary = self.files / f".archive-{identifier}"
                destination = self.files / identifier
                temporary.mkdir()
                try:
                    final = Path(source["output"])
                    raw = Path(source["raw_inputs"])
                    shutil.copytree(raw, temporary / "raw_inputs")
                    shutil.copytree(final / "panels", temporary / "panels")
                    for path in final.iterdir():
                        if path.is_file() and (path.suffix.lower() in (".png", ".docx") or path.name == "evidence_v40.json"):
                            shutil.copy2(path, temporary / path.name)
                    write_json(temporary / "algorithm_draft.json", source["algorithm_draft"])
                    write_json(temporary / "confirmed_report.json", draft)
                    diff = edit_diff(source["algorithm_draft"], draft)
                    write_json(temporary / "edit_diff.json", diff)
                    primary = next(iter(draft["candidates"]), {})
                    now = timestamp()
                    columns = {
                        "case_id": identifier, "title": title, "asset_id": draft["asset_id"],
                        "equipment_name": draft["equipment_name"], "template_id": metadata.get("template_id"),
                        "point_name": draft["point_name"], "input_mode": metadata["input_mode"],
                        "primary_hypothesis_id": primary.get("hypothesis_id"),
                        "primary_hypothesis_name": primary.get("hypothesis_name_zh"),
                        "severity": metadata.get("severity"), "reviewer": reviewer or draft["review"]["reviewer"],
                        "review_status": draft["review"]["status"], "confirmed_at": source["confirmed_at"],
                        "is_classic": int(is_classic), "tags_json": _tags(tags),
                        "edit_diff_summary": f"{len(diff)} 处修订", "files_dir": f"files/{identifier}",
                        "created_at": now, "updated_at": now,
                    }
                    temporary.replace(destination)
                    placeholders = ", ".join("?" for _ in columns)
                    db.execute(f"INSERT INTO fault_cases ({', '.join(columns)}) VALUES ({placeholders})", tuple(columns.values()))
                    db.execute("INSERT INTO case_sources VALUES (?, ?, ?)", (session_id, revision, identifier))
                    db.commit()
                except BaseException:
                    shutil.rmtree(temporary, ignore_errors=True)
                    shutil.rmtree(destination, ignore_errors=True)
                    raise
                return _public(self._row(db, identifier))

    def search(self, filters, page=1, size=25):
        where, values = [], []
        for field in ("asset_id", "input_mode", "primary_hypothesis_id", "template_id", "is_classic"):
            if filters.get(field) not in (None, ""):
                where.append(f"{field}=?")
                values.append(filters[field])
        for key, operator in (("from_date", ">="), ("to_date", "<=")):
            if filters.get(key):
                where.append(f"substr(confirmed_at,1,10) {operator} ?")
                values.append(filters[key])
        if filters.get("q"):
            columns = ("title", "equipment_name", "point_name", "primary_hypothesis_name", "asset_id", "tags_json", "reviewer")
            where.append("(" + " OR ".join(f"instr(lower(coalesce({c}, '')), lower(?)) > 0" for c in columns) + ")")
            values.extend([filters["q"]] * len(columns))
        clause = " WHERE " + " AND ".join(where) if where else ""
        with self.db() as db:
            total = db.execute("SELECT count(*) FROM fault_cases" + clause, values).fetchone()[0]
            rows = db.execute("SELECT * FROM fault_cases" + clause + " ORDER BY confirmed_at DESC, case_id DESC LIMIT ? OFFSET ?",
                              [*values, size, (page - 1) * size]).fetchall()
            counts = db.execute("SELECT count(*) AS total, coalesce(sum(is_classic),0) AS classic, "
                                "count(DISTINCT template_id) AS equipment_types FROM fault_cases").fetchone()
        return {"items": [_public(row) for row in rows], "total": total, "stats": dict(counts), "page": page, "size": size}

    def detail(self, identifier):
        with self.lock, self.db() as db:
            record = _public(self._row(db, identifier))
            folder = self.files / identifier
            images = sorted(
                folder.glob("diagnosis_summary*.png"),
                key=lambda p: int(p.stem.rsplit("_p", 1)[-1]) if "_p" in p.stem else 1,
            )
            root_url = f"/api/cases/{identifier}/files"
            from urllib.parse import quote
            return {
                "item": record, "algorithm_draft": read_json(folder / "algorithm_draft.json"),
                "confirmed_report": read_json(folder / "confirmed_report.json"),
                "edit_diff": read_json(folder / "edit_diff.json"),
                "images": [f"{root_url}/{p.name}" for p in images],
                "word": f"{root_url}/diagnosis_report.docx",
                "evidence_json": f"{root_url}/evidence_v40.json" if (folder / "evidence_v40.json").exists() else None,
                "raw_inputs": [{"name": p.name, "url": f"{root_url}/raw_inputs/{quote(p.name)}"}
                               for p in sorted((folder / "raw_inputs").iterdir()) if p.is_file()],
            }

    def get_file(self, identifier, filename):
        with self.lock, self.db() as db:
            self._row(db, identifier)
            relative = Path(filename)
            directory = self.files / identifier
            path = (directory / relative).resolve()
            if not path.is_relative_to(directory.resolve()) or not path.is_file():
                raise FileNotFoundError("未找到案例文件。")
            return path

    def update(self, identifier, values):
        with self.lock, self.db() as db:
            row = self._row(db, identifier)
            db.execute("UPDATE fault_cases SET title=?, tags_json=?, is_classic=?, updated_at=? WHERE case_id=?",
                       (values.get("title", row["title"]), _tags(values["tags"]) if "tags" in values else row["tags_json"],
                        int(values.get("is_classic", row["is_classic"])), timestamp(), identifier))
            return _public(self._row(db, identifier))

    def delete(self, identifier):
        with self.lock, self.db() as db:
            self._row(db, identifier)
            folder = self.files / identifier
            temporary = self.files / f".remove-{identifier}"
            folder.replace(temporary)
            try:
                db.execute("DELETE FROM fault_cases WHERE case_id=?", (identifier,))
                db.commit()
            except BaseException:
                temporary.replace(folder)
                raise
            shutil.rmtree(temporary, ignore_errors=True)
        return {"deleted": identifier}

    def export(self, identifiers, fmt):
        if not identifiers:
            raise ValueError("请先勾选案例。")
        with self.lock, self.db() as db:
            records = [_public(self._row(db, identifier)) for identifier in dict.fromkeys(identifiers)]
            if fmt == "jsonl":
                lines = []
                for record in records:
                    folder = self.files / record["case_id"]
                    evidence_path=folder / "evidence_v40.json"
                    evidence=read_json(evidence_path) if evidence_path.exists() else None
                    lines.append(json.dumps({
                        "schema_version": evidence.get("engine_version","4.0") if evidence else "3.6", "metadata": record,
                        "algorithm_draft": read_json(folder / "algorithm_draft.json"),
                        "confirmed_report": read_json(folder / "confirmed_report.json"),
                        "edit_diff": read_json(folder / "edit_diff.json"),
                        **({"diagnostic_v40": evidence} if evidence else {}),
                    }, ensure_ascii=False))
                return ("\n".join(lines) + "\n").encode("utf-8"), "案例库数据集.jsonl"
            out = BytesIO()
            if fmt == "zip":
                if len(records) != 1:
                    raise ValueError("完整资产包一次请选择一个案例。")
                record = records[0]
                folder = self.files / record["case_id"]
                with ZipFile(out, "w", ZIP_DEFLATED) as zip_file:
                    zip_file.writestr("case_metadata.json", json.dumps(record, ensure_ascii=False, indent=2))
                    for file in sorted(folder.rglob("*")):
                        if file.is_file():
                            zip_file.write(file, file.relative_to(folder).as_posix())
                return out.getvalue(), f"案例资产_{record['case_id'][:10]}.zip"
            wb = openpyxl.Workbook()
            sheet = wb.active
            sheet.title = "故障案例库台账"
            sheet.append(list(EXPORT_FIELDS.values()))
            from workbench_report import MODES, REVIEW
            for record in records:
                record["input_mode"] = MODES.get(record["input_mode"], record["input_mode"])
                record["review_status"] = REVIEW.get(record["review_status"], record["review_status"])
                record["tags"] = "、".join(record["tags"])
                record["is_classic"] = "是" if record["is_classic"] else "否"
                sheet.append([record.get(key) for key in EXPORT_FIELDS])
                for cell in sheet[sheet.max_row]:
                    if cell.data_type == "f":
                        cell.data_type = "s"
            from kb_excel_io import _style_sheet
            _style_sheet(sheet, [24] * len(EXPORT_FIELDS))
            sheet.auto_filter.ref = sheet.dimensions
            wb.save(out)
            return out.getvalue(), "故障案例库台账.xlsx"
