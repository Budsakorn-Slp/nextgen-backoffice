from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm

from app.core.exceptions import ServiceError
from app.core.rbac import can, require_permission
from app.modules.master_data import services as master
from app.modules.repairs.filters import local_today
from app.modules.wages import services

bp = Blueprint("wages", __name__, url_prefix="/wages")


def _month():
    return services.parse_month(request.args.get("month"), local_today())


@bp.get("")
@require_permission("wages", "view")
def index():
    """รายได้ช่างแต่ละคนในเดือน: ประเภทงานที่ทำ รายได้รวม และค่าซ่อมหลังหักค่าแรง"""
    month = _month()
    return render_template("wages/index.html", month=month, months=services.months(local_today()),
                           people=services.income(month), unassigned=services.unassigned(month))


@bp.get("/<int:closer_id>")
@require_permission("wages", "view")
def person(closer_id: int):
    """รายได้ของช่างคนเดียว ทีละงาน"""
    month = _month()
    try:
        row = services.income(month, closer_id)[0]
    except ServiceError:
        abort(404)
    return render_template("wages/person.html", month=month, months=services.months(local_today()), p=row)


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
            if len(part) == 3 and part[0] == "p" and part[1].isdigit() and part[2].isdigit():
                typed[int(part[1]), int(part[2])] = value
        if form.validate_on_submit():
            try:
                n = services.save_rates(typed, current_user.id)
                flash(f"บันทึกค่าแรงแล้ว ({n} ช่องที่เปลี่ยน)" if n else "ไม่มีค่าแรงที่เปลี่ยน", "success")
                return redirect(url_for("wages.rates"))
            except ServiceError as e:
                flash(e.message, "danger")
        else:
            flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    return render_template("wages/rates.html", faults=master.named_list("fault", active_only=True),
                           closers=master.named_list("closer", active_only=True), table=services.rate_table(),
                           ranges=services.price_ranges(), typed=typed, form=form)
