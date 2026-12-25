"""Manajer Auto-Queue khusus Instagrapi untuk item Waiting List yang dipilih admin."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from backend.ig_service import IgService, PublishJob, ServiceError
from backend.rbac import UserPrincipal
from backend.repo_rbac import RbacRepo

MAX_HISTORY_ITEMS = 50
_PREVIEW_LEN = 72


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _preview(text: str) -> str:
    clean = " ".join((text or "").split())
    return f"{clean[:_PREVIEW_LEN - 1]}…" if len(clean) > _PREVIEW_LEN else clean


@dataclass
class QueueEntry:
    code: str
    content_preview: str
    added_at: str
    added_by: str
    user: UserPrincipal
    ip_address: str = ""

    def to_public(self, position: int) -> dict[str, Any]:
        return {
            "code": self.code,
            "position": position,
            "contentPreview": self.content_preview,
            "addedAt": self.added_at,
            "addedBy": self.added_by,
        }


@dataclass
class ActiveQueueEntry:
    code: str
    content_preview: str
    started_at: str
    started_mono: float
    added_by: str
    phase: str = "menunggu_giliran"
    message: str = "Menyiapkan publish…"
    waited_seconds: float = 0.0

    def to_public(self) -> dict[str, Any]:
        elapsed = max(0.0, time.monotonic() - self.started_mono)
        return {
            "code": self.code,
            "contentPreview": self.content_preview,
            "startedAt": self.started_at,
            "addedBy": self.added_by,
            "phase": self.phase,
            "message": self.message,
            "waitedSeconds": round(self.waited_seconds, 1),
            "elapsedSeconds": round(elapsed, 1),
        }


@dataclass
class QueueHistoryEntry:
    code: str
    content_preview: str
    state: str  # ok | failed | skipped
    message: str
    permalink: str | None
    media_id: str | None
    warning: str | None
    finished_at: str
    gap_seconds: float
    duration_seconds: float
    added_by: str

    def to_public(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "contentPreview": self.content_preview,
            "state": self.state,
            "message": self.message,
            "permalink": self.permalink,
            "mediaId": self.media_id,
            "warning": self.warning,
            "finishedAt": self.finished_at,
            "gapSeconds": round(self.gap_seconds, 1),
            "durationSeconds": round(self.duration_seconds, 1),
            "addedBy": self.added_by,
        }


class InstagrapiQueueManager:
    """Antrean FIFO di memori untuk publish Instagrapi yang dipilih admin dari Waiting List."""

    def __init__(self, service: IgService, rbac: RbacRepo) -> None:
        self._service = service
        self._rbac = rbac
        self._cond = threading.Condition()
        self._queue: list[QueueEntry] = []
        self._current: ActiveQueueEntry | None = None
        self._history: list[QueueHistoryEntry] = []
        self._paused: bool = False
        self._pause_reason: str | None = None
        self._published_count: int = 0
        self._failed_count: int = 0
        self._skipped_count: int = 0
        self._last_published_at: str | None = None
        self._last_gap_seconds: float | None = None
        self._stopped: bool = False
        self._worker: threading.Thread | None = None

    def _ensure_worker_locked(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(
            target=self._worker_loop,
            name="instagrapi-auto-queue",
            daemon=True,
        )
        self._worker.start()

    def stop(self) -> None:
        with self._cond:
            self._stopped = True
            self._cond.notify_all()

    def enqueue(self, code: str, *, user: UserPrincipal, ip_address: str = "") -> dict[str, Any]:
        if not self._service.repo.configured:
            raise ServiceError(503, "DATABASE_URL belum diatur di .env.")

        item = self._service.repo.fetch_by_code(code)
        if item is None:
            raise ServiceError(404, "Item tidak ditemukan.")
        if item.status == "published":
            raise ServiceError(409, "Item ini sudah published.")
        if item.status != "waiting_manual":
            raise ServiceError(
                409,
                f"Status item saat ini '{item.status}', hanya item Waiting List yang bisa masuk antrean Instagrapi.",
            )
        if not item.image_urls:
            raise ServiceError(400, "Item belum memiliki gambar hasil render.")
        if item.is_carousel:
            raise ServiceError(
                409,
                "Carousel berisiko memicu logout sesi & checkpoint bila dipublish lewat Instagrapi. "
                "Gunakan Requeue ke API Resmi saat kuota pulih, atau Upload Manual (HP/Web).",
            )

        with self._cond:
            if self._current is not None and self._current.code == code:
                raise ServiceError(409, f"{code} sedang diproses oleh antrean Instagrapi.")
            if any(entry.code == code for entry in self._queue):
                raise ServiceError(409, f"{code} sudah ada di antrean Instagrapi.")

            self._queue.append(
                QueueEntry(
                    code=item.code,
                    content_preview=_preview(item.content),
                    added_at=_now_iso(),
                    added_by=user.username,
                    user=user,
                    ip_address=ip_address,
                )
            )
            self._ensure_worker_locked()
            self._cond.notify_all()
        return self.snapshot()

    def remove(self, code: str) -> dict[str, Any]:
        with self._cond:
            if self._current is not None and self._current.code == code:
                raise ServiceError(409, f"{code} sedang diproses sehingga tidak bisa dihapus dari antrean.")
            before = len(self._queue)
            self._queue = [entry for entry in self._queue if entry.code != code]
            if len(self._queue) == before:
                raise ServiceError(404, f"{code} tidak ada di antrean Instagrapi.")
        return self.snapshot()

    def pause(self, reason: str | None = None) -> dict[str, Any]:
        with self._cond:
            self._paused = True
            self._pause_reason = (reason or "").strip() or "Dijeda oleh admin."
        return self.snapshot()

    def resume(self) -> dict[str, Any]:
        with self._cond:
            self._paused = False
            self._pause_reason = None
            if self._queue:
                self._ensure_worker_locked()
            self._cond.notify_all()
        return self.snapshot()

    def clear_pending(self) -> tuple[int, dict[str, Any]]:
        with self._cond:
            removed = len(self._queue)
            self._queue.clear()
        return removed, self.snapshot()

    def clear_history(self) -> dict[str, Any]:
        with self._cond:
            self._history.clear()
            self._published_count = 0
            self._failed_count = 0
            self._skipped_count = 0
            self._last_published_at = None
            self._last_gap_seconds = None
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        rule = self._service.private.publish_rule()
        with self._cond:
            return self._snapshot_locked(rule)

    def _snapshot_locked(self, rule: dict[str, Any] | None = None) -> dict[str, Any]:
        pending_count = len(self._queue)
        completed_count = self._published_count + self._failed_count + self._skipped_count
        running_count = 1 if self._current is not None else 0
        total_batch = completed_count + running_count + pending_count
        return {
            "paused": self._paused,
            "pauseReason": self._pause_reason,
            "running": self._current is not None,
            "active": self._current is not None or pending_count > 0,
            "pendingCount": pending_count,
            "publishedCount": self._published_count,
            "failedCount": self._failed_count,
            "skippedCount": self._skipped_count,
            "completedCount": completed_count,
            "totalBatch": total_batch,
            "lastPublishedAt": self._last_published_at,
            "lastGapSeconds": round(self._last_gap_seconds, 1) if self._last_gap_seconds is not None else None,
            "rule": rule if rule is not None else self._service.private.publish_rule(),
            "current": self._current.to_public() if self._current is not None else None,
            "queue": [entry.to_public(idx + 1) for idx, entry in enumerate(self._queue)],
            "queuedCodes": [entry.code for entry in self._queue],
            "history": [h.to_public() for h in self._history],
        }

    def _worker_loop(self) -> None:
        while True:
            with self._cond:
                while not self._stopped and (self._paused or not self._queue):
                    self._cond.wait()
                if self._stopped:
                    return
                entry = self._queue.pop(0)
                active = ActiveQueueEntry(
                    code=entry.code,
                    content_preview=entry.content_preview,
                    started_at=_now_iso(),
                    started_mono=time.monotonic(),
                    added_by=entry.added_by,
                )
                self._current = active

            waited_gap = 0.0

            def _on_wait(sec: float) -> None:
                nonlocal waited_gap
                waited_gap = max(waited_gap, float(sec))
                with self._cond:
                    if self._current is active:
                        active.waited_seconds = waited_gap

            def _on_phase(phase: str, message: str) -> None:
                with self._cond:
                    if self._current is active:
                        active.phase = phase
                        active.message = message

            def _audit(job: PublishJob) -> None:
                if job.state == "skipped":
                    return
                ok = job.state == "ok"
                self._rbac.write_audit(
                    "menfess",
                    entry.user,
                    "menfess.publish",
                    submission_code=job.code,
                    target_id=job.media_id or job.id,
                    status="success" if ok else "failed",
                    detail={
                        "source": "waiting_auto_queue",
                        "via": job.via,
                        "ig_media_id": job.media_id,
                        "ig_permalink": job.permalink,
                        "warning": job.warning,
                        "gap_seconds": round(waited_gap, 1),
                        "error": None if ok else job.message,
                    },
                    ip_address=entry.ip_address,
                )

            job = self._service.execute_queued_publish(
                entry.code,
                on_wait=_on_wait,
                on_phase=_on_phase,
                on_complete=_audit,
            )

            finished_at = _now_iso()
            duration = max(0.0, time.monotonic() - active.started_mono)
            rule_after = self._service.private.publish_rule()
            scheduled_gap = rule_after.get("lastScheduledGapSeconds")

            with self._cond:
                self._current = None
                if job.state == "ok":
                    self._published_count += 1
                    self._last_published_at = finished_at
                    self._last_gap_seconds = (
                        waited_gap if waited_gap > 0 else (float(scheduled_gap) if scheduled_gap is not None else 0.0)
                    )
                elif job.state == "skipped":
                    self._skipped_count += 1
                else:
                    self._failed_count += 1
                    if job.session_expired:
                        self._paused = True
                        self._pause_reason = (
                            "Antrean dijeda otomatis karena sesi Instagrapi berakhir. "
                            "Login ulang di Pengaturan & Sesi lalu klik Lanjutkan."
                        )

                self._history.insert(
                    0,
                    QueueHistoryEntry(
                        code=entry.code,
                        content_preview=entry.content_preview,
                        state=job.state,
                        message=job.message,
                        permalink=job.permalink,
                        media_id=job.media_id,
                        warning=job.warning,
                        finished_at=finished_at,
                        gap_seconds=waited_gap,
                        duration_seconds=duration,
                        added_by=entry.added_by,
                    ),
                )
                if len(self._history) > MAX_HISTORY_ITEMS:
                    del self._history[MAX_HISTORY_ITEMS:]
