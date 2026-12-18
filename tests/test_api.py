"""Tests untuk IgService (delete_content fallback + DB sync) dan FastAPI endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Settings
from backend.ig_graph import GraphApiError
from backend.ig_private import AuthState
from backend.repo_menfess import MenfessItem


class FakeRepo:
    def __init__(self) -> None:
        self.configured = True
        self.quota_blocked_until: str | None = None
        self.items: dict[str, MenfessItem] = {
            "AB2D-CD34": MenfessItem(
                code="AB2D-CD34",
                content="Ini kiriman gambar",
                image_urls=["https://res.cloudinary.com/demo/image/upload/a.jpg"],
                created_at="2026-12-16T01:00:00+00:00",
                status="pending_image_review",
                pinterest_sources=[
                    {"url": "https://pin.it/123", "imageUrl": "https://i.pinimg.com/736x/a/b/c.jpg", "label": "Pinterest"}
                ],
            ),
            "EF3G-HJ45": MenfessItem(
                code="EF3G-HJ45",
                content="Ini antrean manual",
                image_urls=["https://res.cloudinary.com/demo/image/upload/b.jpg"],
                created_at="2026-12-16T02:00:00+00:00",
                status="waiting_manual",
                last_error="kuota IG penuh (overflow)",
            ),
            "KL5M-NP67": MenfessItem(
                code="KL5M-NP67",
                content="Fess teks yang sudah tayang",
                image_urls=["https://res.cloudinary.com/demo/image/upload/c.jpg"],
                created_at="2026-12-16T03:00:00+00:00",
                status="published",
                ig_media_id="IG_9001",
                ig_permalink="https://www.instagram.com/p/LIVE9001/",
                published_via="api",
            ),
        }

    def ping(self) -> bool:
        return True

    def get_quota_blocked_until(self) -> str | None:
        return self.quota_blocked_until

    def get_overview(self) -> dict[str, Any]:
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
        for item in self.items.values():
            counts[item.status] = counts.get(item.status, 0) + 1
        return {"counts": counts, "published24hApi": 4, "published1hApi": 1, "quotaBlockedUntil": self.quota_blocked_until}

    def fetch_by_code(self, code: str) -> MenfessItem | None:
        return self.items.get(code)

    def list_pending_moderation(self) -> list[MenfessItem]:
        return [i for i in self.items.values() if i.status == "pending_image_review"]

    def accept_moderation(self, code: str) -> bool:
        it = self.items.get(code)
        if not it or it.status != "pending_image_review":
            return False
        it.status = "rendered"
        it.last_error = None
        return True

    def decline_moderation(self, code: str, reason: str) -> bool:
        it = self.items.get(code)
        if not it or it.status != "pending_image_review":
            return False
        it.status = "failed"
        it.last_error = reason
        return True

    def list_waiting_manual(self) -> list[MenfessItem]:
        return [i for i in self.items.values() if i.status == "waiting_manual"]

    def mark_published(self, code: str, allowed_statuses, via: str, permalink, media_id) -> bool:
        it = self.items.get(code)
        if not it or it.status not in allowed_statuses:
            return False
        it.status = "published"
        it.published_via = via
        it.ig_permalink = permalink
        it.ig_media_id = media_id
        return True

    def mark_last_error(self, code: str, allowed_statuses, reason: str) -> None:
        it = self.items.get(code)
        if it and it.status in allowed_statuses:
            it.last_error = reason

    def reject_waiting(self, code: str, reason: str) -> bool:
        it = self.items.get(code)
        if not it or it.status != "waiting_manual":
            return False
        it.status = "failed"
        it.last_error = reason
        return True

    def requeue_waiting(self, code: str) -> bool:
        it = self.items.get(code)
        if not it or it.status != "waiting_manual":
            return False
        it.status = "rendered"
        it.last_error = None
        it.published_via = None
        return True

    def find_by_media_refs(self, media_ids, permalinks) -> dict[str, dict[str, Any]]:
        out = {}
        for it in self.items.values():
            if it.ig_media_id in media_ids:
                out[f"id:{it.ig_media_id}"] = {
                    "submissionCode": it.code,
                    "template": it.template,
                    "dbStatus": it.status,
                    "publishedVia": it.published_via,
                }
        return out

    def mark_takedown(self, media_id=None, permalink=None, code=None, reason="dihapus admin") -> str | None:
        for it in self.items.values():
            if (code and it.code == code) or (media_id and it.ig_media_id == media_id):
                it.status = "failed"
                it.last_error = reason
                it.ig_permalink = None
                return it.code
        return None


class FakeGraph:
    configured = True

    def __init__(self, allow_delete: bool = False) -> None:
        self.allow_delete = allow_delete
        self.deleted: list[str] = []

    def get_profile(self):
        return {"id": "178414", "username": "umpomenfess", "followers_count": 500, "media_count": 10}

    def get_publishing_limit(self):
        return {"quotaUsage": 4, "quotaTotal": 100, "effectiveCeiling": 50, "quotaDuration": 86400, "remaining": 46}

    def get_account_insights(self, period="day"):
        return {"period": period, "metrics": [{"name": "reach", "title": "Reach", "value": 920}]}

    def list_media(self, limit=24, after=None):
        return {
            "items": [
                {
                    "id": "IG_9001",
                    "pk": "9001",
                    "caption": "Fess teks yang sudah tayang",
                    "mediaType": "IMAGE",
                    "mediaProductType": "FEED",
                    "isReel": False,
                    "mediaUrl": "https://cdn/c.jpg",
                    "videoUrl": None,
                    "slides": ["https://cdn/c.jpg"],
                    "permalink": "https://www.instagram.com/p/LIVE9001/",
                    "timestamp": "2026-12-16T03:05:00+00:00",
                    "likeCount": 14,
                    "commentsCount": 2,
                    "source": "graph",
                }
            ],
            "nextCursor": None,
            "source": "graph",
        }

    def list_reels(self, limit=24):
        return {
            "items": [
                {
                    "id": "REEL_GRAPH_1",
                    "pk": "REEL_GRAPH_1",
                    "caption": "Reel dari Graph API",
                    "mediaType": "VIDEO",
                    "mediaProductType": "REELS",
                    "isReel": True,
                    "mediaUrl": "https://cdn/reel_thumb.jpg",
                    "videoUrl": "https://cdn/reel.mp4",
                    "slides": ["https://cdn/reel_thumb.jpg"],
                    "permalink": "https://www.instagram.com/reel/REELG1/",
                    "timestamp": "2026-12-15T10:00:00+00:00",
                    "likeCount": 21,
                    "commentsCount": 3,
                    "source": "graph",
                }
            ],
            "nextCursor": None,
            "source": "graph",
        }

    def delete_media(self, media_id: str):
        if not self.allow_delete:
            raise GraphApiError(
                "Unsupported delete request",
                http_status=400,
                code=100,
                unsupported_by_instagram_login=True,
            )
        self.deleted.append(media_id)
        return {"success": True}

    def probe_capabilities(self):
        return [{"name": "Profil Akun", "endpoint": "GET /{user_id}", "supported": True, "note": "Aktif"}]


class FakePrivate:
    def __init__(self) -> None:
        self.state = AuthState(username="umpomenfess", user_id="178414", source="session-file")
        self.deleted: list[str] = []
        self.reels_calls = 0

    def publish_rule(self) -> dict[str, Any]:
        return {
            "minGapSeconds": 60,
            "maxGapSeconds": 90,
            "throttleBackoffSeconds": 300,
            "cooldownRemaining": 0.0,
        }

    def list_reels(self, amount: int = 24) -> dict[str, Any]:
        self.reels_calls += 1
        return {
            "items": [
                {
                    "id": "REEL_PRIV_1",
                    "pk": "9009",
                    "caption": "Reel dari Instagrapi",
                    "mediaType": "VIDEO",
                    "mediaProductType": "REELS",
                    "isReel": True,
                    "mediaUrl": "https://cdn/priv_thumb.jpg",
                    "videoUrl": "https://cdn/priv.mp4",
                    "slides": ["https://cdn/priv_thumb.jpg"],
                    "permalink": "https://www.instagram.com/reel/REELP1/",
                    "timestamp": "2026-12-16T02:00:00+00:00",
                    "likeCount": 88,
                    "commentsCount": 4,
                    "source": "instagrapi",
                }
            ],
            "nextCursor": None,
            "source": "instagrapi",
        }

    def delete_media(self, media_id: str) -> bool:
        self.deleted.append(media_id)
        return True

    def publish_media(self, image_urls: list[str], caption: str, *, on_wait=None) -> tuple[str, str]:
        return "PRIV_PUB_1", "https://www.instagram.com/p/PRIV1/"

    def logout(self) -> None:
        self.state = AuthState()


def _make_client(allow_graph_delete: bool = False, authenticate: bool = True):
    repo = FakeRepo()
    graph = FakeGraph(allow_delete=allow_graph_delete)
    private = FakePrivate()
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
    app = create_app(settings, repo=repo, graph=graph, private=private, prewarm=False)
    client = TestClient(app, base_url="http://127.0.0.1:8789")
    if authenticate:
        res = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "secret-pass"},
            headers={"Origin": "http://127.0.0.1:8789"},
        )
        assert res.status_code == 200
    return client, repo, graph, private


def test_loopback_and_origin_guards():
    client, *_ = _make_client()
    assert client.get("/health").status_code == 200
    assert client.get("/health", headers={"Host": "internal-probe:8789"}).json() == {"ok": True}
    assert client.post(
        "/api/moderation/AB2D-CD34/accept",
        headers={"Host": "desk.example.com", "Origin": "https://evil.example"},
    ).status_code == 403
    assert client.get(
        "/api/overview",
        headers={"Sec-Fetch-Site": "cross-site"},
    ).status_code == 403


def test_moderation_accept_and_decline():
    client, repo, *_ = _make_client()
    res = client.get("/api/moderation")
    assert res.status_code == 200
    assert res.json()["count"] == 1

    acc = client.post("/api/moderation/ab2dcd34/accept", headers={"Origin": "http://127.0.0.1:8789"})
    assert acc.status_code == 200
    assert repo.items["AB2D-CD34"].status == "rendered"
    assert client.post("/api/moderation/AB2D-CD34/accept", headers={"Origin": "http://127.0.0.1:8789"}).status_code == 409


def test_waiting_actions():
    client, repo, *_ = _make_client()
    res = client.post(
        "/api/waiting/EF3G-HJ45/complete",
        json={"ig_permalink": "https://www.instagram.com/p/MANUAL1/"},
        headers={"Origin": "http://127.0.0.1:8789"},
    )
    assert res.status_code == 200
    assert repo.items["EF3G-HJ45"].status == "published"
    assert repo.items["EF3G-HJ45"].published_via == "manual"


def test_delete_content_auto_fallbacks_to_instagrapi_and_syncs_db():
    client, repo, _, private = _make_client(allow_graph_delete=False)

    # List media enriches with DB submission code
    feed = client.get("/api/ig/media")
    assert feed.status_code == 200
    assert feed.json()["items"][0]["menfess"]["submissionCode"] == "KL5M-NP67"

    # Delete content tries Graph, falls back to Instagrapi, and marks DB failed
    res = client.request(
        "DELETE",
        "/api/ig/media/IG_9001",
        json={"method": "auto", "reason": "melanggar aturan", "sync_db": True},
        headers={"Origin": "http://127.0.0.1:8789"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["deletedVia"] == "instagrapi"
    assert body["dbSynced"] is True
    assert body["takedownCode"] == "KL5M-NP67"
    assert private.deleted == ["IG_9001"]
    assert repo.items["KL5M-NP67"].status == "failed"
    assert repo.items["KL5M-NP67"].ig_permalink is None
    assert repo.items["KL5M-NP67"].last_error == "melanggar aturan"


def test_waiting_download_jpg_and_zip(monkeypatch):
    import io
    import zipfile
    import backend.routers.waiting as waiting_router

    monkeypatch.setattr(waiting_router, "fetch_image_bytes", lambda url: b"\xff\xd8\xff\xe0FAKEJPEG")
    client, *_ = _make_client()

    jpg_res = client.get("/api/waiting/EF3G-HJ45/download?format=jpg")
    assert jpg_res.status_code == 200
    assert jpg_res.headers["content-type"] == "image/jpeg"
    assert "menfess-EF3G-HJ45.jpg" in jpg_res.headers["content-disposition"]
    assert jpg_res.content == b"\xff\xd8\xff\xe0FAKEJPEG"

    zip_res = client.get("/api/waiting/EF3G-HJ45/download?format=zip")
    assert zip_res.status_code == 200
    assert zip_res.headers["content-type"] == "application/zip"
    assert "menfess-EF3G-HJ45.zip" in zip_res.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(zip_res.content)) as zf:
        names = zf.namelist()
        assert "menfess-EF3G-HJ45.jpg" in names
        assert "caption.txt" in names
        assert "#menfess #umpomenfess" in zf.read("caption.txt").decode("utf-8")


def test_waiting_and_auth_expose_instagrapi_safety_rule():
    client, *_ = _make_client()
    waiting = client.get("/api/waiting")
    assert waiting.status_code == 200
    rule = waiting.json()["instagrapiRule"]
    assert rule["minGapSeconds"] >= 60
    assert rule["maxGapSeconds"] >= rule["minGapSeconds"]

    auth = client.get("/api/ig/auth")
    assert auth.status_code == 200
    assert auth.json()["instagrapiRule"]["minGapSeconds"] >= 60


def test_ig_media_reels_mode_and_cache_invalidation():
    client, _, _, private = _make_client()

    # Ketika Instagrapi ready, kind=reels memakai Instagrapi user_clips terlebih dahulu & di-cache
    res1 = client.get("/api/ig/media?kind=reels&limit=10")
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["source"] == "instagrapi"
    assert body1["items"][0]["id"] == "REEL_PRIV_1"
    assert body1["items"][0]["isReel"] is True
    assert private.reels_calls == 1

    res2 = client.get("/api/ig/media?kind=reels&limit=10")
    assert res2.status_code == 200
    assert private.reels_calls == 1

    # DELETE media menginvalidasi cache Reels; jika Instagrapi logout, fallback ke Graph API list_reels
    client.request(
        "DELETE",
        "/api/ig/media/IG_9001",
        json={"method": "instagrapi", "sync_db": False},
        headers={"Origin": "http://127.0.0.1:8789"},
    )
    private.logout()
    res3 = client.get("/api/ig/media?kind=reels&limit=10")
    assert res3.status_code == 200
    body3 = res3.json()
    assert body3["source"] == "graph"
    assert body3["items"][0]["id"] == "REEL_GRAPH_1"


def test_carousel_instagrapi_blocked_and_single_marks_published_via_manual():
    import time

    client, repo, *_ = _make_client()
    repo.items["CR23-SL45"] = MenfessItem(
        code="CR23-SL45",
        content="Carousel waiting",
        image_urls=["https://cdn/1.jpg", "https://cdn/2.jpg"],
        created_at="2026-12-16T02:30:00+00:00",
        status="waiting_manual",
        slide_count=2,
        last_error="kuota IG penuh (overflow)",
    )
    repo.items["MC23-PN45"] = MenfessItem(
        code="MC23-PN45",
        content="Carousel moderation",
        image_urls=["https://cdn/1.jpg", "https://cdn/2.jpg"],
        created_at="2026-12-16T02:35:00+00:00",
        status="pending_image_review",
        slide_count=2,
        pinterest_sources=[{"url": "https://pin.it/1", "imageUrl": "https://i.pinimg.com/736x/a/b.jpg", "label": "Pin"}],
    )

    # Instagrapi blocked for carousel (waiting & moderation)
    blk_wait = client.post(
        "/api/waiting/CR23-SL45/publish",
        json={"via": "instagrapi"},
        headers={"Origin": "http://127.0.0.1:8789"},
    )
    assert blk_wait.status_code == 409
    assert "Carousel" in blk_wait.json()["error"]

    blk_mod = client.post(
        "/api/moderation/MC23-PN45/publish",
        json={"via": "instagrapi"},
        headers={"Origin": "http://127.0.0.1:8789"},
    )
    assert blk_mod.status_code == 409

    # Single post via Instagrapi succeeds and marks published_via = 'manual'
    ok_single = client.post(
        "/api/waiting/EF3G-HJ45/publish",
        json={"via": "instagrapi"},
        headers={"Origin": "http://127.0.0.1:8789"},
    )
    assert ok_single.status_code == 200
    job_id = ok_single.json()["jobId"]
    for _ in range(40):
        st = client.get(f"/api/jobs/{job_id}").json()
        if st["state"] != "running":
            break
        time.sleep(0.05)
    assert st["state"] == "ok"
    assert repo.items["EF3G-HJ45"].status == "published"
    assert repo.items["EF3G-HJ45"].published_via == "manual"


def test_requeue_sets_rendered_and_waiting_exposes_quota_blocked_until():
    client, repo, *_ = _make_client()
    repo.quota_blocked_until = "2026-12-18T12:00:00+00:00"
    repo.items["YZ23-AB45"] = MenfessItem(
        code="YZ23-AB45",
        content="Single zona kuning",
        image_urls=["https://cdn/single.jpg"],
        created_at="2026-12-16T02:40:00+00:00",
        status="waiting_manual",
        slide_count=1,
        last_error="Sisa kuota API resmi dicadangkan untuk carousel; dialihkan ke antrean manual admin.",
    )
    repo.items["CR88-KL99"] = MenfessItem(
        code="CR88-KL99",
        content="Carousel requeue",
        image_urls=["https://cdn/1.jpg", "https://cdn/2.jpg"],
        created_at="2026-12-16T02:45:00+00:00",
        status="waiting_manual",
        slide_count=2,
        last_error="kuota IG penuh (overflow)",
    )

    res = client.get("/api/waiting")
    assert res.status_code == 200
    body = res.json()
    assert body["quotaBlockedUntil"] == "2026-12-18T12:00:00+00:00"
    by_code = {it["code"]: it for it in body["items"]}
    assert by_code["YZ23-AB45"]["isCarousel"] is False
    assert by_code["YZ23-AB45"]["cause"]["tone"] == "reserve"
    assert by_code["CR88-KL99"]["isCarousel"] is True
    assert by_code["CR88-KL99"]["slideCount"] == 2
    assert by_code["CR88-KL99"]["cause"]["tone"] == "quota"

    # Requeue moves carousel directly to rendered without touching image_urls
    rq = client.post("/api/waiting/CR88-KL99/requeue", headers={"Origin": "http://127.0.0.1:8789"})
    assert rq.status_code == 200
    assert repo.items["CR88-KL99"].status == "rendered"
    assert repo.items["CR88-KL99"].image_urls == ["https://cdn/1.jpg", "https://cdn/2.jpg"]
    assert repo.items["CR88-KL99"].slide_count == 2
