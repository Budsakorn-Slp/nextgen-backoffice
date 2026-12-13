from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models.base import UtcDateTime
from app.core.timeutil import utcnow
from app.extensions import db


class LoginLog(db.Model):
    """ประวัติการเข้าสู่ระบบ (append-only — มี trigger ป้องกัน UPDATE/DELETE)"""

    __tablename__ = "login_logs"
    __table_args__ = (
        Index("ix_login_logs_user_id_created_at", "user_id", "created_at"),
        Index("ix_login_logs_ip_address_created_at", "ip_address", "created_at"),
        Index("ix_login_logs_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    username_attempted: Mapped[str] = mapped_column(String(100), nullable=False)
    event: Mapped[str] = mapped_column(String(20), nullable=False)  # LOGIN / LOGOUT
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(String(50))
    ip_address: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=utcnow)
