"""用于干净 Windows 便携机的离线运行自检。"""
from pathlib import Path
import shutil
import socket
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from starlette.datastructures import UploadFile

from app import config
from app.schemas.models import EditableReportDraft, InputConfig
from app.services.case_repository import CaseRepository
from app.services.diagnosis_service import DEMO_NAMES, HOTFAN_DEMO_NAMES, DiagnosisService
from app.services.kb_manager import KBManager
from app.services.storage import timestamp, write_json
from engine_versions import CURRENT_ENGINE
from extensions.plugin_manager import PluginManager
from font_theme import configure_cms_report_theme


def run():
    report = {"timestamp": timestamp(), "version": CURRENT_ENGINE, "checks": []}
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
        report["checks"].append({"name": "本机回环端口", "passed": True})
        font = configure_cms_report_theme()
        report["font"] = font.to_dict()
        if font.resolved_regular_family in ("", "DejaVu Sans"):
            raise RuntimeError("未解析到中文绘图字体。")
        report["checks"].append({"name": "中文绘图字体", "passed": True, "actual": font.resolved_regular_family})
        catalog = PluginManager(config.SOURCE_PATH / "extensions").catalog()
        if not any(row["manifest"]["plugin_id"] == "wind_2ts_main_bearing" and len(row["presets"]) >= 2 for row in catalog):
            raise RuntimeError("未发现风电 2TS 扩展包与设备预设。")
        report["checks"].append({"name": "外挂设备扩展包发现", "passed": True})
        with TemporaryDirectory(prefix="cms-workbench-self-test-") as path:
            temp = Path(path)
            data = temp / "data"
            for name in ("fault_hypothesis_kb", "maintenance_kb"):
                shutil.copytree(config.DATA / name, data / name)
            manager = KBManager(data)
            service = DiagnosisService(manager, temp / "sessions")
            cases = CaseRepository(data / "case_assets")
            for kind in ("equipment", "fault", "maintenance"):
                exported = manager.excel(kind)
                result = manager.import_excel(kind, exported, True)
                if result["errors"]:
                    raise RuntimeError(f"{kind} 工作簿预校验失败。")
            report["checks"].append({"name": "三大知识库 Excel 导出与预校验", "passed": True})
            for channels, mode, scenario in [
                (["trend", "V", "A", "H"], "FULL_TRIAXIAL", "pump"),
                (["trend", "A"], "PARTIAL_WAVEFORM", "pump"),
                (["V"], "WAVEFORM_ONLY", "pump"),
                (["trend"], "TREND_ONLY", "pump"),
                (["trend", "V", "A", "H"], "FULL_TRIAXIAL", "hotfan"),
            ]:
                uploads = {}
                fan = scenario == "hotfan"
                sources = HOTFAN_DEMO_NAMES if fan else DEMO_NAMES
                try:
                    for key in channels:
                        name = sources[key]
                        uploads[key] = UploadFile((config.DATA / "workbench_demo" / name).open("rb"), filename=name)
                    result = service.analyze(uploads, InputConfig(
                        template_id=72 if fan else 1, asset_id="DEMO-FAN-01" if fan else "DEMO-PUMP-01",
                        equipment_name="合成验收热风机" if fan else "合成验收水泵", point_name="电机负载端",
                        axes_synchronous=fan, motor_drive="vfd" if fan else "unknown",
                        observed_trend_axis="A" if fan else None,
                        waveform_timestamp="2026-11-27T09:00:00" if fan else "2026-11-27T15:49:28",
                    ))
                finally:
                    for upload in uploads.values():
                        upload.file.close()
                if result["input_mode"] != mode:
                    raise RuntimeError(f"{mode} 输入模式识别失败。")
                if fan:
                    diagnostic = result["diagnostic_v40"]
                    if not diagnostic or not diagnostic["competing_pairs"] or not diagnostic["blind_bearing"]["track_b"]:
                        raise RuntimeError("热风机演示未形成预期的双轨与竞争机理证据。")
                    if not {"panel_D_stationarity", "panel_E_envelope", "panel_F_orbit", "panel_G_modulation"} <= result["panels"].keys():
                        raise RuntimeError("热风机演示缺少所需工程图表。")
                result["draft"]["headline_conclusion"] = "离线启动自检定稿"
                result["draft"]["review"]["reviewer"] = "程序自检"
                result["draft"]["maintenance"]["online"] = ["核对运行时复核条目的设备台账记录。"]
                option = next(iter(result["draft"]["charts"].values()))
                option["note"] = "运行时图表批注"
                identifier = result["session_id"]
                final = service.finalize(identifier, 0, EditableReportDraft.model_validate(result["draft"]))
                folder = Path(final["output_path"])
                with ZipFile(folder / "diagnosis_report.docx") as archive:
                    doc = archive.read("word/document.xml").decode("utf-8")
                    if not all(text in doc for text in ("离线启动自检定稿", "运行时复核条目", "运行时图表批注")):
                        raise RuntimeError(f"{mode} Word 内容校验失败。")
                if not (folder / "diagnosis_summary.png").is_file():
                    raise RuntimeError(f"{mode} 大图导出失败。")
                case = cases.archive(service.archive_source(identifier, final["revision"]), mode, "程序自检")
                if not CaseRepository(data / "case_assets").detail(case["case_id"])["edit_diff"]:
                    raise RuntimeError("案例数据库持久化或差异记录校验失败。")
                report["checks"].append({"name": f"热风机 V{CURRENT_ENGINE} 演示" if fan else mode,
                                         "passed": True, "summary_pages": len(final["images"])})
        report["passed"] = True
    except Exception as exc:
        report["passed"] = False
        report["error"] = str(exc)
    write_json(config.REPORTS / "运行自检结果.json", report)
    return 0 if report["passed"] else 1
