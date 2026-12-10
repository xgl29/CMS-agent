from typing import Annotated, Literal

from fastapi import APIRouter, Body, File, Query, UploadFile

from app.services.kb_manager import KB_NAMES
from app.services.web_files import download_bytes

Kind = Literal["equipment", "fault", "maintenance"]


def kb_router(manager):
    router = APIRouter(prefix="/api/kb")

    @router.get("/equipment/choices")
    def choices(q: str = ""):
        return manager.choices(q)

    @router.post("/equipment/initialize")
    def initialize(dry_run: bool = True):
        return manager.initialize_equipment(dry_run)

    @router.get("/{kb_type}/list")
    def records(kb_type: Kind, sub_type: str = "", q: str = "", family: str = "",
                page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1, le=500)] = 25):
        return manager.list(kb_type, sub_type, q, family, page, size)

    @router.post("/{kb_type}/item")
    def create(kb_type: Kind, values: Annotated[dict, Body()], sub_type: str = ""):
        return manager.item(kb_type, "POST", sub_type, values)

    @router.put("/{kb_type}/item")
    def update(kb_type: Kind, values: Annotated[dict, Body()], sub_type: str = ""):
        return manager.item(kb_type, "PUT", sub_type, values)

    @router.delete("/{kb_type}/item")
    def delete(kb_type: Kind, values: Annotated[dict, Body()], sub_type: str = ""):
        return manager.item(kb_type, "DELETE", sub_type, values)

    @router.get("/{kb_type}/template")
    def template(kb_type: Kind):
        return download_bytes(manager.excel(kb_type, template=True), f"{KB_NAMES[kb_type]}_导入模板.xlsx")

    @router.get("/{kb_type}/export")
    def export(kb_type: Kind):
        return download_bytes(manager.excel(kb_type), f"{KB_NAMES[kb_type]}_全量导出.xlsx")

    @router.post("/{kb_type}/import")
    def import_excel(kb_type: Kind, file: Annotated[UploadFile, File()], dry_run: bool = True, token: str = ""):
        if not (file.filename or "").lower().endswith(".xlsx"):
            raise ValueError("请选择 .xlsx 格式的知识库工作簿。")
        return manager.import_excel(kb_type, file.file.read(24 * 1024 * 1024 + 1), dry_run, token)

    @router.post("/{kb_type}/rollback")
    def rollback(kb_type: Kind):
        return manager.rollback(kb_type)

    return router
