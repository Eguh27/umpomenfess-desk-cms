"""Konfigurasi env, validasi origin/host deploy, dan helper loopback."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Request

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = BASE_DIR / ".env"
DEFAULT_SESSION_FILE = BASE_DIR / "session.json"
DEFAULT_GRAPH_BASE = "https://graph.instagram.com/v21.0"
DEFAULT_GH_REPO = "Eguh27/workers"

_ENV_LINE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


def parse_env_file(path: Path) -> dict[str, str]:
    """Baca KEY=VALUE dari berkas .env tanpa dependensi eksternal."""
    out: dict[str, str] = {}
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in raw.splitlines():
        match = _ENV_LINE_RE.match(line)
        if not match:
            continue
        value = match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[match.group(1)] = value
    return out


@dataclass(frozen=True)
class Settings:
    database_url: str
    ig_user_id: str
    ig_access_token: str
    ig_graph_base: str
    ig_sessionid: str
    gh_pat: str
    gh_repo: str
    session_file: Path
    port: int
    admin_username: str = "admin"
    admin_password: str = ""
    admin_password_hash: str = ""
    session_secret: str = ""
    session_ttl_seconds: int = 168 * 3600
    host: str = "0.0.0.0"
    allowed_origins: tuple[str, ...] = ()

    @property
    def db_configured(self) -> bool:
        return bool(self.database_url.strip())

    @property
    def graph_configured(self) -> bool:
        return bool(self.ig_user_id.strip() and self.ig_access_token.strip())

    @property
    def dispatch_configured(self) -> bool:
        return bool(self.gh_pat.strip())

    @property
    def auth_configured(self) -> bool:
        return bool(
            self.admin_username.strip()
            and (self.admin_password.strip() or self.admin_password_hash.strip())
        )


def load_settings(env_file: Path | None = None) -> Settings:
    """Muat konfigurasi; process.env selalu menang atas .env lokal."""
    target = env_file or Path(os.environ.get("DESK_ENV_FILE") or DEFAULT_ENV_FILE)
    file_env = parse_env_file(target)

    def read(key: str, default: str = "") -> str:
        val = os.environ.get(key)
        if val is not None and val.strip() != "":
            return val.strip()
        return file_env.get(key, default).strip()

    port_raw = read("PORT", "8789")
    try:
        port = max(1, min(65535, int(port_raw)))
    except ValueError:
        port = 8789

    ttl_raw = read("SESSION_TTL_HOURS", "168")
    try:
        ttl_hours = max(1, min(720, int(ttl_raw)))
    except ValueError:
        ttl_hours = 168

    allowed_raw = read("ALLOWED_ORIGINS")
    allowed_origins = tuple(
        item.strip().lower().rstrip("/")
        for item in allowed_raw.split(",")
        if item.strip()
    )

    return Settings(
        database_url=read("DATABASE_URL"),
        ig_user_id=read("IG_USER_ID"),
        ig_access_token=read("IG_ACCESS_TOKEN"),
        ig_graph_base=read("IG_GRAPH_BASE", DEFAULT_GRAPH_BASE).rstrip("/") or DEFAULT_GRAPH_BASE,
        ig_sessionid=read("IG_SESSIONID"),
        gh_pat=read("GH_PAT"),
        gh_repo=read("GH_REPO", DEFAULT_GH_REPO) or DEFAULT_GH_REPO,
        session_file=Path(read("IG_SESSION_FILE") or DEFAULT_SESSION_FILE),
        port=port,
        admin_username=read("ADMIN_USERNAME", "admin") or "admin",
        admin_password=read("ADMIN_PASSWORD"),
        admin_password_hash=read("ADMIN_PASSWORD_HASH"),
        session_secret=read("SESSION_SECRET"),
        session_ttl_seconds=ttl_hours * 3600,
        host=read("HOST", "0.0.0.0") or "0.0.0.0",
        allowed_origins=allowed_origins,
    )


def strip_host_port(raw_host: str | None) -> str:
    """Ambil hostname bersih dari header Host atau netloc."""
    value = (raw_host or "").strip().lower()
    if not value:
        return ""
    if value.startswith("["):
        end = value.find("]")
        return value[: end + 1] if end != -1 else value
    return value.split(":", 1)[0]


def is_loopback_host(raw_host: str | None) -> bool:
    """True hanya untuk localhost, 127.0.0.1, atau ::1."""
    return strip_host_port(raw_host) in _LOOPBACK_HOSTS


def effective_host(request: Request) -> str:
    """Ambil host aktual (mendukung reverse proxy PaaS lewat X-Forwarded-Host)."""
    fwd_host = (request.headers.get("x-forwarded-host") or "").split(",", 1)[0].strip()
    raw = fwd_host or request.headers.get("host") or request.url.netloc or ""
    return raw.strip().lower()


def is_https_request(request: Request) -> bool:
    """True jika request masuk via HTTPS (langsung atau melalui X-Forwarded-Proto)."""
    proto = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    if proto:
        return proto == "https"
    return request.url.scheme == "https"


def client_ip(request: Request) -> str:
    """Ambil IP klien untuk rate limit login (mendukung X-Forwarded-For)."""
    fwd = (request.headers.get("x-forwarded-for") or "").split(",", 1)[0].strip()
    if fwd:
        return fwd
    return request.client.host if request.client else "unknown"


def is_loopback_request(request: Request) -> bool:
    """Pastikan Host header dan URL request keduanya loopback lokal."""
    host_header = request.headers.get("host") or request.url.netloc
    if not is_loopback_host(host_header):
        return False
    if request.url.hostname and not is_loopback_host(request.url.hostname):
        return False
    return True


def _origin_matches(raw_url: str, host: str, allowed_origins: tuple[str, ...]) -> bool:
    try:
        parsed = urlparse(raw_url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    origin_base = f"{parsed.scheme}://{parsed.netloc.lower()}"
    return parsed.netloc.lower() == host or origin_base in allowed_origins


def is_same_origin_request(
    request: Request,
    allowed_origins: tuple[str, ...] = (),
) -> bool:
    """Validasi Origin/Referer pada mutasi untuk mencegah CSRF di lokal maupun deploy."""
    host = effective_host(request)
    origin = (request.headers.get("origin") or "").strip()
    if origin:
        return _origin_matches(origin, host, allowed_origins)
    referer = (request.headers.get("referer") or "").strip()
    if referer:
        return _origin_matches(referer, host, allowed_origins)
    return True


def is_same_origin_loopback(request: Request) -> bool:
    """Validasi Origin/Referer pada mutasi loopback agar CSRF lintas situs ditolak."""
    if not is_loopback_request(request):
        return False
    return is_same_origin_request(request)
