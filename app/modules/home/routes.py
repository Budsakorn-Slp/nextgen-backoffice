from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from flask_wtf import FlaskForm

from app.core.rbac import can, is_super_admin, user_permissions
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
    from dataclasses import replace

    from sqlalchemy import and_, case, func

    from app.core.pagination import paginate
    from app.extensions import db
    from app.modules.master_data.models import RepairStatus
    from app.modules.repairs import export
    from app.modules.repairs.filters import PARTNER, REPAIRING, TABS, apply_tab, base_stmt, overdue_clause
    from app.modules.repairs.models import Repair

    f = RepairFilter.from_args(request.args, default_state="all")
    f.state, f.status_id, f.stale = "all", None, False  # สถานะคุมด้วยแท็บ
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "all"
    stale_days = settings_services.get("repair.stale_days")
    # ค่าเริ่มต้น = ตาราง (เช็คข้อมูลง่ายสุด: IMEI อาการต้นทาง / ที่ YB ตรวจ ติ๊กเปลี่ยนสถานะ)
    # แอดมินสูงสุดสลับเป็นการ์ดบริษัท (board) / การ์ดงาน ได้ · คนอื่นเห็นแบบตารางเหมือนเดิม
    boss = is_super_admin()
    keep = request.args.get("view") if boss and request.args.get("view") in ("board", "cards") else None
    view = keep or "list"
    # หน้าภาพรวมแสดงเฉพาะงานที่ใช้งานอยู่ — งานที่ลบ (is_active=false) ไม่นับและไม่แสดง แม้ตอนค้นหา
    scoped = f.apply(base_stmt(), current_user.id, stale_days).where(Repair.is_active.is_(True))

    # ตัวเลขของการ์ด/แท็บ (ขอบเขตเดียวกับตัวกรอง แต่ไม่แยกแท็บ)
    open_ = RepairStatus.is_closed.is_(False)
    sums = (
        func.count(Repair.id),
        func.sum(case((RepairStatus.code == REPAIRING, 1), else_=0)),
        func.sum(case((and_(open_, RepairStatus.code.not_in((REPAIRING, PARTNER))), 1), else_=0)),
        func.sum(case((and_(open_, overdue_clause()), 1), else_=0)),
        func.sum(case((RepairStatus.is_closed.is_(True), 1), else_=0)),
        func.sum(case((RepairStatus.code == PARTNER, 1), else_=0)),
    )
    row = db.session.execute(scoped.with_only_columns(*sums).order_by(None)).one()
    counts = dict(zip(TABS, (int(v or 0) for v in row)))

    stmt = apply_tab(scoped, tab)
    from app.modules.customers.services import companies
    from app.modules.repairs import stock
    from app.modules.master_data.services import named_list
    from app.modules.master_data.services import statuses as master_statuses

    from app.modules.repairs.filters import list_options

    pagination = paginate(f.order(stmt).options(*list_options()))
    sees_price = can("repairs", "view_price")  # คนรับงาน/QC ไม่เห็นราคาเลย
    rows = [(r, export.final_price(r) if sees_price else None) for r in pagination.items]
    # แถบบริษัท: จำนวนงานของแต่ละบริษัทในแท็บที่เปิดอยู่ (ตัวกรองอื่นคงเดิม ไม่รวมตัวกรองบริษัทเอง)
    company_list = companies(f.customer_id)
    every = replace(f, customer_id=None).apply(base_stmt(), current_user.id, stale_days).where(Repair.is_active.is_(True))
    per = {r[0]: dict(zip(TABS, (int(v or 0) for v in r[1:]))) for r in db.session.execute(
        every.with_only_columns(Repair.customer_id, *sums).order_by(None).group_by(Repair.customer_id))}
    board = services.company_board(scoped) if view == "board" else None
    files = services.job_counts([r.id for r in pagination.items]) if view == "cards" else {}
    company_tabs = sorted(((c, per.get(c.id, {}).get(tab, 0)) for c in company_list if c.id in per or c.id == f.customer_id),
                          key=lambda x: (-x[1], x[0].full_name))
    return render_template(
        "home/overview.html", stock=stock.totals(f.customer_id), company_tabs=company_tabs, company_total=sum(v[tab] for v in per.values()), f=f, tab=tab,
        boss=boss, view=view, keep=keep, board=board, files=files,
        idle=[c for c in company_list if c.id not in per and c.is_corporate] if board else [],
        counts=counts, rows=rows, pagination=pagination, sees_price=sees_price, form=FlaskForm(),
        statuses=[st for st in master_statuses(active_only=True) if not st.is_closed and st.code != stock.CLAIM]
        if view == "list" and can("repairs", "edit") else [], partners=stock.partner_names() if view == "list" else [],
        companies=company_list, qcs=named_list("qc"))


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
