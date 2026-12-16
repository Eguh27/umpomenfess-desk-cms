"""Routes manajemen sesi Instagrapi dan probe kapabilitas Graph API."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from backend.ig_private import (
    SUPPORTED_BROWSERS,
    SessionExpiredError,
    TwoFactorNeeded,
)

router = APIRouter(prefix="/api/ig")


def _auth_result(private, fn) -> JSONResponse:
    try:
        fn()
        return JSONResponse({"ok": True, "auth": private.state.to_dict()})
    except TwoFactorNeeded as exc:
        return JSONResponse(
            {"ok": False, "needs2fa": True, "error": str(exc), "identifier": exc.identifier},
            401,
        )
    except SessionExpiredError as exc:
        return JSONResponse({"ok": False, "error": str(exc), "sessionExpired": True}, 401)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, 400)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)


@router.get("/auth")
def get_auth_status(request: Request) -> JSONResponse:
    service = request.app.state.service
    return JSONResponse({
        "auth": service.private.state.to_dict(),
        "browsers": list(SUPPORTED_BROWSERS),
        "graphConfigured": service.graph.configured,
        "graphUserId": service.settings.ig_user_id or None,
        "instagrapiRule": service.private.publish_rule(),
    })


@router.post("/auth/browser")
def login_browser(request: Request, payload: dict | None = None) -> JSONResponse:
    browser = str((payload or {}).get("browser") or "chromium")
    private = request.app.state.service.private
    return _auth_result(private, lambda: private.login_from_browser(browser))


@router.post("/auth/sessionid")
def login_sessionid(request: Request, payload: dict | None = None) -> JSONResponse:
    sid = str((payload or {}).get("sessionid") or "")
    private = request.app.state.service.private
    return _auth_result(private, lambda: private.login_from_sessionid(sid))


@router.post("/auth/password")
def login_password(request: Request, payload: dict | None = None) -> JSONResponse:
    data = payload or {}
    private = request.app.state.service.private
    return _auth_result(
        private,
        lambda: private.login_password(
            str(data.get("username") or ""),
            str(data.get("password") or ""),
            str(data.get("verification_code") or ""),
        ),
    )


@router.post("/auth/logout")
def logout(request: Request) -> JSONResponse:
    private = request.app.state.service.private
    private.logout()
    return JSONResponse({"ok": True, "auth": private.state.to_dict()})


@router.get("/capabilities")
def capabilities(request: Request) -> JSONResponse:
    service = request.app.state.service
    return JSONResponse({
        "graph": service.graph.probe_capabilities(),
        "privateReady": service.private.state.ready,
        "privateUsername": service.private.state.username,
    })
