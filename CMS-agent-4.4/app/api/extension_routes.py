"""Local equipment extension catalog, validation, diagnosis and artifacts."""

from functools import partial
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.services.diagnosis_service import json_ready
from app.services.extension_diagnosis import run_native_comparison
from app.services.extension_inputs import json_object, number, numeric_series, scada_values, uploaded_record, waveform_record
from app.services.storage import read_json, write_json
from app.services.web_files import MIME
from extensions.protocol import DiagnosisContext, ExecutionMode
from font_theme import configure_cms_report_theme
from reporting.extension_word import export_extension_word
from reporting.report_features_v40 import render_v40_panels
from reporting.workbench_report import chart_title


async def run_payload(request: Request):
    if "application/json" in request.headers.get("content-type", ""):
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("诊断请求须为 JSON 对象。")
        return body
    async with request.form(max_files=2, max_fields=12) as form:
        wave = form.get("waveform")
        if not isinstance(wave, UploadFile):
            raise ValueError("请选择多通道波形文件。")
        payload = await run_in_threadpool(uploaded_record, wave)
        if form.get("fs_hz"):
            payload["fs_override"] = form["fs_hz"]
        for field in ("mode", "preset_id", "equipment_id", "mean_rpm"):
            if form.get(field):
                payload[field] = form[field]
        for field in ("profile_override", "scada"):
            if form.get(field):
                payload[field] = json_object(form[field], field)
        scada = form.get("scada_file")
        if isinstance(scada, UploadFile) and scada.filename:
            data = await scada.read(2_000_001)
            if len(data) > 2_000_000 or Path(scada.filename).suffix.casefold() != ".json":
                raise ValueError("SCADA 文件须为不超过 2 MB 的 JSON 文件。")
            data = json_object(data.decode("utf-8-sig"), "SCADA")
            explicit = payload.get("scada") or {}
            values = data.get("scada", data)
            if not isinstance(values, dict) or not isinstance(explicit, dict):
                raise ValueError("SCADA 须为数值字段组成的 JSON 对象。")
            payload["scada"] = {**values, **explicit}
            if "scada" in data and "historical_samples" in data:
                payload["historical_samples"] = data["historical_samples"]
        if form.get("native_points"):
            payload["native_points"] = json.loads(form["native_points"])
        return payload


def _profile(manager, plugin, data):
    overrides = data.get("profile_override", {})
    if not isinstance(overrides, dict):
        raise ValueError("profile_override 须为 JSON 对象。")
    profile=manager.profile(plugin, data.get("preset_id"), overrides)
    if hasattr(plugin,"trial_preset"):
        trial=plugin.trial_preset()["profile_id"]
        if (data.get("preset_id")==trial)!=(profile.get("plugin_version")=="1.1.0"):
            raise ValueError("插件版本与预设冲突")
        if data.get("batch_header") and data.get("preset_id")!=trial:
            raise ValueError("长窗须选择 799LF 试验预设")
    return profile


def _context(payload, profile):
    try:
        mode = ExecutionMode(payload.get("mode", ExecutionMode.EXTENSION_ONLY))
    except ValueError as exc:
        raise ValueError("算法模式无效。") from exc
    signals, fs = waveform_record(payload, payload.get("fs_override"))
    if payload.get("batch_header"):
        header=payload["batch_header"]
        ref=payload.get("shaft_reference") or profile.get("shaft_reference") or {}
        if header["clock"]!=ref.get("clock") or header["calibration_id"]!=profile.get("calibration_version"):
            raise ValueError("长窗与配置时钟或校准版本冲突")
    histories = payload.get("historical_samples", [])
    if not isinstance(histories, list) or len(histories) > 5000 or any(not isinstance(row, dict) for row in histories):
        raise ValueError("历史工况须为最多 5000 条记录组成的 JSON 数组。")
    return DiagnosisContext(
        equipment_id=str(payload.get("equipment_id") or profile.get("profile_id") or "未填写")[:120],
        fs_hz=fs, signals=signals,
        rpm_series=numeric_series(payload["rpm_series"], "转速序列") if payload.get("rpm_series") is not None else None,
        mean_rpm=number(payload.get("mean_rpm"), "平均转速", positive=True),
        tacho_pulse_indices=numeric_series(payload["tacho_pulse_indices"], "键相脉冲索引")
        if payload.get("tacho_pulse_indices") is not None else None,
        scada=scada_values(payload.get("scada", {})), historical_samples=[scada_values(row) for row in histories],
        profile_override=profile, mode=mode, shaft_reference=payload.get("shaft_reference"),
    )


def extension_router(manager, diagnosis_service):
    router = APIRouter(prefix="/api/extensions")
    root = diagnosis_service.sessions.parent / "extension_runs"

    @router.get("")
    def catalog(trial: bool=False):
        items=manager.catalog()
        if trial:
            for item in items:
                plugin=manager.get(item["manifest"]["plugin_id"])
                if hasattr(plugin,"trial_preset"):
                    item["presets"].append(plugin.trial_preset())
        return items

    @router.get("/{plugin_id}/presets")
    def presets(plugin_id: str, trial: bool=False):
        plugin=manager.get(plugin_id)
        return plugin.list_presets()+([plugin.trial_preset()] if trial and hasattr(plugin,"trial_preset") else [])

    @router.post("/{plugin_id}/preview")
    def preview(plugin_id: str, payload: dict):
        plugin = manager.get(plugin_id)
        return json_ready(plugin.preview_profile(_profile(manager, plugin, payload)))

    @router.post("/{plugin_id}/validate")
    def validate(plugin_id: str, payload: dict = Depends(run_payload)):
        plugin = manager.get(plugin_id)
        ctx = _context(payload, _profile(manager, plugin, payload))
        return json_ready(plugin.validate_inputs(ctx))

    @router.post("/{plugin_id}/diagnose")
    def diagnose(plugin_id: str, payload: dict = Depends(run_payload)):
        plugin = manager.get(plugin_id)
        profile = _profile(manager, plugin, payload)
        ctx = _context(payload, profile)
        available = plugin.manifest.get("execution_modes", [])
        if available and ctx.mode.value not in {row["mode"] for row in available}:
            raise ValueError("此扩展包未声明该算法模式。")
        root.mkdir(parents=True, exist_ok=True)
        run_id = uuid4().hex
        url = f"/api/extensions/{plugin_id}/runs/{run_id}"
        with TemporaryDirectory(prefix=".staging-", dir=root) as staging:
            # Keep completed assets isolated from in-flight runs.
            workspace = Path(staging) / "result"
            workspace.mkdir()
            chart_labels = dict(plugin.manifest.get("chart_labels", {}))
            native_charts = {}

            def render_native(analysis):
                directory = workspace / "native"
                directory.mkdir()
                selected = {"panel_H_orders", "panel_G_modulation", "panel_E_envelope"}
                with diagnosis_service.lock:
                    configure_cms_report_theme()
                    panels = render_v40_panels(analysis["diagnostic_v40"], directory,
                                               lambda key: key in selected, pipeline=analysis)
                for key in ("panel_H_orders", "panel_G_modulation", "panel_E_envelope"):
                    if key in panels:
                        chart_labels[key] = chart_title(analysis, key)
                        native_charts[key] = panels[key]

            native = partial(run_native_comparison, profile=profile, manifest=plugin.manifest,
                             native_points=payload.get("native_points"),
                             kb_dir=diagnosis_service.kb.data / "fault_hypothesis_kb",
                             render_native=render_native if ctx.mode == ExecutionMode.NATIVE_FALLBACK else None)
            result = manager.diagnose(plugin, ctx, native)
            with diagnosis_service.lock:
                produced = plugin.render_charts(result, str(workspace)) if result.visual_evidence else {}
            charts = {}
            for key, path in {**produced, **native_charts}.items():
                image = (workspace / path).resolve()
                if (not re.fullmatch(r"[a-zA-Z0-9_-]+", key) or not image.is_relative_to(workspace.resolve())
                        or not image.is_file() or image.suffix.casefold() != ".png"):
                    raise ValueError("扩展包的图表输出须为运行目录中的 PNG 文件。")
                charts[key] = image.relative_to(workspace.resolve()).as_posix()
            export_extension_word(result, ctx.equipment_id, {**plugin.manifest, "chart_labels": chart_labels}, profile,
                                  {key: workspace / name for key, name in charts.items()}, workspace / "report.docx")
            from app.services.run_evidence import archive
            archive(workspace,result,ctx,profile,payload)
            write_json(workspace / "metadata.json", {"plugin_id": plugin_id, "charts": charts})
            workspace.rename(root / run_id)
        return json_ready({**result.to_dict(), "run_id": run_id, "equipment_id": ctx.equipment_id,
                           "chart_urls": {key: f"{url}/charts/{key}" for key in charts},
                           "chart_labels": {key: chart_labels.get(key, key) for key in charts}, "word_url": f"{url}/word"})

    def run_folder(plugin_id, run_id):
        if not re.fullmatch(r"[0-9a-f]{32}", run_id):
            raise FileNotFoundError("诊断结果不存在。")
        folder = root / run_id
        metadata = read_json(folder / "metadata.json")
        if metadata["plugin_id"] != plugin_id:
            raise FileNotFoundError("诊断结果不存在。")
        return folder, metadata

    @router.get("/{plugin_id}/runs/{run_id}/charts/{key}")
    def chart(plugin_id: str, run_id: str, key: str):
        folder, metadata = run_folder(plugin_id, run_id)
        if key not in metadata["charts"]:
            raise FileNotFoundError("诊断图表不存在。")
        return FileResponse(folder / metadata["charts"][key], media_type=MIME["png"])

    @router.get("/{plugin_id}/runs/{run_id}/records/{name}")
    def records(plugin_id: str,run_id: str,name: str):
        folder,_=run_folder(plugin_id,run_id)
        if name not in ("result","resolved_profile","input_manifest","evidence","environment") or not (folder/(name+".json")).is_file():
            raise FileNotFoundError("记录不存在")
        return FileResponse(folder/(name+".json"),media_type="application/json",filename=name+".json")

    @router.get("/{plugin_id}/runs/{run_id}/word")
    def word(plugin_id: str, run_id: str):
        folder, _ = run_folder(plugin_id, run_id)
        return FileResponse(folder / "report.docx", media_type=MIME["docx"],
                            filename=f"CMS-agent_{plugin_id}_{run_id[:8]}.docx")

    return router
