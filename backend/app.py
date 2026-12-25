"""Entrypoint FastAPI untuk umpomenfess-desk-cms."""

from __future__ import annotations

import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.auth import SessionManager, resolve_session_user
from backend.config import (
    Settings,
    is_https_request,
    is_loopback_request,
    is_same_origin_request,
    load_settings,
)
from backend.db import Database
from backend.ig_graph import InstagramGraphClient
from backend.ig_private import InstaPrivateClient
from backend.ig_service import IgService
from backend.instagrapi_queue import InstagrapiQueueManager
from backend.rbac import AuthRequiredError, PermissionDeniedError
from backend.repo_menfess import MenfessRepo
from backend.repo_rbac import RbacRepo
from backend.routers import admin_rbac, audit, auth, ig_auth, ig_content, moderation, overview, waiting

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_PUBLIC_API_PATHS = {"/api/auth/session", "/api/auth/login", "/api/auth/logout"}
_CSP_HEADER = "frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"


def _apply_security_headers(response, request: Request, *, is_api: bool) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = _CSP_HEADER
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if is_api:
        response.headers["Vary"] = "Sec-Fetch-Dest, Sec-Fetch-Mode, Sec-Fetch-Site"
    if is_https_request(request):
        response.headers["Strict-Transport-Security"] = "max-age=300"


def create_app(
    settings: Settings | None = None,
    *,
    repo: MenfessRepo | None = None,
    rbac: RbacRepo | None = None,
    graph: InstagramGraphClient | None = None,
    private: InstaPrivateClient | None = None,
    prewarm: bool = True,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.database_url)
    repo_inst = repo or MenfessRepo(db)
    rbac_inst = rbac if rbac is not None else RbacRepo(db)
    graph_inst = graph or InstagramGraphClient(
        cfg.ig_user_id,
        cfg.ig_access_token,
        cfg.ig_graph_base,
    )
    private_inst = private or InstaPrivateClient(cfg.session_file)
    service = IgService(cfg, repo_inst, graph_inst, private_inst)
    ig_queue = InstagrapiQueueManager(service, rbac_inst)
    auth_mgr = SessionManager(cfg.session_secret, cfg.session_ttl_seconds)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if repo is None:
            try:
                db.open()
            except Exception as exc:
                print(f"[DB] Gagal membuka pool Postgres saat startup: {exc}", file=sys.stderr)
        if rbac is None and db.configured:
            try:
                rbac_inst.ensure_schema_and_seed()
            except Exception as exc:
                print(f"[RBAC] Gagal inisialisasi skema/seed RBAC saat startup: {exc}", file=sys.stderr)
        if prewarm and private is None:
            def _warm() -> None:
                try:
                    private_inst.ensure(cfg.ig_sessionid)
                except Exception:
                    pass

            threading.Thread(target=_warm, name="ig-prewarm", daemon=True).start()
        yield
        ig_queue.stop()
        if repo is None:
            db.close()

    app = FastAPI(
        title="umpomenfess-desk-cms",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.auth = auth_mgr
    app.state.rbac = rbac_inst
    app.state.service = service
    app.state.ig_queue = ig_queue

    @app.exception_handler(AuthRequiredError)
    async def _handle_auth_required(request: Request, exc: AuthRequiredError):
        response = JSONResponse(
            {"ok": False, "error": exc.message, "authRequired": True},
            401,
        )
        _apply_security_headers(response, request, is_api=request.url.path.startswith("/api/"))
        return response

    @app.exception_handler(PermissionDeniedError)
    async def _handle_permission_denied(request: Request, exc: PermissionDeniedError):
        response = JSONResponse(
            {"ok": False, "error": exc.message, "forbidden": True},
            403,
        )
        _apply_security_headers(response, request, is_api=request.url.path.startswith("/api/"))
        return response

    @app.middleware("http")
    async def security_and_auth_middleware(request: Request, call_next):
        path = request.url.path
        is_api = path.startswith("/api/")

        if path == "/health":
            response = await call_next(request)
            _apply_security_headers(response, request, is_api=False)
            return response

        # Fail closed on non-loopback hosts when neither .env auth nor DB RBAC is configured
        auth_ready = cfg.auth_configured or rbac_inst.configured
        if not auth_ready and not is_loopback_request(request):
            response = JSONResponse(
                {"ok": False, "error": "ADMIN_PASSWORD atau DATABASE_URL belum dikonfigurasi di server."},
                503,
            )
            _apply_security_headers(response, request, is_api=is_api)
            return response

        # Fetch Metadata isolation check before auth/session evaluation
        sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
        if is_api and sec_fetch_site == "cross-site":
            response = JSONResponse(
                {"ok": False, "error": "Permintaan lintas situs ditolak."},
                403,
            )
            _apply_security_headers(response, request, is_api=True)
            return response

        if request.method.upper() in _MUTATING_METHODS and not is_same_origin_request(request, cfg.allowed_origins):
            response = JSONResponse({"ok": False, "error": "Origin tidak diizinkan."}, 403)
            _apply_security_headers(response, request, is_api=is_api)
            return response

        if is_api and path not in _PUBLIC_API_PATHS:
            raw_session = auth_mgr.read_session(request)
            principal = resolve_session_user(raw_session, cfg, rbac_inst)
            if principal is None:
                response = JSONResponse(
                    {
                        "ok": False,
                        "error": "Sesi login diperlukan. Silakan masuk terlebih dahulu.",
                        "authRequired": True,
                    },
                    401,
                )
                _apply_security_headers(response, request, is_api=True)
                return response
            request.state.user = principal
            request.state.admin_user = principal.username

        response = await call_next(request)
        _apply_security_headers(response, request, is_api=is_api)
        return response

    app.include_router(auth.router)
    app.include_router(overview.router)
    app.include_router(moderation.router)
    app.include_router(waiting.router)
    app.include_router(ig_content.router)
    app.include_router(ig_auth.router)
    app.include_router(admin_rbac.router)
    app.include_router(audit.router)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(FRONTEND_DIR / "index.html")

    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

    return app


app = create_app()
