"""Routes autentikasi admin Desk CMS (/api/auth/session, login, logout)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from backend.auth import verify_credentials
from backend.config import client_ip

router = APIRouter(prefix="/api/auth")


@router.get("/session")
def get_session(request: Request) -> JSONResponse:
    cfg = request.app.state.settings
    auth_mgr = request.app.state.auth
    session = auth_mgr.read_session(request)
    return JSONResponse({
        "authenticated": session is not None,
        "username": session["username"] if session else None,
        "authConfigured": cfg.auth_configured,
    })


@router.post("/login")
def login(request: Request, payload: dict | None = None) -> JSONResponse:
    cfg = request.app.state.settings
    auth_mgr = request.app.state.auth
    if not cfg.auth_configured:
        return JSONResponse(
            {"ok": False, "error": "ADMIN_PASSWORD belum diatur di environment server."},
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
    if not verify_credentials(username, password, cfg):
        auth_mgr.record_failure(ip)
        return JSONResponse({"ok": False, "error": "Username atau password salah."}, 401)

    auth_mgr.clear_failures(ip)
    response = JSONResponse({"ok": True, "username": cfg.admin_username})
    auth_mgr.set_cookie(response, request, cfg.admin_username)
    return response


@router.post("/logout")
def logout(request: Request) -> JSONResponse:
    auth_mgr = request.app.state.auth
    response = JSONResponse({"ok": True})
    auth_mgr.clear_cookie(response)
    return response
