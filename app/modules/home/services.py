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


# ---------------------------------------------------------------- ภาพรวมแบบการ์ด (แอดมินสูงสุด)
def company_board(stmt) -> dict[str, list[dict]]:
    """การ์ดบริษัทแยกคอลัมน์ตามกลุ่มสถานะ {"waiting" | "repairing" | "done" | "partner": [การ์ด]} — บริษัทที่มีงานมากอยู่บน

    stmt = รายการงานตามตัวกรองของหน้า (join สถานะ/บริษัทแล้ว)
    """
    from app.modules.customers.models import Customer
    from app.modules.master_data.models import QcPerson, RepairStatus
    from app.modules.repairs.filters import PARTNER, REPAIRING, overdue_clause
    from app.modules.repairs.models import Repair, RepairItem

    items = (select(func.sum(RepairItem.price)).where(RepairItem.repair_id == Repair.id)
             .correlate(Repair).scalar_subquery())
    rows = db.session.execute(stmt.with_only_columns(
        Repair.customer_id, Repair.status_id, Repair.qc_id, func.count(Repair.id),
        func.sum(case((RepairStatus.is_closed.is_(False) & overdue_clause(), 1), else_=0)),
        func.sum(func.coalesce(Repair.actual_price, Repair.estimated_price, items)),  # เหมือน export.final_price
        func.max(Repair.is_updated),
    ).order_by(None).group_by(Repair.customer_id, Repair.status_id, Repair.qc_id)).all()

    def by_id(cls, ids):
        return {o.id: o for o in db.session.execute(select(cls).where(cls.id.in_(ids))).scalars()} if ids else {}

    companies, statuses, people = (by_id(cls, {r[i] for r in rows if r[i]})
                                   for i, cls in enumerate((Customer, RepairStatus, QcPerson)))
    cards: dict[tuple, dict] = {}
    for customer_id, status_id, qc_id, n, late, price, updated in rows:
        status = statuses[status_id]
        group = "done" if status.is_closed else {REPAIRING: "repairing", PARTNER: "partner"}.get(status.code, "waiting")
        card = cards.setdefault((group, customer_id), {
            "company": companies[customer_id], "total": 0, "late": 0, "price": None, "updated": updated,
            "statuses": {}, "people": {}})
        card["total"] += n
        card["late"] += int(late or 0)
        if price is not None:
            card["price"] = (card["price"] or 0) + price
        card["updated"] = max(card["updated"], updated)
        card["statuses"][status] = card["statuses"].get(status, 0) + n
        if qc_id:
            name = people[qc_id].name
            card["people"][name] = card["people"].get(name, 0) + n
    out: dict[str, list[dict]] = {"waiting": [], "repairing": [], "done": [], "partner": []}
    for (group, _), card in cards.items():
        card["statuses"] = sorted(card["statuses"].items(), key=lambda x: (x[0].sort_order, x[0].id))
        card["people"] = sorted(card["people"], key=lambda name: (-card["people"][name], name))
        out[group].append(card)
    for group in out:
        out[group].sort(key=lambda c: (-c["total"], c["company"].full_name))
    return out


def job_counts(ids: list[int]) -> dict[int, tuple[int, int]]:
    """{งาน: (จำนวนไฟล์แนบ, จำนวนหมายเหตุ)}"""
    from app.modules.repairs.models import RepairAttachment, RepairNote

    if not ids:
        return {}
    files, notes = (dict(db.session.execute(
        select(cls.repair_id, func.count(cls.id)).where(cls.repair_id.in_(ids), cls.deleted_at.is_(None))
        .group_by(cls.repair_id)).all()) for cls in (RepairAttachment, RepairNote))
    return {i: (files.get(i, 0), notes.get(i, 0)) for i in ids}
