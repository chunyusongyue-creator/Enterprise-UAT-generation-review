"""Requirement document upload. The browser never supplies a filesystem path."""
from __future__ import annotations

from fastapi import APIRouter, File, UploadFile

from uat_services import paths

from .. import deps, errors
from ..schemas import UploadOut

router = APIRouter(prefix="/api/uploads", tags=["uploads"])


@router.post("", response_model=UploadOut, status_code=201)
async def upload_file(file: UploadFile = File(...)) -> UploadOut:
    content = await file.read()
    record = deps.save_upload(file.filename or "requirement.docx", content)
    return UploadOut(upload_id=record["upload_id"], name=record["name"],
                     size=record["size"], sha256=record["sha256"],
                     created_at=record["created_at"])


@router.get("/{upload_id}", response_model=UploadOut)
def get_upload(upload_id: str) -> UploadOut:
    record = deps.resolve_upload(upload_id)
    return UploadOut(upload_id=record["upload_id"], name=record["name"],
                     size=record["size"], sha256=record["sha256"],
                     created_at=record["created_at"])


@router.get("/{upload_id}/exists")
def upload_exists(upload_id: str) -> dict:
    try:
        deps.resolve_upload(upload_id)
        return {"exists": True, "upload_id": upload_id}
    except errors.ApiError:
        return {"exists": False, "upload_id": upload_id}
