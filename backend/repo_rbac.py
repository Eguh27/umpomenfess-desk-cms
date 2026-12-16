"""Repository Postgres untuk RBAC dinamis (desk_roles, desk_users) dan Audit Log (desk_audit_logs)."""

from __future__ import annotations

import json
import sys
import threading
import time
from typing import Any

from backend.auth import hash_password, verify_password
from backend.db import Database
from backend.rbac import (
    ALL_PERMISSIONS,
    AUDIT_ACTIONS_BY_CATEGORY,
    AUDIT_CATEGORIES,
    DEFAULT_OPERATOR_PERMISSIONS,
    PERMISSION_ORDER,
    SUPER_ADMIN_LOCKED_PERMISSIONS,
    UserPrincipal,
    normalize_role_slug,
    normalize_username,
    validate_password,
    validate_permissions,
)

SEED_SUPERADMIN_USERNAME = "superadmin@umpomenfess"
SEED_SUPERADMIN_PASSWORD = "adminbesar"
_CACHE_TTL_S = 60.0

_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS desk_roles (
        id          BIGSERIAL PRIMARY KEY,
        slug        TEXT UNIQUE NOT NULL,
        name        TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        permissions TEXT[] NOT NULL DEFAULT '{}',
        is_system   BOOLEAN NOT NULL DEFAULT FALSE,
        created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS desk_users (
        id                   BIGSERIAL PRIMARY KEY,
        username             TEXT UNIQUE NOT NULL,
        display_name         TEXT NOT NULL DEFAULT '',
        password_hash        TEXT NOT NULL,
        role_id              BIGINT NOT NULL REFERENCES desk_roles(id) ON DELETE RESTRICT,
        is_active            BOOLEAN NOT NULL DEFAULT TRUE,
        must_change_password BOOLEAN NOT NULL DEFAULT FALSE,
        token_version        INTEGER NOT NULL DEFAULT 1,
        created_by           BIGINT REFERENCES desk_users(id) ON DELETE SET NULL,
        created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        last_login_at        TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS desk_audit_logs (
        id              BIGSERIAL PRIMARY KEY,
        category        TEXT NOT NULL CHECK (category IN ('menfess', 'waiting', 'admin')),
        actor_user_id   BIGINT REFERENCES desk_users(id) ON DELETE SET NULL,
        actor_username  TEXT NOT NULL,
        actor_role      TEXT NOT NULL,
        action          TEXT NOT NULL,
        submission_code TEXT,
        target_id       TEXT,
        status          TEXT NOT NULL DEFAULT 'success' CHECK (status IN ('success', 'failed')),
        detail          JSONB NOT NULL DEFAULT '{}'::jsonb,
        ip_address      TEXT,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_desk_audit_logs_cat_created
        ON desk_audit_logs (category, created_at DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_desk_audit_logs_action
        ON desk_audit_logs (action, created_at DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_desk_audit_logs_code
        ON desk_audit_logs (submission_code)
    """,
)


class RbacError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _iso(val: Any) -> str | None:
    if val is None:
        return None
    return val.isoformat() if hasattr(val, "isoformat") else str(val)


def _sort_perms(perms: list[str] | frozenset[str] | set[str]) -> list[str]:
    return sorted(
        {str(p) for p in perms if str(p) in ALL_PERMISSIONS},
        key=lambda k: PERMISSION_ORDER.get(k, 999),
    )


class RbacRepo:
    """Mengelola desk_roles, desk_users, cache principal, dan desk_audit_logs di Postgres."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._cache_lock = threading.Lock()
        self._user_cache: dict[int, tuple[float, UserPrincipal]] = {}

    @property
    def configured(self) -> bool:
        return self._db.configured

    def invalidate_cache(self, user_id: int | None = None) -> None:
        with self._cache_lock:
            if user_id is None:
                self._user_cache.clear()
            else:
                self._user_cache.pop(user_id, None)

    def ensure_schema_and_seed(self) -> None:
        """Buat tabel jika belum ada dan lakukan seeding idempoten role & superadmin awal."""
        if not self.configured:
            return
        for stmt in _SCHEMA_STATEMENTS:
            self._db.execute(stmt)

        all_perms = _sort_perms(ALL_PERMISSIONS)
        op_perms = _sort_perms(DEFAULT_OPERATOR_PERMISSIONS)

        self._db.execute(
            """
            INSERT INTO desk_roles (slug, name, description, permissions, is_system)
            VALUES (%s, %s, %s, %s, TRUE)
            ON CONFLICT (slug) DO NOTHING
            """,
            (
                "super_admin",
                "Super Admin",
                "Akses penuh operasional, manajemen role & pengguna, serta log aktivitas.",
                all_perms,
            ),
        )
        self._db.execute(
            """
            INSERT INTO desk_roles (slug, name, description, permissions, is_system)
            VALUES (%s, %s, %s, %s, TRUE)
            ON CONFLICT (slug) DO NOTHING
            """,
            (
                "operator",
                "Operator",
                "Menjalankan operasional moderasi, waiting list, konten IG, dan sesi Instagrapi.",
                op_perms,
            ),
        )

        rows = self._db.query("SELECT id FROM desk_roles WHERE slug = 'super_admin'")
        if rows:
            sa_role_id = int(rows[0][0])
            self._db.execute(
                """
                INSERT INTO desk_users (username, display_name, password_hash, role_id, is_active, must_change_password)
                VALUES (%s, %s, %s, %s, TRUE, TRUE)
                ON CONFLICT (username) DO NOTHING
                """,
                (
                    SEED_SUPERADMIN_USERNAME,
                    "Super Admin",
                    hash_password(SEED_SUPERADMIN_PASSWORD),
                    sa_role_id,
                ),
            )
        self.invalidate_cache()

    # ---------- Auth & Principal Resolution ----------
    def authenticate(self, username: str, password: str) -> UserPrincipal | None:
        if not self.configured:
            return None
        clean_user = (username or "").strip().lower()
        if not clean_user or not password:
            return None
        rows = self._db.query(
            """
            SELECT u.id, u.username, u.display_name, u.password_hash, u.is_active,
                   u.must_change_password, u.token_version,
                   r.slug, r.name, r.permissions
              FROM desk_users u
              JOIN desk_roles r ON r.id = u.role_id
             WHERE u.username = %s
            """,
            (clean_user,),
        )
        if not rows:
            return None
        (
            uid,
            uname,
            display_name,
            pw_hash,
            is_active,
            must_change,
            token_version,
            role_slug,
            role_name,
            perms,
        ) = rows[0]
        if not is_active:
            return None
        if not verify_password(password, hashed=str(pw_hash or "")):
            return None

        try:
            self._db.execute("UPDATE desk_users SET last_login_at = NOW() WHERE id = %s", (uid,))
        except Exception:
            pass

        principal = UserPrincipal(
            id=int(uid),
            username=str(uname),
            display_name=str(display_name or ""),
            role=str(role_slug),
            role_name=str(role_name),
            permissions=frozenset(p for p in (perms or []) if p in ALL_PERMISSIONS),
            source="db",
            must_change_password=bool(must_change),
            token_version=int(token_version or 1),
            is_active=True,
        )
        with self._cache_lock:
            self._user_cache[principal.id] = (time.monotonic(), principal)
        return principal

    def resolve_user(self, user_id: int) -> UserPrincipal | None:
        if not self.configured:
            return None
        now = time.monotonic()
        with self._cache_lock:
            cached = self._user_cache.get(user_id)
            if cached and (now - cached[0]) < _CACHE_TTL_S:
                return cached[1]
        rows = self._db.query(
            """
            SELECT u.id, u.username, u.display_name, u.is_active,
                   u.must_change_password, u.token_version,
                   r.slug, r.name, r.permissions
              FROM desk_users u
              JOIN desk_roles r ON r.id = u.role_id
             WHERE u.id = %s
            """,
            (user_id,),
        )
        if not rows:
            return None
        (
            uid,
            uname,
            display_name,
            is_active,
            must_change,
            token_version,
            role_slug,
            role_name,
            perms,
        ) = rows[0]
        principal = UserPrincipal(
            id=int(uid),
            username=str(uname),
            display_name=str(display_name or ""),
            role=str(role_slug),
            role_name=str(role_name),
            permissions=frozenset(p for p in (perms or []) if p in ALL_PERMISSIONS),
            source="db",
            must_change_password=bool(must_change),
            token_version=int(token_version or 1),
            is_active=bool(is_active),
        )
        with self._cache_lock:
            self._user_cache[int(uid)] = (now, principal)
        return principal

    # ---------- Roles CRUD ----------
    def list_roles(self) -> list[dict[str, Any]]:
        rows = self._db.query(
            """
            SELECT r.id, r.slug, r.name, r.description, r.permissions, r.is_system,
                   r.created_at, r.updated_at, COUNT(u.id) AS user_count
              FROM desk_roles r
              LEFT JOIN desk_users u ON u.role_id = r.id
             GROUP BY r.id
             ORDER BY r.is_system DESC, r.id ASC
            """
        )
        return [
            {
                "id": int(r[0]),
                "slug": str(r[1]),
                "name": str(r[2]),
                "description": str(r[3] or ""),
                "permissions": _sort_perms(r[4] or []),
                "isSystem": bool(r[5]),
                "createdAt": _iso(r[6]),
                "updatedAt": _iso(r[7]),
                "userCount": int(r[8] or 0),
            }
            for r in rows
        ]

    def get_role(self, role_id: int) -> dict[str, Any] | None:
        rows = self._db.query(
            """
            SELECT r.id, r.slug, r.name, r.description, r.permissions, r.is_system,
                   r.created_at, r.updated_at, COUNT(u.id) AS user_count
              FROM desk_roles r
              LEFT JOIN desk_users u ON u.role_id = r.id
             WHERE r.id = %s
             GROUP BY r.id
            """,
            (role_id,),
        )
        if not rows:
            return None
        r = rows[0]
        return {
            "id": int(r[0]),
            "slug": str(r[1]),
            "name": str(r[2]),
            "description": str(r[3] or ""),
            "permissions": _sort_perms(r[4] or []),
            "isSystem": bool(r[5]),
            "createdAt": _iso(r[6]),
            "updatedAt": _iso(r[7]),
            "userCount": int(r[8] or 0),
        }

    def create_role(self, slug: str, name: str, description: str, permissions: list[str]) -> dict[str, Any]:
        clean_slug = normalize_role_slug(slug)
        if not clean_slug:
            raise RbacError(400, "Slug role harus 2–48 karakter (huruf kecil, angka, '-', '_').")
        clean_name = (name or "").strip()
        if not clean_name or len(clean_name) > 80:
            raise RbacError(400, "Nama role wajib diisi (maks 80 karakter).")
        try:
            valid_perms = validate_permissions(permissions)
        except ValueError as exc:
            raise RbacError(400, str(exc)) from exc

        existing = self._db.query("SELECT id FROM desk_roles WHERE slug = %s", (clean_slug,))
        if existing:
            raise RbacError(409, f"Role dengan slug '{clean_slug}' sudah ada.")

        rows = self._db.query(
            """
            INSERT INTO desk_roles (slug, name, description, permissions, is_system)
            VALUES (%s, %s, %s, %s, FALSE)
            RETURNING id
            """,
            (clean_slug, clean_name, (description or "").strip()[:300], valid_perms),
        )
        self.invalidate_cache()
        role = self.get_role(int(rows[0][0]))
        assert role is not None
        return role

    def update_role(
        self,
        role_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        permissions: list[str] | None = None,
    ) -> dict[str, Any]:
        role = self.get_role(role_id)
        if role is None:
            raise RbacError(404, "Role tidak ditemukan.")

        new_name = role["name"] if name is None else name.strip()
        if not new_name or len(new_name) > 80:
            raise RbacError(400, "Nama role tidak valid (1–80 karakter).")
        new_desc = role["description"] if description is None else description.strip()[:300]

        if permissions is None:
            new_perms = role["permissions"]
        else:
            try:
                new_perms = validate_permissions(permissions)
            except ValueError as exc:
                raise RbacError(400, str(exc)) from exc
            if role["slug"] == "super_admin":
                missing = SUPER_ADMIN_LOCKED_PERMISSIONS - set(new_perms)
                if missing:
                    raise RbacError(
                        400,
                        f"Role super_admin wajib mempertahankan izin: {', '.join(sorted(missing))}.",
                    )

        self._db.execute(
            """
            UPDATE desk_roles
               SET name = %s,
                   description = %s,
                   permissions = %s,
                   updated_at = NOW()
             WHERE id = %s
            """,
            (new_name, new_desc, new_perms, role_id),
        )
        self.invalidate_cache()
        updated = self.get_role(role_id)
        assert updated is not None
        return updated

    def delete_role(self, role_id: int) -> dict[str, Any]:
        role = self.get_role(role_id)
        if role is None:
            raise RbacError(404, "Role tidak ditemukan.")
        if role["isSystem"]:
            raise RbacError(409, f"Role sistem '{role['slug']}' tidak dapat dihapus.")
        if role["userCount"] > 0:
            raise RbacError(
                409,
                f"Role '{role['name']}' masih dipakai oleh {role['userCount']} pengguna. Pindahkan pengguna terlebih dahulu.",
            )
        self._db.execute("DELETE FROM desk_roles WHERE id = %s", (role_id,))
        self.invalidate_cache()
        return role

    # ---------- Users CRUD ----------
    def list_users(self) -> list[dict[str, Any]]:
        rows = self._db.query(
            """
            SELECT u.id, u.username, u.display_name, u.role_id, r.slug, r.name,
                   u.is_active, u.must_change_password, u.created_at, u.updated_at, u.last_login_at
              FROM desk_users u
              JOIN desk_roles r ON r.id = u.role_id
             ORDER BY u.id ASC
            """
        )
        return [
            {
                "id": int(r[0]),
                "username": str(r[1]),
                "displayName": str(r[2] or ""),
                "roleId": int(r[3]),
                "role": str(r[4]),
                "roleName": str(r[5]),
                "isActive": bool(r[6]),
                "mustChangePassword": bool(r[7]),
                "createdAt": _iso(r[8]),
                "updatedAt": _iso(r[9]),
                "lastLoginAt": _iso(r[10]),
            }
            for r in rows
        ]

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        rows = self._db.query(
            """
            SELECT u.id, u.username, u.display_name, u.role_id, r.slug, r.name,
                   u.is_active, u.must_change_password, u.created_at, u.updated_at, u.last_login_at
              FROM desk_users u
              JOIN desk_roles r ON r.id = u.role_id
             WHERE u.id = %s
            """,
            (user_id,),
        )
        if not rows:
            return None
        r = rows[0]
        return {
            "id": int(r[0]),
            "username": str(r[1]),
            "displayName": str(r[2] or ""),
            "roleId": int(r[3]),
            "role": str(r[4]),
            "roleName": str(r[5]),
            "isActive": bool(r[6]),
            "mustChangePassword": bool(r[7]),
            "createdAt": _iso(r[8]),
            "updatedAt": _iso(r[9]),
            "lastLoginAt": _iso(r[10]),
        }

    def count_active_super_admins(self) -> int:
        rows = self._db.query(
            """
            SELECT COUNT(*)
              FROM desk_users u
              JOIN desk_roles r ON r.id = u.role_id
             WHERE u.is_active = TRUE AND r.slug = 'super_admin'
            """
        )
        return int(rows[0][0]) if rows else 0

    def create_user(
        self,
        username: str,
        password: str,
        role_id: int,
        *,
        display_name: str = "",
        created_by: int | None = None,
        reserved_env_username: str = "",
    ) -> dict[str, Any]:
        clean_user = normalize_username(username)
        if not clean_user:
            raise RbacError(400, "Username harus 3–64 karakter (huruf kecil, angka, '@', '.', '_', '-').")
        if reserved_env_username and clean_user == reserved_env_username.strip().lower():
            raise RbacError(409, f"Username '{clean_user}' dicadangkan untuk akun bypass environment.")
        clean_pw = validate_password(password)
        if not clean_pw:
            raise RbacError(400, "Password minimal 8 karakter.")

        role = self.get_role(role_id)
        if role is None:
            raise RbacError(404, "Role tidak ditemukan.")

        existing = self._db.query("SELECT id FROM desk_users WHERE username = %s", (clean_user,))
        if existing:
            raise RbacError(409, f"Username '{clean_user}' sudah digunakan.")

        rows = self._db.query(
            """
            INSERT INTO desk_users (username, display_name, password_hash, role_id, is_active, must_change_password, created_by)
            VALUES (%s, %s, %s, %s, TRUE, TRUE, %s)
            RETURNING id
            """,
            (clean_user, (display_name or "").strip()[:100], hash_password(clean_pw), role_id, created_by),
        )
        uid = int(rows[0][0])
        self.invalidate_cache(uid)
        user = self.get_user(uid)
        assert user is not None
        return user

    def update_user(
        self,
        user_id: int,
        *,
        display_name: str | None = None,
        role_id: int | None = None,
        is_active: bool | None = None,
        actor_user_id: int | None = None,
    ) -> dict[str, Any]:
        target = self.get_user(user_id)
        if target is None:
            raise RbacError(404, "Pengguna tidak ditemukan.")

        new_display = target["displayName"] if display_name is None else display_name.strip()[:100]
        new_role_id = target["roleId"] if role_id is None else int(role_id)
        new_role = self.get_role(new_role_id)
        if new_role is None:
            raise RbacError(404, "Role tujuan tidak ditemukan.")

        new_active = target["isActive"] if is_active is None else bool(is_active)

        if actor_user_id is not None and actor_user_id == user_id and not new_active:
            raise RbacError(400, "Anda tidak dapat menonaktifkan akun Anda sendiri.")

        losing_super_admin = target["role"] == "super_admin" and target["isActive"] and (
            new_role["slug"] != "super_admin" or not new_active
        )
        if losing_super_admin and self.count_active_super_admins() <= 1:
            raise RbacError(409, "Harus ada minimal satu Super Admin aktif di database.")

        bump_tv = 1 if (target["isActive"] and not new_active) else 0
        self._db.execute(
            """
            UPDATE desk_users
               SET display_name = %s,
                   role_id = %s,
                   is_active = %s,
                   token_version = token_version + %s,
                   updated_at = NOW()
             WHERE id = %s
            """,
            (new_display, new_role_id, new_active, bump_tv, user_id),
        )
        self.invalidate_cache(user_id)
        updated = self.get_user(user_id)
        assert updated is not None
        return updated

    def reset_password(self, user_id: int, new_password: str) -> dict[str, Any]:
        target = self.get_user(user_id)
        if target is None:
            raise RbacError(404, "Pengguna tidak ditemukan.")
        clean_pw = validate_password(new_password)
        if not clean_pw:
            raise RbacError(400, "Password baru minimal 8 karakter.")

        self._db.execute(
            """
            UPDATE desk_users
               SET password_hash = %s,
                   must_change_password = TRUE,
                   token_version = token_version + 1,
                   updated_at = NOW()
             WHERE id = %s
            """,
            (hash_password(clean_pw), user_id),
        )
        self.invalidate_cache(user_id)
        updated = self.get_user(user_id)
        assert updated is not None
        return updated

    def change_own_password(self, user_id: int, current_password: str, new_password: str) -> UserPrincipal:
        clean_new = validate_password(new_password)
        if not clean_new:
            raise RbacError(400, "Password baru minimal 8 karakter.")
        if current_password == clean_new:
            raise RbacError(400, "Password baru harus berbeda dari password lama.")

        rows = self._db.query(
            "SELECT password_hash, is_active FROM desk_users WHERE id = %s",
            (user_id,),
        )
        if not rows or not rows[0][1]:
            raise RbacError(404, "Akun pengguna tidak ditemukan atau tidak aktif.")
        if not verify_password(current_password, hashed=str(rows[0][0] or "")):
            raise RbacError(400, "Password lama tidak sesuai.")

        self._db.execute(
            """
            UPDATE desk_users
               SET password_hash = %s,
                   must_change_password = FALSE,
                   token_version = token_version + 1,
                   updated_at = NOW()
             WHERE id = %s
            """,
            (hash_password(clean_new), user_id),
        )
        self.invalidate_cache(user_id)
        principal = self.resolve_user(user_id)
        assert principal is not None
        return principal

    # ---------- Audit Logs ----------
    def write_audit(
        self,
        category: str,
        actor: UserPrincipal,
        action: str,
        *,
        submission_code: str | None = None,
        target_id: str | None = None,
        status: str = "success",
        detail: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> None:
        if not self.configured:
            return
        safe_cat = category if category in AUDIT_CATEGORIES else "admin"
        safe_status = "failed" if status == "failed" else "success"
        clean_detail = detail if isinstance(detail, dict) else {}
        try:
            self._db.execute(
                """
                INSERT INTO desk_audit_logs (
                    category, actor_user_id, actor_username, actor_role,
                    action, submission_code, target_id, status, detail, ip_address
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                """,
                (
                    safe_cat,
                    actor.id,
                    actor.username,
                    actor.role,
                    action,
                    submission_code or None,
                    str(target_id) if target_id is not None and str(target_id) != "" else None,
                    safe_status,
                    json.dumps(clean_detail, ensure_ascii=False, default=str),
                    ip_address or None,
                ),
            )
        except Exception as exc:
            print(f"[AUDIT] Gagal menyimpan log {action}: {exc}", file=sys.stderr)

    def list_audit_logs(
        self,
        category: str,
        *,
        action: str | None = None,
        code: str | None = None,
        actor: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        safe_cat = category if category in AUDIT_CATEGORIES else "menfess"
        safe_page = max(1, int(page))
        safe_size = max(1, min(100, int(page_size)))
        offset = (safe_page - 1) * safe_size

        clauses = ["category = %s"]
        params: list[Any] = [safe_cat]
        if action and action.strip():
            clauses.append("action = %s")
            params.append(action.strip())
        if code and code.strip():
            clauses.append("submission_code ILIKE %s")
            params.append(f"%{code.strip()}%")
        if actor and actor.strip():
            clauses.append("actor_username ILIKE %s")
            params.append(f"%{actor.strip()}%")

        where_sql = " AND ".join(clauses)
        total_rows = self._db.query(f"SELECT COUNT(*) FROM desk_audit_logs WHERE {where_sql}", tuple(params))
        total = int(total_rows[0][0]) if total_rows else 0

        rows = self._db.query(
            f"""
            SELECT id, category, actor_user_id, actor_username, actor_role,
                   action, submission_code, target_id, status, detail, ip_address, created_at
              FROM desk_audit_logs
             WHERE {where_sql}
             ORDER BY created_at DESC, id DESC
             LIMIT %s OFFSET %s
            """,
            tuple(params + [safe_size, offset]),
        )
        items = []
        for r in rows:
            raw_detail = r[9]
            if isinstance(raw_detail, str):
                try:
                    raw_detail = json.loads(raw_detail)
                except ValueError:
                    raw_detail = {}
            items.append({
                "id": int(r[0]),
                "category": str(r[1]),
                "actorUserId": int(r[2]) if r[2] is not None else None,
                "actorUsername": str(r[3]),
                "actorRole": str(r[4]),
                "action": str(r[5]),
                "submissionCode": str(r[6]) if r[6] else None,
                "targetId": str(r[7]) if r[7] else None,
                "status": str(r[8]),
                "detail": raw_detail if isinstance(raw_detail, dict) else {},
                "ipAddress": str(r[10]) if r[10] else None,
                "createdAt": _iso(r[11]),
            })
        total_pages = max(1, (total + safe_size - 1) // safe_size)
        return {
            "category": safe_cat,
            "items": items,
            "total": total,
            "page": safe_page,
            "pageSize": safe_size,
            "totalPages": total_pages,
            "actions": list(AUDIT_ACTIONS_BY_CATEGORY.get(safe_cat, ())),
        }
