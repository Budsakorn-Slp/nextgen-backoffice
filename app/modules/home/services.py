"""ข้อมูลหน้า Dashboard ส่วนผู้ใช้ / การเข้าระบบ / กิจกรรม (สถิติงานซ่อมอยู่ใน repair_stats.py)

เวลา: ฐานข้อมูลเก็บ UTC จัดกลุ่มรายวันตามเวลาไทย (+07:00, ไม่มี DST)
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import case, func, select

from app.core.timeutil import utcnow
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.auth.models import LoginLog
from app.modules.users.models import User

THAI_OFFSET = "+07:00"


def _tz() -> ZoneInfo:
    return ZoneInfo(current_app.config["APP_TIMEZONE"])


def today_local() -> date:
    return datetime.now(_tz()).date()


def _utc_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=_tz()).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


def _local_day(col):
    return func.date(func.convert_tz(col, "+00:00", THAI_OFFSET))


def days_back(n: int) -> list[date]:
    end = today_local()
    return [end - timedelta(days=i) for i in range(n - 1, -1, -1)]


def _daily(stmt_cols, model_col, days: list[date], *filters):
    """นับรายวัน คืน dict[date] -> tuple ของค่าที่ select"""
    start = _utc_start(days[0])
    day = _local_day(model_col)
    rows = db.session.execute(
        select(day.label("d"), *stmt_cols).where(model_col >= start, *filters).group_by(day)
    ).all()
    return {r[0] if isinstance(r[0], date) else date.fromisoformat(str(r[0])): r[1:] for r in rows}


def login_series(days: list[date]) -> dict[str, list[int]]:
    data = _daily(
        [func.sum(case((LoginLog.success.is_(True), 1), else_=0)),
         func.sum(case((LoginLog.success.is_(False), 1), else_=0))],
        LoginLog.created_at, days, LoginLog.event == "LOGIN",
    )
    return {
        "success": [int(data.get(d, (0, 0))[0] or 0) for d in days],
        "failed": [int(data.get(d, (0, 0))[1] or 0) for d in days],
    }


def recent_activity(limit: int = 8) -> list[AuditLog]:
    return db.session.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).scalars().all()


def alerts() -> list[dict]:
    now = utcnow()
    items = []
    locked = db.session.execute(
        select(User).where(User.locked_until > now).order_by(User.locked_until.desc()).limit(5)
    ).scalars().all()
    for u in locked:
        items.append({"icon": "bi-lock", "tone": "warning", "title": f"บัญชี {u.username} ถูกล็อก",
                      "detail": "ใส่รหัสผ่านผิดหลายครั้ง", "user_id": u.id, "at": u.locked_until})
    pending = db.session.execute(
        select(func.count(User.id)).where(User.must_change_password.is_(True), User.is_active.is_(True))
    ).scalar_one()
    if pending:
        items.append({"icon": "bi-key", "tone": "info", "title": f"ผู้ใช้ {pending} คนยังไม่ได้ตั้งรหัสผ่านใหม่",
                      "detail": "รอเข้าสู่ระบบครั้งแรก", "user_id": None, "at": None})
    return items


def my_login_count(user_id: int, days: int = 30) -> int:
    start = _utc_start(today_local() - timedelta(days=days - 1))
    return db.session.execute(
        select(func.count(LoginLog.id)).where(
            LoginLog.user_id == user_id, LoginLog.event == "LOGIN", LoginLog.success.is_(True),
            LoginLog.created_at >= start,
        )
    ).scalar_one()
