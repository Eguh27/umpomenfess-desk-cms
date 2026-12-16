"""Unit tests untuk InstagramGraphClient dengan fake HTTP session."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pytest

from backend.ig_graph import GraphApiError, InstagramGraphClient


@dataclass
class FakeResponse:
    status_code: int
    payload: dict[str, Any]

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    @property
    def text(self) -> str:
        return json.dumps(self.payload)

    def json(self) -> dict[str, Any]:
        return self.payload


class FakeSession:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[tuple[str, str, dict[str, Any] | None, dict[str, Any] | None]] = []

    def request(self, method: str, url: str, params=None, data=None, timeout=None):
        self.calls.append((method, url, params, data))
        return self.handler(method, url, params, data)


def test_graph_profile_quota_and_media():
    def handler(method, url, params, data):
        if url.endswith("/178414"):
            return FakeResponse(200, {"id": "178414", "username": "umpomenfess", "followers_count": 1200})
        if url.endswith("/content_publishing_limit"):
            return FakeResponse(200, {"data": [{"quota_usage": 12, "config": {"quota_total": 100, "quota_duration": 86400}}]})
        if url.endswith("/178414/media"):
            return FakeResponse(
                200,
                {
                    "data": [
                        {
                            "id": "m1",
                            "caption": "tes menfess",
                            "media_type": "CAROUSEL_ALBUM",
                            "permalink": "https://www.instagram.com/p/XYZ/",
                            "children": {"data": [{"media_url": "https://cdn/1.jpg"}, {"media_url": "https://cdn/2.jpg"}]},
                        }
                    ],
                    "paging": {"cursors": {"after": "CUR2"}, "next": "https://next"},
                },
            )
        return FakeResponse(404, {"error": {"message": "not found"}})

    client = InstagramGraphClient("178414", "tok", session=FakeSession(handler))
    prof = client.get_profile()
    assert prof["username"] == "umpomenfess"

    quota = client.get_publishing_limit()
    assert quota["effectiveCeiling"] == 50
    assert quota["remaining"] == 38

    media = client.list_media()
    assert media["nextCursor"] == "CUR2"
    assert len(media["items"][0]["slides"]) == 2


def test_graph_delete_marks_unsupported_instagram_login():
    def handler(method, url, params, data):
        assert method == "DELETE"
        return FakeResponse(
            400,
            {"error": {"message": "Unsupported delete request. Object with ID '999' does not support this operation.", "code": 100}},
        )

    client = InstagramGraphClient("178414", "tok", session=FakeSession(handler))
    with pytest.raises(GraphApiError) as exc_info:
        client.delete_media("999")
    assert exc_info.value.unsupported_by_instagram_login is True


def test_graph_carousel_publish_calls_media_publish_once():
    session = FakeSession(
        lambda method, url, params, data: FakeResponse(
            200,
            {"id": "child_1" if (data or {}).get("is_carousel_item") else "pub_123"}
            if method == "POST"
            else {"permalink": "https://www.instagram.com/p/CAR123/"},
        )
    )
    client = InstagramGraphClient("178414", "tok", session=session)
    media_id, permalink = client.publish_media(["https://cdn/1.jpg", "https://cdn/2.jpg"], "caption")
    assert media_id == "pub_123"
    assert permalink == "https://www.instagram.com/p/CAR123/"
    publish_calls = [c for c in session.calls if c[1].endswith("/media_publish")]
    assert len(publish_calls) == 1


def test_graph_list_reels_scans_pages_and_uses_thumbnail_poster():
    def handler(method, url, params, data):
        assert url.endswith("/178414/media")
        after = (params or {}).get("after")
        if after is None:
            return FakeResponse(
                200,
                {
                    "data": [
                        {
                            "id": "img_1",
                            "caption": "Foto biasa",
                            "media_type": "IMAGE",
                            "media_product_type": "FEED",
                            "media_url": "https://cdn/img1.jpg",
                            "permalink": "https://www.instagram.com/p/IMG1/",
                        },
                        {
                            "id": "reel_1",
                            "caption": "Reel satu",
                            "media_type": "VIDEO",
                            "media_product_type": "REELS",
                            "media_url": "https://cdn/reel1.mp4",
                            "thumbnail_url": "https://cdn/reel1_thumb.jpg",
                            "permalink": "https://www.instagram.com/reel/REEL1/",
                            "like_count": 46,
                            "comments_count": 2,
                        },
                    ],
                    "paging": {"cursors": {"after": "P2"}, "next": "https://next"},
                },
            )
        return FakeResponse(
            200,
            {
                "data": [
                    {
                        "id": "reel_2",
                        "caption": "Reel dua",
                        "media_type": "VIDEO",
                        "media_product_type": "REELS",
                        "media_url": "https://cdn/reel2.mp4",
                        "thumbnail_url": "https://cdn/reel2_thumb.jpg",
                        "permalink": "https://www.instagram.com/reel/REEL2/",
                    }
                ],
                "paging": {},
            },
        )

    client = InstagramGraphClient("178414", "tok", session=FakeSession(handler))
    out = client.list_reels(limit=10)
    assert out["source"] == "graph"
    assert [it["id"] for it in out["items"]] == ["reel_1", "reel_2"]
    first = out["items"][0]
    assert first["isReel"] is True
    assert first["mediaProductType"] == "REELS"
    assert first["mediaUrl"] == "https://cdn/reel1_thumb.jpg"
    assert first["videoUrl"] == "https://cdn/reel1.mp4"
