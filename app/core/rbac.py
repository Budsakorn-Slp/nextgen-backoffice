"""การตรวจสิทธิ์ (RBAC) — ตรวจที่ backend ทุกครั้ง

ใช้งาน:
    @bp.get("/users")
    @require_permission("users", "view")
    def list_users(): ...

ใน template: {% if can('users', 'edit') %} ... {% endif %}  (ซ่อน UI เท่านั้น ไม่ใช่การป้องกัน)
"""
from __future__ import annotations

from functools import wraps

from flask import abort, g
from flask_login import current_user
from sqlalchemy import select

from app.core.permissions_catalog import SUPER_ADMIN
from app.extensions import db, login_manager


def _load_permissions(user) -> frozenset[tuple[str, str]]:
    from app.modules.rbac.models import Permission, Role, RolePermission

    rows = db.session.execute(
        select(Permission.module, Permission.action)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .join(Role, Role.id == RolePermission.role_id)
        .where(Role.id == user.role_id, Role.is_active.is_(True))
    ).all()
    return frozenset((m, a) for m, a in rows)


def user_permissions(user=None) -> frozenset[tuple[str, str]]:
    """สิทธิ์ของผู้ใช้ cache ไว้ตลอด request เดียว"""
    user = user or current_user
    if not getattr(user, "is_authenticated", False):
        return frozenset()
    cache = g.setdefault("_perm_cache", {})
    if user.id not in cache:
        cache[user.id] = _load_permissions(user)
    return cache[user.id]


def is_super_admin(user=None) -> bool:
    user = user or current_user
    return bool(
        getattr(user, "is_authenticated", False)
        and user.role is not None
        and user.role.is_active
        and user.role.code == SUPER_ADMIN
    )


def can(module: str, action: str, user=None) -> bool:
    user = user or current_user
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    if is_super_admin(user):
        return True
    return (module, action) in user_permissions(user)


def require_permission(module: str, action: str):
    """ต้อง login และมีสิทธิ์ module.action มิฉะนั้นตอบ 401/403"""

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return login_manager.unauthorized()
            if not can(module, action):
                abort(403)
            return view(*args, **kwargs)

        wrapped._required_permission = (module, action)  # ใช้ตรวจใน test ว่าทุก route มีการป้องกัน
        return wrapped

    return decorator


def invalidate_cache() -> None:
    g.pop("_perm_cache", None)
