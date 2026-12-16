"""Routes administrasi RBAC (/api/admin/permissions, /roles, /users)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from backend.config import client_ip
from backend.rbac import (
    PERMISSION_CATALOG,
    SUPER_ADMIN_LOCKED_PERMISSIONS,
    UserPrincipal,
    require_any_permission,
    require_permission,
)
from backend.repo_rbac import RbacError

router = APIRouter(prefix="/api/admin")


def _require_db(request: Request):
    rbac = request.app.state.rbac
    if rbac is None or not rbac.configured:
        return None, JSONResponse({"ok": False, "error": "DATABASE_URL belum diatur di .env."}, 503)
    return rbac, None


@router.get(
    "/permissions",
    dependencies=[Depends(require_any_permission("roles:manage", "users:manage"))],
)
def list_permissions() -> JSONResponse:
    return JSONResponse({
        "permissions": list(PERMISSION_CATALOG),
        "superAdminLocked": sorted(SUPER_ADMIN_LOCKED_PERMISSIONS),
    })


@router.get(
    "/roles",
    dependencies=[Depends(require_any_permission("roles:manage", "users:manage"))],
)
def list_roles(request: Request) -> JSONResponse:
    rbac, err = _require_db(request)
    if err is not None:
        return err
    return JSONResponse({"roles": rbac.list_roles()})


@router.post("/roles")
def create_role(
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("roles:manage")),
) -> JSONResponse:
    rbac, err = _require_db(request)
    if err is not None:
        return err
    data = payload if isinstance(payload, dict) else {}
    try:
        role = rbac.create_role(
            slug=str(data.get("slug") or ""),
            name=str(data.get("name") or ""),
            description=str(data.get("description") or ""),
            permissions=data.get("permissions") if "permissions" in data else [],
        )
    except RbacError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, exc.status)

    rbac.write_audit(
        "admin",
        user,
        "role.create",
        target_id=role["slug"],
        detail={
            "role_slug": role["slug"],
            "name": role["name"],
            "permissions": role["permissions"],
        },
        ip_address=client_ip(request),
    )
    return JSONResponse({"ok": True, "role": role}, 201)


@router.patch("/roles/{role_id}")
def update_role(
    role_id: int,
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("roles:manage")),
) -> JSONResponse:
    rbac, err = _require_db(request)
    if err is not None:
        return err
    data = payload if isinstance(payload, dict) else {}
    try:
        role = rbac.update_role(
            role_id,
            name=str(data["name"]) if "name" in data and data["name"] is not None else None,
            description=str(data["description"]) if "description" in data and data["description"] is not None else None,
            permissions=data["permissions"] if "permissions" in data else None,
        )
    except RbacError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, exc.status)

    rbac.write_audit(
        "admin",
        user,
        "role.update",
        target_id=role["slug"],
        detail={
            "role_slug": role["slug"],
            "name": role["name"],
            "permissions": role["permissions"],
        },
        ip_address=client_ip(request),
    )
    return JSONResponse({"ok": True, "role": role})


@router.delete("/roles/{role_id}")
def delete_role(
    role_id: int,
    request: Request,
    user: UserPrincipal = Depends(require_permission("roles:manage")),
) -> JSONResponse:
    rbac, err = _require_db(request)
    if err is not None:
        return err
    try:
        removed = rbac.delete_role(role_id)
    except RbacError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, exc.status)

    rbac.write_audit(
        "admin",
        user,
        "role.delete",
        target_id=removed["slug"],
        detail={"role_slug": removed["slug"], "name": removed["name"]},
        ip_address=client_ip(request),
    )
    return JSONResponse({"ok": True, "deleted": removed["slug"]})


@router.get("/users", dependencies=[Depends(require_permission("users:manage"))])
def list_users(request: Request) -> JSONResponse:
    rbac, err = _require_db(request)
    if err is not None:
        return err
    return JSONResponse({"users": rbac.list_users()})


@router.post("/users")
def create_user(
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("users:manage")),
) -> JSONResponse:
    rbac, err = _require_db(request)
    if err is not None:
        return err
    data = payload if isinstance(payload, dict) else {}
    raw_role_id = data.get("role_id")
    try:
        role_id = int(raw_role_id)
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "role_id wajib berupa angka yang valid."}, 400)

    cfg = request.app.state.settings
    try:
        created = rbac.create_user(
            username=str(data.get("username") or ""),
            password=str(data.get("password") or ""),
            role_id=role_id,
            display_name=str(data.get("display_name") or ""),
            created_by=user.id,
            reserved_env_username=cfg.admin_username,
        )
    except RbacError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, exc.status)

    rbac.write_audit(
        "admin",
        user,
        "user.create",
        target_id=str(created["id"]),
        detail={"target_username": created["username"], "role": created["role"]},
        ip_address=client_ip(request),
    )
    return JSONResponse({"ok": True, "user": created}, 201)


@router.patch("/users/{user_id}")
def update_user(
    user_id: int,
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("users:manage")),
) -> JSONResponse:
    rbac, err = _require_db(request)
    if err is not None:
        return err
    data = payload if isinstance(payload, dict) else {}
    before = rbac.get_user(user_id)
    if before is None:
        return JSONResponse({"ok": False, "error": "Pengguna tidak ditemukan."}, 404)

    role_id = None
    if "role_id" in data and data["role_id"] is not None:
        try:
            role_id = int(data["role_id"])
        except (TypeError, ValueError):
            return JSONResponse({"ok": False, "error": "role_id tidak valid."}, 400)

    is_active = bool(data["is_active"]) if "is_active" in data and data["is_active"] is not None else None
    display_name = (
        str(data["display_name"])
        if "display_name" in data and data["display_name"] is not None
        else None
    )

    try:
        updated = rbac.update_user(
            user_id,
            display_name=display_name,
            role_id=role_id,
            is_active=is_active,
            actor_user_id=user.id,
        )
    except RbacError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, exc.status)

    action = (
        "user.toggle_active"
        if is_active is not None and updated["isActive"] != before["isActive"]
        else "user.update"
    )
    rbac.write_audit(
        "admin",
        user,
        action,
        target_id=str(updated["id"]),
        detail={
            "target_username": updated["username"],
            "role": updated["role"],
            "is_active": updated["isActive"],
        },
        ip_address=client_ip(request),
    )
    return JSONResponse({"ok": True, "user": updated})


@router.post("/users/{user_id}/reset-password")
def reset_user_password(
    user_id: int,
    request: Request,
    payload: dict | None = None,
    user: UserPrincipal = Depends(require_permission("users:manage")),
) -> JSONResponse:
    rbac, err = _require_db(request)
    if err is not None:
        return err
    data = payload if isinstance(payload, dict) else {}
    new_password = str(data.get("new_password") or "")
    try:
        updated = rbac.reset_password(user_id, new_password)
    except RbacError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, exc.status)

    rbac.write_audit(
        "admin",
        user,
        "user.reset_password",
        target_id=str(updated["id"]),
        detail={"target_username": updated["username"]},
        ip_address=client_ip(request),
    )
    return JSONResponse({"ok": True, "user": updated})
