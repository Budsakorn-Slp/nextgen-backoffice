from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm

from app.core.exceptions import NotFound, ServiceError
from app.core.forms import apply_service_error
from app.core.pagination import paginate
from app.core.rbac import can, require_permission
from app.core.timeutil import to_local, utcnow
from app.core.warnings import NeedsConfirmation, parse_ack
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.customers import services as customer_services
from app.modules.devices import services as device_services
from app.modules.master_data import services as master
from app.modules.repairs import services
from app.modules.repairs.filters import RepairFilter, base_stmt
from app.modules.repairs.forms import RepairForm
from app.modules.settings import services as settings_services
from app.modules.repairs.services import ACCESSORY_CHOICES, ItemData, RepairData
from app.services.storage import get_storage
from sqlalchemy import or_, select

bp = Blueprint("repairs", __name__, template_folder="templates")
LOCAL_INPUT_FMT = "%Y-%m-%dT%H:%M"
SORT_LABELS = {"received_desc": "รับล่าสุดก่อน", "received_asc": "รับเก่าสุดก่อน",
               "status_changed": "สถานะไม่ขยับนานสุด", "code_desc": "เลขที่งาน"}


def _get_or_404(repair_id: int):
    repair = services.get(repair_id)
    if repair is None:
        abort(404)
    return repair


def _version() -> int:
    try:
        return int(request.form.get("version", ""))
    except ValueError:
        abort(400)


def _parse_local(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        local = datetime.strptime(text.strip(), LOCAL_INPUT_FMT)
    except ValueError as e:
        raise ServiceError("รูปแบบวันเวลาไม่ถูกต้อง", field="received_at") from e
    tz = ZoneInfo(current_app.config["APP_TIMEZONE"])
    return local.replace(tzinfo=tz).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


def _accessories() -> str | None:
    picked = [a for a in request.form.getlist("accessories") if a in ACCESSORY_CHOICES]
    other = (request.form.get("accessories_other") or "").strip()
    if other:
        picked.append(other)
    return ", ".join(picked) or None


def _items() -> list[ItemData]:
    faults = request.form.getlist("item_fault")
    descs = request.form.getlist("item_desc")
    prices = request.form.getlist("item_price")
    items = []
    for i in range(min(max(len(faults), len(descs), len(prices)), services.MAX_ITEMS + 1)):
        fault = faults[i] if i < len(faults) else ""
        items.append(ItemData(description=descs[i] if i < len(descs) else "",
                              fault_type_id=int(fault) if fault.isdigit() else None,
                              price=prices[i] if i < len(prices) else ""))
    return items


def _data(form: RepairForm) -> RepairData:
    return RepairData(
        problem_description=form.problem_description.data or "",
        received_at=_parse_local(form.received_at.data),
        accessories=_accessories(),
        condition_note=form.condition_note.data,
        repair_shop_id=form.repair_shop_id.data,
        technician_id=form.technician_id.data,
        estimated_price=form.estimated_price.data,
        items=_items(),
    )


def _form_context(device, repair=None) -> dict:
    shops = master.named_list("shop", active_only=True)
    if repair and repair.repair_shop and repair.repair_shop not in shops:
        shops.append(repair.repair_shop)
    techs = services.technicians()
    if repair and repair.technician and repair.technician not in techs:
        techs.append(repair.technician)
    faults = master.named_list("fault", active_only=True)
    return {"shops": shops, "techs": techs, "faults": faults, "accessory_choices": ACCESSORY_CHOICES,
            "price_map": master.price_map(device.model_id if device else None)}


def _form_items(repair) -> list[dict]:
    """แถวรายการซ่อมที่จะแสดง (จากข้อมูลที่ส่งมา หรือจากงานเดิม)"""
    if request.method == "POST":
        return [{"fault_type_id": i.fault_type_id, "description": i.description, "price": i.price or ""}
                for i in _items()]
    if repair:
        return [{"fault_type_id": i.fault_type_id, "description": i.description,
                 "price": "" if i.price is None else str(i.price)} for i in repair.items]
    return []


def _selected_accessories(repair) -> tuple[list[str], str]:
    if request.method == "POST":
        return request.form.getlist("accessories"), request.form.get("accessories_other", "")
    parts = [p.strip() for p in (repair.accessories or "").split(",")] if repair else []
    return [p for p in parts if p in ACCESSORY_CHOICES], ", ".join(p for p in parts if p and p not in ACCESSORY_CHOICES)


# ---------------------------------------------------------------- list
@bp.get("/repairs")
@require_permission("repairs", "view")
def index():
    f = RepairFilter.from_args(request.args)
    stale_days = settings_services.get("repair.stale_days")
    pagination = paginate(f.order(f.apply(base_stmt(), current_user.id, stale_days)))
    brands = master.brands()
    return render_template("repairs/index.html", pagination=pagination, f=f, statuses=master.statuses(),
                           shops=master.named_list("shop"), techs=services.technicians(), brands=brands,
                           models=master.models(), stale_days=stale_days, sorts=SORT_LABELS)


# ---------------------------------------------------------------- intake
@bp.route("/repairs/new", methods=["GET", "POST"])
@require_permission("repairs", "create")
def create():
    customer_id = request.values.get("customer_id", type=int)
    customer = customer_services.get(customer_id) if customer_id else None
    if customer is None:
        # ขั้นที่ 1: ค้นหาลูกค้า
        q = request.args.get("q", "").strip()
        results = []
        if q:
            results = db.session.execute(customer_services.search_stmt(q, "active").limit(20)).scalars().all()
        return render_template("repairs/pick_customer.html", q=q, results=results)

    devices = [d for d in device_services.for_customer(customer.id) if d.is_active]
    device_id = request.values.get("device_id", type=int)
    device = next((d for d in devices if d.id == device_id), None)
    if device is None and len(devices) == 1 and request.method == "GET" and not device_id:
        device = devices[0]

    form = RepairForm()
    if request.method == "GET":
        form.received_at.data = to_local(utcnow()).strftime(LOCAL_INPUT_FMT)
    warning = None
    status = 200
    if request.method == "POST":
        if device is None:
            flash("กรุณาเลือกเครื่องที่รับซ่อม", "danger")
            status = 400
        elif form.validate_on_submit():
            try:
                repair = services.create_repair(customer.id, device.id, _data(form), current_user.id,
                                                parse_ack(request.form.getlist("ack")))
                flash(f"รับเครื่องแล้ว เลขที่งาน {repair.repair_code}", "success")
                return redirect(url_for("repairs.detail", repair_id=repair.id))
            except NeedsConfirmation as e:
                warning, status = e, 409
            except ServiceError as e:
                apply_service_error(form, e)
                status = 400
        else:
            status = 400
    accessories, accessories_other = _selected_accessories(None)
    if request.method == "GET":
        form.accessories_other.data = accessories_other
    return render_template("repairs/form.html", form=form, customer=customer, devices=devices, device=device,
                           repair=None, warning=warning, items=_form_items(None), accessories=accessories,
                           **_form_context(device)), status


# ---------------------------------------------------------------- detail / edit
@bp.get("/repairs/<int:repair_id>")
@require_permission("repairs", "view")
def detail(repair_id: int):
    repair = _get_or_404(repair_id)
    audit_rows = db.session.execute(
        select(AuditLog).where(
            or_(AuditLog.entity_type == "repair", AuditLog.entity_type == "repair_attachment"),
            AuditLog.entity_id == str(repair.id),
        ).order_by(AuditLog.id.desc()).limit(30)
    ).scalars().all()
    statuses = [s for s in master.statuses(active_only=True) if s.id != repair.status_id]
    return render_template(
        "repairs/detail.html", repair=repair, history=audit_rows, status_history=services.status_history(repair.id),
        notes=services.notes(repair.id), attachments=services.attachments(repair.id), statuses=statuses,
        items_total=services.total_items(repair.items), form=FlaskForm(),
        can_approve=can("repairs", "approve"), max_mb=current_app.config["UPLOAD_MAX_BYTES"] // (1024 * 1024),
    )


@bp.route("/repairs/<int:repair_id>/edit", methods=["GET", "POST"])
@require_permission("repairs", "edit")
def edit(repair_id: int):
    repair = _get_or_404(repair_id)
    if repair.is_closed and not can("repairs", "approve"):
        flash("งานที่ปิดแล้ว แก้ไขได้เฉพาะผู้มีสิทธิ์อนุมัติ", "warning")
        return redirect(url_for("repairs.detail", repair_id=repair.id))
    form = RepairForm(obj=repair)
    if request.method == "GET":
        form.received_at.data = to_local(repair.received_at).strftime(LOCAL_INPUT_FMT)
        form.estimated_price.data = "" if repair.estimated_price is None else str(repair.estimated_price)
        form.version.data = repair.version
    status = 200
    if request.method == "POST":
        if form.validate_on_submit():
            try:
                services.update_repair(repair.id, _data(form), _version(), current_user.id, can("repairs", "approve"))
                flash("บันทึกงานซ่อมแล้ว", "success")
                return redirect(url_for("repairs.detail", repair_id=repair.id))
            except ServiceError as e:
                apply_service_error(form, e)
                status = 400
        else:
            status = 400
    accessories, other = _selected_accessories(repair)
    if request.method == "GET":
        form.accessories_other.data = other
    return render_template("repairs/form.html", form=form, customer=repair.customer, devices=[repair.device],
                           device=repair.device, repair=repair, warning=None, items=_form_items(repair),
                           accessories=accessories, **_form_context(repair.device, repair)), status


def _action(repair_id: int, fn, success: str):
    _get_or_404(repair_id)
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    else:
        try:
            fn()
            flash(success, "success")
        except ServiceError as e:
            flash(e.message, "danger")
    return redirect(url_for("repairs.detail", repair_id=repair_id))


@bp.post("/repairs/<int:repair_id>/status")
@require_permission("repairs", "edit")
def change_status(repair_id: int):
    return _action(repair_id, lambda: services.change_status(
        repair_id, request.form.get("status_id", 0, type=int), request.form.get("note"), _version(),
        current_user.id, can("repairs", "approve")), "เปลี่ยนสถานะแล้ว")


@bp.post("/repairs/<int:repair_id>/price")
@require_permission("repairs", "approve")
def set_price(repair_id: int):
    return _action(repair_id, lambda: services.set_actual_price(
        repair_id, request.form.get("actual_price"), _version(), current_user.id, True), "บันทึกราคาซ่อมจริงแล้ว")


@bp.post("/repairs/<int:repair_id>/notes")
@require_permission("repairs", "edit")
def add_note(repair_id: int):
    return _action(repair_id, lambda: services.add_note(repair_id, request.form.get("body", ""), current_user.id),
                   "เพิ่มหมายเหตุแล้ว")


@bp.post("/repairs/<int:repair_id>/attachments")
@require_permission("repairs", "edit")
def upload(repair_id: int):
    files = [(f.filename, f.read()) for f in request.files.getlist("files") if f and f.filename]
    return _action(repair_id, lambda: services.add_attachments(repair_id, files, current_user.id), "อัปโหลดรูปแล้ว")


@bp.post("/repairs/<int:repair_id>/attachments/<int:attachment_id>/delete")
@require_permission("repairs", "delete")
def delete_attachment(repair_id: int, attachment_id: int):
    return _action(repair_id, lambda: services.delete_attachment(repair_id, attachment_id, current_user.id),
                   "ลบรูปแล้ว")


@bp.get("/repairs/<int:repair_id>/attachments/<int:attachment_id>")
@require_permission("repairs", "view")
def attachment(repair_id: int, attachment_id: int):
    """ส่งรูปให้เฉพาะผู้มีสิทธิ์ — R2: redirect ไป presigned URL อายุสั้น, local: ส่งไฟล์ตรง"""
    try:
        att = services.attachment_for(repair_id, attachment_id)
    except NotFound:
        abort(404)
    key = att.thumb_key if request.args.get("thumb") and att.thumb_key else att.storage_key
    storage = get_storage()
    if hasattr(storage, "presigned_url"):
        resp = redirect(storage.presigned_url(key))
    else:
        resp = current_app.response_class(storage.open(key), mimetype=att.content_type)
    resp.headers["Cache-Control"] = "private, max-age=300"
    return resp
