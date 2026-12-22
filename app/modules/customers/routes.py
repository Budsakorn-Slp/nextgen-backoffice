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
from app.modules.customers import services
from app.modules.customers.forms import CustomerForm
from app.modules.customers.services import CustomerData
from app.modules.devices import services as device_services
from app.modules.repairs import services as repair_services

bp = Blueprint("customers", __name__, template_folder="templates")


def _get_or_404(customer_id: int):
    customer = services.get(customer_id)
    if customer is None:
        abort(404)
    return customer


def _data(form: CustomerForm) -> CustomerData:
    return CustomerData(**{f.name: getattr(form, f.name).data for f in fields(CustomerData)})


@bp.get("/customers")
@require_permission("customers", "view")
def index():
    filters = {k: request.args.get(k, "").strip() for k in ("q", "status", "type")}
    pagination = paginate(services.search_stmt(filters["q"], filters["status"], filters["type"]))
    return render_template("customers/index.html", pagination=pagination, filters=filters, types=services.TYPES)


def _form_page(form, customer, warning: NeedsConfirmation | None = None, status: int = 200):
    return render_template("customers/form.html", form=form, customer=customer, warning=warning), status


def _save(form, customer):
    acked = parse_ack(request.form.getlist("ack"))
    try:
        if customer is None:
            saved = services.create_customer(_data(form), current_user.id, acked)
            flash(f"บันทึกลูกค้าใหม่แล้ว รหัส {saved.customer_code}", "success")
            if request.values.get("return_to") == "intake" and can("repairs", "create"):
                return redirect(url_for("repairs.create", customer_id=saved.id))
        else:
            saved = services.update_customer(customer.id, _data(form), current_user.id, acked)
            flash("บันทึกข้อมูลลูกค้าแล้ว", "success")
    except NeedsConfirmation as e:
        return _form_page(form, customer, e, 409)
    except ServiceError as e:
        apply_service_error(form, e)
        return _form_page(form, customer, status=400)
    return redirect(url_for("customers.detail", customer_id=saved.id))


@bp.route("/customers/new", methods=["GET", "POST"])
@require_permission("customers", "create")
def create():
    form = CustomerForm()
    if request.method == "GET":
        if request.args.get("customer_type") in services.TYPES:
            form.customer_type.data = request.args["customer_type"]
        # เติมจากคำค้นหา (ค้นหาแล้วไม่พบ → เพิ่มใหม่)
        q = request.args.get("q", "").strip()
        if q and all(ch.isdigit() or ch in " +-()" for ch in q):
            form.phone.data = q
        elif q:
            form.full_name.data = q
    if form.validate_on_submit():
        return _save(form, None)
    return _form_page(form, None, status=400 if form.errors else 200)


@bp.get("/customers/<int:customer_id>")
@require_permission("customers", "view")
def detail(customer_id: int):
    customer = _get_or_404(customer_id)
    devices = paginate(device_services.for_customer_stmt(customer.id), "devices_page") if can("devices", "view") else None
    history = db.session.execute(
        select(AuditLog).where(AuditLog.entity_type == "customer", AuditLog.entity_id == str(customer.id))
        .order_by(AuditLog.id.desc()).limit(20)
    ).scalars().all()
    repairs = paginate(repair_services.history_stmt(customer_id=customer.id)) if can("repairs", "view") else None
    return render_template("customers/detail.html", customer=customer, devices=devices, history=history, repairs=repairs,
                           types=services.TYPES, confirm_form=FlaskForm())


@bp.route("/customers/<int:customer_id>/edit", methods=["GET", "POST"])
@require_permission("customers", "edit")
def edit(customer_id: int):
    customer = _get_or_404(customer_id)
    form = CustomerForm(obj=customer)
    if form.validate_on_submit():
        return _save(form, customer)
    return _form_page(form, customer, status=400 if form.errors else 200)


@bp.post("/customers/<int:customer_id>/active")
@require_permission("customers", "edit")
def set_active(customer_id: int):
    _get_or_404(customer_id)
    if not FlaskForm().validate_on_submit():
        abort(400)
    active = request.form.get("active") == "1"
    services.set_active(customer_id, active, current_user.id)
    flash("เปิดการใช้งานลูกค้าแล้ว" if active else "ปิดการใช้งานลูกค้าแล้ว", "success")
    return redirect(url_for("customers.detail", customer_id=customer_id))


@bp.get("/api/customers/search")
@require_permission("customers", "view")
def api_search():
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return {"items": []}
    rows = db.session.execute(services.search_stmt(q, "active").limit(10)).scalars()
    return {"items": [{"id": c.id, "code": c.customer_code, "name": c.full_name, "phone": c.phone} for c in rows]}


# ---------------------------------------------------------------- บริษัทที่ส่งซ่อม (เมนูลัด)
@bp.route("/companies", methods=["GET", "POST"])
@require_permission("customers", "view")
def companies():
    """รายชื่อบริษัท (ลูกค้านิติบุคคล) + เพิ่มด่วนด้วยชื่อ (เบอร์ไม่บังคับ) — ใช้ในช่อง "บริษัท" ของหน้ารับเครื่อง"""
    form = FlaskForm()
    warning, status = None, 200
    if request.method == "POST":
        if not can("customers", "create"):
            abort(403)
        if form.validate_on_submit():
            data = CustomerData(full_name=request.form.get("full_name", ""), phone=request.form.get("phone", ""),
                                customer_type="CORPORATE")
            try:
                saved = services.create_customer(data, current_user.id, parse_ack(request.form.getlist("ack")))
                flash(f"เพิ่มบริษัท {saved.full_name} แล้ว ({saved.customer_code})", "success")
                return redirect(url_for("customers.companies"))
            except NeedsConfirmation as e:
                warning, status = e, 409
            except ServiceError as e:
                flash(e.message, "danger")
                status = 400
        else:
            flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
            status = 400
    filters = {k: request.args.get(k, "").strip() for k in ("q", "status")}
    pagination = paginate(services.search_stmt(filters["q"], filters["status"], "CORPORATE"))
    open_counts = repair_services.open_count_by_customer([c.id for c in pagination.items])
    return render_template("customers/companies.html", pagination=pagination, filters=filters, form=form, warning=warning,
                           open_counts=open_counts), status


@bp.post("/companies/<int:customer_id>/return-rules")
@require_permission("customers", "edit")
def return_rules(customer_id: int):
    """ส่งคืนแบบทยอย / ต้องครบล็อต + จำนวนวันประกัน ของบริษัท"""
    customer = _get_or_404(customer_id)
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    else:
        try:
            services.set_return_rules(customer_id, request.form.get("full_lot") == "1",
                                      request.form.get("warranty_days", type=int), current_user.id,
                                      request.form.get("screen_warranty_days", type=int))
            flash(f"บันทึกการส่งคืนและประกันของ {customer.full_name} แล้ว", "success")
        except ServiceError as e:
            flash(e.message, "danger")
    return redirect(url_for("customers.companies"))
