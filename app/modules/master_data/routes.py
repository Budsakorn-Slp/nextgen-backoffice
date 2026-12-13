from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_wtf import FlaskForm

from app.core.exceptions import ServiceError
from app.core.rbac import require_permission
from app.modules.master_data import services

bp = Blueprint("master_data", __name__, url_prefix="/master-data", template_folder="templates")


@bp.get("")
@require_permission("master_data", "view")
def index():
    brands = services.brands()
    brand_id = request.args.get("brand_id", type=int) or (brands[0].id if brands else None)
    models = services.models(brand_id) if brand_id else []
    return render_template("master_data/index.html", brands=brands, models=models, brand_id=brand_id,
                           form=FlaskForm())


def _run(action, success: str, brand_id: int | None = None):
    """ตรวจ CSRF, เรียก service, แจ้งผล แล้วกลับหน้ารายการ"""
    if FlaskForm().validate_on_submit():
        try:
            result = action()
            brand_id = brand_id or getattr(result, "brand_id", None) or result.id
            flash(success, "success")
        except ServiceError as e:
            flash(e.message, "danger")
    else:
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    return redirect(url_for("master_data.index", brand_id=brand_id))


@bp.post("/brands")
@require_permission("master_data", "create")
def create_brand():
    return _run(lambda: services.create_brand(request.form.get("name", "")), "เพิ่มยี่ห้อแล้ว")


@bp.post("/brands/<int:brand_id>")
@require_permission("master_data", "edit")
def update_brand(brand_id: int):
    return _run(
        lambda: services.update_brand(brand_id, request.form.get("name", ""), request.form.get("is_active") == "1"),
        "บันทึกยี่ห้อแล้ว", brand_id,
    )


@bp.post("/brands/<int:brand_id>/models")
@require_permission("master_data", "create")
def create_model(brand_id: int):
    return _run(lambda: services.create_model(brand_id, request.form.get("name", "")), "เพิ่มรุ่นแล้ว", brand_id)


@bp.post("/models/<int:model_id>")
@require_permission("master_data", "edit")
def update_model(model_id: int):
    return _run(
        lambda: services.update_model(model_id, request.form.get("name", ""), request.form.get("is_active") == "1"),
        "บันทึกรุ่นแล้ว",
    )
