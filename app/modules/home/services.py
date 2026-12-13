"""ข้อมูลหน้า Dashboard (Phase 1: ผู้ใช้ / การเข้าระบบ / กิจกรรม)

Phase 4 จะเพิ่ม KPI งานซ่อม — โครงนี้แยก query ออกจาก template ไว้แล้ว
เวลา: ฐานข้อมูลเก็บ UTC จัดกลุ่มรายวันตามเวลาไทย (+07:00, ไม่มี DST)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import case, func, select

from app.core.timeutil import utcnow
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.auth.models import LoginLog
from app.modules.rbac.models import Role
from app.modules.users.models import User

THAI_OFFSET = "+07:00"


@dataclass
class Kpi:
    key: str
    label: str
    value: int
    icon: str
    tone: str
    series: list[int] = field(default_factory=list)
    delta_pct: float | None = None  # เทียบเมื่อวาน
    url: str | None = None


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


def audit_series(days: list[date]) -> list[int]:
    data = _daily([func.count(AuditLog.id)], AuditLog.created_at, days)
    return [int(data.get(d, (0,))[0] or 0) for d in days]


def _delta(series: list[int]) -> float | None:
    if len(series) < 2 or series[-2] == 0:
        return None
    return round((series[-1] - series[-2]) * 100 / series[-2], 1)


def active_user_count() -> int:
    return db.session.execute(select(func.count(User.id)).where(User.is_active.is_(True))).scalar_one()


def users_by_role() -> list[tuple[str, int]]:
    rows = db.session.execute(
        select(Role.name, func.count(User.id))
        .join(User, (User.role_id == Role.id) & User.is_active.is_(True), isouter=True)
        .where(Role.is_active.is_(True))
        .group_by(Role.id, Role.name)
        .order_by(func.count(User.id).desc(), Role.id)
    ).all()
    return [(name, int(n)) for name, n in rows]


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


def build_kpis(can_users: bool, can_audit: bool) -> list[Kpi]:
    days = days_back(7)
    kpis: list[Kpi] = []
    if can_users:
        kpis.append(Kpi("users", "ผู้ใช้ที่ใช้งานอยู่", active_user_count(), "bi-people", "violet",
                        url="users.index"))
    if can_audit:
        logins = login_series(days)
        events = audit_series(days)
        kpis += [
            Kpi("login_ok", "เข้าระบบสำเร็จวันนี้", logins["success"][-1], "bi-box-arrow-in-right", "blue",
                logins["success"], _delta(logins["success"]), "audit.logins"),
            Kpi("login_fail", "เข้าระบบไม่สำเร็จวันนี้", logins["failed"][-1], "bi-shield-exclamation", "orange",
                logins["failed"], _delta(logins["failed"]), "audit.logins"),
            Kpi("events", "กิจกรรมวันนี้", events[-1], "bi-activity", "teal", events, _delta(events),
                "audit.index"),
        ]
    return kpis
