from __future__ import annotations

from datetime import datetime

from flask_login import UserMixin
from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.models.base import TimestampMixin, UtcDateTime
from app.extensions import db
from app.modules.rbac.models import Role


class User(UserMixin, TimestampMixin, db.Model):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), unique=True)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(20))
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_login_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # เพิ่มค่าเมื่อเปลี่ยนรหัส / role / ปิดบัญชี → session เดิมทั้งหมดหลุดทันที
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # ลบโดย SUPER_ADMIN แต่ยังมีประวัติอ้างอิง → เก็บแถวไว้ ปลดชื่อผู้ใช้/อีเมล และซ่อนจากรายการ
    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime, index=True)
    created_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))

    role: Mapped[Role] = relationship(lazy="joined")

    # Flask-Login: id ที่เก็บใน session ผูกกับ session_version
    def get_id(self) -> str:
        return f"{self.id}:{self.session_version}"

    @property
    def is_super_admin(self) -> bool:
        return self.role is not None and self.role.code == "SUPER_ADMIN"

    def __repr__(self) -> str:
        return f"<User {self.username}>"
