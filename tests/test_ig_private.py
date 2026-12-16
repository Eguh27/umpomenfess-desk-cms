"""Unit tests untuk aturan jeda aman Instagrapi (>20 detik) dan list_reels()."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from instagrapi.exceptions import RateLimitError

import backend.ig_private as ig_private
from backend.ig_private import (
    CLIENT_DELAY_RANGE,
    MIN_SAFE_PUBLISH_GAP_S,
    PUBLISH_GAP_MAX_S,
    PUBLISH_GAP_MIN_S,
    THROTTLE_COOLDOWN_S,
    InstaPrivateClient,
)


def test_instagrapi_safety_constants_strictly_above_20s():
    assert MIN_SAFE_PUBLISH_GAP_S > 20.0
    assert PUBLISH_GAP_MIN_S == 60.0
    assert PUBLISH_GAP_MAX_S == 90.0
    assert CLIENT_DELAY_RANGE == [2, 5]

    clamped = InstaPrivateClient(
        Path("/tmp/nonexistent-session.json"),
        publish_gap_min_s=5.0,
        publish_gap_max_s=10.0,
    )
    assert clamped.publish_gap_min_s == MIN_SAFE_PUBLISH_GAP_S
    assert clamped.publish_gap_max_s == MIN_SAFE_PUBLISH_GAP_S


def test_consecutive_publish_waits_randomized_gap_and_notifies(monkeypatch, tmp_path):
    now = 100.0
    slept: list[float] = []
    waited_notices: list[float] = []

    def fake_monotonic() -> float:
        return now

    def fake_sleep(sec: float) -> None:
        nonlocal now
        slept.append(sec)
        now += sec

    def fake_download(url: str, timeout: float = 30.0) -> Path:
        p = tmp_path / "slide.jpg"
        p.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 2048)
        return p

    monkeypatch.setattr(ig_private, "download_image", fake_download)

    class FakeClient:
        username = "umpomenfess"
        user_id = "178414"

        def photo_upload(self, path, caption):
            return SimpleNamespace(pk="111", code="ABC123")

    priv = InstaPrivateClient(
        tmp_path / "session.json",
        publish_gap_min_s=60.0,
        publish_gap_max_s=90.0,
        sleep_fn=fake_sleep,
        monotonic_fn=fake_monotonic,
        uniform_fn=lambda lo, hi: 75.0,
    )
    priv.client = FakeClient()
    priv.state = ig_private.AuthState(username="umpomenfess", user_id="178414", source="sessionid")

    pk1, link1 = priv.publish_media(["https://cdn.example/1.jpg"], "first")
    assert pk1 == "111"
    assert link1 == "https://www.instagram.com/p/ABC123/"
    assert slept == []
    assert priv.cooldown_remaining() == 75.0

    # 10 detik kemudian: harus menunggu sisa 65 detik
    now += 10.0
    pk2, _ = priv.publish_media(
        ["https://cdn.example/2.jpg"],
        "second",
        on_wait=lambda sec: waited_notices.append(sec),
    )
    assert pk2 == "111"
    assert waited_notices == [65.0]
    assert slept == [65.0]


def test_transient_rate_limit_activates_300s_cooldown(monkeypatch, tmp_path):
    now = 50.0

    def fake_download(url: str, timeout: float = 30.0) -> Path:
        p = tmp_path / "slide.jpg"
        p.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 2048)
        return p

    monkeypatch.setattr(ig_private, "download_image", fake_download)

    class ThrottledClient:
        username = "umpomenfess"
        user_id = "178414"

        def photo_upload(self, path, caption):
            raise RateLimitError("Too many requests")

    priv = InstaPrivateClient(
        tmp_path / "session.json",
        monotonic_fn=lambda: now,
    )
    priv.client = ThrottledClient()
    priv.state = ig_private.AuthState(username="umpomenfess", user_id="178414", source="sessionid")

    with pytest.raises(RuntimeError, match=str(int(THROTTLE_COOLDOWN_S))):
        priv.publish_media(["https://cdn.example/1.jpg"], "boom")

    assert priv.cooldown_remaining() == THROTTLE_COOLDOWN_S


def test_list_reels_calls_user_clips_and_normalizes(tmp_path):
    calls: list[tuple[str, int]] = []

    class ReelsClient:
        username = "umpomenfess"
        user_id = "178414"

        def user_clips(self, uid: str, amount: int = 0):
            calls.append((uid, amount))
            return [
                SimpleNamespace(
                    id="999_178414",
                    pk="999",
                    code="REELXYZ",
                    media_type=2,
                    product_type="clips",
                    caption_text="Video reel kampus",
                    thumbnail_url="https://cdn.example/thumb.jpg",
                    video_url="https://cdn.example/video.mp4",
                    resources=[],
                    taken_at=datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc),
                    like_count=42,
                    comment_count=5,
                )
            ]

    priv = InstaPrivateClient(tmp_path / "session.json")
    priv.client = ReelsClient()
    priv.state = ig_private.AuthState(username="umpomenfess", user_id="178414", source="sessionid")

    out = priv.list_reels(amount=12)
    assert calls == [("178414", 12)]
    assert out["source"] == "instagrapi"
    item = out["items"][0]
    assert item["mediaType"] == "VIDEO"
    assert item["mediaProductType"] == "REELS"
    assert item["isReel"] is True
    assert item["mediaUrl"] == "https://cdn.example/thumb.jpg"
    assert item["videoUrl"] == "https://cdn.example/video.mp4"
    assert item["permalink"] == "https://www.instagram.com/reel/REELXYZ/"
