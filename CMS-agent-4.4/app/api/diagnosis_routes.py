from typing import Annotated
import os

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from app import config
from app.schemas.models import EditableReportDraft, FinalizeRequest, InputConfig
from app.services.diagnosis_service import DEMO_NAMES, HOTFAN_DEMO_NAMES


def _uploads(trend, V, A, H, shaft_xy=None):
    return {key: value for key, value in {"shaft_xy":shaft_xy, "trend": trend, "V": V, "A": A, "H": H}.items() if value is not None}


Upload = Annotated[UploadFile | None, File()]


def diagnosis_router(service):
    router = APIRouter(prefix="/api/diagnosis")

    @router.get("/demo/{channel}")
    def demo(channel: str, scenario: str = "pump"):
        names = HOTFAN_DEMO_NAMES if scenario == "hotfan" else DEMO_NAMES
        filename = names.get(channel)
        if filename is None or not (config.DATA / "workbench_demo" / filename).exists():
            raise FileNotFoundError("演示文件不存在。")
        return FileResponse(config.DATA / "workbench_demo" / filename, filename=filename)

    @router.post("/precheck")
    def precheck(trend: Upload = None, V: Upload = None, A: Upload = None, H: Upload = None, shaft_xy: Upload = None):
        return service.precheck(_uploads(trend, V, A, H, shaft_xy))

    @router.post("/analyze")
    def analyze(params: Annotated[str, Form()], trend: Upload = None, V: Upload = None, A: Upload = None, H: Upload = None, shaft_xy: Upload = None):
        return service.analyze(_uploads(trend, V, A, H, shaft_xy), InputConfig.model_validate_json(params))

    @router.get("/sessions")
    def sessions():
        return service.recent()

    @router.get("/{session_id}")
    def session(session_id: str):
        return service.get(session_id)

    @router.put("/{session_id}/draft")
    def save(session_id: str, draft: EditableReportDraft, revision: Annotated[int, Query(ge=0)] = 0):
        return service.save(session_id, revision, draft)

    @router.post("/{session_id}/finalize")
    def finalize(session_id: str, request: FinalizeRequest):
        return service.finalize(session_id, request.revision, request.draft)

    @router.post("/{session_id}/open-output")
    def open_output(session_id: str, revision: Annotated[int, Query(ge=0)]):
        folder = service.output_folder(session_id, revision)
        if os.name == "nt":
            os.startfile(str(folder), "explore")
        else:
            raise HTTPException(400, "打开本地文件夹功能由 Windows 桌面提供。")
        return {"opened": True}

    @router.get("/{session_id}/files/{filename:path}")
    def files(session_id: str, filename: str, download: bool = False):
        path = service.get_file(session_id, filename)
        return FileResponse(path, filename=path.name if download or path.suffix == ".docx" else None)

    return router
