"""Routes manajemen sesi Instagrapi dan probe kapabilitas Graph API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from backend.config import client_ip
from backend.ig_private import (
    SUPPORTED_BROWSERS,
    SessionExpiredError,
    TwoFactorNeeded,
)
from backend.rbac import UserPrincipal, require_permission

router = APIRouter(prefix="/api/ig")


def _auth_result(
    request: Request,
    user: UserPrincipal,
    private,
    fn,
    *,
    method: str,
) -> JSONResponse:
    try:
        fn()
        request.app.state.rbac.write_audit(
            "admin",
            user,
            "ig_auth.login",
            target_id=private.state.username or private.state.user_id,
            detail={
                "method": method,
                "ig_username": private.state.username,
            },
            ip_address=client_ip(request),
        )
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


@router.get("/auth", dependencies=[Depends(require_permission("ig:auth"))])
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
def login_browser(
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("ig:auth")),
) -> JSONResponse:
    browser = str((payload or {}).get("browser") or "chromium")
    private = request.app.state.service.private
    return _auth_result(request, user, private, lambda: private.login_from_browser(browser), method=f"browser:{browser}")


@router.post("/auth/sessionid")
def login_sessionid(
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("ig:auth")),
) -> JSONResponse:
    sid = str((payload or {}).get("sessionid") or "")
    private = request.app.state.service.private
    return _auth_result(request, user, private, lambda: private.login_from_sessionid(sid), method="sessionid")


@router.post("/auth/password")
def login_password(
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("ig:auth")),
) -> JSONResponse:
    data = payload or {}
    private = request.app.state.service.private
    return _auth_result(
        request,
        user,
        private,
        lambda: private.login_password(
            str(data.get("username") or ""),
            str(data.get("password") or ""),
            str(data.get("verification_code") or ""),
        ),
        method="password",
    )


@router.post("/auth/logout")
def logout(
    request: Request,
    user: UserPrincipal = Depends(require_permission("ig:auth")),
) -> JSONResponse:
    private = request.app.state.service.private
    prev_username = private.state.username
    private.logout()
    request.app.state.rbac.write_audit(
        "admin",
        user,
        "ig_auth.logout",
        target_id=prev_username,
        detail={"ig_username": prev_username},
        ip_address=client_ip(request),
    )
    return JSONResponse({"ok": True, "auth": private.state.to_dict()})


@router.get("/capabilities", dependencies=[Depends(require_permission("ig:auth"))])
def capabilities(request: Request) -> JSONResponse:
    service = request.app.state.service
    return JSONResponse({
        "graph": service.graph.probe_capabilities(),
        "privateReady": service.private.state.ready,
        "privateUsername": service.private.state.username,
    })
