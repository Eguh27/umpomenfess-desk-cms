"""Route Log Aktivitas (/api/audit-logs) dengan 3 kategori: menfess, waiting, admin."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from backend.rbac import AUDIT_CATEGORIES, require_permission

router = APIRouter(prefix="/api/audit-logs")


@router.get("", dependencies=[Depends(require_permission("audit:read"))])
def list_audit_logs(
    request: Request,
    category: str = Query(default="menfess"),
    action: str | None = Query(default=None),
    code: str | None = Query(default=None),
    actor: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> JSONResponse:
    rbac = request.app.state.rbac
    if rbac is None or not rbac.configured:
        return JSONResponse({"ok": False, "error": "DATABASE_URL belum diatur di .env."}, 503)

    safe_cat = category.strip().lower()
    if safe_cat not in AUDIT_CATEGORIES:
        return JSONResponse(
            {"ok": False, "error": "Kategori log harus 'menfess', 'waiting', atau 'admin'."},
            400,
        )

    try:
        data = rbac.list_audit_logs(
            safe_cat,
            action=action,
            code=code,
            actor=actor,
            page=page,
            page_size=page_size,
        )
        return JSONResponse(data)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Gagal memuat log aktivitas: {exc}"}, 503)
