"""หน้าดู Audit Log และ Login Log (อ่านอย่างเดียว — ไม่มี route สำหรับแก้ไข/ลบ)"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, current_app, flash, render_template, request
from sqlalchemy import select

from app.core.pagination import paginate
from app.core.rbac import require_permission
from app.core.timeutil import parse_thai_date
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.auth.models import LoginLog
from app.modules.users.models import User

bp = Blueprint("audit", __name__, url_prefix="/audit", template_folder="templates")


def _date_range() -> tuple[datetime | None, datetime | None]:
    """แปลงวันที่ (เวลาไทย) จาก query string เป็นช่วงเวลา UTC"""
    tz = ZoneInfo(current_app.config["APP_TIMEZONE"])
    try:
        d_from = parse_thai_date(request.args.get("date_from"))
        d_to = parse_thai_date(request.args.get("date_to"))
    except ValueError:
        flash("รูปแบบวันที่ไม่ถูกต้อง (วว/ดด/ปปปป)", "warning")
        return None, None

    def to_utc(d, end=False):
        if d is None:
            return None
        local = datetime.combine(d, time.min, tzinfo=tz) + (timedelta(days=1) if end else timedelta())
        return local.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)

    return to_utc(d_from), to_utc(d_to, end=True)


@bp.get("")
@require_permission("audit", "view")
def index():
    stmt = select(AuditLog)
    entity_type = request.args.get("entity_type", "").strip()
    action = request.args.get("action", "").strip()
    actor = request.args.get("actor", "").strip()
    entity_id = request.args.get("entity_id", "").strip()
    start, end = _date_range()

    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if actor:
        stmt = stmt.join(User, User.id == AuditLog.actor_user_id).where(User.username == actor.lower())
    if start:
        stmt = stmt.where(AuditLog.created_at >= start)
    if end:
        stmt = stmt.where(AuditLog.created_at < end)

    pagination = paginate(stmt.order_by(AuditLog.id.desc()))
    entity_types = db.session.execute(select(AuditLog.entity_type).distinct().order_by(AuditLog.entity_type)).scalars().all()
    actions = db.session.execute(select(AuditLog.action).distinct().order_by(AuditLog.action)).scalars().all()
    return render_template("audit/index.html", pagination=pagination, entity_types=entity_types, actions=actions,
                           filters=request.args)


@bp.get("/<int:log_id>")
@require_permission("audit", "view")
def detail(log_id: int):
    log = db.session.get(AuditLog, log_id)
    if log is None:
        abort(404)
    keys = sorted(set((log.before_data or {}).keys()) | set((log.after_data or {}).keys()))
    return render_template("audit/detail.html", log=log, keys=keys)


@bp.get("/logins")
@require_permission("audit", "view")
def logins():
    stmt = select(LoginLog)
    username = request.args.get("username", "").strip().lower()
    result = request.args.get("result", "")
    start, end = _date_range()
    if username:
        stmt = stmt.where(LoginLog.username_attempted == username)
    if result == "success":
        stmt = stmt.where(LoginLog.success.is_(True))
    elif result == "failed":
        stmt = stmt.where(LoginLog.success.is_(False))
    if start:
        stmt = stmt.where(LoginLog.created_at >= start)
    if end:
        stmt = stmt.where(LoginLog.created_at < end)
    pagination = paginate(stmt.order_by(LoginLog.id.desc()))
    from app.core.timeutil import BE_OFFSET
    from app.modules.home import services as home_services

    days = home_services.days_back(30)
    series = home_services.login_series(days)
    chart = {"labels": [f"{d.day:02d}/{d.month:02d}" for d in days],
             "full_labels": [f"{d.day:02d}/{d.month:02d}/{d.year + BE_OFFSET}" for d in days],
             "series": [{"key": "success", "name": "สำเร็จ", "values": series["success"]},
                        {"key": "failed", "name": "ไม่สำเร็จ", "values": series["failed"]}]}
    return render_template("audit/logins.html", pagination=pagination, filters=request.args, chart=chart)
