from __future__ import annotations

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import ServiceError
from app.core.rbac import can, require_permission
from app.core.security import to_id
from app.modules.master_data import services as master
from app.modules.repairs.filters import local_today
from app.modules.wages import services

bp = Blueprint("wages", __name__, url_prefix="/wages")


def _period():
    return services.parse_period(request.args, local_today())


def _view(period) -> dict:
    today, here = local_today(), dict(request.view_args or {})
    prev, nxt = period.shift(-1, today), period.shift(1, today)
    return {"period": period, "months": services.months(today), "today": today, "oldest": services.months(today)[-1],
            "prev_url": prev and url_for(request.endpoint, **here, **prev),
            "next_url": nxt and url_for(request.endpoint, **here, **nxt)}


@bp.get("")
@require_permission("wages", "view")
def index():
    """รายได้ช่างแต่ละคนในเดือน: ประเภทงานที่ทำ รายได้รวม และค่าซ่อมหลังหักค่าแรง"""
    period = _period()
    return render_template("wages/index.html", **_view(period), people=services.income(period.start, end=period.end),
                           unassigned=services.unassigned(period.start, period.end))


@bp.get("/<int:closer_id>")
@require_permission("wages", "view")
def person(closer_id: int):
    """รายได้ของช่างคนเดียว ทีละงาน"""
    period = _period()
    try:
        row = services.income(period.start, closer_id, period.end)[0]
    except ServiceError:
        abort(404)
    return render_template("wages/person.html", **_view(period), p=row, form=FlaskForm(),
                           faults=master.named_list("fault", active_only=True))


def _xlsx(people, period, who: str) -> Response:
    """Excel สรุปค่าช่าง (รายคน / รายบริษัท / ทีละงาน) — บันทึกประวัติการส่งออก"""
    from app.modules.repairs.export import filename
    from app.modules.wages import export

    data = export.build(people, export.period_text(period))
    jobs = sum(len(p.jobs) for p in people)
    with transaction():
        audit.log(AuditAction.EXPORT, "wages", None, actor_id=current_user.id, only_changes=False,
                  after={"format": "xlsx", "people": [p.closer.name for p in people if p.jobs], "jobs": jobs,
                         "from": period.start.isoformat(), "to": period.end.isoformat()},
                  summary=f"ส่งออกสรุปค่าช่าง {who}")
    return Response(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename("wages", "xlsx")}"',
                             "Cache-Control": "no-store"})


@bp.get("/export.xlsx")
@require_permission("wages", "view")
def export_all():
    period = _period()
    return _xlsx(services.income(period.start, end=period.end), period, "ช่างทุกคน")


@bp.get("/<int:closer_id>/export.xlsx")
@require_permission("wages", "view")
def export_person(closer_id: int):
    period = _period()
    try:
        people = services.income(period.start, closer_id, period.end)
    except ServiceError:
        abort(404)
    return _xlsx(people, period, people[0].closer.name)


@bp.route("/rates", methods=["GET", "POST"])
@require_permission("wages", "view")
def rates():
    """กำหนดค่าแรง: แถว = รายการซ่อม, คอลัมน์ = ช่าง (รายชื่อคนปิดงาน)"""
    form, typed = FlaskForm(), {}
    if request.method == "POST":
        if not can("wages", "edit"):
            abort(403)
        for key, value in request.form.items():  # ช่อง = p_<รายการซ่อม>_<ช่าง>
            part = key.split("_")
            if len(part) == 3 and part[0] == "p" and to_id(part[1]) is not None and to_id(part[2]) is not None:
                typed[int(part[1]), int(part[2])] = value
        if form.validate_on_submit():
            try:
                n = services.save_rates(typed, current_user.id)
                flash(f"บันทึกค่าแรงแล้ว ({n} ช่องที่เปลี่ยน)" if n else "ไม่มีค่าแรงที่เปลี่ยน", "success")
                jobs = services.apply_to_month(local_today(), current_user.id) if request.form.get("apply_month") == "1" else 0
                if jobs:
                    flash(f"ปรับค่าแรงงานที่ปิดในเดือนนี้ให้ตรงแล้ว {jobs} งาน", "success")
                return redirect(url_for("wages.rates"))
            except ServiceError as e:
                flash(e.message, "danger")
        else:
            flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    return render_template("wages/rates.html", faults=master.named_list("fault", active_only=True),
                           closers=master.named_list("closer", active_only=True), table=services.rate_table(),
                           ranges=services.price_ranges(), typed=typed, form=form)
