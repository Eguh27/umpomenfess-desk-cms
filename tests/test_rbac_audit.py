"""Tests komprehensif untuk Multi-User Login, RBAC Dinamis, Ganti Password, dan Audit Log 3 Tab."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.auth import hash_password, verify_password
from backend.config import Settings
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
from backend.repo_rbac import (
    SEED_SUPERADMIN_PASSWORD,
    SEED_SUPERADMIN_USERNAME,
    RbacError,
)
from tests.test_api import FakeGraph, FakePrivate, FakeRepo


def _sort_perms(perms) -> list[str]:
    return sorted({str(p) for p in perms if str(p) in ALL_PERMISSIONS}, key=lambda k: PERMISSION_ORDER.get(k, 999))


class FakeRbacRepo:
    """In-memory implementation of RbacRepo for deterministic unit/API testing."""

    def __init__(self, configured: bool = True) -> None:
        self.configured = configured
        self._role_seq = 0
        self._user_seq = 0
        self._audit_seq = 0
        self.roles: dict[int, dict[str, Any]] = {}
        self.users: dict[int, dict[str, Any]] = {}
        self.audit_logs: list[dict[str, Any]] = []
        if configured:
            self.ensure_schema_and_seed()

    def ensure_schema_and_seed(self) -> None:
        if not self.configured:
            return
        if not any(r["slug"] == "super_admin" for r in self.roles.values()):
            self._role_seq += 1
            self.roles[self._role_seq] = {
                "id": self._role_seq,
                "slug": "super_admin",
                "name": "Super Admin",
                "description": "Akses penuh.",
                "permissions": _sort_perms(ALL_PERMISSIONS),
                "isSystem": True,
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        if not any(r["slug"] == "operator" for r in self.roles.values()):
            self._role_seq += 1
            self.roles[self._role_seq] = {
                "id": self._role_seq,
                "slug": "operator",
                "name": "Operator",
                "description": "Operasional sistem.",
                "permissions": _sort_perms(DEFAULT_OPERATOR_PERMISSIONS),
                "isSystem": True,
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        sa_role = next(r for r in self.roles.values() if r["slug"] == "super_admin")
        if not any(u["username"] == SEED_SUPERADMIN_USERNAME for u in self.users.values()):
            self._user_seq += 1
            self.users[self._user_seq] = {
                "id": self._user_seq,
                "username": SEED_SUPERADMIN_USERNAME,
                "displayName": "Super Admin",
                "passwordHash": hash_password(SEED_SUPERADMIN_PASSWORD),
                "roleId": sa_role["id"],
                "isActive": True,
                "mustChangePassword": True,
                "tokenVersion": 1,
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
                "lastLoginAt": None,
            }

    def _to_principal(self, u: dict[str, Any]) -> UserPrincipal:
        r = self.roles[u["roleId"]]
        return UserPrincipal(
            id=u["id"],
            username=u["username"],
            display_name=u["displayName"],
            role=r["slug"],
            role_name=r["name"],
            permissions=frozenset(r["permissions"]),
            source="db",
            must_change_password=u["mustChangePassword"],
            token_version=u["tokenVersion"],
            is_active=u["isActive"],
        )

    def authenticate(self, username: str, password: str) -> UserPrincipal | None:
        if not self.configured:
            return None
        clean = (username or "").strip().lower()
        for u in self.users.values():
            if u["username"] == clean:
                if not u["isActive"]:
                    return None
                if not verify_password(password, hashed=u["passwordHash"]):
                    return None
                u["lastLoginAt"] = datetime.now(timezone.utc).isoformat()
                return self._to_principal(u)
        return None

    def resolve_user(self, user_id: int) -> UserPrincipal | None:
        u = self.users.get(user_id)
        return self._to_principal(u) if u else None

    def list_roles(self) -> list[dict[str, Any]]:
        out = []
        for r in self.roles.values():
            cnt = sum(1 for u in self.users.values() if u["roleId"] == r["id"])
            out.append({**r, "userCount": cnt})
        return out

    def get_role(self, role_id: int) -> dict[str, Any] | None:
        r = self.roles.get(role_id)
        if not r:
            return None
        cnt = sum(1 for u in self.users.values() if u["roleId"] == r["id"])
        return {**r, "userCount": cnt}

    def create_role(self, slug: str, name: str, description: str, permissions: list[str]) -> dict[str, Any]:
        clean_slug = normalize_role_slug(slug)
        if not clean_slug:
            raise RbacError(400, "Slug tidak valid.")
        clean_name = (name or "").strip()
        if not clean_name:
            raise RbacError(400, "Nama role wajib diisi.")
        try:
            valid_perms = validate_permissions(permissions)
        except ValueError as exc:
            raise RbacError(400, str(exc)) from exc
        if any(r["slug"] == clean_slug for r in self.roles.values()):
            raise RbacError(409, "Slug sudah dipakai.")
        self._role_seq += 1
        self.roles[self._role_seq] = {
            "id": self._role_seq,
            "slug": clean_slug,
            "name": clean_name,
            "description": (description or "").strip(),
            "permissions": valid_perms,
            "isSystem": False,
            "createdAt": datetime.now(timezone.utc).isoformat(),
            "updatedAt": datetime.now(timezone.utc).isoformat(),
        }
        return self.get_role(self._role_seq)

    def update_role(self, role_id: int, *, name=None, description=None, permissions=None) -> dict[str, Any]:
        r = self.roles.get(role_id)
        if not r:
            raise RbacError(404, "Role tidak ditemukan.")
        if permissions is not None:
            try:
                valid_perms = validate_permissions(permissions)
            except ValueError as exc:
                raise RbacError(400, str(exc)) from exc
            if r["slug"] == "super_admin" and not SUPER_ADMIN_LOCKED_PERMISSIONS.issubset(valid_perms):
                raise RbacError(400, "Permission inti super_admin tidak boleh dicabut.")
            r["permissions"] = valid_perms
        if name is not None:
            if not name.strip():
                raise RbacError(400, "Nama role tidak valid.")
            r["name"] = name.strip()
        if description is not None:
            r["description"] = description.strip()
        return self.get_role(role_id)

    def delete_role(self, role_id: int) -> dict[str, Any]:
        role = self.get_role(role_id)
        if not role:
            raise RbacError(404, "Role tidak ditemukan.")
        if role["isSystem"]:
            raise RbacError(409, "Role sistem tidak dapat dihapus.")
        if role["userCount"] > 0:
            raise RbacError(409, "Role masih digunakan.")
        self.roles.pop(role_id)
        return role

    def _public_user(self, u: dict[str, Any]) -> dict[str, Any]:
        r = self.roles[u["roleId"]]
        return {
            "id": u["id"],
            "username": u["username"],
            "displayName": u["displayName"],
            "roleId": u["roleId"],
            "role": r["slug"],
            "roleName": r["name"],
            "isActive": u["isActive"],
            "mustChangePassword": u["mustChangePassword"],
            "createdAt": u["createdAt"],
            "updatedAt": u["updatedAt"],
            "lastLoginAt": u["lastLoginAt"],
        }

    def list_users(self) -> list[dict[str, Any]]:
        return [self._public_user(u) for u in self.users.values()]

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        u = self.users.get(user_id)
        return self._public_user(u) if u else None

    def count_active_super_admins(self) -> int:
        return sum(
            1
            for u in self.users.values()
            if u["isActive"] and self.roles[u["roleId"]]["slug"] == "super_admin"
        )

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
        clean = normalize_username(username)
        if not clean:
            raise RbacError(400, "Username tidak valid.")
        if reserved_env_username and clean == reserved_env_username.strip().lower():
            raise RbacError(409, "Username dicadangkan untuk bypass .env.")
        clean_pw = validate_password(password)
        if not clean_pw:
            raise RbacError(400, "Password minimal 8 karakter.")
        if role_id not in self.roles:
            raise RbacError(404, "Role tidak ditemukan.")
        if any(u["username"] == clean for u in self.users.values()):
            raise RbacError(409, "Username sudah digunakan.")
        self._user_seq += 1
        self.users[self._user_seq] = {
            "id": self._user_seq,
            "username": clean,
            "displayName": display_name.strip(),
            "passwordHash": hash_password(clean_pw),
            "roleId": role_id,
            "isActive": True,
            "mustChangePassword": True,
            "tokenVersion": 1,
            "createdAt": datetime.now(timezone.utc).isoformat(),
            "updatedAt": datetime.now(timezone.utc).isoformat(),
            "lastLoginAt": None,
        }
        return self._public_user(self.users[self._user_seq])

    def update_user(
        self,
        user_id: int,
        *,
        display_name=None,
        role_id=None,
        is_active=None,
        actor_user_id=None,
    ) -> dict[str, Any]:
        u = self.users.get(user_id)
        if not u:
            raise RbacError(404, "Pengguna tidak ditemukan.")
        cur_role = self.roles[u["roleId"]]
        new_role_id = u["roleId"] if role_id is None else int(role_id)
        if new_role_id not in self.roles:
            raise RbacError(404, "Role tidak ditemukan.")
        new_role = self.roles[new_role_id]
        new_active = u["isActive"] if is_active is None else bool(is_active)
        if actor_user_id == user_id and not new_active:
            raise RbacError(400, "Tidak bisa menonaktifkan diri sendiri.")
        losing_sa = cur_role["slug"] == "super_admin" and u["isActive"] and (
            new_role["slug"] != "super_admin" or not new_active
        )
        if losing_sa and self.count_active_super_admins() <= 1:
            raise RbacError(409, "Minimal 1 super_admin aktif.")
        if u["isActive"] and not new_active:
            u["tokenVersion"] += 1
        if display_name is not None:
            u["displayName"] = display_name.strip()
        u["roleId"] = new_role_id
        u["isActive"] = new_active
        return self._public_user(u)

    def reset_password(self, user_id: int, new_password: str) -> dict[str, Any]:
        u = self.users.get(user_id)
        if not u:
            raise RbacError(404, "Pengguna tidak ditemukan.")
        clean_pw = validate_password(new_password)
        if not clean_pw:
            raise RbacError(400, "Password minimal 8 karakter.")
        u["passwordHash"] = hash_password(clean_pw)
        u["mustChangePassword"] = True
        u["tokenVersion"] += 1
        return self._public_user(u)

    def change_own_password(self, user_id: int, current_password: str, new_password: str) -> UserPrincipal:
        clean_new = validate_password(new_password)
        if not clean_new:
            raise RbacError(400, "Password minimal 8 karakter.")
        if current_password == clean_new:
            raise RbacError(400, "Password baru harus berbeda.")
        u = self.users.get(user_id)
        if not u or not u["isActive"]:
            raise RbacError(404, "Akun tidak aktif.")
        if not verify_password(current_password, hashed=u["passwordHash"]):
            raise RbacError(400, "Password lama salah.")
        u["passwordHash"] = hash_password(clean_new)
        u["mustChangePassword"] = False
        u["tokenVersion"] += 1
        return self._to_principal(u)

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
        self._audit_seq += 1
        self.audit_logs.insert(
            0,
            {
                "id": self._audit_seq,
                "category": category if category in AUDIT_CATEGORIES else "admin",
                "actorUserId": actor.id,
                "actorUsername": actor.username,
                "actorRole": actor.role,
                "action": action,
                "submissionCode": submission_code,
                "targetId": str(target_id) if target_id else None,
                "status": "failed" if status == "failed" else "success",
                "detail": detail or {},
                "ipAddress": ip_address,
                "createdAt": datetime.now(timezone.utc).isoformat(),
            },
        )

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
        filtered = [x for x in self.audit_logs if x["category"] == category]
        if action:
            filtered = [x for x in filtered if x["action"] == action]
        if code:
            filtered = [x for x in filtered if code.lower() in (x["submissionCode"] or "").lower()]
        if actor:
            filtered = [x for x in filtered if actor.lower() in x["actorUsername"].lower()]
        total = len(filtered)
        start = (page - 1) * page_size
        items = filtered[start : start + page_size]
        total_pages = max(1, (total + page_size - 1) // page_size)
        return {
            "category": category,
            "items": items,
            "total": total,
            "page": page,
            "pageSize": page_size,
            "totalPages": total_pages,
            "actions": list(AUDIT_ACTIONS_BY_CATEGORY.get(category, ())),
        }


class PublishFakeGraph(FakeGraph):
    def __init__(self, allow_delete: bool = False) -> None:
        super().__init__(allow_delete=allow_delete)
        self.fail_publish = False

    def publish_media(self, image_urls: list[str], caption: str) -> tuple[str, str]:
        if self.fail_publish:
            raise RuntimeError("Graph publish error")
        return "IG_PUB_123", "https://www.instagram.com/p/PUB123/"


def _make_app(*, admin_password: str = "env-secret", rbac: FakeRbacRepo | None = None):
    settings = Settings(
        database_url="",
        ig_user_id="178414",
        ig_access_token="tok",
        ig_graph_base="https://graph.instagram.com/v21.0",
        ig_sessionid="",
        gh_pat="",
        gh_repo="Eguh27/workers",
        session_file=Path("/tmp/s.json"),
        port=8789,
        admin_username="envadmin",
        admin_password=admin_password,
        session_secret="signing-secret-32-chars-minimum",
    )
    repo = FakeRepo()
    rbac_repo = rbac if rbac is not None else FakeRbacRepo(configured=True)
    graph = PublishFakeGraph()
    private = FakePrivate()
    app = create_app(settings, repo=repo, rbac=rbac_repo, graph=graph, private=private, prewarm=False)
    return app, repo, rbac_repo, graph, private


def test_seeded_superadmin_and_env_bypass_login():
    app, _, rbac, _, _ = _make_app()
    client = TestClient(app)

    # Login via seeded DB super_admin
    res = client.post(
        "/api/auth/login",
        json={"username": SEED_SUPERADMIN_USERNAME, "password": SEED_SUPERADMIN_PASSWORD},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["user"]["username"] == SEED_SUPERADMIN_USERNAME
    assert body["user"]["role"] == "super_admin"
    assert body["user"]["source"] == "db"
    assert body["user"]["mustChangePassword"] is True
    assert "roles:manage" in body["user"]["permissions"]

    # Reserved env username cannot be created in DB
    op_role_id = next(r["id"] for r in rbac.list_roles() if r["slug"] == "operator")
    conflict = client.post(
        "/api/admin/users",
        json={"username": "envadmin", "password": "password123", "role_id": op_role_id},
    )
    assert conflict.status_code == 409

    # Env bypass login works on separate client
    env_client = TestClient(app)
    env_res = env_client.post("/api/auth/login", json={"username": "envadmin", "password": "env-secret"})
    assert env_res.status_code == 200
    assert env_res.json()["user"]["source"] == "env"
    assert env_res.json()["user"]["role"] == "super_admin"
    # Env bypass cannot self-change password via UI
    cp_env = env_client.post(
        "/api/auth/change-password",
        json={"current_password": "env-secret", "new_password": "newpassword123"},
    )
    assert cp_env.status_code == 400


def test_operator_rbac_live_permission_toggle_and_custom_role():
    app, _, rbac, _, _ = _make_app()
    sa = TestClient(app)
    assert sa.post(
        "/api/auth/login",
        json={"username": SEED_SUPERADMIN_USERNAME, "password": SEED_SUPERADMIN_PASSWORD},
    ).status_code == 200

    op_role = next(r for r in rbac.list_roles() if r["slug"] == "operator")
    created = sa.post(
        "/api/admin/users",
        json={"username": "op1@umpomenfess", "display_name": "Op Satu", "password": "operator123", "role_id": op_role["id"]},
    )
    assert created.status_code == 201
    op_uid = created.json()["user"]["id"]

    op = TestClient(app)
    assert op.post("/api/auth/login", json={"username": "op1@umpomenfess", "password": "operator123"}).status_code == 200

    # Operator blocked from admin & audit (403, not 401!)
    for path in ("/api/admin/users", "/api/admin/roles", "/api/audit-logs"):
        r = op.get(path)
        assert r.status_code == 403
        assert r.json().get("forbidden") is True

    # Operator allowed ig:auth and ig:delete by default
    assert op.get("/api/ig/auth").status_code == 200
    assert op.get("/api/moderation").status_code == 200

    # Super Admin revokes ig:auth and ig:delete from operator -> applies immediately without logout
    reduced_perms = [p for p in op_role["permissions"] if p not in ("ig:auth", "ig:delete")]
    upd = sa.patch(f"/api/admin/roles/{op_role['id']}", json={"permissions": reduced_perms})
    assert upd.status_code == 200

    assert op.get("/api/ig/auth").status_code == 403
    assert op.delete("/api/ig/media/IG_9001").status_code == 403
    # Operator still logged in for other operational endpoints
    assert op.get("/api/moderation").status_code == 200

    # Super Admin creates custom role, tries deleting system role (409), deletes unused custom role
    custom = sa.post(
        "/api/admin/roles",
        json={"slug": "reviewer_foto", "name": "Reviewer Foto", "permissions": ["overview:read", "moderation:read", "moderation:review"]},
    )
    assert custom.status_code == 201
    custom_id = custom.json()["role"]["id"]

    assert sa.delete(f"/api/admin/roles/{op_role['id']}").status_code == 409
    assert sa.delete(f"/api/admin/roles/{custom_id}").status_code == 200

    # Deactivating operator immediately invalidates their cookie (401)
    deact = sa.patch(f"/api/admin/users/{op_uid}", json={"is_active": False})
    assert deact.status_code == 200
    assert op.get("/api/moderation").status_code == 401


def test_self_change_password_and_reset_revokes_other_sessions():
    app, _, rbac, _, _ = _make_app()
    sa = TestClient(app)
    assert sa.post(
        "/api/auth/login",
        json={"username": SEED_SUPERADMIN_USERNAME, "password": SEED_SUPERADMIN_PASSWORD},
    ).status_code == 200

    op_role = next(r for r in rbac.list_roles() if r["slug"] == "operator")
    uid = sa.post(
        "/api/admin/users",
        json={"username": "op2", "password": "oldpassword1", "role_id": op_role["id"]},
    ).json()["user"]["id"]

    dev1 = TestClient(app)
    dev2 = TestClient(app)
    assert dev1.post("/api/auth/login", json={"username": "op2", "password": "oldpassword1"}).status_code == 200
    assert dev2.post("/api/auth/login", json={"username": "op2", "password": "oldpassword1"}).status_code == 200
    assert dev1.get("/api/auth/session").json()["user"]["mustChangePassword"] is True

    # Device 1 changes own password -> stays logged in, mustChangePassword cleared, device 2 kicked out
    cp = dev1.post(
        "/api/auth/change-password",
        json={"current_password": "oldpassword1", "new_password": "newpassword2"},
    )
    assert cp.status_code == 200
    assert cp.json()["user"]["mustChangePassword"] is False
    assert dev1.get("/api/moderation").status_code == 200
    assert dev2.get("/api/moderation").status_code == 401

    # Super Admin resets password -> device 1 also invalidated
    assert sa.post(f"/api/admin/users/{uid}/reset-password", json={"new_password": "resetpass99"}).status_code == 200
    assert dev1.get("/api/moderation").status_code == 401


def test_audit_logs_three_categories_and_async_publish_and_delete():
    app, _, rbac, graph, private = _make_app()
    sa = TestClient(app)
    assert sa.post(
        "/api/auth/login",
        json={"username": SEED_SUPERADMIN_USERNAME, "password": SEED_SUPERADMIN_PASSWORD},
    ).status_code == 200

    # 1. Menfess accept & delete (success + failed) & async publish
    assert sa.post("/api/moderation/AB2D-CD34/accept").status_code == 200

    # Async publish from waiting list (via graph) -> success
    pub = sa.post("/api/waiting/EF3G-HJ45/publish", json={"via": "graph"})
    assert pub.status_code == 200
    job_id = pub.json()["jobId"]
    for _ in range(40):
        st = sa.get(f"/api/jobs/{job_id}").json()
        if st["state"] != "running":
            break
        time.sleep(0.05)
    assert st["state"] == "ok"

    # Async publish failure -> logged as menfess.publish failed
    from backend.repo_menfess import MenfessItem
    app.state.service.repo.items["PF22-ZZ99"] = MenfessItem(
        code="PF22-ZZ99", content="tes fail", image_urls=["https://example.com/f.jpg"], created_at="2026-12-16T01:00:00+00:00", status="waiting_manual"
    )
    graph.fail_publish = True
    pub_fail = sa.post("/api/waiting/PF22-ZZ99/publish", json={"via": "graph"})
    assert pub_fail.status_code == 200
    fail_job_id = pub_fail.json()["jobId"]
    for _ in range(40):
        st2 = sa.get(f"/api/jobs/{fail_job_id}").json()
        if st2["state"] != "running":
            break
        time.sleep(0.05)
    assert st2["state"] == "failed"

    # Delete content success (auto falls back to FakePrivate)
    assert sa.delete("/api/ig/media/IG_9001", params={"code": "KL5M-NP67", "reason": "melanggar"}).status_code == 200
    # Delete content failed (graph only with allow_delete=False)
    del_fail = sa.delete("/api/ig/media/IG_FAIL", params={"method": "graph", "code": "XX22-YY33"})
    assert del_fail.status_code in (400, 500, 502, 503)

    # 2. Waiting manual mutations (add fresh waiting item via repo)
    app.state.service.repo.items["WW22-AA33"] = MenfessItem(
        code="WW22-AA33", content="tes", image_urls=["https://example.com/1.jpg"], created_at="2026-12-16T01:00:00+00:00", status="waiting_manual"
    )
    app.state.service.repo.items["WW44-BB55"] = MenfessItem(
        code="WW44-BB55", content="tes", image_urls=["https://example.com/2.jpg"], created_at="2026-12-16T01:00:00+00:00", status="waiting_manual"
    )
    assert sa.post("/api/waiting/WW22-AA33/requeue").status_code == 200
    assert sa.post("/api/waiting/WW44-BB55/fail", json={"reason": "duplikat"}).status_code == 200

    # 3. Admin category: ig_auth logout
    assert sa.post("/api/ig/auth/logout").status_code == 200

    # Verify 3 audit tabs via API
    menfess_logs = sa.get("/api/audit-logs", params={"category": "menfess"}).json()
    menfess_actions = [(x["action"], x["status"]) for x in menfess_logs["items"]]
    assert ("menfess.accept", "success") in menfess_actions
    assert ("menfess.publish", "success") in menfess_actions
    assert ("menfess.publish", "failed") in menfess_actions
    assert ("menfess.delete", "success") in menfess_actions
    assert ("menfess.delete", "failed") in menfess_actions

    waiting_logs = sa.get("/api/audit-logs", params={"category": "waiting"}).json()
    waiting_actions = [x["action"] for x in waiting_logs["items"]]
    assert "waiting.requeue" in waiting_actions
    assert "waiting.fail" in waiting_actions

    admin_logs = sa.get("/api/audit-logs", params={"category": "admin"}).json()
    assert any(x["action"] == "ig_auth.logout" for x in admin_logs["items"])

    # Verify filter by submission code
    filtered = sa.get("/api/audit-logs", params={"category": "menfess", "code": "AB2D"}).json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["submissionCode"] == "AB2D-CD34"
