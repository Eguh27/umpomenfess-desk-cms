"""Route /health, /api/status, dan /api/overview."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from backend.rbac import require_permission

router = APIRouter()


@router.get("/health")
def health() -> JSONResponse:
    return JSONResponse({"ok": True})


@router.get("/api/status")
def service_status(request: Request) -> JSONResponse:
    service = request.app.state.service
    db_ok = service.repo.ping()
    return JSONResponse({
        "ok": True,
        "db": db_ok,
        "dbConfigured": service.repo.configured,
        "graphConfigured": service.graph.configured,
        "privateReady": service.private.state.ready,
        "privateSource": service.private.state.source,
    })


@router.get("/api/overview", dependencies=[Depends(require_permission("overview:read"))])
def api_overview(request: Request) -> JSONResponse:
    service = request.app.state.service
    db_data = None
    db_error = None
    if not service.repo.configured:
        db_error = "DATABASE_URL belum diisi di .env."
    else:
        try:
            db_data = service.repo.get_overview()
        except Exception as exc:
            db_error = f"Gagal membaca database: {exc}"

    profile_res = service.get_profile()
    quota_res = service.get_quota()
    return JSONResponse({
        "db": db_data,
        "dbError": db_error,
        "profile": profile_res["profile"],
        "profileErrors": profile_res["errors"],
        "quota": quota_res,
        "auth": service.private.state.to_dict(),
        "config": {
            "dbConfigured": service.repo.configured,
            "graphConfigured": service.graph.configured,
            "dispatchConfigured": service.settings.dispatch_configured,
        },
        "publishBusy": service.publish_busy(),
    })
