from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.core.rbac import can, user_permissions
from app.core.timeutil import BE_OFFSET
from app.modules.home import repair_stats, services
from app.modules.home.repair_stats import PRESETS, Period, Scope
from app.modules.master_data import services as master
from app.modules.repairs import services as repair_services
from app.modules.repairs.filters import RepairFilter, _date, _int, local_today
from app.modules.settings import services as settings_services

bp = Blueprint("home", __name__, template_folder="templates")


def _labels(series: dict) -> tuple[list[str], list[str]]:
    short, full = [], []
    for d in series["buckets"]:
        if series["monthly"]:
            text = f"{d.month:02d}/{(d.year + BE_OFFSET) % 100:02d}"
            short.append(text)
            full.append(f"เดือน {d.month:02d}/{d.year + BE_OFFSET}")
        else:
            short.append(f"{d.day:02d}/{d.month:02d}")
            full.append(f"{d.day:02d}/{d.month:02d}/{d.year + BE_OFFSET}")
    return short, full


@bp.get("/")
@login_required
def index():
    ctx = {"my_logins": services.my_login_count(current_user.id), "my_perm_count": len(user_permissions())}
    if not can("repairs", "view"):
        return render_template("home/index.html", stats=None, **ctx)
    if not can("dashboard", "view"):
        return _status_board()

    args = request.args
    period = Period.from_args(args.get("range"), _date(args.get("date_from")), _date(args.get("date_to")))
    scope = Scope(shop_id=_int(args.get("shop_id")), qc_id=_int(args.get("qc_id")),
                  mine_user_id=current_user.id if args.get("mine") == "1" else None)
    stale_days = settings_services.get("repair.stale_days")
    stats = repair_stats.compute(scope, period, stale_days)
    short, full = _labels(stats.series)
    chart = {"labels": short, "full_labels": full, "series": [
        {"key": "received", "name": "รับเข้า", "values": stats.series["received"]},
        {"key": "closed", "name": "ปิดงาน", "values": stats.series["closed"]},
    ]}
    # ฐานของลิงก์ไปหน้ารายการ: ขอบเขตเดียวกับ Dashboard
    base = RepairFilter(shop_id=scope.shop_id, qc_id=scope.qc_id, mine=bool(scope.mine_user_id),
                        state="all")
    status_ids = {s.code: s.id for s in master.statuses()}
    today = local_today()
    oldest = repair_services.oldest_open(scope, 5)
    return render_template(
        "home/index.html", stats=stats, chart=chart, period=period, presets=PRESETS, scope=scope,
        stale_days=stale_days, base=base, status_ids=status_ids, today=today, oldest=oldest,
        shops=master.named_list("shop"), qcs=master.named_list("qc"),
        **ctx)


def _status_board():
    """หน้าภาพรวมของคนที่ไม่มีสิทธิ์ดูแดชบอร์ด (เช่น คนรับงาน/QC): ตารางสถานะเครื่อง"""
    from sqlalchemy import func, select

    from app.core.pagination import paginate
    from app.core.timeutil import utcnow
    from app.extensions import db
    from app.modules.repairs.filters import base_stmt
    from app.modules.repairs.models import Repair

    f = RepairFilter.from_args(request.args)
    stale_days = settings_services.get("repair.stale_days")
    pagination = paginate(f.order(f.apply(base_stmt(), current_user.id, stale_days)))
    counts = dict(db.session.execute(select(Repair.status_id, func.count(Repair.id)).group_by(Repair.status_id)).all())
    statuses = [(s, counts.get(s.id, 0)) for s in master.statuses() if s.is_active or counts.get(s.id)]
    open_total = sum(n for s, n in statuses if not s.is_closed)
    return render_template("home/status_board.html", pagination=pagination, f=f, statuses=statuses,
                           open_total=open_total, qcs=master.named_list("qc"), now=utcnow(),
                           stale_days=stale_days)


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
