from __future__ import annotations

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm

from app.core.exceptions import NotFound, ServiceError
from app.core.rbac import can, require_permission
from app.modules.settings import companies as company_services
from app.modules.settings import services

bp = Blueprint("settings", __name__, url_prefix="/settings", template_folder="templates")


@bp.route("", methods=["GET", "POST"])
@require_permission("settings", "view")
def index():
    form = FlaskForm()
    errors: dict[str, str] = {}
    submitted: dict | None = None
    if request.method == "POST":
        if not can("settings", "edit"):
            abort(403)
        if form.validate_on_submit():
            submitted = request.form.to_dict()
            try:
                changed = services.update(submitted, current_user.id)
                flash(f"บันทึกการตั้งค่าแล้ว ({changed} รายการที่เปลี่ยน)" if changed else "ไม่มีการเปลี่ยนแปลง",
                      "success" if changed else "info")
                return redirect(url_for("settings.index"))
            except ServiceError as e:
                errors[e.field or "_"] = e.message
                flash(e.message, "danger")
    return render_template("settings/index.html", form=form, groups=services.grouped(), errors=errors,
                           submitted=submitted), (400 if errors else 200)


# ---------------------------------------------------------------- บริษัทผู้ออกเอกสาร (หัวบิล / ใบสรุป)
@bp.get("/companies")
@require_permission("settings", "view")
def companies():
    return render_template("settings/companies.html", form=FlaskForm(), companies=company_services.all_companies(),
                           editable=can("settings", "edit"))


def _company_action(action, success: str):
    if not FlaskForm().validate_on_submit():
        flash("ฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
        return redirect(url_for("settings.companies"))
    try:
        c = action()
        flash(success.format(name=c.name), "success")
    except ServiceError as e:
        flash(e.message, "danger")
    return redirect(url_for("settings.companies"))


@bp.post("/companies")
@require_permission("settings", "edit")
def company_create():
    return _company_action(lambda: company_services.create(request.form.to_dict(), current_user.id),
                           "เพิ่มบริษัท {name} แล้ว")


@bp.post("/companies/<int:company_id>")
@require_permission("settings", "edit")
def company_update(company_id: int):
    return _company_action(lambda: company_services.update_company(company_id, request.form.to_dict(), current_user.id),
                           "บันทึกข้อมูล {name} แล้ว")


@bp.post("/companies/<int:company_id>/default")
@require_permission("settings", "edit")
def company_default(company_id: int):
    return _company_action(lambda: company_services.set_default(company_id, current_user.id),
                           "ตั้ง {name} เป็นบริษัทค่าเริ่มต้นแล้ว")


@bp.post("/companies/<int:company_id>/logo")
@require_permission("settings", "edit")
def company_logo_upload(company_id: int):
    file = request.files.get("logo")
    raw = file.read(company_services.LOGO_MAX_UPLOAD + 1) if file else b""
    return _company_action(lambda: company_services.set_logo(company_id, raw, current_user.id), "เปลี่ยนโลโก้ {name} แล้ว")


@bp.post("/companies/<int:company_id>/logo/delete")
@require_permission("settings", "edit")
def company_logo_delete(company_id: int):
    return _company_action(lambda: company_services.remove_logo(company_id, current_user.id), "ลบโลโก้ {name} แล้ว")


@bp.get("/companies/<int:company_id>/logo")
@require_permission("repairs", "view")
def company_logo(company_id: int):
    """โลโก้ส่งผ่านแอป (ไม่ใช้ลิงก์ R2 ที่หมดอายุ) — ใช้ในใบสรุปทั้งหน้าตัวอย่างและหน้าพิมพ์ PDF"""
    try:
        c = company_services.get(company_id)
    except NotFound:
        abort(404)
    data = company_services.logo_bytes(c.logo_key)
    if data is None:
        abort(404)
    resp = current_app.response_class(data, mimetype="image/png")
    resp.headers["Cache-Control"] = "private, max-age=300"
    return resp
