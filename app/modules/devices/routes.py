from __future__ import annotations

from dataclasses import fields

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm
from sqlalchemy import select

from app.core.exceptions import ServiceError
from app.core.forms import apply_service_error
from app.core.pagination import paginate
from app.core.rbac import can, require_permission
from app.core.warnings import NeedsConfirmation, parse_ack
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.customers import services as customer_services
from app.modules.devices import services
from app.modules.devices.forms import DeviceForm
from app.modules.devices.services import DeviceData
from app.modules.master_data import services as master
from app.modules.repairs import services as repair_services

bp = Blueprint("devices", __name__, template_folder="templates")


def _get_or_404(device_id: int):
    device = services.get(device_id)
    if device is None:
        abort(404)
    return device


def _data(form: DeviceForm) -> DeviceData:
    return DeviceData(**{f.name: getattr(form, f.name).data for f in fields(DeviceData)})


@bp.get("/devices")
@require_permission("devices", "view")
def index():
    q = request.args.get("q", "").strip()
    brand_id = request.args.get("brand_id", type=int)
    model_id = request.args.get("model_id", type=int)
    pagination = paginate(services.search_stmt(q, brand_id, model_id))
    return render_template("devices/index.html", pagination=pagination, brands=master.brands(),
                           models=master.models(), filters={"q": q, "brand_id": brand_id, "model_id": model_id})


def _form_page(form, customer, device, warning=None, status: int = 200):
    brands = master.brands(active_only=True)
    models = master.models(active_only=True)
    # คงค่าที่ถูกปิดใช้งานไว้ในตัวเลือก ถ้าอุปกรณ์เดิมใช้อยู่
    if device is not None:
        if device.brand not in brands:
            brands.append(device.brand)
        if device.model and device.model not in models:
            models.append(device.model)
    if form.brand_id.data is None and brands:
        form.brand_id.data = brands[0].id
    return render_template("devices/form.html", form=form, customer=customer, device=device, brands=brands,
                           models=models, capacities=services.CAPACITIES, warning=warning), status


def _save(form, customer, device):
    acked = parse_ack(request.form.getlist("ack"))
    try:
        if device is None:
            saved = services.create_device(customer.id, _data(form), current_user.id, acked)
        else:
            saved = services.update_device(device.id, _data(form), current_user.id, acked)
    except NeedsConfirmation as e:
        return _form_page(form, customer, device, e, 409)
    except ServiceError as e:
        apply_service_error(form, e)
        return _form_page(form, customer, device, status=400)
    flash("บันทึกข้อมูลอุปกรณ์แล้ว", "success")
    if device is None and request.values.get("return_to") == "intake" and can("repairs", "create"):
        return redirect(url_for("repairs.create", customer_id=customer.id, device_id=saved.id))
    return redirect(url_for("devices.detail", device_id=saved.id))


@bp.route("/customers/<int:customer_id>/devices/new", methods=["GET", "POST"])
@require_permission("devices", "create")
def create(customer_id: int):
    customer = customer_services.get(customer_id)
    if customer is None:
        abort(404)
    form = DeviceForm()
    if form.validate_on_submit():
        return _save(form, customer, None)
    return _form_page(form, customer, None, status=400 if form.errors else 200)


@bp.get("/devices/<int:device_id>")
@require_permission("devices", "view")
def detail(device_id: int):
    device = _get_or_404(device_id)
    history = db.session.execute(
        select(AuditLog).where(AuditLog.entity_type == "device", AuditLog.entity_id == str(device.id))
        .order_by(AuditLog.id.desc()).limit(20)
    ).scalars().all()
    repairs = paginate(repair_services.history_stmt(device_id=device.id)) if can("repairs", "view") else None
    return render_template("devices/detail.html", device=device, history=history, repairs=repairs,
                           confirm_form=FlaskForm())


@bp.route("/devices/<int:device_id>/edit", methods=["GET", "POST"])
@require_permission("devices", "edit")
def edit(device_id: int):
    device = _get_or_404(device_id)
    form = DeviceForm(obj=device)
    if form.validate_on_submit():
        return _save(form, device.customer, device)
    return _form_page(form, device.customer, device, status=400 if form.errors else 200)


@bp.post("/devices/<int:device_id>/transfer")
@require_permission("devices", "edit")
def transfer(device_id: int):
    _get_or_404(device_id)
    if not FlaskForm().validate_on_submit():
        abort(400)
    try:
        services.transfer(device_id, request.form.get("customer_id", 0, type=int), current_user.id)
        flash("ย้ายเจ้าของอุปกรณ์แล้ว", "success")
    except ServiceError as e:
        flash(e.message, "danger")
    return redirect(url_for("devices.detail", device_id=device_id))


@bp.post("/devices/<int:device_id>/active")
@require_permission("devices", "edit")
def set_active(device_id: int):
    _get_or_404(device_id)
    if not FlaskForm().validate_on_submit():
        abort(400)
    services.set_active(device_id, request.form.get("active") == "1", current_user.id)
    flash("บันทึกสถานะอุปกรณ์แล้ว", "success")
    return redirect(url_for("devices.detail", device_id=device_id))


@bp.get("/api/devices/search")
@require_permission("devices", "view")
def api_search():
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return {"items": []}
    rows = db.session.execute(services.search_stmt(q).limit(10)).unique().scalars()
    return {"items": [{"id": d.id, "title": d.title, "imei1": d.imei1, "serial": d.serial_number,
                       "customer_id": d.customer_id, "customer": d.customer.full_name} for d in rows]}
