"""Aturan domain murni: kode submission, caption, validasi Pinterest & penyebab waiting."""

from __future__ import annotations

import json
import re
from typing import Any, Sequence
from urllib.parse import urlparse

CAPTION_SUFFIX = "#menfess #umpomenfess"
MAX_REASON_LEN = 500
DEFAULT_DECLINE_REASON = "ditolak moderator gambar"
DEFAULT_WAITING_REJECT_REASON = "ditolak admin"
DEFAULT_TAKEDOWN_REASON = "dihapus admin dari Instagram"

_CODE_RE = re.compile(
    r"^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{4}-?[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{4}$"
)
_IG_PERMALINK_RE = re.compile(r"^https://(www\.)?instagram\.com/\S+$", re.IGNORECASE)
_PINIMG_HOST_RE = re.compile(r"(^|\.)pinimg\.com$", re.IGNORECASE)
_IMAGE_EXT_RE = re.compile(r"\.(png|jpe?g|webp|gif)(\?|$)", re.IGNORECASE)


def caption_for(content: str = "") -> str:
    return f"{content}\n\n{CAPTION_SUFFIX}"


def normalize_code(raw: Any) -> str | None:
    """Normalisasi `AB2DCD34` → `AB2D-CD34`, atau None bila invalid."""
    if not isinstance(raw, str):
        return None
    clean = re.sub(r"\s+", "", raw.strip().upper())
    if not _CODE_RE.match(clean):
        return None
    return clean if "-" in clean else f"{clean[:4]}-{clean[4:]}"


def normalize_reason(raw: Any, default: str, max_len: int = MAX_REASON_LEN) -> str:
    if not isinstance(raw, str):
        return default
    trimmed = raw.strip()
    return trimmed[:max_len] if trimmed else default


def is_ig_permalink(raw: Any) -> bool:
    if not isinstance(raw, str):
        return False
    return bool(_IG_PERMALINK_RE.match(raw.strip()))


def normalize_permalink(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    if not trimmed:
        return None
    parsed = urlparse(trimmed)
    if parsed.scheme not in ("http", "https") or "instagram.com" not in parsed.netloc.lower():
        return trimmed
    path = parsed.path.rstrip("/")
    return f"https://www.instagram.com{path}/" if path else None


def is_https_url(raw: Any) -> bool:
    if not isinstance(raw, str):
        return False
    trimmed = raw.strip()
    if not trimmed:
        return False
    try:
        return urlparse(trimmed).scheme == "https"
    except ValueError:
        return False


def is_allowed_pinimg(url: Any) -> bool:
    if not isinstance(url, str):
        return False
    trimmed = url.strip()
    try:
        parsed = urlparse(trimmed)
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(_PINIMG_HOST_RE.search(parsed.hostname or ""))
        and bool(_IMAGE_EXT_RE.search(parsed.path or ""))
    )


def as_config_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def has_pinterest_image_slide(custom_config: Any) -> bool:
    cfg = as_config_dict(custom_config)
    items = cfg.get("slide_items")
    if not isinstance(items, list):
        return False
    return any(
        isinstance(item, dict)
        and item.get("type") == "pinterest"
        and is_allowed_pinimg(item.get("imageUrl"))
        for item in items
    )


def extract_pinterest_sources(custom_config: Any) -> list[dict[str, str]]:
    cfg = as_config_dict(custom_config)
    items = cfg.get("slide_items")
    if not isinstance(items, list):
        return []
    out: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict) or item.get("type") != "pinterest":
            continue
        image_url = item.get("imageUrl")
        if not is_allowed_pinimg(image_url):
            continue
        raw_url = item.get("url") if isinstance(item.get("url"), str) and item["url"].strip() else item.get("sourceUrl")
        pin_url = raw_url.strip() if isinstance(raw_url, str) else ""
        raw_label = item.get("label")
        label = raw_label.strip()[:60] if isinstance(raw_label, str) and raw_label.strip() else "Pinterest"
        out.append({"url": pin_url, "imageUrl": image_url.strip(), "label": label})
    return out


def extract_image_urls(image_url: Any, custom_config: Any) -> list[str]:
    cfg = as_config_dict(custom_config)
    stored = cfg.get("image_urls")
    if isinstance(stored, Sequence) and not isinstance(stored, (str, bytes)):
        urls = [u.strip() for u in stored if is_https_url(u)]
        if urls:
            return urls
    if is_https_url(image_url):
        return [image_url.strip()]
    return []


def resolve_slide_count(custom_config: Any, image_url: Any = None) -> int:
    """Deteksi jumlah slide defensif selaras dengan umpomenfess-workers.

    Prioritas:
    1. Panjang array `custom_config.image_urls` (> 0).
    2. Fallback `custom_config.slide_count` (int > 0 atau string numerik bulat > 0).
    3. Default 1 (single post).
    """
    cfg = as_config_dict(custom_config)
    raw_urls = cfg.get("image_urls")
    if isinstance(raw_urls, Sequence) and not isinstance(raw_urls, (str, bytes)):
        valid_urls = [u for u in raw_urls if isinstance(u, str) and u.strip()]
        if valid_urls:
            return len(valid_urls)

    raw_count = cfg.get("slide_count")
    if isinstance(raw_count, int) and not isinstance(raw_count, bool) and raw_count > 0:
        return raw_count
    if isinstance(raw_count, str) and re.fullmatch(r"\d+", raw_count.strip()):
        parsed = int(raw_count.strip())
        if parsed > 0:
            return parsed

    return 1


def classify_waiting_cause(last_error: str | None, attempts: int) -> dict[str, str]:
    err = (last_error or "").lower()
    if "dicadangkan untuk carousel" in err:
        return {"label": "Cadangan Carousel (Zona Kuning)", "tone": "reserve"}
    if "overflow" in err or "kuota" in err or "quota" in err:
        return {"label": "Kuota API Penuh (Zona Merah)", "tone": "quota"}
    if "ttl" in err:
        return {"label": "Melewati TTL Antrean", "tone": "ttl"}
    if attempts >= 3:
        return {"label": "Gagal Publish (3×)", "tone": "attempt"}
    return {"label": "Perlu Tinjauan Manual", "tone": "manual"}
