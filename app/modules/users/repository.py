"""Data access ของผู้ใช้"""
from __future__ import annotations

from sqlalchemy import Select, func, or_, select

from app.core.permissions_catalog import SUPER_ADMIN
from app.extensions import db
from app.modules.rbac.models import Role
from app.modules.users.models import User


def get(user_id: int) -> User | None:
    return db.session.get(User, user_id)


def get_for_update(user_id: int) -> User | None:
    """ล็อกแถว (SELECT ... FOR UPDATE) กันการแก้พร้อมกัน"""
    return db.session.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one_or_none()


def get_by_username(username: str) -> User | None:
    return db.session.execute(select(User).where(User.username == username)).scalar_one_or_none()


def get_by_email(email: str) -> User | None:
    return db.session.execute(select(User).where(User.email == email)).scalar_one_or_none()


def search_stmt(q: str | None = None, role_id: int | None = None, status: str | None = None) -> Select:
    stmt = select(User).join(User.role)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(User.username.like(like), User.full_name.like(like), User.email.like(like), User.phone.like(like))
        )
    if role_id:
        stmt = stmt.where(User.role_id == role_id)
    if status == "deleted":  # บัญชีที่ถูกลบ (เก็บไว้เพราะมีประวัติอ้างอิง) แสดงเฉพาะเมื่อเลือกตัวกรองนี้
        return stmt.where(User.deleted_at.is_not(None)).order_by(User.username)
    stmt = stmt.where(User.deleted_at.is_(None))
    if status == "active":
        stmt = stmt.where(User.is_active.is_(True))
    elif status == "inactive":
        stmt = stmt.where(User.is_active.is_(False))
    return stmt.order_by(User.is_active.desc(), User.username)


def count_active_super_admins(*, exclude_user_id: int | None = None) -> int:
    stmt = (
        select(func.count(User.id))
        .join(Role, Role.id == User.role_id)
        .where(Role.code == SUPER_ADMIN, User.is_active.is_(True))
    )
    if exclude_user_id is not None:
        stmt = stmt.where(User.id != exclude_user_id)
    return db.session.execute(stmt).scalar_one()


def count_users_in_role(role_id: int, *, active_only: bool = True) -> int:
    stmt = select(func.count(User.id)).where(User.role_id == role_id)
    if active_only:
        stmt = stmt.where(User.is_active.is_(True))
    return db.session.execute(stmt).scalar_one()
