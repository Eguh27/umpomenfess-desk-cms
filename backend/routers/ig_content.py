"""Routes Dashboard Konten Instagram (Graph API v21.0 + Instagrapi + Delete Content)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from backend.config import client_ip
from backend.ig_private import SessionExpiredError
from backend.ig_service import ServiceError
from backend.rbac import UserPrincipal, require_permission

router = APIRouter(prefix="/api/ig")


def _err_response(exc: ServiceError) -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": str(exc), "sessionExpired": exc.session_expired},
        exc.status,
    )


@router.get("/profile", dependencies=[Depends(require_permission("ig:read"))])
def ig_profile(request: Request) -> JSONResponse:
    return JSONResponse(request.app.state.service.get_profile())


@router.get("/quota", dependencies=[Depends(require_permission("ig:read"))])
def ig_quota(request: Request) -> JSONResponse:
    return JSONResponse(request.app.state.service.get_quota())


@router.get("/insights", dependencies=[Depends(require_permission("ig:read"))])
def ig_insights(request: Request, period: str = Query(default="day")) -> JSONResponse:
    safe_period = period if period in ("day", "week", "days_28") else "day"
    return JSONResponse(request.app.state.service.get_account_insights(period=safe_period))


@router.get("/media", dependencies=[Depends(require_permission("ig:read"))])
def ig_media_list(
    request: Request,
    source: str = Query(default="auto"),
    limit: int = Query(default=24, ge=1, le=50),
    after: str | None = Query(default=None),
    kind: str = Query(default="all"),
    refresh: bool = Query(default=False),
) -> JSONResponse:
    safe_kind = "reels" if kind.strip().lower() == "reels" else "all"
    try:
        data = request.app.state.service.list_content(
            source=source,
            limit=limit,
            after=after,
            kind=safe_kind,
            refresh=refresh,
        )
        return JSONResponse(data)
    except ServiceError as exc:
        return _err_response(exc)


@router.get("/media/{media_id}/insights", dependencies=[Depends(require_permission("ig:read"))])
def ig_media_insights(
    media_id: str,
    request: Request,
    media_type: str = Query(default="IMAGE"),
) -> JSONResponse:
    try:
        return JSONResponse(request.app.state.service.get_media_insights(media_id, media_type=media_type))
    except ServiceError as exc:
        return _err_response(exc)


@router.get("/media/{media_id}/comments", dependencies=[Depends(require_permission("ig:read"))])
def ig_media_comments(
    media_id: str,
    request: Request,
    source: str = Query(default="auto"),
) -> JSONResponse:
    try:
        return JSONResponse(request.app.state.service.list_comments(media_id, source=source))
    except ServiceError as exc:
        return _err_response(exc)


@router.post("/media/{media_id}/comments", dependencies=[Depends(require_permission("ig:comment"))])
def ig_post_comment(media_id: str, request: Request, payload: dict | None = None) -> JSONResponse:
    data = payload or {}
    try:
        return JSONResponse(
            request.app.state.service.post_comment(
                media_id,
                str(data.get("message") or ""),
                reply_to=str(data.get("reply_to") or "") or None,
            )
        )
    except ServiceError as exc:
        return _err_response(exc)


@router.post("/comments/{comment_id}/reply", dependencies=[Depends(require_permission("ig:comment"))])
def ig_reply_comment(comment_id: str, request: Request, payload: dict | None = None) -> JSONResponse:
    data = payload or {}
    try:
        return JSONResponse(
            request.app.state.service.post_comment(
                str(data.get("media_id") or ""),
                str(data.get("message") or ""),
                reply_to=comment_id,
            )
        )
    except ServiceError as exc:
        return _err_response(exc)


@router.post("/comments/{comment_id}/hide", dependencies=[Depends(require_permission("ig:comment"))])
def ig_hide_comment(comment_id: str, request: Request, payload: dict | None = None) -> JSONResponse:
    hide = bool((payload or {}).get("hide", True))
    try:
        return JSONResponse(request.app.state.service.hide_comment(comment_id, hide=hide))
    except ServiceError as exc:
        return _err_response(exc)


@router.delete("/comments/{comment_id}", dependencies=[Depends(require_permission("ig:comment"))])
def ig_delete_comment(
    comment_id: str,
    request: Request,
    media_id: str | None = Query(default=None),
) -> JSONResponse:
    try:
        return JSONResponse(request.app.state.service.delete_comment(comment_id, media_id=media_id))
    except ServiceError as exc:
        return _err_response(exc)


@router.patch("/media/{media_id}/caption", dependencies=[Depends(require_permission("ig:edit"))])
def ig_edit_caption(media_id: str, request: Request, payload: dict | None = None) -> JSONResponse:
    caption = str((payload or {}).get("caption") or "").strip()
    if not caption:
        return JSONResponse({"ok": False, "error": "Caption tidak boleh kosong."}, 400)
    try:
        ok = request.app.state.service.private.edit_caption(media_id, caption)
        return JSONResponse({"ok": ok})
    except SessionExpiredError as exc:
        return JSONResponse({"ok": False, "error": str(exc), "sessionExpired": True}, 401)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Gagal mengubah caption: {exc}"}, 502)


@router.post("/media/{media_id}/archive", dependencies=[Depends(require_permission("ig:edit"))])
def ig_archive_media(media_id: str, request: Request, payload: dict | None = None) -> JSONResponse:
    revert = bool((payload or {}).get("revert", False))
    try:
        ok = request.app.state.service.private.archive_media(media_id, revert=revert)
        return JSONResponse({"ok": ok, "archived": not revert})
    except SessionExpiredError as exc:
        return JSONResponse({"ok": False, "error": str(exc), "sessionExpired": True}, 401)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Gagal arsipkan media: {exc}"}, 502)


@router.post("/media/{media_id}/pin", dependencies=[Depends(require_permission("ig:edit"))])
def ig_pin_media(media_id: str, request: Request, payload: dict | None = None) -> JSONResponse:
    revert = bool((payload or {}).get("revert", False))
    try:
        ok = request.app.state.service.private.pin_media(media_id, revert=revert)
        return JSONResponse({"ok": ok, "pinned": not revert})
    except SessionExpiredError as exc:
        return JSONResponse({"ok": False, "error": str(exc), "sessionExpired": True}, 401)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Gagal pin media: {exc}"}, 502)


@router.post("/media/{media_id}/story", dependencies=[Depends(require_permission("ig:edit"))])
def ig_share_story(media_id: str, request: Request) -> JSONResponse:
    try:
        res = request.app.state.service.private.share_to_story(media_id)
        return JSONResponse({"ok": True, **res})
    except SessionExpiredError as exc:
        return JSONResponse({"ok": False, "error": str(exc), "sessionExpired": True}, 401)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Gagal bagikan ke story: {exc}"}, 502)


@router.delete("/media/{media_id}")
def ig_delete_media(
    media_id: str,
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("ig:delete")),
) -> JSONResponse:
    data = payload or {}
    method = str(data.get("method") or request.query_params.get("method") or "auto").lower()
    reason = data.get("reason") or request.query_params.get("reason")
    permalink = data.get("permalink") or request.query_params.get("permalink")
    code = data.get("code") or request.query_params.get("code")
    sync_db = data.get("sync_db", True)
    rbac = request.app.state.rbac
    ip = client_ip(request)
    try:
        res = request.app.state.service.delete_content(
            media_id,
            method=method,
            reason=reason,
            permalink=permalink,
            code=code,
            sync_db=bool(sync_db),
        )
        rbac.write_audit(
            "menfess",
            user,
            "menfess.delete",
            submission_code=res.get("takedownCode") or (str(code) if code else None),
            target_id=media_id,
            status="success",
            detail={
                "method": method,
                "deleted_via": res.get("deletedVia"),
                "reason": reason,
                "sync_db": bool(sync_db),
                "db_synced": res.get("dbSynced"),
            },
            ip_address=ip,
        )
        return JSONResponse(res)
    except ServiceError as exc:
        rbac.write_audit(
            "menfess",
            user,
            "menfess.delete",
            submission_code=str(code) if code else None,
            target_id=media_id,
            status="failed",
            detail={
                "method": method,
                "reason": reason,
                "sync_db": bool(sync_db),
                "error": str(exc),
            },
            ip_address=ip,
        )
        return _err_response(exc)
