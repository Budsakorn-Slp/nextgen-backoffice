from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.core.rbac import can, user_permissions
from app.modules.home import services
from app.modules.repairs.filters import RepairFilter
from app.modules.settings import services as settings_services

bp = Blueprint("home", __name__, template_folder="templates")


@bp.get("/")
@login_required
def index():
    """ภาพรวมงานซ่อม: การ์ดสถิติ + แท็บสถานะ + ตารางงาน (ทุกคนที่ดูงานซ่อมได้)"""
    if not can("repairs", "view"):
        return render_template("home/index.html", stats=None, my_logins=services.my_login_count(current_user.id),
                               my_perm_count=len(user_permissions()))
    return _overview()


def _overview():

    from sqlalchemy import and_, case, func

    from app.core.pagination import paginate
    from app.extensions import db
    from app.modules.master_data.models import RepairStatus
    from app.modules.repairs import export
    from app.modules.repairs.filters import REPAIRING, TABS, apply_tab, base_stmt, overdue_clause
    from app.modules.repairs.models import Repair

    f = RepairFilter.from_args(request.args, default_state="all")
    f.state, f.status_id, f.stale = "all", None, False  # สถานะคุมด้วยแท็บ
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "all"
    stale_days = settings_services.get("repair.stale_days")
    # หน้าภาพรวมแสดงเฉพาะงานที่ใช้งานอยู่ — งานที่ลบ (is_active=false) ไม่นับและไม่แสดง แม้ตอนค้นหา
    scoped = f.apply(base_stmt(), current_user.id, stale_days).where(Repair.is_active.is_(True))

    # ตัวเลขของการ์ด/แท็บ (ขอบเขตเดียวกับตัวกรอง แต่ไม่แยกแท็บ)
    open_ = RepairStatus.is_closed.is_(False)
    row = db.session.execute(scoped.with_only_columns(
        func.count(Repair.id),
        func.sum(case((RepairStatus.code == REPAIRING, 1), else_=0)),
        func.sum(case((and_(open_, RepairStatus.code != REPAIRING), 1), else_=0)),
        func.sum(case((and_(open_, overdue_clause(stale_days)), 1), else_=0)),
        func.sum(case((RepairStatus.is_closed.is_(True), 1), else_=0)),
    ).order_by(None)).one()
    counts = dict(zip(TABS, (int(v or 0) for v in row)))

    stmt = apply_tab(scoped, tab, stale_days)
    from sqlalchemy.orm import joinedload

    from app.modules.customers.services import companies
    from app.modules.master_data.services import named_list
    from app.modules.users.models import User

    pagination = paginate(f.order(stmt).options(joinedload(Repair.technician).lazyload(User.role)))
    sees_price = can("repairs", "view_price")  # คนรับงาน/QC ไม่เห็นราคาเลย
    rows = [(r, export.final_price(r) if sees_price else None) for r in pagination.items]
    return render_template(
        "home/overview.html", f=f, tab=tab, counts=counts, rows=rows, pagination=pagination, sees_price=sees_price,
        companies=companies(f.customer_id), qcs=named_list("qc"))


@bp.get("/search")
@login_required
def search():
    """ค้นหาจากแถบด้านบน → รายการงานซ่อม (เลขที่งาน / บริษัท / SN / IMEI)"""
    q = request.args.get("q", "").strip()
    if can("repairs", "view"):
        return redirect(url_for("repairs.index", q=q, state="all"))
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
