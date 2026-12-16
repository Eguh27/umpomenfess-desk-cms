"""Routes Moderasi Gambar Pinterest (`pending_image_review`)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from backend.domain import (
    DEFAULT_DECLINE_REASON,
    normalize_code,
    normalize_reason,
)
from backend.github_dispatch import trigger_worker_dispatch
from backend.ig_service import ServiceError

router = APIRouter(prefix="/api/moderation")


@router.get("")
def list_moderation(request: Request) -> JSONResponse:
    service = request.app.state.service
    if not service.repo.configured:
        return JSONResponse({"items": [], "dbError": "DATABASE_URL belum diisi di .env."}, 503)
    try:
        items = [it.to_public() for it in service.repo.list_pending_moderation()]
        return JSONResponse({"items": items, "count": len(items)})
    except Exception as exc:
        return JSONResponse({"items": [], "dbError": f"Gagal memuat antrean moderasi: {exc}"}, 503)


@router.post("/{raw_code}/accept")
def accept_moderation(raw_code: str, request: Request) -> JSONResponse:
    service = request.app.state.service
    code = normalize_code(raw_code)
    if not code:
        return JSONResponse({"ok": False, "error": "Kode fess tidak valid."}, 400)
    if not service.repo.configured:
        return JSONResponse({"ok": False, "error": "DATABASE_URL belum diisi."}, 503)

    item = service.repo.fetch_by_code(code)
    if item is None or item.status != "pending_image_review":
        return JSONResponse({"ok": False, "error": "Item sudah tidak menunggu moderasi gambar."}, 409)
    if not item.pinterest_sources:
        return JSONResponse({"ok": False, "error": "Item bukan kiriman gambar Pinterest."}, 409)

    updated = service.repo.accept_moderation(code)
    if not updated:
        return JSONResponse({"ok": False, "error": "Item sudah diproses proses lain."}, 409)

    dispatched = trigger_worker_dispatch(service.settings.gh_pat, service.settings.gh_repo)
    remaining = len(service.repo.list_pending_moderation())
    return JSONResponse({"ok": True, "code": code, "dispatched": dispatched, "remaining": remaining})


@router.post("/{raw_code}/publish")
def publish_from_moderation(raw_code: str, request: Request, payload: dict | None = None) -> JSONResponse:
    service = request.app.state.service
    code = normalize_code(raw_code)
    if not code:
        return JSONResponse({"ok": False, "error": "Kode fess tidak valid."}, 400)
    via = str((payload or {}).get("via") or "instagrapi").strip().lower()
    try:
        job = service.start_publish_job(
            code,
            via=via,
            allowed_statuses=("pending_image_review",),
        )
        return JSONResponse({"ok": True, "jobId": job.id, "job": job.to_dict()})
    except ServiceError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, exc.status)


@router.post("/{raw_code}/decline")
def decline_moderation(raw_code: str, request: Request, payload: dict | None = None) -> JSONResponse:
    service = request.app.state.service
    code = normalize_code(raw_code)
    if not code:
        return JSONResponse({"ok": False, "error": "Kode fess tidak valid."}, 400)
    if not service.repo.configured:
        return JSONResponse({"ok": False, "error": "DATABASE_URL belum diisi."}, 503)

    reason = normalize_reason((payload or {}).get("reason"), DEFAULT_DECLINE_REASON)
    item = service.repo.fetch_by_code(code)
    if item is None or item.status != "pending_image_review":
        return JSONResponse({"ok": False, "error": "Item sudah tidak menunggu moderasi gambar."}, 409)

    updated = service.repo.decline_moderation(code, reason)
    if not updated:
        return JSONResponse({"ok": False, "error": "Item sudah diproses proses lain."}, 409)

    remaining = len(service.repo.list_pending_moderation())
    return JSONResponse({"ok": True, "code": code, "reason": reason, "remaining": remaining})
