"""诊断会话、预检、版本化确认稿和报告生成。"""
from copy import deepcopy
from dataclasses import fields
from datetime import datetime
import math
from pathlib import Path
import re
import shutil
import tempfile
from threading import RLock
from uuid import uuid4

import numpy as np

from app import config
from app.schemas.models import EditableReportDraft
from app.services.kb_manager import PROFILES
from app.services.storage import read_json, timestamp, write_json
from engine_versions import PHYSICAL_EVIDENCE_ENGINES, POLICY_ENGINES
from diagnosis_report_visualizer import ConciseDiagnosisConclusion, build_concise_conclusion_report, render_diagnosis_summary_figure
from export_editable_word_report import export_editable_word_report, export_standalone_panel_charts
from fault_hypothesis_engine import run_flexible_diagnosis_pipeline
from format_timebase_audit_operator import audit_triaxial_bundle
from joint_evidence_engine import ReferenceLineMeta
from report_features_v40 import without_plot
from snapshot_sentinel_operator import load_cms_trend_excel
from workbench_report import MAINTENANCE, PANEL_TITLES

MAX_INPUT = 48 * 1024 * 1024
INPUTS = {"shaft_xy": (".csv",), "trend": (".xlsx", ".xls"), "V": (".csv",), "A": (".csv",), "H": (".csv",)}
DEMO_NAMES = {"trend": "演示_温振趋势.xlsx", **{axis: f"demo_26837Hz_{axis}.csv" for axis in "VAH"}}
HOTFAN_DEMO_NAMES = {"trend": "演示_热风机温振趋势.xlsx",
                     **{axis: f"demo_hotfan_26641Hz-{axis}.csv" for axis in "VAH"}}


class RevisionConflict(ValueError):
    pass


def json_ready(x):
    if isinstance(x, dict):
        return {key: json_ready(value) for key, value in x.items()}
    if isinstance(x, (list, tuple, np.ndarray)):
        return [json_ready(item) for item in x]
    if isinstance(x, np.generic):
        return json_ready(x.item())
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


def _lines(values):
    return list(dict.fromkeys(str(s).strip() for s in values if s and str(s).strip()))


def _context(result):
    tri = result.get("triaxial_bundle_audit", {})
    trend = result.get("snapshot_sentinel", {})
    alignment = result.get("waveform_snapshot_alignment", {})
    wave_summary = "、".join(
        f"{axis} 轴 {detail['recommended_fs_hz']:g} Hz / {detail['n_samples']} 点"
        for axis, detail in tri.get("axis_audits", {}).items()
    )
    return "。".join(_lines([trend.get("summary_text"), wave_summary,
                           alignment.get("alignment_note") or alignment.get("reason")]))


def make_draft(conclusion, result, paths):
    from workbench_report import chart_title, reviewed_maintenance
    plan = conclusion.maintenance_plan
    trend = result.get("snapshot_sentinel", {})
    bearing_axes = result.get("bearing_screening_by_axis", {})
    if bearing_axes:
        bearing = " ".join(
            f"{axis} 轴：{row.get('status', '')}。{row.get('evidence_summary', '')}"
            for axis, row in bearing_axes.items()
        )
    else:
        bearing = "无波形，盲轴承筛查未测。" if not result.get("triaxial_bundle_audit") else "本次关闭 Layer2 盲轴承筛查。"
    candidates = []
    for row in conclusion.ranked_possibilities:
        candidates.append({key: row.get(key) for key in (
            "hypothesis_id", "hypothesis_name_zh", "tier", "mechanism_support_level", "measured_evidence", "mechanism_record",
        )})
    risk = result["joint_trend_spectrum_evidence"]["risk_assessment"]
    headline = risk["risk_statement"]
    v40 = result.get("diagnostic_v40", {})
    if result.get("engine_version") in PHYSICAL_EVIDENCE_ENGINES and v40.get("competing_pairs"):
        caption = v40.get("visual_evidence_bundle", {}).get("chart_3", {}).get("reading", "")
        headline = " ".join(filter(None, (headline, caption)))
    elif v40.get("competing_pairs"):
        headline += "。高频包络显示同窗周期性，轴承外圈／电蚀与 4 极电机 2fL 需现场竞争鉴别。"
    if result["input_mode"] == "TREND_ONLY":
        headline = trend.get("quadrant_label_zh", "") + "。"
    elif result.get("degraded_capabilities"):
        headline += "。结论适用于本次实际数据覆盖范围。"
    if result.get("operating_decision"):
        from operating_decision import decision_line
        headline = decision_line(result["operating_decision"]) + "\n" + headline
    if result.get("engine_version")=="4.4":
        headline=result["operating_decision"]["action"]+" "+risk["risk_statement"]+" "+" ".join(result["observations"])
        bearing=result["observations"][0]
    structured = [item.get("item_text") or item.get("description") or item.get("text") or item.get("label")
                  for item in conclusion.supplement_checklist]
    structured = _lines([*structured, *trend.get("next_checks", [])])
    raw_draft = {
        "report_mode": "executive" if result.get("engine_version") in POLICY_ENGINES else "full_audit",
        "asset_id": conclusion.asset_id if conclusion.asset_id != "UNKNOWN" else "",
        "equipment_name": conclusion.equipment_name,
        "point_name": conclusion.point_name,
        "capture_context_summary": _context(result),
        "headline_conclusion": headline,
        "bearing_screening_verdict": bearing,
        "charts": {key: {"included": True, "title": chart_title(result, key), "note": ""} for key in paths},
        "candidates": candidates,
        "maintenance": {
            "online": _lines(plan.get("consolidated_online_checks", []) + (trend.get("next_checks", []) if not result.get("triaxial_bundle_audit") else [])),
            "shutdown": _lines(plan.get("consolidated_scheduled_actions", [])),
            "spares": _lines(plan.get("consolidated_spare_parts_and_tools", [])),
            "redlines": _lines(plan.get("anti_over_maintenance_redlines", [])),
            "retest": _lines(plan.get("consolidated_retest", [])),
        },
        "supplement_checklist": structured,
    }
    if result.get("engine_version") in PHYSICAL_EVIDENCE_ENGINES:
        raw_draft["maintenance"] = reviewed_maintenance(raw_draft["maintenance"])
    return EditableReportDraft.model_validate(raw_draft).model_dump()


def apply_draft(base, draft, confirmed_at):
    valid_fields = {field.name for field in fields(ConciseDiagnosisConclusion)}
    conclusion = ConciseDiagnosisConclusion(**{key: value for key, value in deepcopy(base).items() if key in valid_fields})
    for key in ("asset_id", "equipment_name", "point_name", "capture_context_summary",
                "headline_conclusion", "bearing_screening_verdict"):
        setattr(conclusion, key, draft[key])
    conclusion.ranked_possibilities = draft["candidates"]
    conclusion.supplement_checklist = [{"description": s} for s in draft["supplement_checklist"] if s]
    conclusion.edited_maintenance = {key: _lines(draft["maintenance"].get(key, [])) for key in MAINTENANCE}
    conclusion.review = {**draft["review"], "confirmed_at": confirmed_at}
    return conclusion


class DiagnosisService:
    def __init__(self, kb, sessions=None):
        self.kb = kb
        self.sessions = Path(sessions or config.SESSIONS)
        self.sessions.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()

    @staticmethod
    def _copy_uploads(uploads, folder):
        folder.mkdir(parents=True, exist_ok=True)
        originals = {}
        for key, upload in uploads.items():
            name = Path((upload.filename or "").replace("\\", "/")).name
            extension = Path(name).suffix.lower()
            if extension not in INPUTS[key]:
                raise ValueError(f"{key} 通道须上传 {' / '.join(INPUTS[key])} 文件。")
            safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(". ")[:120]
            if not safe_name.lower().endswith(extension):
                safe_name += extension
            destination = folder / f"{key}_{safe_name}"
            count = 0
            with destination.open("wb") as target:
                for chunk in iter(lambda: upload.file.read(1024 * 1024), b""):
                    count += len(chunk)
                    if count > MAX_INPUT:
                        raise ValueError(f"{key} 通道文件须小于 48 MB。")
                    target.write(chunk)
            if not count:
                raise ValueError(f"{key} 通道文件为空。")
            originals[key] = {"filename": destination.name, "name": name, "bytes": count}
        if not originals:
            raise ValueError("请至少上传一个温振或波形文件。")
        return originals

    @staticmethod
    def _inputs(folder, originals):
        return {key: folder / entry["filename"] for key, entry in originals.items()}

    @staticmethod
    def _trend(path):
        points, metadata = load_cms_trend_excel(path)
        fields_to_check = ("vel_v", "vel_a", "vel_h", "hf_acc_v", "hf_acc_a", "hf_acc_h", "temp_c")
        if not points or not any(
            x is not None and math.isfinite(x) for s in points
            for field in fields_to_check if (x := getattr(s, field)) is not None
        ):
            raise ValueError("温振趋势无可用记录，请检查采集时间、单位及温振列。")
        from dataclasses import replace
        for index, point in enumerate(points):
            parsed = datetime.fromisoformat(point.timestamp.replace("Z", "+00:00").replace("/", "-"))
            if parsed.tzinfo is None:
                points[index] = replace(point, timestamp=parsed.isoformat(sep=" ") + "+08:00")
        points.sort(key=lambda p: datetime.fromisoformat(p.timestamp.replace("Z", "+00:00")).timestamp())
        return points, metadata

    def precheck(self, uploads):
        with tempfile.TemporaryDirectory(prefix="precheck-", dir=self.sessions) as folder_name:
            folder = Path(folder_name)
            originals = self._copy_uploads(uploads, folder)
            paths = self._inputs(folder, originals)
            response = {"channels": originals, "issues": [], "duplicate_channels_detected": False, "blocked": False}
            if "shaft_xy" in paths:
                from evidence_v41 import proximity_orbit
                xy = proximity_orbit(paths.pop("shaft_xy"))
                originals["shaft_xy"].update(samples=xy["samples"],unit="μm")
            if "trend" in paths:
                points, metadata = self._trend(paths.pop("trend"))
                originals["trend"].update(samples=len(points), start=points[0].timestamp, end=points[-1].timestamp,
                                          asset_id=metadata.get("asset_id"), point_name=metadata.get("point_name"))
            if paths:
                audit, waves = audit_triaxial_bundle(paths, acceleration_si=True)
                response.update(issues=audit.issues, duplicate_channels_detected=audit.duplicate_channels_detected,
                                duplicate_pairs=audit.duplicate_pairs,
                                blocked=any(a.status == "BLOCK_INVALID" for a in audit.axis_audits.values()))
                for axis, aud in audit.axis_audits.items():
                    indices = np.linspace(0, len(waves[axis]) - 1, num=min(80, len(waves[axis])), dtype=int)
                    preview_unit = "m/s²（由 g 换算）" if aud.inferred_unit == "g" else aud.inferred_unit
                    originals[axis].update(samples=aud.n_samples, sample_rate=aud.recommended_fs_hz,
                                           unit=preview_unit, status=aud.status,
                                           preview=waves[axis][indices].tolist())
            return json_ready(response)

    def analyze(self, uploads, params):
        identifier = uuid4().hex
        folder = self.sessions / identifier
        folder.mkdir()
        raw = folder / "raw_inputs"
        try:
            originals = self._copy_uploads(uploads, raw)
            paths = self._inputs(raw, originals)
            xy_path = paths.pop("shaft_xy",None)
            trend_path = paths.pop("trend", None)
            snapshots, trend_meta = self._trend(trend_path) if trend_path is not None else (None, {})
            asset_id = params.asset_id or trend_meta.get("asset_id", "")
            point_name = params.point_name or trend_meta.get("point_name") or "监测测点"
            shaft = {"measured_shaft": params.rpm / 60} if params.rpm else None
            wave_ts = params.waveform_timestamp
            if wave_ts:
                parsed = datetime.fromisoformat(wave_ts.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    wave_ts = parsed.isoformat() + "+08:00"
            ref = ReferenceLineMeta(value_mm_s=params.reference_value)
            if params.reference_source:
                ref.source = params.reference_source
            if params.reference_machine:
                ref.applicable_machine = params.reference_machine
            if params.reference_condition:
                ref.measurement_condition = params.reference_condition
            if params.site_calibrated and not params.reference_source:
                raise ValueError("标记为现场参考线时须填写来源。")
            ref.is_site_calibrated = params.site_calibrated
            metadata = {
                "asset_id": asset_id, "point_name": point_name,
                "measured_rpm": params.rpm, "rated_rpm": params.rated_rpm,
                "blade_count": params.blades, "bearing_model": params.bearing_model,
            }
            metadata.update(params.model_dump(include={
                "stop_mode", "stop_source", "stop_axis", "stop_limit",
                "trend_contract", "axes_synchronous", "component_role", "motor_drive", "motor_poles", "vfd_output_hz", "bearing_type",
                "bearing_bpfo_order", "bearing_elements", "rolling_diameter_mm", "pitch_diameter_mm",
                "bearing_contact_angle_deg", "gear_teeth", "slot_count", "mains_hz", "mains_freq_hz", "drive_type", "observed_trend_axis",
                "observed_trough_mm_s", "observed_peak_mm_s",
                "chain_rpm", "chain_teeth", "chain_links", "chain_grinding", "recip_baseline_confirmed",
            }))
            if xy_path:
                if not paths or params.engine_version == "3.6":
                    raise ValueError("正交位移作为新版波形诊断的附加通道，请同时选择至少一轴加速度波形。")
                metadata["shaft_xy_file"]=str(xy_path)
            if params.observed_trough_mm_s is not None or params.observed_peak_mm_s is not None:
                if not params.observed_trend_axis or not (params.observed_trough_mm_s and params.observed_peak_mm_s
                                                          and params.observed_peak_mm_s > params.observed_trough_mm_s):
                    raise ValueError("录入历史峰谷时须指定轴向，并且峰值大于谷值。")
            if params.rolling_diameter_mm and params.pitch_diameter_mm and params.rolling_diameter_mm >= params.pitch_diameter_mm:
                raise ValueError("滚动体直径须小于节圆直径。")
            with self.lock:
                with self.kb.lock:
                    profile = self.kb.rows(self.kb._state(), PROFILES).get(params.template_id)
                    if not profile:
                        raise ValueError("所选设备模板已变更，请更新设备选择。")
                    result = run_flexible_diagnosis_pipeline(
                        paths, params.template_id, snapshot_source=snapshots, known_shaft_freqs=shaft,
                        include_layer2_bearing_screen=params.include_layer2,
                        kb_dir=self.kb.data / "fault_hypothesis_kb", waveform_timestamp=wave_ts,
                        asset_metadata=metadata, point_name=point_name, reference_line=ref,
                        engine_version=params.engine_version,
                    )
                    conclusion = build_concise_conclusion_report(
                        result, asset_id=asset_id, equipment_display_name=params.equipment_name or profile["normalized_type"],
                        point_name=point_name, maint_kb_dir=self.kb.data / "maintenance_kb",
                    )
                trend_id = trend_meta.get("asset_id")
                if params.asset_id and trend_id not in ("UNKNOWN", None, "", params.asset_id):
                    if params.stop_mode != "unknown":
                        raise ValueError("设备编码与趋势文件标识不符，请核对后再应用本机停机依据。")
                    result["degraded_capabilities"].append(f"趋势文件标识 {trend_id} 与所选设备 {params.asset_id} 不一致，请复核数据归属。")
                panels = export_standalone_panel_charts(result, paths, snapshots, folder / "panels", conclusion)
                draft = make_draft(conclusion, result, panels)
            state = json_ready({
                "revision": 0, "metadata": {
                    "template_id": params.template_id, "input_mode": result["input_mode"],
                    "engine_version": result.get("engine_version", "3.6"),
                    "severity": (result["operating_decision"]["severity"] if params.engine_version=="4.4"
                                 else conclusion.unified_diagnosis.get("severity_short")),
                },
                "inputs": originals, "params": params.model_dump(), "pipeline": result,
                "base_conclusion": conclusion.to_dict(), "draft": draft, "panels": list(panels),
                "created_at": timestamp(),
            })
            write_json(folder / "algorithm_draft.json", state["draft"])
            if result.get("diagnostic_v40"):
                evidence = without_plot(state["pipeline"]["diagnostic_v40"])
                evidence.update(operating_decision=result["operating_decision"], chart_review=result.get("chart_review", {}))
                write_json(folder / "evidence_v40.json", json_ready(evidence))
            write_json(folder / "session.json", state)
            return self._response(identifier, state)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def _folder(self, identifier):
        if not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise FileNotFoundError("诊断会话编号无效。")
        folder = self.sessions / identifier
        if not (folder / "session.json").exists():
            raise FileNotFoundError("诊断会话不存在。")
        return folder

    @staticmethod
    def _response(identifier, state):
        result = state["pipeline"]
        prefix = f"/api/diagnosis/{identifier}/files"
        from engine_versions import migrate_version
        version=migrate_version({**result,"legacy_entry":state.get("legacy_entry") or result.get("legacy_entry")})
        return {**version, "session_id": identifier, "revision": state["revision"], "draft": state["draft"],
                "input_mode": result["input_mode"], "available_channels": result["available_channels"],
                "degraded_capabilities": result["degraded_capabilities"],
                "operating_decision": result.get("operating_decision"),
                "chart_review": result.get("chart_review", {}),
                "panels": {key: f"{prefix}/panels/{key}.png" for key in state["panels"]},
                "severity": state["metadata"]["severity"], "engine_version": version["effective_engine"],
                "diagnostic_v40": without_plot(result["diagnostic_v40"]) if result.get("diagnostic_v40") else None,
                "decisive_test_cards": state["base_conclusion"].get("maintenance_plan", {}).get("decisive_test_cards", []),
                "evidence_json": f"{prefix}/evidence_v40.json" if result.get("diagnostic_v40") else None}

    def recent(self):
        with self.lock:
            sessions = []
            for folder in self.sessions.iterdir():
                if not re.fullmatch(r"[a-f0-9]{32}", folder.name) or not (folder / "session.json").exists():
                    continue
                try:
                    state = read_json(folder / "session.json")
                except (OSError, ValueError):
                    continue
                sessions.append({"session_id": folder.name, "created_at": state["created_at"],
                                 "equipment_name": state["draft"]["equipment_name"],
                                 "input_mode": state["metadata"]["input_mode"]})
            return sorted(sessions, key=lambda row: row["created_at"], reverse=True)[:30]

    def get(self, identifier):
        with self.lock:
            folder = self._folder(identifier)
            state = read_json(folder / "session.json")
            response = self._response(identifier, state)
            final = folder / "final" / str(state["revision"])
            if (final / "outputs.json").exists():
                response["final"] = {**read_json(final / "outputs.json"), "output_path": str(final)}
            return response

    def _edit(self, state, revision, draft):
        if revision != state["revision"]:
            raise RevisionConflict("草稿已在另一个窗口更新，请重新打开会话。")
        if draft is None:
            return False
        proposed = draft.model_dump()
        if state["pipeline"].get("engine_version") in PHYSICAL_EVIDENCE_ENGINES:
            from workbench_report import reviewed_maintenance
            original = state["base_conclusion"].get("maintenance_plan", {}).get("consolidated_scheduled_actions", ())
            proposed["maintenance"] = reviewed_maintenance(proposed["maintenance"], original_shutdown=original)
        if set(proposed["charts"]) != set(state["panels"]):
            raise ValueError("子图清单与已生成的预览不一致。")
        if state.get("params", {}).get("stop_mode", "unknown") != "unknown" and any(
                proposed[key] != state["draft"][key] for key in ("asset_id", "point_name")):
            raise ValueError("停机依据已绑定本次设备和测点，更换对象请重新分析。")
        if proposed == state["draft"]:
            return False
        state["draft"] = proposed
        state["revision"] += 1
        return True

    def save(self, identifier, revision, draft):
        with self.lock:
            folder = self._folder(identifier)
            state = read_json(folder / "session.json")
            if self._edit(state, revision, draft):
                write_json(folder / "session.json", state)
            return self._response(identifier, state)

    def finalize(self, identifier, revision, draft=None):
        with self.lock:
            folder = self._folder(identifier)
            state = read_json(folder / "session.json")
            changed = self._edit(state, revision, draft)
            if not state["draft"]["review"]["reviewer"]:
                raise ValueError("请先填写复核人。")
            rev = state["revision"]
            final = folder / "final" / str(rev)
            while (final / "outputs.json").exists():
                previous = read_json(final / "outputs.json")
                if previous["draft"] == state["draft"]:
                    if changed:
                        write_json(folder / "session.json", state)
                    return {**previous, "output_path": str(final)}
                # Recover if a previous render succeeded but its session pointer was not committed.
                rev += 1
                state["revision"] = rev
                changed = True
                final = folder / "final" / str(rev)
            final.parent.mkdir(exist_ok=True)
            temporary = Path(tempfile.mkdtemp(prefix=".r-", dir=final.parent))
            try:
                now = timestamp()
                conclusion = apply_draft(state["base_conclusion"], state["draft"], now)
                panel_folder = temporary / "panels"
                shutil.copytree(folder / "panels", panel_folder)
                panel_paths = {key: panel_folder / (key + ".png") for key in state["panels"]}
                options = state["draft"]["charts"]
                pipeline = state["pipeline"]
                mode = state["draft"].get("report_mode")
                png = render_diagnosis_summary_figure(pipeline, {}, output_path=temporary / "diagnosis_summary.png",
                    prebuilt_conclusion=conclusion, chart_options=options, panel_paths=panel_paths, report_mode=mode)
                images = [png.name, *[Path(path).name for path in conclusion.continuation_chart_paths]]
                word = export_editable_word_report(pipeline, {}, temporary / "diagnosis_report.docx",
                    prebuilt_conclusion=conclusion, chart_options=options, panel_paths=panel_paths, report_mode=mode)
                prefix = f"/api/diagnosis/{identifier}/files/final/{rev}"
                response = {"session_id": identifier, "revision": rev, "confirmed_at": now,
                            "output_path": str(final), "images": [f"{prefix}/{name}" for name in images],
                            "word": f"{prefix}/{word.name}", "draft": state["draft"]}
                if (folder / "evidence_v40.json").exists():
                    shutil.copy2(folder / "evidence_v40.json", temporary / "evidence_v40.json")
                    response["evidence_json"] = f"{prefix}/evidence_v40.json"
                write_json(temporary / "confirmed_report.json", state["draft"])
                write_json(temporary / "outputs.json", response)
                temporary.replace(final)
                if changed:
                    write_json(folder / "session.json", state)
                return response
            finally:
                shutil.rmtree(temporary, ignore_errors=True)

    def archive_source(self, identifier, revision):
        folder = self._folder(identifier)
        final = folder / "final" / str(revision)
        if not (final / "outputs.json").is_file():
            raise ValueError("请先确认并生成正式报告。")
        state = read_json(folder / "session.json")
        return {
            "session_id": identifier, "revision": revision, "output": final,
            "algorithm_draft": read_json(folder / "algorithm_draft.json"),
            "confirmed_report": read_json(final / "confirmed_report.json"),
            "confirmed_at": read_json(final / "outputs.json")["confirmed_at"],
            "raw_inputs": folder / "raw_inputs", "metadata": state["metadata"],
        }

    def get_file(self, identifier, name):
        folder = self._folder(identifier).resolve()
        target = (folder / name).resolve()
        if not target.is_relative_to(folder) or not target.is_file() or (target.suffix not in {".png", ".docx"} and target.name != "evidence_v40.json"):
            raise FileNotFoundError("输出文件不存在。")
        return target

    def output_folder(self, identifier, revision):
        return self.archive_source(identifier, revision)["output"]
