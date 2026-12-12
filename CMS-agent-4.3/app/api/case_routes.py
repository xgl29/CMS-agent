from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from app.services.web_files import download_bytes


class ArchiveRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    session_id: str
    revision: int = Field(ge=0)
    title: str = Field(min_length=1, max_length=180)
    reviewer: str = Field(default="", max_length=100)
    tags: list[str] = Field(default_factory=list, max_length=30)
    is_classic: bool = False


class CaseUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str | None = Field(default=None, min_length=1, max_length=180)
    tags: list[str] | None = Field(default=None, max_length=30)
    is_classic: bool | None = None


class CaseExport(BaseModel):
    case_ids: list[str] = Field(min_length=1, max_length=300)
    format: Literal["xlsx", "zip", "jsonl"]


def case_router(repo, diagnosis):
    router = APIRouter(prefix="/api/cases")

    @router.get("")
    def search(q: str = "", asset_id: str = "", template_id: int | None = None,
               input_mode: str = "", primary_hypothesis_id: str = "", is_classic: bool | None = None,
               from_date: date | None = None, to_date: date | None = None,
               page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1, le=100)] = 25):
        if from_date and to_date and from_date > to_date:
            raise ValueError("开始日期须早于或等于结束日期。")
        filters = {"q": q, "asset_id": asset_id, "template_id": template_id, "input_mode": input_mode,
                   "primary_hypothesis_id": primary_hypothesis_id, "is_classic": is_classic,
                   "from_date": from_date, "to_date": to_date}
        return repo.search(filters, page, size)

    @router.post("")
    def archive(form: ArchiveRequest):
        with diagnosis.lock:
            source = diagnosis.archive_source(form.session_id, form.revision)
            return repo.archive(source, form.title, form.reviewer, form.tags, form.is_classic)

    @router.post("/export")
    def export(form: CaseExport):
        data, filename = repo.export(form.case_ids, form.format)
        return download_bytes(data, filename)

    @router.get("/{case_id}")
    def detail(case_id: str):
        return repo.detail(case_id)

    @router.put("/{case_id}")
    def update(case_id: str, form: CaseUpdate):
        return repo.update(case_id, form.model_dump(exclude_none=True))

    @router.delete("/{case_id}")
    def remove(case_id: str):
        return repo.delete(case_id)

    @router.get("/{case_id}/files/{filename:path}")
    def files(case_id: str, filename: str):
        path = repo.get_file(case_id, filename)
        return FileResponse(path, filename=path.name if path.suffix.lower() != ".png" else None)

    return router
