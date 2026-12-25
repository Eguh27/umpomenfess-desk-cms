"""Klien Instagram Private API (instagrapi): auth berlapis, publish single/carousel, & manajemen konten."""

from __future__ import annotations

import random
import re
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from instagrapi import Client
from instagrapi.exceptions import (
    ChallengeRequired,
    ClientLoginRequired,
    ClientThrottledError,
    LoginRequired,
    PleaseWaitFewMinutes,
    RateLimitError,
    TwoFactorRequired,
)

SUPPORTED_BROWSERS = ("chromium", "chrome", "firefox", "librewolf", "brave", "edge", "opera", "vivaldi")
MIN_SAFE_PUBLISH_GAP_S = 25.0
PUBLISH_GAP_MIN_S = 60.0
PUBLISH_GAP_MAX_S = 90.0
PUBLISH_GAP_S = PUBLISH_GAP_MIN_S
THROTTLE_COOLDOWN_S = 300.0
CLIENT_DELAY_RANGE = [2, 5]

_EXPIRED_HINTS = re.compile(
    r"login_required|challenge_required|checkpoint|bad password|user_has_logged_out|"
    r"session.*(invalid|expired)|not logged in",
    re.IGNORECASE,
)


class SessionExpiredError(RuntimeError):
    """Sesi Instagram tidak sah lagi — perlu login ulang."""


class TwoFactorNeeded(RuntimeError):
    """Instagram meminta kode 2FA."""

    def __init__(self, message: str, identifier: str = "") -> None:
        super().__init__(message)
        self.identifier = identifier


@dataclass
class AuthState:
    username: str | None = None
    user_id: str | None = None
    source: str | None = None
    error: str | None = None

    @property
    def ready(self) -> bool:
        return bool(self.username or self.user_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "username": self.username,
            "userId": self.user_id,
            "source": self.source,
            "error": self.error,
        }


def is_session_expired_error(message: str) -> bool:
    return bool(_EXPIRED_HINTS.search(message or ""))


def is_transient_private_error(message: str, exc: Exception | None = None) -> bool:
    if isinstance(exc, (PleaseWaitFewMinutes, RateLimitError, ClientThrottledError)):
        return True
    return bool(re.search(r"wait a few minutes|rate.?limit|too many|429|temporarily blocked", message or "", re.I))


def _hint(message: str) -> str:
    return (
        f"Sesi Instagram ditolak: {message.strip()[:200]}. "
        "Login ulang di tab Pengaturan & Sesi."
    )


def download_image(url: str, timeout: float = 30.0) -> Path:
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http"):
        raise ValueError(f"URL tidak didukung: {parsed.scheme or '(kosong)'}")
    with requests.get(url, stream=True, timeout=timeout) as res:
        res.raise_for_status()
        mime = (res.headers.get("content-type") or "").lower()
        if not mime.startswith("image/"):
            raise ValueError(f"URL bukan gambar (MIME {mime or 'tanpa tipe'})")
        tmp = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
        for chunk in res.iter_content(chunk_size=64 * 1024):
            if chunk:
                tmp.write(chunk)
        tmp.close()
    path = Path(tmp.name)
    if path.stat().st_size < 1024:
        path.unlink(missing_ok=True)
        raise ValueError("File gambar terlalu kecil — kemungkinan unduhan rusak.")
    return path


class InstaPrivateClient:
    """Pemegang sesi Instagrapi beserta operasi publish, media, komentar, dan insights."""

    def __init__(
        self,
        session_file: Path,
        *,
        publish_gap_min_s: float = PUBLISH_GAP_MIN_S,
        publish_gap_max_s: float = PUBLISH_GAP_MAX_S,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        uniform_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.session_file = session_file
        self.client: Client | None = None
        self.state = AuthState()
        self.publish_gap_min_s = max(MIN_SAFE_PUBLISH_GAP_S, float(publish_gap_min_s))
        self.publish_gap_max_s = max(self.publish_gap_min_s, float(publish_gap_max_s))
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn
        self._uniform = uniform_fn
        self._next_publish_ts: float | None = None
        self._last_scheduled_gap_s: float | None = None
        self._gap_lock = threading.Lock()

    @staticmethod
    def _new_client() -> Client:
        client = Client()
        client.delay_range = list(CLIENT_DELAY_RANGE)
        return client

    def _verify(self, client: Client) -> None:
        try:
            client.account_info()
        except LoginRequired as exc:
            raise SessionExpiredError(str(exc)) from exc

    def _adopt(self, client: Client, source: str) -> Client:
        self._verify(client)
        self.client = client
        self.state = AuthState(
            username=getattr(client, "username", None),
            user_id=str(getattr(client, "user_id", "") or "") or None,
            source=source,
            error=None,
        )
        try:
            client.dump_settings(self.session_file)
        except Exception:
            pass
        return client

    def login_from_session_file(self) -> Client | None:
        if not self.session_file.exists():
            return None
        try:
            client = self._new_client()
            client.load_settings(self.session_file)
            settings = client.get_settings() or {}
            cookies = settings.get("cookies") or {}
            sid = cookies.get("sessionid") if isinstance(cookies, dict) else None
            if isinstance(sid, str) and len(sid) > 30:
                client.login_by_sessionid(sid)
            else:
                self._verify(client)
            return self._adopt(client, "session-file")
        except Exception as exc:
            self.state.error = f"session.json tidak terpakai: {exc}"
            return None

    def login_from_sessionid(self, sessionid: str, source: str = "sessionid") -> Client:
        sid = (sessionid or "").strip().strip('"').strip("'")
        if len(sid) <= 30:
            raise SessionExpiredError("IG_SESSIONID terlalu pendek — tempel nilai cookie sessionid utuh.")
        if not re.match(r"^\d+", sid):
            raise SessionExpiredError("IG_SESSIONID harus diawali angka user id.")
        client = self._new_client()
        try:
            client.login_by_sessionid(sid)
        except (LoginRequired, ClientLoginRequired) as exc:
            raise SessionExpiredError(_hint(str(exc))) from exc
        except Exception as exc:
            if is_session_expired_error(str(exc)):
                raise SessionExpiredError(_hint(str(exc))) from exc
            raise
        return self._adopt(client, source)

    def login_from_browser(self, browser: str = "chromium") -> Client:
        name = (browser or "chromium").strip().lower()
        if name not in SUPPORTED_BROWSERS:
            raise ValueError(f"Browser '{name}' tidak didukung.")
        try:
            import browser_cookie3
        except ImportError as exc:
            raise RuntimeError("browser_cookie3 belum terpasang.") from exc

        try:
            jar = getattr(browser_cookie3, name)(domain_name="instagram.com")
        except Exception as exc:
            raise RuntimeError(f"Tidak bisa membaca cookie {name}: {exc}") from exc

        sid = next((c.value for c in jar if c.name == "sessionid" and c.value), "")
        if not sid:
            raise SessionExpiredError(f"Cookie sessionid tidak ditemukan di {name}.")
        client = self.login_from_sessionid(sid, source="browser")
        self.state.source = "browser"
        return client

    def login_password(self, username: str, password: str, verification_code: str = "") -> Client:
        if not username or not password:
            raise ValueError("Username dan password wajib diisi.")
        client = self._new_client()
        try:
            client.login(username.strip(), password, verification_code=verification_code or "")
        except TwoFactorRequired as exc:
            last = getattr(client, "last_json", None) or {}
            info = last.get("two_factor_info") if isinstance(last, dict) else {}
            identifier = str(info.get("two_factor_identifier") or "") if isinstance(info, dict) else ""
            raise TwoFactorNeeded(
                "Instagram meminta kode verifikasi 2FA.",
                identifier=identifier,
            ) from exc
        except ChallengeRequired as exc:
            raise ChallengeRequired(
                "Instagram meminta challenge perangkat. Selesaikan di aplikasi lalu login via cookie browser."
            ) from exc
        except Exception as exc:
            if is_session_expired_error(str(exc)):
                raise SessionExpiredError(_hint(str(exc))) from exc
            raise
        return self._adopt(client, "password")

    def ensure(self, env_sessionid: str = "") -> Client:
        if self.client is not None and self.state.ready:
            return self.client
        client = self.login_from_session_file()
        if client is not None:
            return client
        if env_sessionid:
            try:
                return self.login_from_sessionid(env_sessionid)
            except SessionExpiredError as exc:
                self.state.error = str(exc)
        for browser in ("chromium", "chrome", "firefox"):
            try:
                return self.login_from_browser(browser)
            except Exception:
                continue
        raise SessionExpiredError("Belum ada sesi Instagrapi yang aktif.")

    def logout(self) -> None:
        self.client = None
        self.state = AuthState()
        try:
            self.session_file.unlink(missing_ok=True)
        except OSError:
            pass

    def cooldown_remaining(self) -> float:
        with self._gap_lock:
            if self._next_publish_ts is None:
                return 0.0
            return max(0.0, self._next_publish_ts - self._monotonic())

    def publish_rule(self) -> dict[str, Any]:
        with self._gap_lock:
            remaining = (
                max(0.0, self._next_publish_ts - self._monotonic())
                if self._next_publish_ts is not None
                else 0.0
            )
            last_gap = round(self._last_scheduled_gap_s, 1) if self._last_scheduled_gap_s is not None else None
        return {
            "minGapSeconds": int(self.publish_gap_min_s),
            "maxGapSeconds": int(self.publish_gap_max_s),
            "throttleBackoffSeconds": int(THROTTLE_COOLDOWN_S),
            "cooldownRemaining": round(remaining, 1),
            "lastScheduledGapSeconds": last_gap,
        }

    def _wait_publish_gap(self, on_wait: Callable[[float], None] | None = None) -> float:
        with self._gap_lock:
            if self._next_publish_ts is None:
                return 0.0
            remaining = max(0.0, self._next_publish_ts - self._monotonic())
        if remaining > 0:
            if on_wait is not None:
                on_wait(remaining)
            self._sleep(remaining)
        return remaining

    def _schedule_next_gap(self, *, throttled: bool = False) -> float:
        with self._gap_lock:
            gap = (
                THROTTLE_COOLDOWN_S
                if throttled
                else float(self._uniform(self.publish_gap_min_s, self.publish_gap_max_s))
            )
            self._last_scheduled_gap_s = gap
            self._next_publish_ts = self._monotonic() + gap
            return gap

    def _run(self, fn):
        client = self.ensure()
        try:
            return fn(client)
        except (LoginRequired, ClientLoginRequired, ChallengeRequired) as exc:
            self.logout()
            raise SessionExpiredError(_hint(str(exc))) from exc
        except Exception as exc:
            if is_session_expired_error(str(exc)):
                self.logout()
                raise SessionExpiredError(_hint(str(exc))) from exc
            raise

    def publish_media(
        self,
        image_urls: list[str],
        caption: str,
        *,
        on_wait: Callable[[float], None] | None = None,
    ) -> tuple[str | None, str | None]:
        if not image_urls:
            raise ValueError("Item tidak punya gambar.")
        paths: list[Path] = []
        try:
            paths = [download_image(url) for url in image_urls]
            self._wait_publish_gap(on_wait=on_wait)

            def _do(client: Client):
                return (
                    client.album_upload(paths, caption)
                    if len(paths) > 1
                    else client.photo_upload(paths[0], caption)
                )

            try:
                media = self._run(_do)
            except Exception as exc:
                if is_transient_private_error(str(exc), exc):
                    self._schedule_next_gap(throttled=True)
                    raise RuntimeError(
                        f"Instagram membatasi sementara (cooldown aman {int(THROTTLE_COOLDOWN_S)} detik diaktifkan): {exc}"
                    ) from exc
                raise

            self._schedule_next_gap(throttled=False)
            pk = getattr(media, "pk", None)
            code = getattr(media, "code", None) or ""
            permalink = f"https://www.instagram.com/p/{code}/" if code else None
            return (str(pk) if pk else None), permalink
        finally:
            for path in paths:
                path.unlink(missing_ok=True)

    def get_profile(self) -> dict[str, Any]:
        def _do(client: Client) -> dict[str, Any]:
            uid = str(getattr(client, "user_id", "") or "")
            info = client.user_info(uid)
            return {
                "id": str(getattr(info, "pk", uid)),
                "username": getattr(info, "username", client.username),
                "name": getattr(info, "full_name", ""),
                "biography": getattr(info, "biography", ""),
                "followers_count": int(getattr(info, "follower_count", 0) or 0),
                "follows_count": int(getattr(info, "following_count", 0) or 0),
                "media_count": int(getattr(info, "media_count", 0) or 0),
                "profile_picture_url": str(getattr(info, "profile_pic_url", "") or ""),
                "source": "instagrapi",
            }

        return self._run(_do)

    def list_medias(self, amount: int = 24) -> dict[str, Any]:
        def _do(client: Client) -> dict[str, Any]:
            uid = str(getattr(client, "user_id", "") or "")
            medias = client.user_medias(uid, amount=max(1, min(amount, 50)))
            items = [_normalize_private_media(m) for m in medias]
            return {"items": items, "nextCursor": None, "source": "instagrapi"}

        return self._run(_do)

    def list_reels(self, amount: int = 24) -> dict[str, Any]:
        def _do(client: Client) -> dict[str, Any]:
            uid = str(getattr(client, "user_id", "") or "")
            clips = client.user_clips(uid, amount=max(1, min(amount, 50)))
            items = [_normalize_private_media(m, force_reel=True) for m in clips]
            return {"items": items, "nextCursor": None, "source": "instagrapi"}

        return self._run(_do)

    def delete_media(self, media_id: str) -> bool:
        return bool(self._run(lambda client: client.media_delete(str(media_id))))

    def edit_caption(self, media_id: str, caption: str) -> bool:
        return bool(self._run(lambda client: client.media_edit(str(media_id), caption)))

    def archive_media(self, media_id: str, revert: bool = False) -> bool:
        return bool(self._run(lambda client: client.media_archive(str(media_id), revert=revert)))

    def pin_media(self, media_pk: str, revert: bool = False) -> bool:
        return bool(self._run(lambda client: client.media_pin(str(media_pk), revert=revert)))

    def share_to_story(self, media_id: str) -> dict[str, Any]:
        story = self._run(lambda client: client.media_share_to_story(str(media_id)))
        return {"id": str(getattr(story, "pk", "") or "")}

    def list_comments(self, media_id: str, amount: int = 40) -> list[dict[str, Any]]:
        def _do(client: Client) -> list[dict[str, Any]]:
            comments = client.media_comments(str(media_id), amount=amount)
            return [
                {
                    "id": str(getattr(c, "pk", "")),
                    "text": str(getattr(c, "text", "")),
                    "username": str(getattr(getattr(c, "user", None), "username", None) or "pengguna"),
                    "timestamp": getattr(c, "created_at_utc", None).isoformat() if getattr(c, "created_at_utc", None) else None,
                    "likeCount": int(getattr(c, "like_count", 0) or 0),
                    "hidden": False,
                    "replies": [],
                }
                for c in comments
            ]

        return self._run(_do)

    def add_comment(self, media_id: str, text: str, replied_to_comment_id: int | None = None) -> dict[str, Any]:
        res = self._run(lambda client: client.media_comment(str(media_id), text, replied_to_comment_id=replied_to_comment_id))
        return {"id": str(getattr(res, "pk", "") or "")}

    def delete_comment(self, media_id: str, comment_pk: int) -> bool:
        return bool(self._run(lambda client: client.comment_bulk_delete(str(media_id), [int(comment_pk)])))

    def pin_comment(self, media_id: str, comment_pk: int, revert: bool = False) -> bool:
        return bool(self._run(lambda client: client.comment_pin(str(media_id), int(comment_pk), revert=revert)))

    def get_media_insights(self, media_pk: str) -> dict[str, Any]:
        data = self._run(lambda client: client.insights_media(int(str(media_pk).split("_")[0])))
        return {"source": "instagrapi", "metrics": data if isinstance(data, dict) else {}}


def _normalize_private_media(media: Any, *, force_reel: bool = False) -> dict[str, Any]:
    pk = str(getattr(media, "pk", "") or "")
    code = str(getattr(media, "code", "") or "")
    media_type_num = int(getattr(media, "media_type", 1) or 1)
    media_type = {1: "IMAGE", 2: "VIDEO", 8: "CAROUSEL_ALBUM"}.get(media_type_num, "IMAGE")
    product_type = str(getattr(media, "product_type", "") or "").lower()
    is_reel = force_reel or (media_type == "VIDEO" and product_type == "clips")
    resources = getattr(media, "resources", None) or []
    slides: list[str] = []
    for res in resources:
        thumb = getattr(res, "thumbnail_url", None)
        if thumb:
            slides.append(str(thumb))
    primary = str(getattr(media, "thumbnail_url", None) or (slides[0] if slides else "") or "")
    if not slides and primary:
        slides = [primary]
    video_url = str(getattr(media, "video_url", "") or "") or None
    taken_at = getattr(media, "taken_at", None)
    permalink = f"https://www.instagram.com/reel/{code}/" if (code and is_reel) else (f"https://www.instagram.com/p/{code}/" if code else "")
    return {
        "id": str(getattr(media, "id", pk) or pk),
        "pk": pk,
        "caption": str(getattr(media, "caption_text", "") or ""),
        "mediaType": media_type,
        "mediaProductType": "REELS" if is_reel else ("FEED" if media_type != "VIDEO" else "VIDEO"),
        "isReel": is_reel,
        "mediaUrl": primary,
        "videoUrl": video_url,
        "slides": slides,
        "permalink": permalink,
        "timestamp": taken_at.isoformat() if hasattr(taken_at, "isoformat") else None,
        "likeCount": int(getattr(media, "like_count", 0) or 0),
        "commentsCount": int(getattr(media, "comment_count", 0) or 0),
        "source": "instagrapi",
    }
