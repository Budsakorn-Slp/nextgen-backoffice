from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.core.rbac import can, user_permissions
from app.core.timeutil import format_thai_date
from app.modules.home import services

bp = Blueprint("home", __name__, template_folder="templates")

RANGES = {"7": 7, "30": 30}


@bp.get("/")
@login_required
def index():
    can_users, can_audit = can("users", "view"), can("audit", "view")
    range_key = request.args.get("range", "7")
    n_days = RANGES.get(range_key, 7)

    chart = None
    if can_audit:
        days = services.days_back(n_days)
        series = services.login_series(days)
        chart = {
            "labels": [format_thai_date(d)[:5] for d in days],
            "full_labels": [format_thai_date(d) for d in days],
            "series": [
                {"key": "success", "name": "สำเร็จ", "values": series["success"]},
                {"key": "failed", "name": "ไม่สำเร็จ", "values": series["failed"]},
            ],
        }

    return render_template(
        "home/index.html",
        kpis=services.build_kpis(can_users, can_audit),
        chart=chart,
        range_key=str(n_days),
        activity=services.recent_activity() if can_audit else [],
        alerts=services.alerts() if can_users else [],
        roles=services.users_by_role() if can_users else [],
        my_logins=services.my_login_count(current_user.id),
        my_perm_count=len(user_permissions()),
    )


@bp.get("/search")
@login_required
def search():
    """ค้นหาจากแถบด้านบน"""
    q = request.args.get("q", "").strip()
    if can("customers", "view"):
        return redirect(url_for("customers.index", q=q))
    if can("users", "view"):
        return redirect(url_for("users.index", q=q))
    return redirect(url_for("home.index"))


@bp.get("/healthz")
def healthz():
    """health check สำหรับ load balancer / monitoring (ไม่เปิดเผยข้อมูลภายใน)"""
    from sqlalchemy import text

    from app.extensions import db

    try:
        db.session.execute(text("SELECT 1"))
        return {"status": "ok"}, 200
    except Exception:
        return {"status": "db_error"}, 503
