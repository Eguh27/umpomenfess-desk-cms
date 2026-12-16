"""Pemicu repository_dispatch ke repo worker GitHub Actions (best-effort)."""

from __future__ import annotations

import requests


def trigger_worker_dispatch(
    gh_pat: str,
    gh_repo: str = "Eguh27/workers",
    event_type: str = "render-now",
) -> bool:
    token = (gh_pat or "").strip()
    repo = (gh_repo or "Eguh27/workers").strip()
    if not token or not repo:
        return False
    try:
        res = requests.post(
            f"https://api.github.com/repos/{repo}/dispatches",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "umpomenfess-desk-cms",
            },
            json={"event_type": event_type},
            timeout=4.0,
        )
        return res.status_code == 204
    except Exception:
        return False
