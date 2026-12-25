"""Layanan terpadu: orkestrasi Postgres, Graph API v21.0, Instagrapi, dan background jobs."""

from __future__ import annotations

import math
import threading
import time
import traceback
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from backend.config import Settings
from backend.domain import (
    DEFAULT_TAKEDOWN_REASON,
    normalize_permalink,
    normalize_reason,
)
from backend.ig_graph import GraphApiError, InstagramGraphClient
from backend.ig_private import InstaPrivateClient, SessionExpiredError
from backend.repo_menfess import MenfessItem, MenfessRepo

REELS_CACHE_TTL_S = 300.0


class ServiceError(RuntimeError):
    def __init__(self, status: int, message: str, *, session_expired: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.session_expired = session_expired


@dataclass
class PublishJob:
    id: str
    code: str
    via: str
    state: str = "running"  # running | ok | failed
    message: str = ""
    permalink: str | None = None
    media_id: str | None = None
    warning: str | None = None
    session_expired: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "code": self.code,
            "via": self.via,
            "state": self.state,
            "message": self.message,
            "permalink": self.permalink,
            "mediaId": self.media_id,
            "warning": self.warning,
            "sessionExpired": self.session_expired,
        }


class IgService:
    """Koordinator operasi konten IG, publish queue, dan sinkronisasi database."""

    def __init__(
        self,
        settings: Settings,
        repo: MenfessRepo,
        graph: InstagramGraphClient,
        private: InstaPrivateClient,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.graph = graph
        self.private = private
        self._publish_lock = threading.Lock()
        self._active_job: PublishJob | None = None
        self._active_started_at: float = 0.0
        self._jobs: dict[str, PublishJob] = {}
        self._jobs_lock = threading.Lock()
        self._reels_cache: tuple[float, dict[str, Any]] | None = None
        self._reels_lock = threading.Lock()

    def _new_job(self, code: str, via: str) -> PublishJob:
        job = PublishJob(id=uuid.uuid4().hex[:12], code=code, via=via)
        with self._jobs_lock:
            stale = [k for k, v in self._jobs.items() if v.state != "running"][:30]
            for key in stale:
                self._jobs.pop(key, None)
            self._jobs[job.id] = job
        return job

    def get_job(self, job_id: str) -> PublishJob | None:
        with self._jobs_lock:
            return self._jobs.get(job_id)

    def active_jobs_by_code(self) -> dict[str, dict[str, Any]]:
        with self._jobs_lock:
            return {job.code: job.to_dict() for job in self._jobs.values()}

    def publish_busy(self) -> bool:
        return self._publish_lock.locked()

    def active_publish(self) -> dict[str, Any] | None:
        """Job publish yang sedang berjalan (untuk banner & tombol disabled di UI)."""
        job = self._active_job
        if job is None:
            return None
        elapsed = max(0.0, time.monotonic() - self._active_started_at)
        return {**job.to_dict(), "elapsedSeconds": round(elapsed, 1)}

    # ---------- Profile, Quota & Insights ----------
    def get_profile(self) -> dict[str, Any]:
        profile: dict[str, Any] | None = None
        errors: list[str] = []
        if self.graph.configured:
            try:
                profile = self.graph.get_profile()
                profile["source"] = "graph"
            except GraphApiError as exc:
                errors.append(f"Graph API: {exc}")
        if profile is None and self.private.state.ready:
            try:
                profile = self.private.get_profile()
            except Exception as exc:
                errors.append(f"Instagrapi: {exc}")
        return {"profile": profile, "errors": errors}

    def get_quota(self) -> dict[str, Any]:
        graph_quota: dict[str, Any] | None = None
        graph_error: str | None = None
        if self.graph.configured:
            try:
                graph_quota = self.graph.get_publishing_limit()
            except GraphApiError as exc:
                graph_error = str(exc)

        db_stats: dict[str, Any] = {}
        if self.repo.configured:
            try:
                overview = self.repo.get_overview()
                db_stats = {
                    "published24hApi": overview["published24hApi"],
                    "published1hApi": overview["published1hApi"],
                    "quotaBlockedUntil": overview["quotaBlockedUntil"],
                }
            except Exception:
                pass

        return {
            "graph": graph_quota,
            "graphError": graph_error,
            "db": db_stats,
        }

    def get_account_insights(self, period: str = "day") -> dict[str, Any]:
        if not self.graph.configured:
            return {"available": False, "reason": "IG_USER_ID / IG_ACCESS_TOKEN belum diisi.", "metrics": []}
        try:
            data = self.graph.get_account_insights(period=period)
            return {"available": True, **data}
        except GraphApiError as exc:
            return {"available": False, "reason": str(exc), "metrics": []}

    # ---------- Media & Enrichment ----------
    def list_content(
        self,
        source: str = "auto",
        limit: int = 24,
        after: str | None = None,
        *,
        kind: str = "all",
        refresh: bool = False,
    ) -> dict[str, Any]:
        if kind == "reels":
            return self.list_reels(source=source, limit=limit, refresh=refresh)

        result: dict[str, Any] | None = None
        fallback_note: str | None = None

        if source in ("auto", "graph") and self.graph.configured:
            try:
                result = self.graph.list_media(limit=limit, after=after)
            except GraphApiError as exc:
                if source == "graph":
                    raise ServiceError(exc.http_status, str(exc)) from exc
                fallback_note = f"Graph API gagal ({exc}); beralih ke Instagrapi."

        if result is None and source in ("auto", "instagrapi"):
            try:
                result = self.private.list_medias(amount=limit)
            except SessionExpiredError as exc:
                if source == "instagrapi" or not self.graph.configured:
                    raise ServiceError(401, str(exc), session_expired=True) from exc
                raise ServiceError(503, fallback_note or str(exc)) from exc
            except Exception as exc:
                raise ServiceError(502, f"Gagal membaca media IG: {exc}") from exc

        if result is None:
            raise ServiceError(503, "Konfigurasikan Graph API atau login Instagrapi terlebih dahulu.")

        items = result.get("items") or []
        self._attach_db_metadata(items)
        return {
            "items": items,
            "nextCursor": result.get("nextCursor"),
            "source": result.get("source"),
            "note": fallback_note,
        }

    def list_reels(self, source: str = "auto", limit: int = 24, refresh: bool = False) -> dict[str, Any]:
        if source == "auto" and not refresh:
            with self._reels_lock:
                if self._reels_cache is not None:
                    ts, cached = self._reels_cache
                    if (time.monotonic() - ts) < REELS_CACHE_TTL_S:
                        return {**cached, "items": list(cached.get("items") or [])}

        result: dict[str, Any] | None = None
        fallback_note: str | None = None

        if source in ("auto", "instagrapi") and self.private.state.ready:
            try:
                result = self.private.list_reels(amount=limit)
            except SessionExpiredError as exc:
                if source == "instagrapi" or not self.graph.configured:
                    raise ServiceError(401, str(exc), session_expired=True) from exc
                fallback_note = f"Instagrapi Reels gagal ({exc}); beralih ke Graph API."
            except Exception as exc:
                if source == "instagrapi" or not self.graph.configured:
                    raise ServiceError(502, f"Gagal membaca Reels IG: {exc}") from exc
                fallback_note = f"Instagrapi Reels gagal ({exc}); beralih ke Graph API."

        if result is None and source in ("auto", "graph") and self.graph.configured:
            try:
                result = self.graph.list_reels(limit=limit)
            except GraphApiError as exc:
                raise ServiceError(exc.http_status, str(exc)) from exc

        if result is None:
            raise ServiceError(503, "Konfigurasikan Graph API atau login Instagrapi terlebih dahulu.")

        items = result.get("items") or []
        self._attach_db_metadata(items)
        payload = {
            "items": items,
            "nextCursor": None,
            "source": result.get("source"),
            "note": fallback_note,
        }
        if source == "auto":
            with self._reels_lock:
                self._reels_cache = (time.monotonic(), payload)
        return payload

    def _attach_db_metadata(self, items: list[dict[str, Any]]) -> None:
        if not self.repo.configured or not items:
            return
        ids = [str(it.get("id") or "") for it in items if it.get("id")]
        ids += [str(it.get("pk") or "") for it in items if it.get("pk")]
        links = [str(it.get("permalink") or "") for it in items if it.get("permalink")]
        try:
            mapping = self.repo.find_by_media_refs(ids, links)
        except Exception:
            return
        for item in items:
            mid = str(item.get("id") or "")
            pk = str(item.get("pk") or "")
            norm_link = normalize_permalink(item.get("permalink")) or ""
            meta = mapping.get(f"id:{mid}") or mapping.get(f"id:{pk}") or mapping.get(f"link:{norm_link}")
            item["menfess"] = meta

    def get_media_insights(self, media_id: str, media_type: str = "IMAGE") -> dict[str, Any]:
        if self.graph.configured:
            try:
                return self.graph.get_media_insights(media_id, media_type=media_type)
            except GraphApiError as exc:
                graph_err = str(exc)
        else:
            graph_err = "Graph API belum dikonfigurasi."

        if self.private.state.ready:
            try:
                return self.private.get_media_insights(media_id)
            except Exception as exc:
                raise ServiceError(502, f"Insights gagal: {graph_err} | Instagrapi: {exc}") from exc
        raise ServiceError(502, graph_err)

    # ---------- Comments ----------
    def list_comments(self, media_id: str, source: str = "auto") -> dict[str, Any]:
        if source in ("auto", "graph") and self.graph.configured:
            try:
                return {"source": "graph", "comments": self.graph.list_comments(media_id)}
            except GraphApiError as exc:
                if source == "graph":
                    raise ServiceError(exc.http_status, str(exc)) from exc
        try:
            return {"source": "instagrapi", "comments": self.private.list_comments(media_id)}
        except SessionExpiredError as exc:
            raise ServiceError(401, str(exc), session_expired=True) from exc
        except Exception as exc:
            raise ServiceError(502, f"Gagal memuat komentar: {exc}") from exc

    def post_comment(self, media_id: str, text: str, reply_to: str | None = None) -> dict[str, Any]:
        clean = text.strip()
        if not clean:
            raise ServiceError(400, "Isi komentar tidak boleh kosong.")
        if self.graph.configured:
            try:
                res = (
                    self.graph.reply_comment(reply_to, clean)
                    if reply_to
                    else self.graph.post_comment(media_id, clean)
                )
                return {"ok": True, "source": "graph", "id": res.get("id")}
            except GraphApiError as exc:
                if not self.private.state.ready:
                    raise ServiceError(exc.http_status, str(exc)) from exc
        try:
            reply_pk = int(reply_to) if reply_to and reply_to.isdigit() else None
            res = self.private.add_comment(media_id, clean, replied_to_comment_id=reply_pk)
            return {"ok": True, "source": "instagrapi", "id": res.get("id")}
        except SessionExpiredError as exc:
            raise ServiceError(401, str(exc), session_expired=True) from exc
        except Exception as exc:
            raise ServiceError(502, f"Gagal mengirim komentar: {exc}") from exc

    def hide_comment(self, comment_id: str, hide: bool) -> dict[str, Any]:
        if not self.graph.configured:
            raise ServiceError(503, "Hide/unhide komentar memerlukan Graph API.")
        try:
            self.graph.hide_comment(comment_id, hide=hide)
            return {"ok": True, "hidden": hide}
        except GraphApiError as exc:
            raise ServiceError(exc.http_status, str(exc)) from exc

    def delete_comment(self, comment_id: str, media_id: str | None = None) -> dict[str, Any]:
        if self.graph.configured:
            try:
                self.graph.delete_comment(comment_id)
                return {"ok": True, "source": "graph"}
            except GraphApiError as exc:
                if not (self.private.state.ready and media_id):
                    raise ServiceError(exc.http_status, str(exc)) from exc
        if not media_id:
            raise ServiceError(400, "media_id dibutuhkan untuk hapus komentar via Instagrapi.")
        try:
            self.private.delete_comment(media_id, int(comment_id))
            return {"ok": True, "source": "instagrapi"}
        except SessionExpiredError as exc:
            raise ServiceError(401, str(exc), session_expired=True) from exc
        except Exception as exc:
            raise ServiceError(502, f"Gagal menghapus komentar: {exc}") from exc

    # ---------- Media Actions & Delete Content ----------
    def delete_content(
        self,
        media_id: str,
        *,
        method: str = "auto",
        reason: str | None = None,
        permalink: str | None = None,
        code: str | None = None,
        sync_db: bool = True,
    ) -> dict[str, Any]:
        """Hapus postingan IG (Graph API → fallback Instagrapi) lalu sinkronkan ke DB."""
        deleted_via: str | None = None
        graph_reason: str | None = None

        if method not in ("auto", "graph", "instagrapi"):
            raise ServiceError(400, "Metode hapus harus 'auto', 'graph', atau 'instagrapi'.")

        if method in ("auto", "graph"):
            if self.graph.configured:
                try:
                    self.graph.delete_media(media_id)
                    deleted_via = "graph"
                except GraphApiError as exc:
                    graph_reason = str(exc)
                    if method == "graph":
                        raise ServiceError(exc.http_status, f"Graph API menolak delete_content: {exc}") from exc
                    if not exc.unsupported_by_instagram_login and exc.http_status >= 500:
                        raise ServiceError(exc.http_status, graph_reason) from exc
            elif method == "graph":
                raise ServiceError(503, "Graph API belum dikonfigurasi di .env.")

        if deleted_via is None and method in ("auto", "instagrapi"):
            try:
                ok = self.private.delete_media(media_id)
                if not ok:
                    raise ServiceError(502, "Instagrapi mengembalikan gagal saat menghapus media.")
                deleted_via = "instagrapi"
            except SessionExpiredError as exc:
                hint = (
                    "Token Instagram Login tidak mendukung DELETE media dan sesi Instagrapi belum aktif. "
                    "Login Instagrapi di tab Pengaturan & Sesi lalu coba lagi."
                    if graph_reason
                    else str(exc)
                )
                raise ServiceError(401, hint, session_expired=True) from exc
            except ServiceError:
                raise
            except Exception as exc:
                raise ServiceError(502, f"Gagal hapus via Instagrapi: {exc}") from exc

        with self._reels_lock:
            self._reels_cache = None

        takedown_code: str | None = None
        if sync_db and self.repo.configured:
            clean_reason = normalize_reason(reason, DEFAULT_TAKEDOWN_REASON)
            takedown_code = self.repo.mark_takedown(
                media_id=media_id,
                permalink=permalink,
                code=code,
                reason=clean_reason,
            )

        return {
            "ok": True,
            "mediaId": media_id,
            "deletedVia": deleted_via,
            "graphFallbackNote": graph_reason if deleted_via == "instagrapi" and graph_reason else None,
            "dbSynced": bool(takedown_code),
            "takedownCode": takedown_code,
        }

    # ---------- Publish Queue (Waiting Room / Direct Moderation) ----------
    def start_publish_job(
        self,
        code: str,
        *,
        via: str = "instagrapi",
        allowed_statuses: tuple[str, ...] = ("waiting_manual",),
        on_complete: Callable[[PublishJob], None] | None = None,
    ) -> PublishJob:
        if via not in ("instagrapi", "graph"):
            raise ServiceError(400, "Jalur publish harus 'instagrapi' atau 'graph'.")
        if not self.repo.configured:
            raise ServiceError(503, "DATABASE_URL belum diatur di .env.")

        if not self._publish_lock.acquire(blocking=False):
            active = self._active_job
            if active is not None:
                elapsed = int(max(0.0, time.monotonic() - self._active_started_at))
                detail = f" ({active.code} via {active.via}, {elapsed} detik)"
            else:
                detail = ""
            raise ServiceError(
                409,
                f"Masih ada publish lain yang sedang berjalan{detail}. "
                "Tunggu sampai selesai, halaman akan refresh otomatis.",
            )

        try:
            item = self.repo.fetch_by_code(code)
            if item is None:
                raise ServiceError(404, "Item tidak ditemukan.")
            if item.status == "published":
                raise ServiceError(409, "Item ini sudah published.")
            if item.status not in allowed_statuses:
                raise ServiceError(
                    409,
                    f"Status item saat ini '{item.status}', tidak bisa dipublish dari jalur ini. "
                    "Muat ulang daftar untuk melihat status terbaru.",
                )
            if not item.image_urls:
                raise ServiceError(400, "Item belum memiliki gambar hasil render.")
            if via == "instagrapi" and item.is_carousel:
                raise ServiceError(
                    409,
                    "Carousel berisiko memicu logout sesi & checkpoint bila dipublish lewat Instagrapi. "
                    "Gunakan Requeue ke API Resmi saat kuota pulih, atau Upload Manual (HP/Web).",
                )
            if via == "graph" and not self.graph.configured:
                raise ServiceError(503, "Graph API (IG_USER_ID / IG_ACCESS_TOKEN) belum dikonfigurasi.")

            job = self._new_job(item.code, via)
            self._active_job = job
            self._active_started_at = time.monotonic()
            thread = threading.Thread(
                target=self._run_publish_job,
                args=(job, item, allowed_statuses, on_complete),
                name=f"publish-{item.code}",
                daemon=True,
            )
            thread.start()
            return job
        except BaseException:
            self._active_job = None
            self._publish_lock.release()
            raise

    def execute_queued_publish(
        self,
        code: str,
        *,
        on_wait: Callable[[float], None] | None = None,
        on_phase: Callable[[str, str], None] | None = None,
        on_complete: Callable[[PublishJob], None] | None = None,
    ) -> PublishJob:
        """Jalankan satu publish Instagrapi dari auto-queue secara sinkron dengan lock bersama."""
        if on_phase is not None:
            on_phase("menunggu_giliran", "Menunggu giliran publish…")
        self._publish_lock.acquire()
        try:
            item = self.repo.fetch_by_code(code)
            if item is None:
                job = PublishJob(id=uuid.uuid4().hex[:12], code=code, via="instagrapi", state="skipped", message="Item tidak ditemukan di database.")
                self._publish_lock.release()
                return job
            if item.status != "waiting_manual":
                job = PublishJob(
                    id=uuid.uuid4().hex[:12],
                    code=code,
                    via="instagrapi",
                    state="skipped",
                    message=f"Dilewati karena status sudah berubah menjadi '{item.status}'.",
                )
                self._publish_lock.release()
                return job
            if not item.image_urls:
                job = PublishJob(id=uuid.uuid4().hex[:12], code=code, via="instagrapi", state="skipped", message="Item belum memiliki gambar hasil render.")
                self._publish_lock.release()
                return job
            if item.is_carousel:
                job = PublishJob(
                    id=uuid.uuid4().hex[:12],
                    code=code,
                    via="instagrapi",
                    state="skipped",
                    message="Dilewati: carousel tidak diizinkan via Instagrapi.",
                )
                self._publish_lock.release()
                return job

            job = self._new_job(item.code, "instagrapi")
            self._active_job = job
            self._active_started_at = time.monotonic()
        except BaseException:
            self._active_job = None
            if self._publish_lock.locked():
                self._publish_lock.release()
            raise

        self._run_publish_job(
            job,
            item,
            ("waiting_manual",),
            on_complete=on_complete,
            on_wait=on_wait,
            on_phase=on_phase,
        )
        return job

    def _run_publish_job(
        self,
        job: PublishJob,
        item: MenfessItem,
        allowed_statuses: tuple[str, ...],
        on_complete: Callable[[PublishJob], None] | None = None,
        on_wait: Callable[[float], None] | None = None,
        on_phase: Callable[[str, str], None] | None = None,
    ) -> None:
        try:
            try:
                if job.via == "graph":
                    if on_phase is not None:
                        on_phase("mengunggah", "Mengunggah ke Graph API…")
                    media_id, permalink = self.graph.publish_media(item.image_urls, item.caption)
                else:
                    if not self.private.state.ready:
                        if on_phase is not None:
                            on_phase("autentikasi", "Memverifikasi sesi Instagrapi…")
                        self.private.ensure(self.settings.ig_sessionid)

                    def _on_wait(sec: float) -> None:
                        msg = f"Menunggu jeda aman Instagrapi ({math.ceil(sec)} detik)…"
                        job.message = msg
                        if on_phase is not None:
                            on_phase("menunggu_jeda", msg)
                        if on_wait is not None:
                            on_wait(sec)

                    if on_phase is not None:
                        on_phase("mengunggah", "Mengunduh & mengunggah ke Instagram…")
                    media_id, permalink = self.private.publish_media(
                        item.image_urls,
                        item.caption,
                        on_wait=_on_wait,
                    )
                    job.message = ""
            except SessionExpiredError as exc:
                job.state = "failed"
                job.message = str(exc)
                job.session_expired = True
                return
            except Exception as exc:
                traceback.print_exc()
                job.state = "failed"
                job.message = f"{type(exc).__name__}: {exc}"
                try:
                    self.repo.mark_last_error(item.code, allowed_statuses, job.message)
                except Exception:
                    pass
                return

            job.media_id = media_id
            job.permalink = permalink
            try:
                updated = self.repo.mark_published(item.code, allowed_statuses, "manual", permalink, media_id)
            except Exception as exc:
                job.state = "ok"
                job.warning = f"Post tayang di IG, tapi update DB gagal: {exc}"
                return

            if not updated:
                job.state = "failed"
                job.message = "Post tayang, tapi status row berubah di DB."
                return
            job.state = "ok"
        finally:
            self._active_job = None
            if self._publish_lock.locked():
                self._publish_lock.release()
            if on_complete is not None:
                try:
                    on_complete(job)
                except Exception:
                    pass
