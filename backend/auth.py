"""Autentikasi admin Desk CMS: verifikasi password, cookie HMAC-SHA256, dan rate limit."""

from __future__ import annotations

import base64
import getpass
import hashlib
import hmac
import json
import secrets
import threading
import time
from typing import Any

from fastapi import Request, Response

from backend.config import Settings, is_https_request
from backend.rbac import UserPrincipal, env_super_admin_principal

HTTPS_COOKIE_NAME = "__Host-desk_session"
HTTP_COOKIE_NAME = "desk_session"
MAX_LOGIN_FAILURES = 8
LOGIN_WINDOW_S = 900.0


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(raw: str) -> bytes:
    pad = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode(raw + pad)


def hash_password(password: str) -> str:
    """Buat hash password scrypt untuk disimpan sebagai ADMIN_PASSWORD_HASH."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(candidate: str, *, plain: str = "", hashed: str = "") -> bool:
    """Verifikasi kandidat password terhadap ADMIN_PASSWORD_HASH atau ADMIN_PASSWORD."""
    if hashed:
        parts = hashed.split("$")
        try:
            if parts[0] == "scrypt" and len(parts) == 3:
                salt = bytes.fromhex(parts[1])
                expected = bytes.fromhex(parts[2])
                derived = hashlib.scrypt(
                    candidate.encode("utf-8"),
                    salt=salt,
                    n=2**14,
                    r=8,
                    p=1,
                    dklen=len(expected),
                )
                return hmac.compare_digest(derived, expected)
            if parts[0] == "pbkdf2_sha256" and len(parts) == 4:
                iters = int(parts[1])
                salt = bytes.fromhex(parts[2])
                expected = bytes.fromhex(parts[3])
                derived = hashlib.pbkdf2_hmac(
                    "sha256",
                    candidate.encode("utf-8"),
                    salt,
                    iters,
                    dklen=len(expected),
                )
                return hmac.compare_digest(derived, expected)
        except (ValueError, TypeError):
            return False
        return False

    if plain:
        cand_digest = hashlib.sha256(candidate.encode("utf-8")).digest()
        plain_digest = hashlib.sha256(plain.encode("utf-8")).digest()
        return hmac.compare_digest(cand_digest, plain_digest)
    return False


def verify_credentials(username: str, password: str, settings: Settings) -> bool:
    """Periksa username dan password admin dalam waktu konstan."""
    if not settings.auth_configured:
        return False
    user_digest = hashlib.sha256(username.strip().encode("utf-8")).digest()
    expected_digest = hashlib.sha256(settings.admin_username.strip().encode("utf-8")).digest()
    user_ok = hmac.compare_digest(user_digest, expected_digest)
    pass_ok = verify_password(
        password,
        plain=settings.admin_password.strip(),
        hashed=settings.admin_password_hash.strip(),
    )
    return user_ok and pass_ok


class SessionManager:
    """Penerbit dan verifikator token cookie sesi HMAC-SHA256 beserta rate limit login."""

    def __init__(self, secret: str, ttl_seconds: int = 168 * 3600) -> None:
        clean = secret.strip()
        self.ephemeral = not bool(clean)
        key_str = clean or secrets.token_urlsafe(32)
        self._key = key_str.encode("utf-8")
        self.ttl_seconds = max(300, int(ttl_seconds))
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def issue_token(
        self,
        username: str,
        *,
        uid: int | None = None,
        token_version: int = 1,
        source: str = "env",
    ) -> str:
        now = int(time.time())
        payload = {
            "u": username,
            "uid": uid,
            "tv": int(token_version),
            "src": source if source in ("db", "env") else "env",
            "iat": now,
            "exp": now + self.ttl_seconds,
            "n": secrets.token_hex(8),
        }
        body = _b64e(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        sig = _b64e(hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def verify_token(self, token: str | None) -> dict[str, Any] | None:
        if not token or "." not in token:
            return None
        body, sig = token.split(".", 1)
        expected = _b64e(hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        try:
            payload = json.loads(_b64d(body).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(payload, dict):
            return None
        username = payload.get("u")
        exp = payload.get("exp")
        if not isinstance(username, str) or not username or not isinstance(exp, int):
            return None
        if exp <= int(time.time()):
            return None
        uid = payload.get("uid")
        if uid is not None and not isinstance(uid, int):
            return None
        raw_tv = payload.get("tv", 1)
        if not isinstance(raw_tv, int) or raw_tv < 1:
            return None
        src = payload.get("src", "env")
        if src not in ("db", "env"):
            return None
        return {"uid": uid, "username": username, "tv": raw_tv, "src": src, "exp": exp}

    def read_session(self, request: Request) -> dict[str, Any] | None:
        if is_https_request(request):
            token = request.cookies.get(HTTPS_COOKIE_NAME)
        else:
            token = request.cookies.get(HTTP_COOKIE_NAME) or request.cookies.get(HTTPS_COOKIE_NAME)
        return self.verify_token(token)

    def set_cookie(
        self,
        response: Response,
        request: Request,
        username: str,
        *,
        uid: int | None = None,
        token_version: int = 1,
        source: str = "env",
    ) -> None:
        https = is_https_request(request)
        name = HTTPS_COOKIE_NAME if https else HTTP_COOKIE_NAME
        response.set_cookie(
            key=name,
            value=self.issue_token(
                username,
                uid=uid,
                token_version=token_version,
                source=source,
            ),
            max_age=self.ttl_seconds,
            httponly=True,
            secure=https,
            samesite="lax",
            path="/",
        )

    def clear_cookie(self, response: Response) -> None:
        response.delete_cookie(
            key=HTTPS_COOKIE_NAME,
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
        response.delete_cookie(
            key=HTTP_COOKIE_NAME,
            path="/",
            secure=False,
            httponly=True,
            samesite="lax",
        )
        response.headers["Clear-Site-Data"] = '"cookies", "storage", "cache"'

    def retry_after_seconds(self, ip: str) -> int:
        now = time.monotonic()
        cutoff = now - LOGIN_WINDOW_S
        with self._lock:
            recent = [ts for ts in self._failures.get(ip, []) if ts > cutoff]
            self._failures[ip] = recent
            if len(recent) < MAX_LOGIN_FAILURES:
                return 0
            return max(1, int(LOGIN_WINDOW_S - (now - recent[0])) + 1)

    def record_failure(self, ip: str) -> None:
        now = time.monotonic()
        cutoff = now - LOGIN_WINDOW_S
        with self._lock:
            recent = [ts for ts in self._failures.get(ip, []) if ts > cutoff]
            recent.append(now)
            self._failures[ip] = recent

    def clear_failures(self, ip: str) -> None:
        with self._lock:
            self._failures.pop(ip, None)


def resolve_session_user(
    session: dict[str, Any] | None,
    settings: Settings,
    rbac: Any,
) -> UserPrincipal | None:
    """Resolve payload token sesi menjadi UserPrincipal aktif (DB atau bypass .env)."""
    if session is None:
        return None
    src = session.get("src", "env")
    if src == "env":
        if not settings.auth_configured:
            return None
        u_digest = hashlib.sha256(str(session.get("username") or "").strip().encode("utf-8")).digest()
        exp_digest = hashlib.sha256(settings.admin_username.strip().encode("utf-8")).digest()
        if not hmac.compare_digest(u_digest, exp_digest):
            return None
        return env_super_admin_principal(settings.admin_username)

    if src == "db":
        uid = session.get("uid")
        if not isinstance(uid, int) or rbac is None or not rbac.configured:
            return None
        try:
            principal = rbac.resolve_user(uid)
        except Exception:
            return None
        if principal is None or not principal.is_active:
            return None
        if principal.token_version != session.get("tv"):
            return None
        return principal

    return None


if __name__ == "__main__":
    raw_password = getpass.getpass("Password admin baru: ")
    if not raw_password.strip():
        raise SystemExit("Password tidak boleh kosong.")
    print(f"ADMIN_PASSWORD_HASH={hash_password(raw_password)}")
