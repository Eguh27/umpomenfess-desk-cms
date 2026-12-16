"""Katalog permission RBAC, principal pengguna, validator, dan FastAPI dependency guards."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from fastapi import Depends, Request

PERMISSION_CATALOG: tuple[dict[str, str], ...] = (
    {
        "key": "overview:read",
        "group": "Ringkasan",
        "label": "Lihat Ringkasan",
        "description": "Melihat ringkasan operasional, jumlah antrean, profil, dan kuota IG.",
    },
    {
        "key": "moderation:read",
        "group": "Moderasi Gambar",
        "label": "Lihat Antrean Moderasi",
        "description": "Melihat daftar kiriman bergambar Pinterest yang menunggu review.",
    },
    {
        "key": "moderation:review",
        "group": "Moderasi Gambar",
        "label": "Setujui / Tolak Moderasi",
        "description": "Menyetujui (accept) atau menolak (decline) kiriman moderasi gambar.",
    },
    {
        "key": "moderation:publish",
        "group": "Moderasi Gambar",
        "label": "Publish Langsung dari Moderasi",
        "description": "Menerbitkan kiriman moderasi langsung ke Instagram via API/Instagrapi.",
    },
    {
        "key": "waiting:read",
        "group": "Waiting List Manual",
        "label": "Lihat & Unduh Waiting List",
        "description": "Melihat antrean waiting list manual dan mengunduh aset gambar/ZIP.",
    },
    {
        "key": "waiting:manage",
        "group": "Waiting List Manual",
        "label": "Kelola Waiting List Manual",
        "description": "Menandai selesai manual, mengembalikan ke worker (requeue), atau menolak item.",
    },
    {
        "key": "waiting:publish",
        "group": "Waiting List Manual",
        "label": "Publish dari Waiting List",
        "description": "Menerbitkan item waiting list ke Instagram via Instagrapi atau Graph API.",
    },
    {
        "key": "ig:read",
        "group": "Konten Instagram",
        "label": "Lihat Konten & Insights IG",
        "description": "Melihat feed, Reels, profil, kuota, insights, dan komentar Instagram.",
    },
    {
        "key": "ig:comment",
        "group": "Konten Instagram",
        "label": "Kelola Komentar IG",
        "description": "Membalas, menyembunyikan, atau menghapus komentar pada postingan IG.",
    },
    {
        "key": "ig:edit",
        "group": "Konten Instagram",
        "label": "Edit & Aksi Feed IG",
        "description": "Mengubah caption, pin/unpin, arsipkan, dan bagikan postingan ke Story.",
    },
    {
        "key": "ig:delete",
        "group": "Konten Instagram",
        "label": "Hapus Postingan IG (Delete Content)",
        "description": "Menghapus postingan permanen dari Instagram dan sinkronisasi status DB.",
    },
    {
        "key": "ig:auth",
        "group": "Pengaturan & Sesi IG",
        "label": "Kelola Sesi Instagrapi",
        "description": "Melihat status sesi, uji kapabilitas API, login, dan logout Instagrapi.",
    },
    {
        "key": "roles:manage",
        "group": "Administrasi",
        "label": "Kelola Role & Hak Akses",
        "description": "Membuat role baru, mengubah daftar permission role, dan menghapus role kustom.",
    },
    {
        "key": "users:manage",
        "group": "Administrasi",
        "label": "Kelola Pengguna & Password",
        "description": "Membuat akun user, mengubah role, menonaktifkan akun, dan reset password.",
    },
    {
        "key": "audit:read",
        "group": "Administrasi",
        "label": "Lihat Log Aktivitas",
        "description": "Melihat riwayat aktivitas Menfess, Waiting List Manual, dan Aktivitas Admin.",
    },
)

ALL_PERMISSIONS: frozenset[str] = frozenset(p["key"] for p in PERMISSION_CATALOG)
PERMISSION_ORDER: dict[str, int] = {p["key"]: i for i, p in enumerate(PERMISSION_CATALOG)}
SUPER_ADMIN_LOCKED_PERMISSIONS: frozenset[str] = frozenset({"roles:manage", "users:manage", "audit:read"})
DEFAULT_OPERATOR_PERMISSIONS: frozenset[str] = ALL_PERMISSIONS - SUPER_ADMIN_LOCKED_PERMISSIONS

AUDIT_CATEGORIES: tuple[str, ...] = ("menfess", "waiting", "admin")
AUDIT_ACTIONS_BY_CATEGORY: dict[str, tuple[str, ...]] = {
    "menfess": (
        "menfess.accept",
        "menfess.decline",
        "menfess.publish",
        "menfess.delete",
    ),
    "waiting": (
        "waiting.complete",
        "waiting.requeue",
        "waiting.fail",
    ),
    "admin": (
        "role.create",
        "role.update",
        "role.delete",
        "user.create",
        "user.update",
        "user.toggle_active",
        "user.reset_password",
        "user.change_password",
        "ig_auth.login",
        "ig_auth.logout",
    ),
}

_USERNAME_RE = re.compile(r"^[a-z0-9@._-]{3,64}$")
_ROLE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")
MIN_PASSWORD_LEN = 8


class AuthRequiredError(Exception):
    def __init__(self, message: str = "Sesi login diperlukan. Silakan masuk terlebih dahulu.") -> None:
        super().__init__(message)
        self.message = message


class PermissionDeniedError(Exception):
    def __init__(self, message: str = "Anda tidak memiliki izin untuk mengakses fitur ini.") -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class UserPrincipal:
    id: int | None
    username: str
    display_name: str
    role: str
    role_name: str
    permissions: frozenset[str]
    source: str = "db"  # "db" | "env"
    must_change_password: bool = False
    token_version: int = 1
    is_active: bool = True

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    def can_any(self, *permissions: str) -> bool:
        return any(p in self.permissions for p in permissions)

    def sorted_permissions(self) -> list[str]:
        return sorted(self.permissions, key=lambda k: PERMISSION_ORDER.get(k, 999))

    def to_public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "username": self.username,
            "displayName": self.display_name or self.username,
            "role": self.role,
            "roleName": self.role_name,
            "source": self.source,
            "mustChangePassword": self.must_change_password,
            "permissions": self.sorted_permissions(),
        }


def env_super_admin_principal(username: str) -> UserPrincipal:
    clean = (username or "admin").strip() or "admin"
    return UserPrincipal(
        id=None,
        username=clean,
        display_name=f"{clean} (Env)",
        role="super_admin",
        role_name="Super Admin",
        permissions=ALL_PERMISSIONS,
        source="env",
        must_change_password=False,
        token_version=1,
        is_active=True,
    )


def normalize_username(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    clean = raw.strip().lower()
    if not _USERNAME_RE.match(clean):
        return None
    return clean


def normalize_role_slug(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    clean = raw.strip().lower().replace(" ", "_")
    if not _ROLE_SLUG_RE.match(clean):
        return None
    return clean


def validate_password(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    if len(raw) < MIN_PASSWORD_LEN or len(raw) > 256:
        return None
    return raw


def validate_permissions(raw: Any) -> list[str]:
    if not isinstance(raw, Iterable) or isinstance(raw, (str, bytes, dict)):
        raise ValueError("Daftar permissions harus berupa array string.")
    cleaned: set[str] = set()
    invalid: list[str] = []
    for item in raw:
        key = str(item or "").strip()
        if not key:
            continue
        if key not in ALL_PERMISSIONS:
            invalid.append(key)
        else:
            cleaned.add(key)
    if invalid:
        raise ValueError(f"Permission tidak dikenal: {', '.join(sorted(invalid))}.")
    return sorted(cleaned, key=lambda k: PERMISSION_ORDER.get(k, 999))


def get_current_user(request: Request) -> UserPrincipal:
    user = getattr(request.state, "user", None)
    if not isinstance(user, UserPrincipal):
        raise AuthRequiredError()
    return user


def require_permission(*perms: str) -> Callable[..., UserPrincipal]:
    """Dependency FastAPI: user wajib memiliki seluruh permission yang disebutkan."""

    def _guard(user: UserPrincipal = Depends(get_current_user)) -> UserPrincipal:
        if not all(user.can(p) for p in perms):
            raise PermissionDeniedError("Hak akses Anda tidak mencukupi untuk tindakan ini.")
        return user

    return _guard


def require_any_permission(*perms: str) -> Callable[..., UserPrincipal]:
    """Dependency FastAPI: user wajib memiliki minimal salah satu permission."""

    def _guard(user: UserPrincipal = Depends(get_current_user)) -> UserPrincipal:
        if not user.can_any(*perms):
            raise PermissionDeniedError("Hak akses Anda tidak mencukupi untuk melihat halaman ini.")
        return user

    return _guard
