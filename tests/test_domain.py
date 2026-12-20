"""Unit tests untuk backend/domain.py dan backend/config.py."""

from backend.config import is_loopback_host, strip_host_port
from backend.domain import (
    caption_for,
    classify_waiting_cause,
    extract_image_urls,
    extract_pinterest_sources,
    has_pinterest_image_slide,
    is_allowed_pinimg,
    is_ig_permalink,
    normalize_code,
    normalize_permalink,
    normalize_reason,
    resolve_slide_count,
)


def test_normalize_code():
    assert normalize_code("ab2dcd34") == "AB2D-CD34"
    assert normalize_code("  ab2d-cd34 ") == "AB2D-CD34"
    assert normalize_code("AB2D-0011") is None  # 0/1 excluded
    assert normalize_code("short") is None


def test_caption_and_reason():
    assert caption_for("halo kampus") == "halo kampus\n\n#menfess #umpomenfess"
    assert normalize_reason("  ", "default") == "default"
    assert len(normalize_reason("x" * 600, "default", max_len=500)) == 500


def test_pinterest_detection():
    cfg = {
        "slide_items": [
            {"type": "text", "text": "hai"},
            {
                "type": "pinterest",
                "url": "https://pin.it/abc",
                "imageUrl": "https://i.pinimg.com/736x/aa/bb/cc.jpg",
                "label": "Pin Keren",
            },
        ]
    }
    assert has_pinterest_image_slide(cfg) is True
    assert len(extract_pinterest_sources(cfg)) == 1
    assert is_allowed_pinimg("https://i.pinimg.com/originals/a.png") is True
    assert is_allowed_pinimg("http://i.pinimg.com/originals/a.png") is False
    assert is_allowed_pinimg("https://evil.example/a.jpg") is False
    assert has_pinterest_image_slide({"slide_items": [{"type": "text", "text": "teks saja"}]}) is False


def test_extract_urls_and_permalinks():
    urls = extract_image_urls("https://res.cloudinary.com/demo/a.jpg", {"image_urls": ["https://res.cloudinary.com/demo/1.jpg", "https://res.cloudinary.com/demo/2.jpg"]})
    assert len(urls) == 2
    assert is_ig_permalink("https://www.instagram.com/p/ABC123/") is True
    assert is_ig_permalink("https://evil.com/p/ABC123/") is False
    assert normalize_permalink("https://instagram.com/p/ABC123") == "https://www.instagram.com/p/ABC123/"


def test_resolve_slide_count_defensive():
    # Priority 1: custom_config.image_urls wins over stale slide_count
    assert resolve_slide_count({
        "image_urls": ["https://cdn/1.jpg", "https://cdn/2.jpg"],
        "slide_count": 1,
    }) == 2
    # Priority 2: integer or numeric string slide_count when image_urls absent/empty
    assert resolve_slide_count({"slide_count": 3}) == 3
    assert resolve_slide_count({"slide_count": "4"}) == 4
    # Guard against bool / invalid / zero / empty
    assert resolve_slide_count({"slide_count": True}) == 1
    assert resolve_slide_count({"slide_count": 0}) == 1
    assert resolve_slide_count({"slide_count": "abc"}) == 1
    assert resolve_slide_count({}) == 1
    assert resolve_slide_count(None) == 1


def test_waiting_causes_and_loopback():
    yellow = classify_waiting_cause(
        "Sisa kuota API resmi dicadangkan untuk carousel; dialihkan ke antrean manual admin.",
        0,
    )
    assert yellow["tone"] == "reserve"
    assert "Cadangan Carousel" in yellow["label"]

    assert classify_waiting_cause("kuota IG penuh (overflow)", 0)["tone"] == "quota"
    assert classify_waiting_cause("melewati TTL", 0)["tone"] == "ttl"
    assert classify_waiting_cause("error lain", 3)["tone"] == "attempt"
    assert classify_waiting_cause(None, 0)["tone"] == "manual"

    assert strip_host_port("localhost:8789") == "localhost"
    assert is_loopback_host("127.0.0.1:8789") is True
    assert is_loopback_host("[::1]:8789") is True
    assert is_loopback_host("umpomenfess.vercel.app") is False
