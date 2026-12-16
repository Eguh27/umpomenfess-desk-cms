"""Entrypoint utama umpomenfess-desk-cms untuk lokal maupun deploy cloud (PaaS)."""

from __future__ import annotations

import logging
import sys

import uvicorn

from backend.app import app, create_app
from backend.config import load_settings

logger = logging.getLogger("desk-cms")

__all__ = ["app", "create_app", "main"]


def main() -> None:
    cfg = load_settings()
    if not cfg.auth_configured:
        print(
            "[PERINGATAN] ADMIN_PASSWORD / ADMIN_PASSWORD_HASH belum diatur. "
            "Permintaan selain localhost akan ditolak (503).",
            file=sys.stderr,
        )
    if not cfg.session_secret:
        print(
            "[PERINGATAN] SESSION_SECRET kosong; sesi login akan direset setiap server restart.",
            file=sys.stderr,
        )
    print(f"→ umpomenfess-desk-cms berjalan di http://{cfg.host}:{cfg.port}")
    uvicorn.run(
        app,
        host=cfg.host,
        port=cfg.port,
        log_level="info",
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
