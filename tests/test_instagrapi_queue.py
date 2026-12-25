"""Tests untuk Instagrapi Auto-Queue (admin-selected FIFO, monitor telemetry, pause/resume, safety rules)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Settings
from backend.ig_private import AuthState, SessionExpiredError
from backend.repo_menfess import MenfessItem
from tests.test_api import FakeGraph, FakeRepo

ORIGIN = {"Origin": "http://127.0.0.1:8789"}


class ControllablePrivate:
    """Fake InstaPrivateClient yang mendukung simulasi jeda aman, urutan publish, & session expired."""

    def __init__(self, *, simulated_gap: float = 0.0, fail_expired_on: str | None = None) -> None:
        self.state = AuthState(username="umpomenfess", user_id="178414", source="session-file")
        self.published: list[str] = []
        self.simulated_gap = simulated_gap
        self.fail_expired_on = fail_expired_on
        self.last_scheduled_gap: float | None = None
        self.cooldown_remaining: float = 0.0
        self.gate: threading.Event | None = None

    def ensure(self, env_sessionid: str = ""):
        return None

    def publish_rule(self) -> dict[str, Any]:
        return {
            "minGapSeconds": 60,
            "maxGapSeconds": 90,
            "throttleBackoffSeconds": 300,
            "cooldownRemaining": self.cooldown_remaining,
            "lastScheduledGapSeconds": self.last_scheduled_gap,
        }

    def publish_media(self, image_urls: list[str], caption: str, *, on_wait=None) -> tuple[str, str]:
        if self.gate is not None:
            self.gate.wait(timeout=3.0)
        if self.fail_expired_on and self.fail_expired_on in caption:
            raise SessionExpiredError("Sesi Instagram berakhir.")
        if self.published and self.simulated_gap > 0 and on_wait is not None:
            on_wait(self.simulated_gap)
        idx = len(self.published) + 1
        self.published.append(caption)
        self.last_scheduled_gap = 72.0
        return f"PRIV_Q_{idx}", f"https://www.instagram.com/p/QUEUE{idx}/"


def _setup_queue_client(private: ControllablePrivate | None = None):
    repo = FakeRepo()
    repo.items["AA22-BB33"] = MenfessItem(
        code="AA22-BB33",
        content="Post pilihan pertama",
        image_urls=["https://cdn/1.jpg"],
        created_at="2026-12-16T02:10:00+00:00",
        status="waiting_manual",
        slide_count=1,
    )
    repo.items["CC44-DD55"] = MenfessItem(
        code="CC44-DD55",
        content="Post pilihan kedua",
        image_urls=["https://cdn/2.jpg"],
        created_at="2026-12-16T02:20:00+00:00",
        status="waiting_manual",
        slide_count=1,
    )
    repo.items["EE66-FF77"] = MenfessItem(
        code="EE66-FF77",
        content="Post tidak dipilih admin",
        image_urls=["https://cdn/3.jpg"],
        created_at="2026-12-16T02:30:00+00:00",
        status="waiting_manual",
        slide_count=1,
    )
    repo.items["CR88-SL99"] = MenfessItem(
        code="CR88-SL99",
        content="Carousel tidak boleh ke instagrapi",
        image_urls=["https://cdn/c1.jpg", "https://cdn/c2.jpg"],
        created_at="2026-12-16T02:40:00+00:00",
        status="waiting_manual",
        slide_count=2,
    )

    priv = private or ControllablePrivate(simulated_gap=68.0)
    settings = Settings(
        "",
        "178414",
        "tok",
        "https://graph.instagram.com/v21.0",
        "",
        "",
        "Eguh27/workers",
        Path("/tmp/s.json"),
        8789,
        admin_username="admin",
        admin_password="secret-pass",
        session_secret="test-signing-secret",
    )
    app = create_app(settings, repo=repo, graph=FakeGraph(), private=priv, prewarm=False)
    client = TestClient(app, base_url="http://127.0.0.1:8789")
    login = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "secret-pass"},
        headers=ORIGIN,
    )
    assert login.status_code == 200
    return client, repo, priv


def _wait_queue_idle(client: TestClient, timeout: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        res = client.get("/api/waiting/queue")
        assert res.status_code == 200
        last = res.json()["queue"]
        if not last["active"] or (last["paused"] and not last["running"]):
            return last
        time.sleep(0.03)
    return last


def test_admin_selected_auto_queue_publishes_fifo_and_tracks_gap():
    client, repo, priv = _setup_queue_client(ControllablePrivate(simulated_gap=74.0))

    # Carousel ditolak
    bad = client.post("/api/waiting/CR88-SL99/queue", headers=ORIGIN)
    assert bad.status_code == 409
    assert "Carousel" in bad.json()["error"]

    # Pause sebentar supaya kita bisa enqueue 2 item sekaligus dan verifikasi duplikat
    assert client.post("/api/waiting/queue/pause", headers=ORIGIN).status_code == 200
    r1 = client.post("/api/waiting/AA22-BB33/queue", headers=ORIGIN)
    assert r1.status_code == 200
    assert r1.json()["queue"]["queuedCodes"] == ["AA22-BB33"]

    dup = client.post("/api/waiting/AA22-BB33/queue", headers=ORIGIN)
    assert dup.status_code == 409

    r2 = client.post("/api/waiting/CC44-DD55/queue", headers=ORIGIN)
    assert r2.status_code == 200
    assert r2.json()["queue"]["queuedCodes"] == ["AA22-BB33", "CC44-DD55"]

    # Resume -> keduanya diproses berurutan, sedangkan EE66-FF77 tidak disentuh
    assert client.post("/api/waiting/queue/resume", headers=ORIGIN).status_code == 200
    q = _wait_queue_idle(client)

    assert q["publishedCount"] == 2
    assert q["failedCount"] == 0
    assert q["pendingCount"] == 0
    assert q["lastPublishedAt"] is not None
    assert q["lastGapSeconds"] == 74.0
    assert len(q["history"]) == 2
    assert q["history"][0]["code"] == "CC44-DD55"
    assert q["history"][0]["gapSeconds"] == 74.0
    assert q["history"][1]["code"] == "AA22-BB33"
    assert q["history"][1]["gapSeconds"] == 0.0

    assert repo.items["AA22-BB33"].status == "published"
    assert repo.items["AA22-BB33"].published_via == "manual"
    assert repo.items["CC44-DD55"].status == "published"
    assert repo.items["EE66-FF77"].status == "waiting_manual"
    assert len(priv.published) == 2

    # Clear history mereset penghitung sesi
    cleared = client.post("/api/waiting/queue/clear-history", headers=ORIGIN)
    assert cleared.status_code == 200
    assert cleared.json()["queue"]["publishedCount"] == 0
    assert cleared.json()["queue"]["history"] == []


def test_queue_remove_and_clear_pending():
    client, repo, _ = _setup_queue_client()
    assert client.post("/api/waiting/queue/pause", headers=ORIGIN).status_code == 200
    assert client.post("/api/waiting/AA22-BB33/queue", headers=ORIGIN).status_code == 200
    assert client.post("/api/waiting/CC44-DD55/queue", headers=ORIGIN).status_code == 200
    assert client.post("/api/waiting/EE66-FF77/queue", headers=ORIGIN).status_code == 200

    rem = client.delete("/api/waiting/queue/CC44-DD55", headers=ORIGIN)
    assert rem.status_code == 200
    assert rem.json()["queue"]["queuedCodes"] == ["AA22-BB33", "EE66-FF77"]

    clr = client.post("/api/waiting/queue/clear", headers=ORIGIN)
    assert clr.status_code == 200
    assert clr.json()["removed"] == 2
    assert clr.json()["queue"]["pendingCount"] == 0
    assert repo.items["AA22-BB33"].status == "waiting_manual"


def test_queue_auto_pauses_on_session_expired():
    priv = ControllablePrivate(fail_expired_on="Post pilihan pertama")
    client, repo, _ = _setup_queue_client(priv)

    assert client.post("/api/waiting/queue/pause", headers=ORIGIN).status_code == 200
    assert client.post("/api/waiting/AA22-BB33/queue", headers=ORIGIN).status_code == 200
    assert client.post("/api/waiting/CC44-DD55/queue", headers=ORIGIN).status_code == 200
    assert client.post("/api/waiting/queue/resume", headers=ORIGIN).status_code == 200

    q = _wait_queue_idle(client)
    assert q["paused"] is True
    assert "sesi Instagrapi" in (q["pauseReason"] or "")
    assert q["failedCount"] == 1
    # Item kedua tetap aman di antrean menunggu login ulang
    assert q["queuedCodes"] == ["CC44-DD55"]
    assert repo.items["CC44-DD55"].status == "waiting_manual"


def test_wait_publish_gap_does_not_block_publish_rule_or_cooldown():
    """Regresi: saat worker tidur menunggu jeda aman 60-90 dtk, publish_rule() & cooldown_remaining() tidak boleh ikut terkunci."""
    from backend.ig_private import InstaPrivateClient

    started_sleep = threading.Event()
    release_sleep = threading.Event()

    def _blocking_sleep(_sec: float) -> None:
        started_sleep.set()
        release_sleep.wait(timeout=3.0)

    priv = InstaPrivateClient(Path("/tmp/nonexistent-session.json"), sleep_fn=_blocking_sleep)
    priv._schedule_next_gap(throttled=False)

    worker = threading.Thread(target=priv._wait_publish_gap, daemon=True)
    worker.start()
    assert started_sleep.wait(timeout=1.0)

    t0 = time.monotonic()
    rule = priv.publish_rule()
    rem = priv.cooldown_remaining()
    elapsed = time.monotonic() - t0

    release_sleep.set()
    worker.join(timeout=1.0)

    assert elapsed < 0.2
    assert rule["cooldownRemaining"] > 0
    assert rem > 0

