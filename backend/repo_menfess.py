"""Repository Postgres untuk antrean moderasi, waiting list, dan sinkronisasi konten IG."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from backend.db import Database
from backend.domain import (
    as_config_dict,
    caption_for,
    classify_waiting_cause,
    extract_image_urls,
    extract_pinterest_sources,
    has_pinterest_image_slide,
    normalize_permalink,
    resolve_slide_count,
)

_COLUMNS = (
    "submission_code, content, image_url, custom_config, created_at, queued_at, "
    "last_error, status, template, bg_preset, publish_attempts, ig_media_id, "
    "ig_permalink, published_via, published_at"
)


@dataclass
class MenfessItem:
    code: str
    content: str
    image_urls: list[str]
    created_at: str
    queued_at: str | None = None
    last_error: str | None = None
    status: str = ""
    template: str = "langit"
    bg_preset: str | None = None
    from_field: str = ""
    to_field: str = ""
    decors: list[str] = field(default_factory=list)
    pinterest_sources: list[dict[str, str]] = field(default_factory=list)
    slide_count: int = 1
    attempts: int = 0
    ig_media_id: str | None = None
    ig_permalink: str | None = None
    published_via: str | None = None
    published_at: str | None = None

    @property
    def caption(self) -> str:
        return caption_for(self.content)

    @property
    def is_carousel(self) -> bool:
        return len(self.image_urls) > 1 or self.slide_count > 1

    def to_public(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "content": self.content,
            "caption": self.caption,
            "imageUrls": self.image_urls,
            "thumbnail": self.image_urls[0] if self.image_urls else None,
            "slideCount": max(self.slide_count, len(self.image_urls) or 1),
            "isCarousel": self.is_carousel,
            "createdAt": self.created_at,
            "queuedAt": self.queued_at,
            "lastError": self.last_error,
            "status": self.status,
            "template": self.template,
            "bgPreset": self.bg_preset,
            "from": self.from_field,
            "to": self.to_field,
            "decors": self.decors,
            "pinterestSources": self.pinterest_sources,
            "attempts": self.attempts,
            "cause": classify_waiting_cause(self.last_error, self.attempts),
            "igMediaId": self.ig_media_id,
            "igPermalink": self.ig_permalink,
            "publishedVia": self.published_via,
            "publishedAt": self.published_at,
            "chars": len(self.content),
        }


def _iso(val: Any) -> str | None:
    if val is None:
        return None
    return val.isoformat() if hasattr(val, "isoformat") else str(val)


def _row_to_item(row: tuple[Any, ...]) -> MenfessItem:
    (
        code,
        content,
        image_url,
        custom_config,
        created_at,
        queued_at,
        last_error,
        status,
        template,
        bg_preset,
        attempts,
        ig_media_id,
        ig_permalink,
        published_via,
        published_at,
    ) = row
    cfg = as_config_dict(custom_config)
    urls = extract_image_urls(image_url, cfg)
    slide_count = resolve_slide_count(cfg, image_url)
    decors = cfg.get("decors")
    return MenfessItem(
        code=str(code or ""),
        content=str(content or ""),
        image_urls=urls,
        created_at=_iso(created_at) or "",
        queued_at=_iso(queued_at),
        last_error=str(last_error) if last_error else None,
        status=str(status or ""),
        template=str(template or "langit"),
        bg_preset=str(bg_preset) if bg_preset else None,
        from_field=str(cfg["from"]) if isinstance(cfg.get("from"), str) else "",
        to_field=str(cfg["to"]) if isinstance(cfg.get("to"), str) else "",
        decors=[str(d) for d in decors] if isinstance(decors, Sequence) and not isinstance(decors, str) else [],
        pinterest_sources=extract_pinterest_sources(cfg),
        slide_count=slide_count,
        attempts=int(attempts or 0),
        ig_media_id=str(ig_media_id) if ig_media_id else None,
        ig_permalink=str(ig_permalink) if ig_permalink else None,
        published_via=str(published_via) if published_via else None,
        published_at=_iso(published_at),
    )


class MenfessRepo:
    """Operasi database tabel `menfess` dan `worker_state`."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @property
    def configured(self) -> bool:
        return self._db.configured

    def ping(self) -> bool:
        return self._db.ping()

    def get_quota_blocked_until(self) -> str | None:
        state_rows = self._db.query(
            "SELECT quota_blocked_until FROM worker_state WHERE id = 'default' LIMIT 1"
        )
        return _iso(state_rows[0][0]) if state_rows else None

    def get_overview(self) -> dict[str, Any]:
        counts_rows = self._db.query(
            "SELECT status, count(*)::int FROM menfess GROUP BY status"
        )
        counts = {
            "queued": 0,
            "rendering": 0,
            "pending_image_review": 0,
            "rendered": 0,
            "publishing": 0,
            "waiting_manual": 0,
            "published": 0,
            "failed": 0,
        }
        for status, count in counts_rows:
            counts[str(status)] = int(count)

        quota_rows = self._db.query(
            """
            SELECT
              count(*) FILTER (WHERE published_at > now() - interval '24 hours')::int,
              count(*) FILTER (WHERE published_at > now() - interval '1 hour')::int
            FROM menfess
            WHERE status = 'published' AND published_via = 'api'
            """
        )
        pub_24h, pub_1h = quota_rows[0] if quota_rows else (0, 0)

        blocked_until = self.get_quota_blocked_until()
        return {
            "counts": counts,
            "published24hApi": int(pub_24h or 0),
            "published1hApi": int(pub_1h or 0),
            "quotaBlockedUntil": blocked_until,
        }

    def _reset_waitroom_state_if_empty(self) -> None:
        rows = self._db.query(
            "SELECT count(*)::int FROM menfess WHERE status = 'waiting_manual'"
        )
        remaining = int(rows[0][0]) if rows else 0
        if remaining == 0:
            self._db.query(
                """
                UPDATE worker_state
                   SET quota_blocked_until = NULL,
                       last_notified_at = NULL,
                       updated_at = now()
                 WHERE id = 'default'
                """
            )

    def fetch_by_code(self, code: str) -> MenfessItem | None:
        rows = self._db.query(
            f"SELECT {_COLUMNS} FROM menfess WHERE submission_code = %s LIMIT 1",
            (code,),
        )
        return _row_to_item(rows[0]) if rows else None

    def list_pending_moderation(self) -> list[MenfessItem]:
        rows = self._db.query(
            f"""
            SELECT {_COLUMNS}
              FROM menfess
             WHERE status = 'pending_image_review'
             ORDER BY queued_at ASC NULLS LAST, created_at ASC
            """
        )
        items = [_row_to_item(r) for r in rows]
        return [it for it in items if it.pinterest_sources or has_pinterest_image_slide({"slide_items": [{"type": "pinterest", "imageUrl": s["imageUrl"]} for s in it.pinterest_sources]})]

    def accept_moderation(self, code: str) -> bool:
        rows = self._db.query(
            """
            UPDATE menfess
               SET status = 'rendered',
                   last_error = NULL,
                   queued_at = now(),
                   updated_at = now()
             WHERE submission_code = %s
               AND status = 'pending_image_review'
            RETURNING id
            """,
            (code,),
        )
        return bool(rows)

    def decline_moderation(self, code: str, reason: str) -> bool:
        rows = self._db.query(
            """
            UPDATE menfess
               SET status = 'failed',
                   last_error = %s,
                   updated_at = now()
             WHERE submission_code = %s
               AND status = 'pending_image_review'
            RETURNING id
            """,
            (reason[:500], code),
        )
        return bool(rows)

    def list_waiting_manual(self) -> list[MenfessItem]:
        rows = self._db.query(
            f"""
            SELECT {_COLUMNS}
              FROM menfess
             WHERE status = 'waiting_manual'
             ORDER BY queued_at ASC NULLS LAST, created_at ASC
            """
        )
        return [_row_to_item(r) for r in rows]

    def mark_published(
        self,
        code: str,
        allowed_statuses: tuple[str, ...],
        via: str,
        permalink: str | None,
        media_id: str | None,
    ) -> bool:
        rows = self._db.query(
            """
            UPDATE menfess
               SET status = 'published',
                   published_via = %s,
                   published_at = now(),
                   ig_permalink = coalesce(%s, ig_permalink),
                   ig_media_id = coalesce(%s, ig_media_id),
                   last_error = NULL,
                   updated_at = now()
             WHERE submission_code = %s
               AND status = ANY(%s)
            RETURNING id
            """,
            (via, permalink, media_id, code, list(allowed_statuses)),
        )
        if rows:
            self._reset_waitroom_state_if_empty()
        return bool(rows)

    def mark_last_error(self, code: str, allowed_statuses: tuple[str, ...], reason: str) -> None:
        self._db.query(
            """
            UPDATE menfess
               SET last_error = %s, updated_at = now()
             WHERE submission_code = %s AND status = ANY(%s)
            """,
            (reason[:500], code, list(allowed_statuses)),
        )

    def reject_waiting(self, code: str, reason: str) -> bool:
        rows = self._db.query(
            """
            UPDATE menfess
               SET status = 'failed',
                   last_error = %s,
                   updated_at = now()
             WHERE submission_code = %s
               AND status = 'waiting_manual'
            RETURNING id
            """,
            (reason[:500], code),
        )
        if rows:
            self._reset_waitroom_state_if_empty()
        return bool(rows)

    def reject_waiting_bulk(self, codes: list[str], reason: str) -> list[str]:
        clean_codes = list(dict.fromkeys(c for c in codes if c))
        if not clean_codes:
            return []
        rows = self._db.query(
            """
            UPDATE menfess
               SET status = 'failed',
                   last_error = %s,
                   updated_at = now()
             WHERE submission_code = ANY(%s)
               AND status = 'waiting_manual'
            RETURNING submission_code
            """,
            (reason[:500], clean_codes),
        )
        failed = [str(r[0]) for r in rows]
        if failed:
            self._reset_waitroom_state_if_empty()
        return failed

    def requeue_waiting(self, code: str) -> bool:
        rows = self._db.query(
            """
            UPDATE menfess
               SET status = 'rendered',
                   queued_at = now(),
                   last_error = NULL,
                   published_via = NULL,
                   updated_at = now()
             WHERE submission_code = %s
               AND status = 'waiting_manual'
            RETURNING id
            """,
            (code,),
        )
        if rows:
            self._reset_waitroom_state_if_empty()
        return bool(rows)

    def find_by_media_refs(
        self,
        media_ids: list[str],
        permalinks: list[str],
    ) -> dict[str, dict[str, Any]]:
        """Petakan ig_media_id dan permalink ke metadata menfess di Postgres."""
        clean_ids = [m for m in media_ids if m]
        clean_links = list({p for p in (normalize_permalink(l) or l for l in permalinks) if p})
        if not clean_ids and not clean_links:
            return {}

        rows = self._db.query(
            """
            SELECT submission_code, template, status, published_via,
                   ig_media_id, ig_permalink, created_at
              FROM menfess
             WHERE (ig_media_id = ANY(%s))
                OR (ig_permalink = ANY(%s))
                OR (rtrim(ig_permalink, '/') || '/' = ANY(%s))
            """,
            (clean_ids or [""], permalinks or [""], clean_links or [""]),
        )
        by_ref: dict[str, dict[str, Any]] = {}
        for code, template, status, via, mid, link, created_at in rows:
            meta = {
                "submissionCode": str(code),
                "template": str(template or ""),
                "dbStatus": str(status or ""),
                "publishedVia": str(via) if via else None,
                "createdAt": _iso(created_at),
            }
            if mid:
                by_ref[f"id:{mid}"] = meta
            if link:
                norm = normalize_permalink(str(link)) or str(link)
                by_ref[f"link:{norm}"] = meta
        return by_ref

    def mark_takedown(
        self,
        media_id: str | None = None,
        permalink: str | None = None,
        code: str | None = None,
        reason: str = "dihapus admin dari Instagram",
    ) -> str | None:
        """Sinkronkan takedown konten IG ke Postgres agar hilang dari papan publik."""
        clauses: list[str] = []
        params: list[Any] = [reason[:500]]
        if code:
            clauses.append("submission_code = %s")
            params.append(code)
        if media_id:
            clauses.append("ig_media_id = %s")
            params.append(media_id)
        if permalink:
            norm = normalize_permalink(permalink) or permalink
            clauses.append("(ig_permalink = %s OR rtrim(ig_permalink, '/') || '/' = %s)")
            params.extend([permalink, norm])
        if not clauses:
            return None

        where_sql = " OR ".join(clauses)
        rows = self._db.query(
            f"""
            UPDATE menfess
               SET status = 'failed',
                   last_error = %s,
                   ig_permalink = NULL,
                   updated_at = now()
             WHERE ({where_sql})
            RETURNING submission_code
            """,
            tuple(params),
        )
        return str(rows[0][0]) if rows else None
