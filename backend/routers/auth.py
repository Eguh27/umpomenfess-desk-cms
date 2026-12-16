"""Routes autentikasi Desk CMS (/api/auth/session, login, logout, change-password)."""

from __future__ import annotations

import sys

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from backend.auth import resolve_session_user, verify_credentials
from backend.config import client_ip
from backend.rbac import UserPrincipal, env_super_admin_principal, get_current_user
from backend.repo_rbac import RbacError

router = APIRouter(prefix="/api/auth")


def _auth_ready(request: Request) -> bool:
    cfg = request.app.state.settings
    rbac = request.app.state.rbac
    return bool(cfg.auth_configured or (rbac is not None and rbac.configured))


@router.get("/session")
def get_session(request: Request) -> JSONResponse:
    cfg = request.app.state.settings
    auth_mgr = request.app.state.auth
    rbac = request.app.state.rbac
    raw_session = auth_mgr.read_session(request)
    user = resolve_session_user(raw_session, cfg, rbac)
    return JSONResponse({
        "authenticated": user is not None,
        "username": user.username if user else None,
        "authConfigured": _auth_ready(request),
        "user": user.to_public() if user else None,
    })


@router.post("/login")
def login(request: Request, payload: dict | None = None) -> JSONResponse:
    cfg = request.app.state.settings
    auth_mgr = request.app.state.auth
    rbac = request.app.state.rbac
    if not _auth_ready(request):
        return JSONResponse(
            {"ok": False, "error": "ADMIN_PASSWORD atau DATABASE_URL belum diatur di environment server."},
            503,
        )

    ip = client_ip(request)
    retry_after = auth_mgr.retry_after_seconds(ip)
    if retry_after > 0:
        mins = max(1, (retry_after + 59) // 60)
        return JSONResponse(
            {"ok": False, "error": f"Terlalu banyak percobaan login. Coba lagi dalam {mins} menit."},
            429,
            headers={"Retry-After": str(retry_after)},
        )

    data = payload if isinstance(payload, dict) else {}
    username = str(data.get("username") or "")
    password = str(data.get("password") or "")

    user: UserPrincipal | None = None
    if rbac is not None and rbac.configured:
        try:
            user = rbac.authenticate(username, password)
        except Exception as exc:
            print(f"[AUTH] Gagal autentikasi DB, lanjut ke fallback .env: {exc}", file=sys.stderr)

    if user is None and verify_credentials(username, password, cfg):
        user = env_super_admin_principal(cfg.admin_username)

    if user is None:
        auth_mgr.record_failure(ip)
        return JSONResponse({"ok": False, "error": "Username atau password salah."}, 401)

    auth_mgr.clear_failures(ip)
    response = JSONResponse({
        "ok": True,
        "username": user.username,
        "user": user.to_public(),
    })
    auth_mgr.set_cookie(
        response,
        request,
        user.username,
        uid=user.id,
        token_version=user.token_version,
        source=user.source,
    )
    return response


@router.post("/logout")
def logout(request: Request) -> JSONResponse:
    auth_mgr = request.app.state.auth
    response = JSONResponse({"ok": True})
    auth_mgr.clear_cookie(response)
    return response


@router.post("/change-password")
def change_password(
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(get_current_user),
) -> JSONResponse:
    if user.source != "db" or user.id is None:
        return JSONResponse(
            {"ok": False, "error": "Akun bypass environment (.env) tidak dapat mengganti password melalui UI."},
            400,
        )
    rbac = request.app.state.rbac
    if rbac is None or not rbac.configured:
        return JSONResponse({"ok": False, "error": "Database belum terkonfigurasi."}, 503)

    data = payload if isinstance(payload, dict) else {}
    current_password = str(data.get("current_password") or "")
    new_password = str(data.get("new_password") or "")
    try:
        updated = rbac.change_own_password(user.id, current_password, new_password)
    except RbacError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, exc.status)

    rbac.write_audit(
        "admin",
        updated,
        "user.change_password",
        target_id=str(updated.id),
        detail={"target_username": updated.username},
        ip_address=client_ip(request),
    )
    response = JSONResponse({"ok": True, "user": updated.to_public()})
    request.app.state.auth.set_cookie(
        response,
        request,
        updated.username,
        uid=updated.id,
        token_version=updated.token_version,
        source="db",
    )
    return response
