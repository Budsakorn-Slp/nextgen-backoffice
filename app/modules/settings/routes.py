from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm

from app.core.exceptions import ServiceError
from app.core.rbac import can, require_permission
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
