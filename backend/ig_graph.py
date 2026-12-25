"""Klien Instagram Login Graph API (graph.instagram.com/v21.0)."""

from __future__ import annotations

import time
from typing import Any

import requests

PUBLISH_POLL_MAX = 6
PUBLISH_POLL_DELAY_S = 10.0
# Publish butuh waktu lebih lama: Instagram mengunduh gambar dari URL lalu memproses media.
PUBLISH_REQUEST_TIMEOUT_S = 60.0
NETWORK_TIMEOUT_HINT = (
    "Instagram tidak merespons dalam batas waktu. Post MUNGKIN sudah tayang — "
    "cek feed Instagram sebelum publish ulang."
)


class GraphApiError(RuntimeError):
    """Kesalahan resmi dari Graph API beserta kode/subcode Meta."""

    def __init__(
        self,
        message: str,
        http_status: int = 400,
        code: int | None = None,
        subcode: int | None = None,
        unsupported_by_instagram_login: bool = False,
        network_error: bool = False,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.subcode = subcode
        self.unsupported_by_instagram_login = unsupported_by_instagram_login
        self.network_error = network_error


class InstagramGraphClient:
    """Wrapper penuh endpoint Graph API v21.0 untuk akun Instagram profesional."""

    def __init__(
        self,
        user_id: str,
        access_token: str,
        graph_base: str = "https://graph.instagram.com/v21.0",
        session: requests.Session | None = None,
    ) -> None:
        self.user_id = (user_id or "").strip()
        self.access_token = (access_token or "").strip()
        self.graph_base = graph_base.rstrip("/")
        self._http = session or requests.Session()

    @property
    def configured(self) -> bool:
        return bool(self.user_id and self.access_token)

    def _require_configured(self) -> None:
        if not self.configured:
            raise GraphApiError(
                "IG_USER_ID atau IG_ACCESS_TOKEN belum diisi di .env.",
                http_status=503,
            )

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        self._require_configured()
        url = f"{self.graph_base}/{path.lstrip('/')}"
        query = dict(params or {})
        body = dict(data or {})
        if method.upper() in ("GET", "DELETE"):
            query["access_token"] = self.access_token
        else:
            body["access_token"] = self.access_token

        try:
            res = self._http.request(
                method.upper(),
                url,
                params=query or None,
                data=body or None,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise GraphApiError(
                f"Gagal menghubungi Graph API: {exc}",
                http_status=502,
                network_error=True,
            ) from exc

        try:
            payload = res.json()
        except ValueError:
            payload = {"error": {"message": res.text[:300] or f"HTTP {res.status_code}"}}

        if not res.ok or "error" in payload:
            err = payload.get("error") if isinstance(payload.get("error"), dict) else {}
            msg = str(err.get("message") or payload.get("error") or f"HTTP {res.status_code}")
            code = err.get("code") if isinstance(err.get("code"), int) else None
            subcode = err.get("error_subcode") if isinstance(err.get("error_subcode"), int) else None
            unsupported = _looks_unsupported_delete(method, res.status_code, code, msg)
            raise GraphApiError(
                msg,
                http_status=res.status_code if res.status_code >= 400 else 400,
                code=code,
                subcode=subcode,
                unsupported_by_instagram_login=unsupported,
            )
        return payload if isinstance(payload, dict) else {}

    def get_profile(self) -> dict[str, Any]:
        fields = (
            "id,username,name,account_type,profile_picture_url,"
            "followers_count,follows_count,media_count,biography,website"
        )
        return self._request("GET", self.user_id, params={"fields": fields})

    def get_publishing_limit(self) -> dict[str, Any]:
        raw = self._request(
            "GET",
            f"{self.user_id}/content_publishing_limit",
            params={"fields": "quota_usage,config"},
        )
        entry = (raw.get("data") or [raw])[0] if isinstance(raw.get("data"), list) else raw
        usage = int(entry.get("quota_usage") or 0)
        cfg = entry.get("config") if isinstance(entry.get("config"), dict) else {}
        quota_total = int(cfg.get("quota_total") or 50)
        # Plafon efektif umpomenfess max 50/24 jam
        effective_ceiling = min(50, quota_total)
        return {
            "quotaUsage": usage,
            "quotaTotal": quota_total,
            "effectiveCeiling": effective_ceiling,
            "quotaDuration": int(cfg.get("quota_duration") or 86400),
            "remaining": max(0, effective_ceiling - usage),
        }

    def get_account_insights(self, period: str = "day") -> dict[str, Any]:
        metrics = "reach,profile_views,accounts_engaged,total_interactions"
        raw = self._request(
            "GET",
            f"{self.user_id}/insights",
            params={"metric": metrics, "period": period, "metric_type": "total_value"},
        )
        out: dict[str, Any] = {"period": period, "metrics": []}
        for row in raw.get("data") or []:
            if not isinstance(row, dict):
                continue
            total_val = (row.get("total_value") or {}).get("value")
            if total_val is None and isinstance(row.get("values"), list) and row["values"]:
                total_val = row["values"][-1].get("value")
            out["metrics"].append(
                {
                    "name": row.get("name"),
                    "title": row.get("title") or row.get("name"),
                    "value": total_val,
                }
            )
        return out

    def list_media(self, limit: int = 24, after: str | None = None) -> dict[str, Any]:
        fields = (
            "id,caption,media_type,media_product_type,media_url,thumbnail_url,permalink,timestamp,"
            "like_count,comments_count,children{id,media_type,media_url,thumbnail_url}"
        )
        params: dict[str, Any] = {"fields": fields, "limit": max(1, min(limit, 50))}
        if after:
            params["after"] = after
        raw = self._request("GET", f"{self.user_id}/media", params=params)
        items = [_normalize_graph_media(item) for item in (raw.get("data") or []) if isinstance(item, dict)]
        cursors = (raw.get("paging") or {}).get("cursors") or {}
        next_cursor = cursors.get("after") if (raw.get("paging") or {}).get("next") else None
        return {"items": items, "nextCursor": next_cursor, "source": "graph"}

    def list_reels(self, limit: int = 24, max_scan_pages: int = 50) -> dict[str, Any]:
        target = max(1, min(limit, 50))
        fields = (
            "id,caption,media_type,media_product_type,media_url,thumbnail_url,"
            "permalink,timestamp,like_count,comments_count"
        )
        reels: list[dict[str, Any]] = []
        after: str | None = None
        for _ in range(max_scan_pages):
            params: dict[str, Any] = {"fields": fields, "limit": 50}
            if after:
                params["after"] = after
            raw = self._request("GET", f"{self.user_id}/media", params=params)
            for row in raw.get("data") or []:
                if not isinstance(row, dict):
                    continue
                item = _normalize_graph_media(row)
                if item["isReel"]:
                    reels.append(item)
                    if len(reels) >= target:
                        break
            if len(reels) >= target:
                break
            paging = raw.get("paging") or {}
            cursors = paging.get("cursors") or {}
            after = cursors.get("after") if paging.get("next") else None
            if not after:
                break
        return {"items": reels[:target], "nextCursor": None, "source": "graph"}

    def get_media_insights(self, media_id: str, media_type: str = "IMAGE") -> dict[str, Any]:
        metric_sets = (
            ["views,reach,saved,likes,comments,shares,total_interactions"]
            if media_type != "VIDEO"
            else ["views,reach,saved,likes,comments,shares,total_interactions,plays"]
        )
        metric_sets.append("reach,saved,likes,comments,shares,total_interactions")
        metric_sets.append("impressions,reach,saved")

        last_err: Exception | None = None
        for metrics in metric_sets:
            try:
                raw = self._request("GET", f"{media_id}/insights", params={"metric": metrics})
                parsed: dict[str, Any] = {}
                for row in raw.get("data") or []:
                    name = row.get("name")
                    vals = row.get("values") or []
                    if name and vals:
                        parsed[str(name)] = vals[0].get("value")
                return {"source": "graph", "metrics": parsed}
            except GraphApiError as exc:
                last_err = exc
                continue
        raise last_err or GraphApiError("Insights media tidak tersedia.")

    def list_comments(self, media_id: str, limit: int = 50) -> list[dict[str, Any]]:
        fields = "id,text,username,timestamp,like_count,hidden,replies{id,text,username,timestamp,like_count,hidden}"
        raw = self._request(
            "GET",
            f"{media_id}/comments",
            params={"fields": fields, "limit": max(1, min(limit, 100))},
        )
        out: list[dict[str, Any]] = []
        for row in raw.get("data") or []:
            if not isinstance(row, dict):
                continue
            replies_raw = (row.get("replies") or {}).get("data") or []
            out.append(
                {
                    "id": str(row.get("id") or ""),
                    "text": str(row.get("text") or ""),
                    "username": str(row.get("username") or "pengguna"),
                    "timestamp": row.get("timestamp"),
                    "likeCount": int(row.get("like_count") or 0),
                    "hidden": bool(row.get("hidden", False)),
                    "replies": [
                        {
                            "id": str(r.get("id") or ""),
                            "text": str(r.get("text") or ""),
                            "username": str(r.get("username") or "pengguna"),
                            "timestamp": r.get("timestamp"),
                            "likeCount": int(r.get("like_count") or 0),
                            "hidden": bool(r.get("hidden", False)),
                        }
                        for r in replies_raw
                        if isinstance(r, dict)
                    ],
                }
            )
        return out

    def post_comment(self, media_id: str, message: str) -> dict[str, Any]:
        return self._request("POST", f"{media_id}/comments", data={"message": message})

    def reply_comment(self, comment_id: str, message: str) -> dict[str, Any]:
        return self._request("POST", f"{comment_id}/replies", data={"message": message})

    def hide_comment(self, comment_id: str, hide: bool = True) -> dict[str, Any]:
        return self._request("POST", comment_id, data={"hide": "true" if hide else "false"})

    def delete_comment(self, comment_id: str) -> dict[str, Any]:
        return self._request("DELETE", comment_id)

    def delete_media(self, media_id: str) -> dict[str, Any]:
        return self._request("DELETE", media_id)

    def publish_media(self, image_urls: list[str], caption: str) -> tuple[str, str]:
        if not image_urls:
            raise GraphApiError("Tidak ada URL gambar untuk dipublish.", http_status=400)
        if len(image_urls) == 1:
            created = self._create_container(
                {"image_url": image_urls[0], "caption": caption}
            )
            creation_id = str(created.get("id") or "")
        else:
            children: list[str] = []
            for url in image_urls:
                child = self._create_container({"image_url": url, "is_carousel_item": "true"})
                children.append(str(child.get("id") or ""))
            parent = self._create_container(
                {"media_type": "CAROUSEL", "children": ",".join(children), "caption": caption}
            )
            creation_id = str(parent.get("id") or "")

        media_id = self._publish_container(creation_id)
        permalink = self.get_permalink(media_id)
        return media_id, permalink

    def _create_container(self, data: dict[str, Any]) -> dict[str, Any]:
        """Buat media container; aman diulang sekali bila koneksi putus."""
        for attempt in (1, 2):
            try:
                return self._request(
                    "POST",
                    f"{self.user_id}/media",
                    data=data,
                    timeout=PUBLISH_REQUEST_TIMEOUT_S,
                )
            except GraphApiError as exc:
                if attempt == 2 or not exc.network_error:
                    raise
                time.sleep(2.0)
        raise GraphApiError("Gagal membuat media container.", http_status=502, network_error=True)

    def _publish_container(self, creation_id: str) -> str:
        last_err: Exception | None = None
        for _ in range(PUBLISH_POLL_MAX):
            try:
                res = self._request(
                    "POST",
                    f"{self.user_id}/media_publish",
                    data={"creation_id": creation_id},
                    timeout=PUBLISH_REQUEST_TIMEOUT_S,
                )
                return str(res.get("id") or "")
            except GraphApiError as exc:
                last_err = exc
                if exc.network_error:
                    # Tidak diulang otomatis: post bisa saja sudah tayang.
                    raise GraphApiError(
                        f"{exc}. {NETWORK_TIMEOUT_HINT}",
                        http_status=504,
                        network_error=True,
                    ) from exc
                if not _is_container_not_ready(str(exc), exc.subcode):
                    raise
                time.sleep(PUBLISH_POLL_DELAY_S)
        raise last_err or GraphApiError("Container publish belum siap.")

    def get_permalink(self, media_id: str) -> str:
        try:
            meta = self._request("GET", media_id, params={"fields": "permalink"})
            if isinstance(meta.get("permalink"), str):
                return meta["permalink"]
        except GraphApiError:
            pass
        return f"https://www.instagram.com/p/{media_id}/"

    def probe_capabilities(self) -> list[dict[str, Any]]:
        if not self.configured:
            return [
                {"name": "Profil Akun", "endpoint": "GET /{user_id}", "supported": False, "note": "IG_USER_ID / IG_ACCESS_TOKEN belum diset"},
                {"name": "Kuota Publish", "endpoint": "GET /{user_id}/content_publishing_limit", "supported": False, "note": "Belum dikonfigurasi"},
                {"name": "Daftar Media", "endpoint": "GET /{user_id}/media", "supported": False, "note": "Belum dikonfigurasi"},
                {"name": "Insights Akun", "endpoint": "GET /{user_id}/insights", "supported": False, "note": "Belum dikonfigurasi"},
                {"name": "Moderasi Komentar", "endpoint": "GET/POST/DELETE /{media|comment}", "supported": False, "note": "Belum dikonfigurasi"},
                {"name": "Hapus Media (Delete Content)", "endpoint": "DELETE /{media_id}", "supported": False, "note": "Graph Instagram Login tidak menyediakan DELETE media; gunakan Instagrapi sebagai fallback"},
            ]

        checks = [
            ("Profil Akun", "GET /{user_id}", self.get_profile),
            ("Kuota Publish 24h", "GET /{user_id}/content_publishing_limit", self.get_publishing_limit),
            ("Daftar Media", "GET /{user_id}/media", lambda: self.list_media(limit=1)),
            ("Insights Akun", "GET /{user_id}/insights", lambda: self.get_account_insights("day")),
        ]
        results: list[dict[str, Any]] = []
        for name, endpoint, fn in checks:
            try:
                fn()
                results.append({"name": name, "endpoint": endpoint, "supported": True, "note": "Aktif & dapat diakses"})
            except GraphApiError as exc:
                results.append({"name": name, "endpoint": endpoint, "supported": False, "note": str(exc)[:180]})

        results.append({
            "name": "Moderasi Komentar",
            "endpoint": "GET/POST/DELETE /{media|comment}",
            "supported": results[2]["supported"],
            "note": "Aktif bersama scope instagram_business_manage_comments" if results[2]["supported"] else "Memerlukan akses media aktif",
        })
        results.append({
            "name": "Hapus Media (Delete Content)",
            "endpoint": "DELETE /{media_id}",
            "supported": False,
            "note": "Dicoba otomatis dulu bila method=auto; bila Graph Instagram Login menolak, otomatis fallback ke Instagrapi.",
        })
        return results


def _normalize_graph_media(row: dict[str, Any]) -> dict[str, Any]:
    media_type = str(row.get("media_type") or "IMAGE")
    media_product_type = str(row.get("media_product_type") or "").upper() or None
    permalink = str(row.get("permalink") or "")
    is_reel = (media_product_type == "REELS") or ("/reel/" in permalink.lower())
    children_data = (row.get("children") or {}).get("data") or []
    slides: list[str] = []
    for child in children_data:
        if isinstance(child, dict):
            url = child.get("media_url") or child.get("thumbnail_url")
            if isinstance(url, str) and url:
                slides.append(url)
    if media_type == "VIDEO":
        primary_url = row.get("thumbnail_url") or ""
        video_url = row.get("media_url")
    else:
        primary_url = row.get("media_url") or row.get("thumbnail_url") or (slides[0] if slides else "")
        video_url = None
    if not slides and isinstance(primary_url, str) and primary_url:
        slides = [primary_url]
    return {
        "id": str(row.get("id") or ""),
        "pk": str(row.get("id") or ""),
        "caption": str(row.get("caption") or ""),
        "mediaType": media_type,
        "mediaProductType": media_product_type,
        "isReel": is_reel,
        "mediaUrl": str(primary_url or ""),
        "videoUrl": str(video_url) if isinstance(video_url, str) and video_url else None,
        "slides": slides,
        "permalink": permalink,
        "timestamp": row.get("timestamp"),
        "likeCount": int(row.get("like_count") or 0),
        "commentsCount": int(row.get("comments_count") or 0),
        "source": "graph",
    }


def _is_container_not_ready(msg: str, subcode: int | None) -> bool:
    if subcode == 2207046:
        return True
    lower = msg.lower()
    return "not ready" in lower or "not finish" in lower or "media id" in lower


def _looks_unsupported_delete(method: str, status: int, code: int | None, msg: str) -> bool:
    if method.upper() != "DELETE":
        return False
    lower = msg.lower()
    return (
        status in (400, 403, 404, 405)
        or code in (3, 10, 100, 200, 803)
        or any(hint in lower for hint in ("unsupported", "capability", "permission", "delete", "does not exist"))
    )
