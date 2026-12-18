"""Routes Waiting List Manual (`waiting_manual`) dan background publish jobs."""

from __future__ import annotations

import io
import zipfile

import requests
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response

from backend.config import client_ip
from backend.domain import (
    DEFAULT_WAITING_REJECT_REASON,
    is_https_url,
    is_ig_permalink,
    normalize_code,
    normalize_reason,
)
from backend.github_dispatch import trigger_worker_dispatch
from backend.ig_service import PublishJob, ServiceError
from backend.rbac import UserPrincipal, require_any_permission, require_permission

router = APIRouter()


def fetch_image_bytes(url: str) -> bytes:
    """Unduh bytes gambar dari URL HTTPS tervalidasi."""
    if not is_https_url(url):
        raise ValueError("URL gambar tidak valid.")
    res = requests.get(url, timeout=20.0)
    res.raise_for_status()
    return res.content


@router.get("/api/waiting", dependencies=[Depends(require_permission("waiting:read"))])
def list_waiting(request: Request) -> JSONResponse:
    service = request.app.state.service
    if not service.repo.configured:
        return JSONResponse({"items": [], "dbError": "DATABASE_URL belum diisi di .env."}, 503)
    try:
        items = [it.to_public() for it in service.repo.list_waiting_manual()]
        quota_blocked_until = (
            service.repo.get_quota_blocked_until()
            if hasattr(service.repo, "get_quota_blocked_until")
            else None
        )
        return JSONResponse({
            "items": items,
            "count": len(items),
            "jobs": service.active_jobs_by_code(),
            "publishBusy": service.publish_busy(),
            "instagrapiRule": service.private.publish_rule(),
            "quotaBlockedUntil": quota_blocked_until,
        })
    except Exception as exc:
        return JSONResponse({"items": [], "dbError": f"Gagal memuat waiting list: {exc}"}, 503)


@router.post("/api/waiting/{raw_code}/publish")
def publish_waiting(
    raw_code: str,
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("waiting:publish")),
) -> JSONResponse:
    service = request.app.state.service
    rbac = request.app.state.rbac
    ip = client_ip(request)
    code = normalize_code(raw_code)
    if not code:
        return JSONResponse({"ok": False, "error": "Kode fess tidak valid."}, 400)
    via = str((payload or {}).get("via") or "instagrapi").strip().lower()

    def _audit_publish(job: PublishJob) -> None:
        ok = job.state == "ok"
        rbac.write_audit(
            "menfess",
            user,
            "menfess.publish",
            submission_code=job.code,
            target_id=job.media_id or job.id,
            status="success" if ok else "failed",
            detail={
                "source": "waiting",
                "via": job.via,
                "ig_media_id": job.media_id,
                "ig_permalink": job.permalink,
                "warning": job.warning,
                "error": None if ok else job.message,
            },
            ip_address=ip,
        )

    try:
        job = service.start_publish_job(
            code,
            via=via,
            allowed_statuses=("waiting_manual",),
            on_complete=_audit_publish,
        )
        return JSONResponse({"ok": True, "jobId": job.id, "job": job.to_dict()})
    except ServiceError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, exc.status)


@router.get(
    "/api/jobs/{job_id}",
    dependencies=[Depends(require_any_permission("waiting:read", "waiting:publish", "moderation:publish"))],
)
def get_job(job_id: str, request: Request) -> JSONResponse:
    job = request.app.state.service.get_job(job_id)
    if job is None:
        return JSONResponse({"error": "Job tidak ditemukan."}, 404)
    return JSONResponse(job.to_dict())


@router.post("/api/waiting/{raw_code}/complete")
def complete_waiting(
    raw_code: str,
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("waiting:manage")),
) -> JSONResponse:
    service = request.app.state.service
    code = normalize_code(raw_code)
    if not code:
        return JSONResponse({"ok": False, "error": "Kode fess tidak valid."}, 400)
    if not service.repo.configured:
        return JSONResponse({"ok": False, "error": "DATABASE_URL belum diisi."}, 503)

    raw_link = (payload or {}).get("ig_permalink")
    permalink: str | None = None
    if isinstance(raw_link, str) and raw_link.strip():
        if not is_ig_permalink(raw_link):
            return JSONResponse({"ok": False, "error": "URL post IG harus https://www.instagram.com/…"}, 400)
        permalink = raw_link.strip()

    updated = service.repo.mark_published(code, ("waiting_manual",), "manual", permalink, None)
    if not updated:
        return JSONResponse({"ok": False, "error": "Item sudah tidak di Waiting List."}, 409)
    request.app.state.rbac.write_audit(
        "waiting",
        user,
        "waiting.complete",
        submission_code=code,
        detail={"ig_permalink": permalink},
        ip_address=client_ip(request),
    )
    remaining = len(service.repo.list_waiting_manual())
    return JSONResponse({"ok": True, "code": code, "remaining": remaining})


@router.post("/api/waiting/{raw_code}/requeue")
def requeue_waiting(
    raw_code: str,
    request: Request,
    user: UserPrincipal = Depends(require_permission("waiting:manage")),
) -> JSONResponse:
    service = request.app.state.service
    code = normalize_code(raw_code)
    if not code:
        return JSONResponse({"ok": False, "error": "Kode fess tidak valid."}, 400)
    if not service.repo.configured:
        return JSONResponse({"ok": False, "error": "DATABASE_URL belum diisi."}, 503)

    updated = service.repo.requeue_waiting(code)
    if not updated:
        return JSONResponse({"ok": False, "error": "Item sudah tidak di Waiting List."}, 409)
    dispatched = trigger_worker_dispatch(service.settings.gh_pat, service.settings.gh_repo)
    request.app.state.rbac.write_audit(
        "waiting",
        user,
        "waiting.requeue",
        submission_code=code,
        detail={"dispatched": dispatched},
        ip_address=client_ip(request),
    )
    remaining = len(service.repo.list_waiting_manual())
    return JSONResponse({"ok": True, "code": code, "dispatched": dispatched, "remaining": remaining})


@router.post("/api/waiting/{raw_code}/fail")
def fail_waiting(
    raw_code: str,
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("waiting:manage")),
) -> JSONResponse:
    service = request.app.state.service
    code = normalize_code(raw_code)
    if not code:
        return JSONResponse({"ok": False, "error": "Kode fess tidak valid."}, 400)
    if not service.repo.configured:
        return JSONResponse({"ok": False, "error": "DATABASE_URL belum diisi."}, 503)

    reason = normalize_reason((payload or {}).get("reason"), DEFAULT_WAITING_REJECT_REASON)
    updated = service.repo.reject_waiting(code, reason)
    if not updated:
        return JSONResponse({"ok": False, "error": "Item sudah tidak di Waiting List."}, 409)
    request.app.state.rbac.write_audit(
        "waiting",
        user,
        "waiting.fail",
        submission_code=code,
        detail={"reason": reason},
        ip_address=client_ip(request),
    )
    remaining = len(service.repo.list_waiting_manual())
    return JSONResponse({"ok": True, "code": code, "reason": reason, "remaining": remaining})


@router.get("/api/waiting/{raw_code}/download", dependencies=[Depends(require_permission("waiting:read"))])
def download_waiting_assets(
    raw_code: str,
    request: Request,
    slide: int | None = Query(default=None, ge=1),
    format: str = Query(default="auto"),
) -> Response:
    """Unduh JPEG tunggal atau arsip ZIP (semua slide + caption.txt) tanpa kendala CORS."""
    service = request.app.state.service
    code = normalize_code(raw_code)
    if not code:
        return JSONResponse({"ok": False, "error": "Kode fess tidak valid."}, 400)
    if not service.repo.configured:
        return JSONResponse({"ok": False, "error": "DATABASE_URL belum diisi."}, 503)

    item = service.repo.fetch_by_code(code)
    if item is None:
        return JSONResponse({"ok": False, "error": "Item tidak ditemukan."}, 404)
    if not item.image_urls:
        return JSONResponse({"ok": False, "error": "Item belum memiliki gambar."}, 400)

    fmt = format.strip().lower()
    if fmt not in ("auto", "jpg", "zip"):
        return JSONResponse({"ok": False, "error": "Format unduhan harus 'auto', 'jpg', atau 'zip'."}, 400)

    if slide is not None:
        if slide > len(item.image_urls):
            return JSONResponse({"ok": False, "error": f"Slide {slide} tidak ada (total {len(item.image_urls)})."}, 404)
        try:
            content = fetch_image_bytes(item.image_urls[slide - 1])
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"Gagal mengunduh gambar: {exc}"}, 502)
        filename = f"menfess-{code}-slide-{slide}.jpg" if len(item.image_urls) > 1 else f"menfess-{code}.jpg"
        return Response(
            content=content,
            media_type="image/jpeg",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    if fmt == "jpg" or (fmt == "auto" and len(item.image_urls) == 1):
        try:
            content = fetch_image_bytes(item.image_urls[0])
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"Gagal mengunduh gambar: {exc}"}, 502)
        return Response(
            content=content,
            media_type="image/jpeg",
            headers={"Content-Disposition": f'attachment; filename="menfess-{code}.jpg"'},
        )

    buf = io.BytesIO()
    try:
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for idx, url in enumerate(item.image_urls, start=1):
                img_bytes = fetch_image_bytes(url)
                name = f"menfess-{code}-slide-{idx}.jpg" if len(item.image_urls) > 1 else f"menfess-{code}.jpg"
                zf.writestr(name, img_bytes)
            zf.writestr("caption.txt", item.caption.encode("utf-8"))
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Gagal membuat arsip ZIP: {exc}"}, 502)

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="menfess-{code}.zip"'},
    )
