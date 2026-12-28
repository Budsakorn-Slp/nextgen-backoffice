from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import (Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template, request,
                   send_file, session, url_for)
from flask_login import current_user
from flask_wtf import FlaskForm

from app.core.exceptions import DuplicateError, NotFound, ServiceError, ValidationError
from app.core.i18n import translate
from app.core.forms import apply_service_error
from app.core.pagination import paginate, paginate_list
from app.core.rbac import can, require_permission
from app.core.security import link_args, safe_next, to_id
from app.core.timeutil import to_local, utcnow
from app.core.warnings import NeedsConfirmation, parse_ack
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.customers import services as customer_services
from app.modules.devices import services as device_services
from app.modules.devices.services import CAPACITIES, DeviceData
from app.modules.master_data.models import DeviceModel, RepairStatus
from app.modules.master_data import services as master
from app.modules.repairs import case_report, extra_items, lot_move, services
from app.modules.repairs.filters import TAB_LABELS, TABS, RepairFilter, apply_tab, base_stmt, list_options, local_today, parse_picks, PICKS_MAX
from app.modules.repairs import (claims, export, gsheet, handover_pdf, import_files, import_lots, intake, intake_pdf, intake_report,
                                 log_retention, lots, pdf_import, sheet_import, stock)
from app.modules.repairs import summary as repair_summary
from app.modules.repairs.models import LOT_ORDER, ImportBatch, Repair
from app.extensions import limiter
from app.services import ocr
from app.core import audit, xlsx
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.timeutil import format_thai_date
from app.modules.repairs.forms import RepairForm
from app.modules.settings import services as settings_services
from app.modules.repairs.services import ACCESSORY_CHOICES, ItemData, RepairData
from app.services.storage import get_storage
from sqlalchemy import func, or_, select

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
    if isinstance(text, datetime):  # ไม่ได้ส่งช่องนี้มา → ค่าเดิมจากงาน (UTC อยู่แล้ว)
        return text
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
                              fault_type_id=to_id(fault),
                              price=prices[i] if i < len(prices) else ""))
    return items


def _data(form: RepairForm, repair=None) -> RepairData:
    return RepairData(
        problem_description=form.problem_description.data or "",
        received_at=_parse_local(form.received_at.data),
        accessories=_accessories(),
        condition_note=form.condition_note.data,
        # ร้านซ่อม / ช่าง ไม่มีในหน้าแก้ไขแล้ว → คงค่าเดิมของงาน
        repair_shop_id=form.repair_shop_id.data if "repair_shop_id" in request.form else (
            repair.repair_shop_id if repair else None),
        technician_id=form.technician_id.data if "technician_id" in request.form else (
            repair.technician_id if repair else None),
        qc_id=form.qc_id.data,
        estimated_price=form.estimated_price.data if _sees_price() else None,
        items=_merged_items(repair),
        battery_health=form.battery_health.data,
        conditions=request.form.getlist("conditions"),
        parts_origin=request.form.get("parts_origin") if "parts_origin" in request.form else (
            repair.parts_origin if repair else None),
        due_date=_due_date(repair),
    )


def _data_priced(form: RepairForm, repair=None) -> RepairData:
    data = _data(form, repair)
    if not _sees_price():
        data.estimated_price = _auto_estimate(data.items, repair.estimated_price if repair else None)
    return data


def _due_date(repair=None):
    """ช่องกำหนดส่ง (YYYY-MM-DD) — ไม่ได้ส่งมา = คงค่าเดิม, ว่าง = ไม่กำหนด"""
    if "due_date" not in request.form:
        return repair.due_date if repair else None
    text = (request.form.get("due_date") or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise ServiceError("รูปแบบวันที่ไม่ถูกต้อง", field="due_date") from None


def _merged_items(repair=None) -> list[ItemData]:
    """อาการที่ติ๊ก (ราคาตามใบราคา หรือราคาเดิมของงานถ้าเคยติ๊กไว้) + รายการเพิ่มเติมที่พิมพ์เอง"""
    ticked = list(dict.fromkeys(_ids("fault_ids")))
    kept = {i.fault_type_id: i for i in (repair.items if repair else []) if i.fault_type_id}
    fresh = {i.fault_type_id: i for i in intake.build_items(
        repair.device.model_id if repair and repair.device else None, [f for f in ticked if f not in kept],
        repair.customer_id if repair else None)}
    items = []
    for fid in ticked:
        if fid in kept:
            old = kept[fid]
            items.append(ItemData(description=old.description, fault_type_id=fid,
                                  price="" if old.price is None else str(old.price)))
        elif fid in fresh:
            items.append(fresh[fid])
    extra = [i for i in _items() if i.fault_type_id not in ticked]
    if not _sees_price():
        # คนไม่มีสิทธิ์ดูราคา: ราคาที่ส่งมาไม่นับ — รายการเดิม (ชื่อเดียวกัน) คงราคาเดิม รายการใหม่ไม่มีราคา
        old_prices: dict[tuple, list] = {}
        for i in (repair.items if repair else []):
            old_prices.setdefault((i.fault_type_id, (i.description or "").strip()), []).append(i.price)
        for i in extra:
            saved = old_prices.get((i.fault_type_id, (i.description or "").strip()))
            price = saved.pop(0) if saved else None
            i.price = "" if price is None else str(price)
    return items + extra


def _sees_price() -> bool:
    return can("repairs", "view_price")


def _auto_estimate(items: list[ItemData], current) -> str:
    """ผู้ที่ไม่เห็นราคา: ราคาประเมิน = รวมราคาของรายการ (ถ้าไม่มีราคาเลย คงค่าเดิม)"""
    priced = [master.parse_price(i.price) for i in items if str(i.price or "").strip()]
    if priced:
        return str(sum(p or 0 for p in priced))
    return "" if current is None else str(current)


def _price_customer(repair, device) -> int | None:
    """ใบราคาของบริษัทไหน: บริษัทของงาน (หรือเจ้าของเครื่อง ถ้ายังไม่มีงาน)"""
    if repair is not None:
        return repair.customer_id
    return device.customer_id if device is not None else None


def _symptom_state(repair, device, faults) -> dict:
    """ช่องติ๊กอาการ: อาการที่ติ๊ก, ราคาที่แสดงบนแต่ละช่อง, แถวรายการเพิ่มเติม"""
    prices = master.price_map(device.model_id if device else None, _price_customer(repair, device))
    active = {f.id for f in faults}
    existing = [i for i in (repair.items if repair else [])]
    for i in existing:
        if i.fault_type_id in active and i.price is not None:
            prices[i.fault_type_id] = str(i.price)  # ราคาที่บันทึกไว้ในงาน (snapshot)
    if request.method == "POST":
        ticked = _ids("fault_ids")
        rows = [r for r in _form_items(repair) if r["fault_type_id"] not in ticked]
    else:
        ticked = [i.fault_type_id for i in existing if i.fault_type_id in active]
        rows = [r for r in _form_items(repair) if r["fault_type_id"] not in ticked]
    return {"ticked_faults": ticked, "tick_prices": prices, "items": rows, "extra_names": extra_items.suggestions()}


def _techs(repair=None) -> list:
    """ช่างที่เลือกได้ (รายชื่อคนปิดงาน) + ช่างเดิมของงาน แม้ถูกปิดใช้งานแล้ว"""
    techs = services.technicians()
    if repair and repair.technician and repair.technician not in techs:
        techs.append(repair.technician)
    return techs


def _form_context(device, repair=None) -> dict:
    shops = master.named_list("shop", active_only=True)
    if repair and repair.repair_shop and repair.repair_shop not in shops:
        shops.append(repair.repair_shop)
    techs = _techs(repair)
    faults = master.named_list("fault", active_only=True)
    qcs = master.named_list("qc", active_only=True)
    if repair and repair.qc and repair.qc not in qcs:
        qcs.append(repair.qc)
    conditions = [c.name for c in master.named_list("condition", active_only=True)]
    for c in (repair.conditions or []) if repair else []:
        if c not in conditions:
            conditions.append(c)
    picked = request.form.getlist("conditions") if request.method == "POST" else (repair.conditions or [] if repair else [])
    return {"shops": shops, "techs": techs, "faults": faults, "accessory_choices": ACCESSORY_CHOICES,
            "qcs": qcs, "condition_names": conditions, "picked_conditions": picked,
            "price_map": master.price_map(device.model_id if device else None, _price_customer(repair, device))}


def _detail_symptoms(repair) -> dict:
    """ช่องติ๊กอาการในหน้ารายละเอียด (เหมือนหน้าแก้ไข)"""
    faults = master.named_list("fault", active_only=True)
    for i in repair.items:
        if i.fault_type and i.fault_type not in faults:
            faults.append(i.fault_type)
    return {"faults": faults, "device": repair.device, **_symptom_state(repair, repair.device, faults)}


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
    if f.q and re.fullmatch(r"\d{8}-\d+-\d{3}(-\d+)?", f.q.strip()):
        with transaction():  # ค้นด้วยรหัสล็อต/เคส → ตัดล็อตที่พ้นวันแล้วก่อน (ล็อตที่ยังไม่ตัดยังไม่มีรหัส)
            lots.close_due()
    stale_days = settings_services.get("repair.stale_days")
    pagination = paginate(f.order(f.apply(base_stmt(), current_user.id, stale_days)).options(*list_options()))
    brands = master.brands()
    counts, open_total = services.status_counts()
    batch = import_lots.get(f.batch_id)
    open_matching = db.session.execute(select(func.count()).select_from(
        f.apply(base_stmt(), current_user.id, stale_days).where(Repair.closed_at.is_(None), Repair.is_active.is_(True))
        .with_only_columns(Repair.id).distinct().subquery())).scalar() \
        if can("repairs", "edit") or can("repairs", "delete") else 0
    statuses = master.statuses()
    away = next((s.id for s in statuses if s.code == stock.PARTNER), None)
    if f.partner and not f.status_id:  # ลิงก์จากหน้าสต็อก → เปิดแท็บส่งต่อร้านอื่น
        f.status_id = away
    forwarded = bool(f.status_id) and f.status_id == away
    return render_template("repairs/index.html", pagination=pagination, f=f, statuses=statuses,
                           forwarded=forwarded, partner_stock=stock.partner_totals(f.customer_id) if forwarded else [],
                           partners=stock.partner_names() if can("repairs", "edit") else [],
                           open_matching=open_matching, form=FlaskForm(),
                           lots=import_lots.choices(f.batch_id), batch=batch,
                           lot_waiting=lot_move.waiting(batch) if can("repairs", "edit") else [],
                           companies=customer_services.companies(f.customer_id),
                           lot_progress=import_lots.progress(batch.id) if batch else None,
                           shops=master.named_list("shop"), techs=services.technicians(), brands=brands,
                           models=master.models(), stale_days=stale_days, sorts=SORT_LABELS,
                           closer_people=master.named_list("closer", active_only=True), faults=master.named_list("fault", active_only=True),
                           qcs=master.named_list("qc"), status_counts=counts, open_total=open_total)


@bp.get("/repairs/extra-items")
@require_permission("repairs", "view")
def extra_items_page():
    """รายการเพิ่มเติม (นอกใบราคา) ของทุกงาน · ?name= ดูทีละเครื่องของรายการนั้น"""
    by = "closed" if request.args.get("by") == "closed" else "received"
    keys = ("closed_from", "closed_to") if by == "closed" else ("date_from", "date_to")
    given = {k: request.args.get(k) for k in ("customer_id", "batch_id")}
    given |= {"state": "closed" if by == "closed" else "all", keys[0]: request.args.get("from"), keys[1]: request.args.get("to")}
    f = RepairFilter.from_args(given)
    start, end = getattr(f, keys[0]), getattr(f, keys[1])
    args = {"customer_id": f.customer_id, "batch_id": f.batch_id, "by": "closed" if by == "closed" else None,
            "from": start and start.isoformat(), "to": end and end.isoformat()}
    rows = extra_items.groups(f)
    wanted = extra_items.key(request.args.get("name"))
    picked = next((g for g in rows if wanted and extra_items.key(g.name) == wanted), None)
    page = paginate(extra_items.lines_stmt(f, picked.names)) if picked else paginate_list(rows)
    return render_template("repairs/extra_items.html", f=f, by=by, start=start, end=end, picked=picked, pagination=page,
                           args={k: v for k, v in args.items() if v}, jobs=extra_items.jobs_of(page.items) if picked else {},
                           times=sum(g.times for g in rows), total=sum(g.total for g in rows), job_total=extra_items.job_count(f),
                           companies=customer_services.companies(f.customer_id), lots=import_lots.choices(f.batch_id))


# ติ๊กหลายงาน: หน้าเว็บแบ่งส่งทีละ BULK_CHUNK งาน (ส่วนหัว X-Bulk: 1 → ตอบ JSON ไม่ flash)
# เลือก "ทุกงานตามตัวกรอง" → ขอรายการเลขงานก่อน (ids_only=1) แล้วค่อยแบ่งส่ง · ไม่มี JS = ส่งครั้งเดียวไม่เกิน BULK_CLOSE_MAX
BULK_CHUNK = 100
BULK_GATHER_MAX = 5000
NEW_PARTNER = "+new"  # ตัวเลือก "เพิ่มชื่อใหม่" ในช่องส่งต่อไปที่


def _bulk_json() -> bool:
    return request.headers.get("X-Bulk") == "1"


def _bulk_back() -> str:
    return safe_next(request.form.get("back")) or url_for("repairs.index", **link_args(request.args))


def _bulk_ids(limit: int) -> list[int]:
    if request.form.get("all_filtered") == "1":
        f = RepairFilter.from_args(request.args)
        stmt = (f.apply(base_stmt(), current_user.id, settings_services.get("repair.stale_days"))
                .where(Repair.closed_at.is_(None), Repair.is_active.is_(True)).with_only_columns(Repair.id).distinct()
                .order_by(Repair.id).limit(limit))
        return list(db.session.execute(stmt).scalars())
    return [i for v in request.form.getlist("repair_ids") if (i := to_id(v)) is not None]


def _bulk(run, ok_text, fail_text):
    """run(ids) → (done, problems) · ok_text(n) / fail_text(n) = ข้อความ · ตอบ JSON (แบ่งส่ง) หรือ flash แล้วกลับหน้าเดิม"""
    back = _bulk_back()
    if not FlaskForm().validate_on_submit():
        if _bulk_json():
            return jsonify(error=translate("แบบฟอร์มหมดอายุ กรุณาลองใหม่")), 400
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
        return redirect(back)
    if _bulk_json() and request.form.get("ids_only") == "1":
        return jsonify(ids=_bulk_ids(BULK_GATHER_MAX))
    ids = _bulk_ids(services.BULK_CLOSE_MAX + 1)
    if _bulk_json() and len(ids) > BULK_CHUNK:
        return jsonify(error=translate(f"ส่งได้ครั้งละไม่เกิน {BULK_CHUNK} งาน")), 400
    try:
        done, problems = run(ids)
    except ServiceError as e:
        if _bulk_json():
            return jsonify(error=translate(e.message)), 400
        flash(e.message, "danger")
        return redirect(back)
    if _bulk_json():
        return jsonify(done=len(done), problems=[translate(p) for p in problems])
    if done:
        flash(ok_text(len(done)), "success")
    if problems:
        more = f" และอีก {len(problems) - 5} งาน" if len(problems) > 5 else ""
        flash(fail_text(len(problems)) + " · ".join(translate(p) for p in problems[:5]) + translate(more), "warning")
    return redirect(back)


@bp.post("/repairs/bulk-close")
@require_permission("repairs", "edit")
def bulk_close():
    """ปิดงานที่ติ๊กในรายการ (หรือทุกงานที่ยังไม่ปิดตามตัวกรองปัจจุบัน) — กลับไปหน้ารายการเดิม"""
    return _bulk(lambda ids: services.bulk_close(
        ids, request.form.get("status_id", 0, type=int), request.form.get("note"), current_user.id,
        can("repairs", "approve"), request.form.get("closer_id", type=int), closer_required=True, fault_ids=_fault_ids()),
        lambda n: f"ปิดงานแล้ว {n} งาน", lambda n: f"ปิดไม่ได้ {n} งาน: ")


def _fault_ids() -> list[int]:
    return [i for v in request.form.getlist("fault_ids") if (i := to_id(v)) is not None]


@bp.post("/repairs/bulk-items")
@require_permission("repairs", "edit")
def bulk_items():
    """ระบุรายการซ่อมให้งานที่ติ๊กในหน้ารายได้ช่าง (งานที่ยังไม่มีรายการ จึงไม่มีราคาและค่าแรง) — กลับไปหน้าเดิม"""
    return _bulk(lambda ids: services.bulk_fill_items(ids, _fault_ids(), current_user.id),
                 lambda n: f"ระบุรายการซ่อมแล้ว {n} งาน", lambda n: f"ระบุรายการซ่อมไม่ได้ {n} งาน: ")


@bp.post("/repairs/bulk-status")
@require_permission("repairs", "edit")
def bulk_status():
    """เปลี่ยนสถานะงานที่ติ๊ก (สถานะระหว่างซ่อม) — กลับไปหน้าเดิม (รายการงานซ่อม / หน้าภาพรวมที่ส่ง back มา)"""
    target, note = request.form.get("to_status_id", 0, type=int), request.form.get("to_note", request.form.get("note"))
    if services.is_forward(target):  # ส่งต่อ: ต้องบอกว่าไปที่ไหน (เลือกจากรายชื่อ หรือพิมพ์ชื่อใหม่)
        pick, doc = request.form.get("partner_pick", ""), None
        partner = request.form.get("partner_new") if pick == NEW_PARTNER else pick

        def forward(ids):
            nonlocal doc
            done, problems, doc = services.bulk_forward(ids, partner, note, current_user.id)
            return done, problems
        return _bulk(forward, lambda n: f"ส่งต่อแล้ว {n} เครื่อง เลขใบส่ง {doc}", lambda n: f"ส่งต่อไม่ได้ {n} งาน: ")
    return _bulk(lambda ids: services.bulk_status(ids, target, note, current_user.id, can("repairs", "approve")),
                 lambda n: f"เปลี่ยนสถานะแล้ว {n} งาน", lambda n: f"เปลี่ยนสถานะไม่ได้ {n} งาน: ")


@bp.post("/repairs/bulk-receive")
@require_permission("repairs", "edit")
def bulk_receive():
    """รับเครื่องที่ติ๊กคืนจากร้านที่ส่งต่อ — กลับไปหน้ารายการเดิม"""
    return _bulk(lambda ids: services.bulk_receive(ids, current_user.id),
                 lambda n: f"รับคืนจากร้านแล้ว {n} เครื่อง", lambda n: f"รับคืนไม่ได้ {n} งาน: ")


@bp.post("/repairs/bulk-lot")
@require_permission("repairs", "edit")
def bulk_lot():
    """ย้ายงานที่คีย์ทีละเครื่องเข้าล็อต (หรือเอาออกจากล็อต) — จากรายการงานซ่อม / แถบของล็อต / ผลการนำเข้า"""
    return _bulk(lambda ids: lot_move.bulk_move(ids, request.form.get("join_batch"), current_user.id),
                 lambda n: f"ย้ายล็อตแล้ว {n} เครื่อง", lambda n: f"ย้ายล็อตไม่ได้ {n} งาน: ")


@bp.post("/repairs/<int:repair_id>/lot")
@require_permission("repairs", "edit")
def move_lot(repair_id: int):
    """ย้ายล็อตจากหน้างาน (ระบุลำดับในชีตเองได้)"""
    back = redirect(url_for("repairs.detail", repair_id=repair_id))
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
        return back
    target, seq = request.form.get("join_batch", ""), (request.form.get("seq") or "").strip()
    try:
        if target != lot_move.NO_LOT and not to_id(target):
            raise ValidationError("กรุณาเลือกล็อต")
        repair = lot_move.move(repair_id, to_id(target), current_user.id, (to_id(seq) or 0) if seq else None)
    except ServiceError as e:
        flash(e.message, "danger")
    else:
        flash(f"ย้ายไป {repair.lot_text} แล้ว" if repair.lot_text else "เอาออกจากล็อตแล้ว", "success")
    return back


@bp.post("/repairs/bulk-delete")
@require_permission("repairs", "delete")
def bulk_delete():
    """ลบ (ซ่อน) งานที่ติ๊กในรายการ หรือทุกงานที่ยังไม่ปิดตามตัวกรองปัจจุบัน — กลับไปหน้ารายการเดิม"""
    return _bulk(lambda ids: services.bulk_delete(ids, current_user.id),
                 lambda n: f"ลบงานแล้ว {n} งาน (กู้คืนไม่ได้)", lambda n: f"ลบไม่ได้ {n} งาน: ")


@bp.post("/repairs/<int:repair_id>/delete")
@require_permission("repairs", "delete")
def delete(repair_id: int):
    """ลบงาน (ไอคอนถังขยะในรายการ → ยืนยันใน modal) — ซ่อนจากทุกเมนูและผลค้นหา ข้อมูลยังเก็บไว้ กู้คืนไม่ได้"""
    back = request.form.get("next") or ""
    if not back.startswith("/repairs") or back.startswith("//"):
        back = url_for("repairs.index")
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
        return redirect(back)
    try:
        repair = services.delete_repair(repair_id, current_user.id)
    except ServiceError as e:
        flash(e.message, "danger")
        return redirect(back)
    flash(f"ลบงาน {repair.repair_code} แล้ว (กู้คืนไม่ได้)", "success")
    if back.split("?")[0].rstrip("/") == f"/repairs/{repair_id}":  # ลบจากหน้างาน → กลับไปรายการ
        back = url_for("repairs.index")
    return redirect(back)


# ---------------------------------------------------------------- export CSV / PDF
STATE_LABELS = {"open": "งานที่ยังไม่ปิด", "closed": "งานที่ปิดแล้ว", "all": "ทุกงาน"}


def _export_query():
    f = RepairFilter.from_args(request.args)
    stale_days = settings_services.get("repair.stale_days")
    stmt = f.apply(base_stmt(), current_user.id, stale_days).where(Repair.is_active.is_(True))  # ไม่ส่งออกงานที่ลบ
    tab = request.args.get("tab")
    if tab in TABS:
        stmt = apply_tab(stmt, tab)
    stmt = f.order(stmt).limit(export.MAX_EXPORT_ROWS + 1)
    return f, list(db.session.execute(stmt).unique().scalars())


def _describe(f: RepairFilter, n: int) -> str:
    tab = request.args.get("tab")
    parts = [TAB_LABELS[tab] if tab in TAB_LABELS else STATE_LABELS.get(f.state, "")]
    if f.status_id:
        s = next((s for s in master.statuses() if s.id == f.status_id), None)
        parts = [f"สถานะ {s.name}" if s else ""]
    if f.partner:
        parts.append(f"ส่งต่อไปที่ {f.partner}")
    if f.date_from or f.date_to:
        parts.append(f"รับเครื่อง {format_thai_date(f.date_from) if f.date_from else '...'} – "
                     f"{format_thai_date(f.date_to) if f.date_to else '...'}")
    if f.closed_from or f.closed_to:
        parts.append(f"ปิดงาน {format_thai_date(f.closed_from) if f.closed_from else '...'} – "
                     f"{format_thai_date(f.closed_to) if f.closed_to else '...'}")
    if f.qc_id:
        q = next((q for q in master.named_list("qc") if q.id == f.qc_id), None)
        parts.append(f"QC {q.name}" if q else "")
    if f.batch_id:
        b = import_lots.get(f.batch_id)
        parts.append(f"ล็อต {import_lots.label(b)}" if b else "")
    if f.q:
        parts.append(f"ค้นหา \"{f.q}\"")
    parts.append(f"{n:,} งาน")
    return " · ".join(p for p in parts if p)


def _download(data: bytes, mimetype: str, name: str) -> Response:
    return Response(data, mimetype=mimetype, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                                      "Cache-Control": "no-store"})


def _log_export(fmt: str, n: int, f: RepairFilter | None = None, repair: Repair | None = None) -> None:
    with transaction():
        audit.log(AuditAction.EXPORT, "repair", repair.id if repair else None, actor_id=current_user.id,
                  only_changes=False, after={"format": fmt, "count": n, "filters": f.to_args() if f else None},
                  summary=f"Export {fmt.upper()} " + (repair.repair_code if repair else f"งานซ่อม {n} งาน"))


@bp.get("/repairs/export.<any(csv, xlsx, pdf):fmt>")
@require_permission("repairs", "export")
def export_list(fmt: str):
    f, rows = _export_query()
    if len(rows) > export.MAX_EXPORT_ROWS:
        flash(f"ข้อมูลเกิน {export.MAX_EXPORT_ROWS:,} งาน กรุณากรองให้แคบลงก่อน Export", "warning")
        return redirect(url_for("repairs.index", **f.to_args()))
    gsheet = fmt == "csv" and request.args.get("to") == "gsheet"
    stale_days = settings_services.get("repair.stale_days")
    if fmt == "csv":
        data, mime = export.to_csv(rows, stale_days, bom=not gsheet), "text/csv"
        name = export.filename("repairs-google-sheet" if gsheet else "repairs", "csv")
    elif fmt == "xlsx":
        data, mime = export.to_xlsx(rows, stale_days), xlsx.MIME
        name = export.filename("repairs", "xlsx")
    else:
        data, mime = export.list_pdf(rows, _describe(f, len(rows)), stale_days), "application/pdf"
        name = export.filename("repairs", "pdf")
    # บันทึก log หลังสร้างไฟล์: commit ทำให้งานที่โหลดไว้หมดอายุ ถ้าสร้างทีหลังจะโหลดใหม่ทีละงาน (2,000 งาน = 4,000 query)
    _log_export("google-sheet" if gsheet else fmt, len(rows), f)
    return _download(data, mime, name)


# ---------------------------------------------------------------- เลือกรายเครื่องเอง (ใช้ร่วมกันทั้ง 3 เอกสารในเมนู Export)
PICKER_ROWS = 30


@bp.get("/repairs/device-picker")
@require_permission("repairs", "view")
def device_picker():
    """เนื้อหาในหน้าต่างเลือกเครื่อง: ค้นหา / กรอง แล้วติ๊ก (device_picker.js จำที่ติ๊กไว้ข้ามการค้นหา) · only=1 → เฉพาะที่เลือกแล้ว"""
    picks = parse_picks(request.args.get("picks")) if request.args.get("only") == "1" else None
    f = RepairFilter.from_args(request.args, default_state="all")
    if picks is not None:
        stmt = base_stmt().where(Repair.is_active.is_(True), Repair.id.in_(picks or (0,))).order_by(*LOT_ORDER)
    else:
        f.state = "all"
        stmt = f.apply(base_stmt(), None, 0).order_by(*(LOT_ORDER if f.batch_id else (Repair.received_at.desc(), Repair.id.desc())))
    return render_template("repairs/_device_picker_list.html", f=f, only=picks is not None,
                           pagination=paginate(stmt.options(*list_options()), per_page=PICKER_ROWS), lots=import_lots.choices(f.batch_id),
                           companies=customer_services.companies(f.customer_id), statuses=master.statuses())


# ---------------------------------------------------------------- ใบสรุปรายการซ่อม (เมนู Export)
def _summary():
    """ข้อมูลชุดเดียวกันสำหรับหน้าตัวอย่าง / PDF / CSV / Google Sheet"""
    from decimal import Decimal
    statuses = repair_summary.statuses()
    opts = repair_summary.SummaryOptions.from_args(request.args, statuses)
    s = repair_summary.build(opts, Decimal(str(settings_services.get("tax.vat_rate") or "7")))
    from app.modules.settings import companies as issuers
    issuer = request.args.get("issuer", "")
    company = issuers.for_document(to_id(issuer))  # หัวบิล: บริษัทที่เลือก / ค่าเริ่มต้น
    return s, statuses, company, repair_summary.status_label(s, statuses)


def _doc_slug(s) -> str:
    """ชื่อไฟล์: ใช้เฉพาะตัวอักษรอังกฤษ/ตัวเลขจากเลขที่เอกสาร (กันอักขระแปลกใน header)"""
    import re
    return "repair-summary-" + (re.sub(r"[^A-Za-z0-9_-]", "", s.options.doc_no)[:30] or "doc")


def _log_summary(fmt: str, s) -> None:
    with transaction():
        audit.log(AuditAction.EXPORT, "repair", None, actor_id=current_user.id, only_changes=False,
                  after={"format": f"summary-{fmt}", "count": len(s.rows), "doc_no": s.options.doc_no,
                         "repair_codes": [row.repair.repair_code for row in s.rows]},  # อ้างอิงว่าใบนี้มีงานไหน
                  summary=f"Export ใบสรุปรายการซ่อม {s.options.doc_no} ({fmt}) {len(s.rows)} งาน")


def _summary_context() -> dict:
    s, statuses, company, status_text = _summary()
    cols, rows = repair_summary.table(s)
    return dict(
        s=s, o=s.options, company=company, columns=repair_summary.COLUMNS,
        table_cols=cols, table_rows=rows, totals=repair_summary.totals(s), status_text=status_text,
        period_label=repair_summary.period_label(s), customer_lines=repair_summary.customer_lines(s.customer),
        vat_modes=repair_summary.VAT_MODES, statuses=list(statuses.values()), date_bases=repair_summary.DATE_BASES,
        baht_text=repair_summary.baht_text, query=link_args(request.args.to_dict(flat=False), "fmt", "to"), max_rows=repair_summary.MAX_ROWS, picks_max=PICKS_MAX,
        today=local_today(), doc_types=repair_summary.DOC_TYPES, photo_modes=repair_summary.PHOTO_MODES,
        photos=repair_summary.photos(s), couriers=repair_summary.COURIERS, case_fields=case_report.FIELDS,
        detail_rows_all=repair_summary.DETAIL_ROWS, detail_modes=repair_summary.DETAIL_MODES, details=repair_summary.details(s), detail_filled=case_report.edited, photos_auto=case_report.PHOTOS_AUTO,
        handover_columns=repair_summary.HANDOVER_COLUMNS, row_no=repair_summary.row_no, extra_max=repair_summary.EXTRA_MAX, extra_len=repair_summary.EXTRA_LEN)


@bp.get("/repairs/summary")
@require_permission("repairs", "export")
def summary_page():
    ctx = _summary_context()
    from app.modules.settings import companies as issuers
    return render_template("repairs/summary.html", companies=intake.companies(ctx["o"].customer_id),
                           issuers=issuers.all_companies(active_only=True),
                           qcs=master.named_list("qc"), shops=master.named_list("shop"),
                           lots=import_lots.choices(ctx["o"].batch_id), **ctx)


@bp.get("/repairs/summary/print")
@require_permission("repairs", "export")
def summary_print():
    """ดาวน์โหลด PDF: หน้าแผ่น A4 template เดียวกับตัวอย่าง แล้วเปิดหน้าต่างบันทึกเป็น PDF ของเบราว์เซอร์"""
    ctx = _summary_context()
    html = render_template("repairs/summary_print.html", **ctx)
    _log_summary("pdf", ctx["s"])  # หลังสร้างหน้า (ดู export_list)
    return html


@bp.get("/repairs/summary.xlsx")
@require_permission("repairs", "export")
def summary_xlsx():
    """Excel จัดหน้าแบบแผ่น A4 เดียวกับตัวอย่าง (หัวกระดาษ ตาราง ยอดรวม ช่องลงชื่อ ตั้งค่าพิมพ์ A4)"""
    from app.modules.repairs import summary_xlsx as xlsx
    s, _statuses, company, status_text = _summary()
    from app.modules.settings.companies import logo_bytes
    data = xlsx.build(s, company, status_text, local_today(), logo=logo_bytes(company.logo_key))
    name = export.filename(_doc_slug(s), "xlsx")
    _log_summary("xlsx", s)  # หลังสร้างไฟล์ (ดู export_list)
    return _download(data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", name)


@bp.get("/repairs/summary.csv")
@require_permission("repairs", "export")
def summary_csv():
    s, _statuses, company, status_text = _summary()
    gsheet_target = request.args.get("to") == "gsheet"
    name = export.filename(_doc_slug(s) + ("-google-sheet" if gsheet_target else ""), "csv")
    data = repair_summary.to_csv(s, company, status_text, local_today(), bom=not gsheet_target)
    _log_summary("gsheet" if gsheet_target else "csv", s)  # หลังสร้างไฟล์ (ดู export_list)
    return _download(data, "text/csv", name)


# ---------------------------------------------------------------- ใบตรวจรับเครื่อง (ที่แจ้งมา ↔ ที่ร้านตรวจ)
def _report_back(**extra):
    return redirect(url_for("repairs.intake_report_page", **intake_report.Selection.from_args(request.args).to_args(), **extra))


@bp.get("/repairs/intake-report")
@require_permission("repairs", "export")
def intake_report_page():
    """เลือกทั้งล็อต / บางเครื่อง / เครื่องเดียว → สร้างลิงก์ หรือดาวน์โหลด PDF (ไม่เกี่ยวกับสถานะงาน)"""
    sel = intake_report.Selection.from_args(request.args)
    found, truncated = intake_report.find(sel)
    customer_id = found[0].customer_id if found else None
    links = paginate(intake_report.links_stmt(customer_id), param="lp") if customer_id else None
    return render_template("repairs/intake_report.html", sel=sel, args=sel.to_args(), devices=intake_report.devices(found),
                           truncated=truncated, links=links, max_rows=intake_report.MAX_DEVICES,
                           picked=_report_ids(),  # กลับมาจากหน้าตัวอย่าง → ติ๊กเฉพาะเครื่องเดิม
                           tokens={x.id: intake_report.token(x) for x in links.items} if links else {},
                           made=request.args.get("made", type=int), lots=import_lots.choices(sel.batch_id), form=FlaskForm())


def _report_ids() -> list[int]:
    return [i for v in request.args.getlist("ids") if (i := to_id(v)) is not None]


@bp.get("/repairs/intake-report/preview")
@require_permission("repairs", "export")
def intake_report_preview():
    """หน้าตาเดียวกับที่บริษัทจะเห็น — ตรวจก่อน แล้วค่อยสร้างลิงก์ / ดาวน์โหลด PDF"""
    from app.modules.settings import companies as issuers

    try:
        repairs = intake_report.pick(_report_ids())
    except ServiceError as e:
        flash(e.message, "danger")
        return _report_back()
    page = paginate_list(repairs)
    return render_template("repairs/intake_report_preview.html", ids=[r.id for r in repairs], pagination=page,
                           first=(page.page - 1) * page.per_page + 1, devices=intake_report.devices(page.items),
                           customer=repairs[0].customer, info=intake_report.doc_info(repairs), repairs=repairs,
                           order={r.id: i for i, r in enumerate(repairs, 1)},
                           company=issuers.for_document(None), form=FlaskForm(), link_days=intake_report.LINK_DAY_CHOICES,
                           args=intake_report.Selection.from_args(request.args).to_args())


@bp.post("/repairs/intake-report/link")
@require_permission("repairs", "export")
def intake_report_link():
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
        return _report_back()
    try:
        days = request.form.get("days", type=int) or intake_report.LINK_DAYS
        link = intake_report.create_link(_ids("ids"), current_user.id, days)
    except ServiceError as e:
        flash(e.message, "danger")
        return _report_back()
    flash("สร้างลิงก์แล้ว คัดลอกด้านล่างไปส่งให้บริษัทได้เลย", "success")
    return _report_back(made=link.id, _anchor=f"link-{link.id}")


@bp.post("/repairs/intake-report/link/<int:link_id>/revoke")
@require_permission("repairs", "export")
def intake_report_revoke(link_id: int):
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
        return _report_back()
    try:
        intake_report.revoke(link_id, current_user.id)
        flash("ยกเลิกลิงก์แล้ว คนที่มีลิงก์นี้เปิดดูไม่ได้อีก", "success")
    except ServiceError as e:
        flash(e.message, "danger")
    return _report_back()


@bp.post("/repairs/intake-report.pdf")
@require_permission("repairs", "export")
def intake_report_pdf():
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
        return _report_back()
    try:
        repairs = intake_report.pick(_ids("ids"))
    except ServiceError as e:
        flash(e.message, "danger")
        return _report_back()
    data = intake_pdf.build(repairs)
    with transaction():
        audit.log(AuditAction.EXPORT, "repair", repairs[0].id if len(repairs) == 1 else None, actor_id=current_user.id,
                  only_changes=False, after={"format": "intake-report-pdf", "count": len(repairs),
                                             "repair_codes": [r.repair_code for r in repairs]},
                  summary=f"Export ใบตรวจรับเครื่อง (pdf) {len(repairs)} เครื่อง")
    return _download(data, "application/pdf", export.filename("intake-report", "pdf"))


@bp.get("/repairs/<int:repair_id>/export.pdf")
@require_permission("repairs", "export")
def export_job(repair_id: int):
    repair = _get_or_404(repair_id)
    data, name = export.job_pdf(repair), f"{repair.repair_code}.pdf"
    _log_export("pdf", 1, repair=repair)
    return _download(data, "application/pdf", name)


# ---------------------------------------------------------------- ใบปะหน้ากล่อง (สติกเกอร์ 100 × 75 มม.)
@bp.get("/repairs/box-labels")
@require_permission("repairs", "view")
def box_labels():
    """เมนู Export › ใบปะหน้ากล่อง: เลือกล็อต (ทุกเครื่องในล็อต) / ค้นหา / ยิงบาร์โค้ดเลขที่งาน → ติ๊กหลายเครื่องพิมพ์พร้อมกัน
    ไม่เลือกอะไร = เครื่องที่รับล่าสุด"""
    from app.modules.repairs import box_label
    from app.modules.repairs.filters import RepairFilter, base_stmt
    q = (request.args.get("q") or "").strip()[:100]
    picks = parse_picks(request.args.get("picks"), box_label.MAX_BATCH)
    batch = None if picks else import_lots.get(request.args.get("batch_id", type=int))
    if picks:
        q = ""
    if q and not batch:
        exact = db.session.execute(select(Repair.id).where(Repair.repair_code == q.upper(),
                                                           Repair.is_active.is_(True))).scalar()
        if exact:  # ตรงเลขที่งานพอดี (ยิงสแกนเนอร์) → ไปหน้าใบปะหน้าเลย
            return redirect(url_for("repairs.box_label_page", repair_id=exact))
    stmt = RepairFilter(q=q, state="all", batch_id=batch.id if batch else None).apply(base_stmt(), None, 0) \
        .where(Repair.is_active.is_(True))
    if picks:
        stmt = stmt.where(Repair.id.in_(picks))
    if batch or picks:  # ทั้งล็อต / เลือกเอง เรียงตามล็อตและลำดับในชีต
        limit, order = box_label.MAX_BATCH, LOT_ORDER
    else:
        limit, order = BOX_LABEL_ROWS, (Repair.received_at.desc(), Repair.id.desc())
    rows = list(db.session.execute(stmt.order_by(*order).limit(limit + 1)).unique().scalars())
    return render_template("repairs/box_labels.html", q=q, rows=rows[:limit], truncated=len(rows) > limit,
                           max_rows=limit, batch=batch, picks=picks, picks_max=box_label.MAX_BATCH, lots=import_lots.choices(batch.id if batch else None),
                           lot_label=import_lots.label(batch) if batch else "")


def _box_label_jobs() -> list[Repair]:
    """งานที่ติ๊กมา (?ids=) ตามลำดับที่ส่งมา ไม่ซ้ำ เฉพาะงานที่ยังไม่ลบ"""
    from app.modules.repairs import box_label
    ids = list(dict.fromkeys(_report_ids()))[:box_label.MAX_BATCH]
    found = {r.id: r for r in db.session.execute(select(Repair).where(Repair.id.in_(ids), Repair.is_active.is_(True)))
             .unique().scalars()} if ids else {}
    return [found[i] for i in ids if i in found]


@bp.get("/repairs/box-labels/batch")
@require_permission("repairs", "view")
def box_labels_batch():
    """หลายเครื่อง: เลือกข้อมูลที่จะพิมพ์ (ใช้ร่วมกันทุกดวง) → ตัวอย่างทุกดวง → ยืนยันพิมพ์"""
    from app.modules.repairs import box_label
    jobs = _box_label_jobs()
    if not jobs:
        flash("กรุณาติ๊กเลือกเครื่องอย่างน้อย 1 เครื่อง", "warning")
        return redirect(url_for("repairs.box_labels", batch_id=request.args.get("batch_id") or None,
                                q=request.args.get("q") or None))
    labels = [box_label.build(r, request.args, editable=False) for r in jobs]
    return render_template("repairs/box_labels_batch.html", jobs=jobs, labels=labels, fields=box_label.FIELDS,
                           opts=labels[0], back=_box_label_back())


def _box_label_back() -> str:
    """ลิงก์กลับไปหน้าเลือกเครื่อง (ล็อต / คำค้นเดิม) — รับเฉพาะ path ภายในหน้าใบปะหน้า"""
    back = request.args.get("back") or ""
    ok = back.startswith("/repairs/box-labels") and not back.startswith("/repairs/box-labels/") and "\\" not in back
    return back if ok else url_for("repairs.box_labels")


@bp.get("/repairs/box-labels/print")
@require_permission("repairs", "view")
def box_labels_print():
    """หน้าพิมพ์หลายดวง: ดวงละหน้ากระดาษ"""
    from app.modules.repairs import box_label
    jobs = _box_label_jobs()
    if not jobs:
        abort(404)
    labels = [box_label.build(r, request.args, editable=False) for r in jobs]
    html = render_template("repairs/box_label_print.html", labels=labels)
    with transaction():
        audit.log(AuditAction.EXPORT, "repair", None, actor_id=current_user.id, only_changes=False,
                  after={"format": "box-label", "count": len(jobs), "fields": list(labels[0].fields),
                         "repair_codes": [r.repair_code for r in jobs]},
                  summary=f"พิมพ์ใบปะหน้ากล่อง {len(jobs)} เครื่อง")
    return html


BOX_LABEL_ROWS = 30


@bp.get("/repairs/<int:repair_id>/box-label")
@require_permission("repairs", "view")
def box_label_page(repair_id: int):
    """เลือกข้อมูล / แก้ข้อความ → ตัวอย่างขนาดจริง → ยืนยันพิมพ์"""
    from app.modules.repairs import box_label
    repair = _get_or_404(repair_id)
    label = box_label.build(repair, request.args)
    return render_template("repairs/box_label.html", repair=repair, label=label, fields=box_label.FIELDS,
                           originals=box_label.values(repair))


@bp.get("/repairs/<int:repair_id>/box-label/print")
@require_permission("repairs", "view")
def box_label_print(repair_id: int):
    """หน้าสติกเกอร์อย่างเดียว ขนาดกระดาษ 100 × 75 มม. เปิดหน้าต่างพิมพ์ให้ทันที"""
    from app.modules.repairs import box_label
    repair = _get_or_404(repair_id)
    label = box_label.build(repair, request.args)
    html = render_template("repairs/box_label_print.html", labels=[label])
    with transaction():
        audit.log(AuditAction.EXPORT, "repair", repair.id, actor_id=current_user.id, only_changes=False,
                  after={"format": "box-label", "fields": list(label.fields)},
                  summary=f"พิมพ์ใบปะหน้ากล่อง {repair.repair_code}")
    return html


# ---------------------------------------------------------------- intake (หน้าเดียว)
DEVICE_FIELDS = ("model_id", "model_text", "capacity", "model_number", "color", "imei1", "imei2", "serial_number",
                 "tag_code")


def _ids(name: str) -> list[int]:
    return [i for v in request.form.getlist(name) if (i := to_id(v)) is not None]


def _intake_values(device) -> dict:
    """ค่าที่จะแสดงในฟอร์ม: ข้อมูลที่ส่งมา (POST) หรือข้อมูลเครื่องเดิม (GET ?device_id=)"""
    if request.method == "POST":
        v = request.form.to_dict(flat=True)
        v["conditions"] = []
        v["fault_ids"] = _ids("fault_ids")  # รายการในใบราคาที่ติ๊ก → ราคาตามรุ่น
        v["accessories"] = request.form.getlist("accessories")
        return v
    v = {"customer_id": request.args.get("customer_id", ""), "qc_id": request.args.get("qc_id", ""),
         "join_batch": request.args.get("join_batch", ""), "fault_ids": [], "conditions": [], "accessories": []}  # เวลารับ = ตอนกดบันทึก
    if device is not None:
        v |= {k: getattr(device, k) or "" for k in DEVICE_FIELDS} | {"device_id": device.id,
                                                                    "brand_id": device.brand_id}
    return v


def _intake_data(v: dict, shops) -> tuple[DeviceData, RepairData]:
    model_id = to_id(v.get("model_id"))
    model = db.session.get(DeviceModel, model_id) if model_id else None
    brand_id = model.brand_id if model else (to_id(v.get("brand_id")) or 0)
    device = DeviceData(brand_id=brand_id, model_id=model_id,
                        **{k: v.get(k) for k in DEVICE_FIELDS if k != "model_id"})
    customer_id = to_id(v.get("customer_id"))
    items = intake.build_items(model_id, v["fault_ids"], customer_id)
    problem = (v.get("problem_description") or "").strip()
    told = problem  # ต้นฉบับที่บริษัทแจ้ง (ว่าง = ไม่ได้แจ้ง)
    if not problem:  # ไม่ได้พิมพ์อาการ → ใช้รายการที่ติ๊ก
        problem = ", ".join(i.description for i in items)
    estimated = (v.get("estimated_price") or "").strip() if _sees_price() else ""
    if not estimated and items:
        estimated = str(sum(master.parse_price(i.price) or 0 for i in items))
    shop_id = to_id(v.get("repair_shop_id"))
    if shop_id is None and len(shops) == 1:
        shop_id = shops[0].id
    qc_id = to_id(v.get("qc_id"))
    repair = RepairData(problem_description=problem, received_at=_parse_local(v.get("received_at")),
                        accessories=_accessories(), condition_note=v.get("condition_note"), repair_shop_id=shop_id,
                        qc_id=qc_id, estimated_price=estimated, items=items,
                        battery_health=v.get("battery_health"), conditions=v["conditions"],
                        parts_origin=v.get("parts_origin"), reported=told)
    return device, repair


# ช่องไฟล์ในหน้ารับเครื่อง → ประเภทรูป (วิดีโอบันทึกเป็น VIDEO เสมอ)
INTAKE_MEDIA = (("sticker_photos", "STICKER"), ("photos", "PHOTO"), ("videos", "PHOTO"), ("ref_photos", "REF"))


def _uploads(name: str) -> list:
    """ไฟล์ที่เลือกในช่องนี้ (FileStorage — วิดีโอไม่ต้องโหลดทั้งไฟล์เข้าหน่วยความจำ)"""
    return [f for f in request.files.getlist(name) if f and f.filename]


@bp.route("/repairs/new", methods=["GET", "POST"])
@require_permission("repairs", "create")
def create():
    device = None
    if request.method == "GET" and request.args.get("device_id", type=int):
        device = device_services.get(request.args.get("device_id", type=int))
    v = _intake_values(device)
    if device is not None and not v.get("customer_id"):
        v["customer_id"] = device.customer_id
    shops = master.named_list("shop", active_only=True)
    warning, error, status = None, None, 200

    if request.method == "POST":
        repair, warning, error, status = _save_intake(v, shops)
        if repair is not None:
            if request.form.get("then") == "next":
                return redirect(url_for("repairs.create", customer_id=repair.customer_id, qc_id=repair.qc_id or None,
                                        join_batch=repair.import_batch_id))
            return redirect(url_for("repairs.detail", repair_id=repair.id))
    return _intake_page(v, shops, device, warning, error, status)


def _save_intake(v: dict, shops, extra: tuple = (), doc: dict | None = None):
    """บันทึกฟอร์มรับเครื่อง → (งาน | None, คำเตือน, ข้อผิดพลาด, status)

    extra = [(kind, [(ชื่อ, bytes)])] รูปเพิ่มจากเอกสาร · doc = เอกสารต้นทาง (PDF) ที่จะผูกกับงาน
    """
    if not FlaskForm().validate_on_submit():
        return None, None, ServiceError("แบบฟอร์มหมดอายุ กรุณาลองใหม่"), 400
    try:
        # ไฟล์แนบตอนรับเครื่อง: ไม่บังคับ (มีรูป / วิดีโอ / อย่างใดอย่างหนึ่ง / ไม่มีเลยก็ได้) — ตรวจทั้งหมดก่อนสร้างงาน
        groups = [(kind, _uploads(name)) for name, kind in INTAKE_MEDIA] + list(extra)
        prepared = [(kind, services.prepare_media(files)) for kind, files in groups if files]
        if doc and doc.get("ref"):
            pdf_import.ensure_new(doc["ref"])
        device_data, repair_data = _intake_data(v, shops)
        device_id = to_id(v.get("device_id"))
        result = intake.run(to_id(v.get("customer_id")),
                            device_id, device_data, repair_data, current_user.id,
                            parse_ack(request.form.getlist("ack")), external_ref=(doc or {}).get("ref"), join_batch=to_id(v.get("join_batch")))
    except NeedsConfirmation as e:
        return None, e, None, 409
    except DuplicateError as e:
        if doc and doc.get("ref"):  # อีกคนบันทึกเอกสารเดียวกันไปก่อนหน้าเสี้ยววินาที → บอกเลขงานของเขา
            try:
                pdf_import.ensure_new(doc["ref"])
            except ServiceError as dup:
                e = dup
        return None, None, e, 400
    except ServiceError as e:
        return None, None, e, 400
    repair = result.repair
    problems = []
    if doc:
        try:
            pdf_import.link(repair.id, doc, current_user.id)
        except ServiceError as e:
            problems.append(f"บันทึกงานแล้ว แต่ยังไม่ได้ผูกเอกสาร PDF: {e.message}")
    for kind, items in prepared:
        try:
            services.save_media(repair.id, items, current_user.id, kind, "INTAKE")
        except ServiceError as e:
            problems.append(f"บันทึกงานแล้ว แต่รูปยังไม่ได้แนบ: {e.message} — อัปโหลดใหม่ได้ที่หน้างาน")
    flash(f"รับเครื่องแล้ว เลขที่งาน {repair.repair_code}", "success")
    for msg in problems:
        flash(msg, "warning")
    return repair, None, None, 302


def _intake_page(v: dict, shops, device=None, warning=None, error=None, status=200, **extra):
    customer_id = to_id(v.get("customer_id"))
    found = device or (device_services.get(to_id(v.get("device_id"))) if to_id(v.get("device_id")) else None)
    return render_template(
        "repairs/intake.html", v=v, lots=import_lots.choices(to_id(v.get("join_batch"))), form=FlaskForm(), warning=warning, error=error, found=found,
        companies=intake.companies(customer_id), qcs=master.named_list("qc", active_only=True), shops=shops,
        models=master.models(active_only=True), brands=master.brands(), capacities=CAPACITIES,
        faults=master.named_list("fault", active_only=True), conditions=master.named_list("condition", active_only=True),
        prices=master.price_matrix_all() if _sees_price() else {}, accessory_choices=ACCESSORY_CHOICES, colors=ocr.COLORS,
        today_jobs=intake.recent_for(customer_id) if customer_id else [], **extra,
    ), status


@bp.route("/repairs/import-pdf", methods=["GET", "POST"])
@require_permission("repairs", "create")
def import_pdf():
    """แท็บ 3: เพิ่มด้วย PDF (แบบฟอร์มส่งมอบอุปกรณ์) — อัปโหลด → ตรวจทาน / ติ๊กอาการ / แนบไฟล์ → บันทึก

    ไฟล์ PDF เก็บใน storage ตั้งแต่ตอนอ่าน (แบบฟอร์มส่งแค่ token ที่ลงลายเซ็น) แล้วผูกกับงานเป็นไฟล์แนบตอนบันทึก
    """
    shops = master.named_list("shop", active_only=True)
    if request.method == "GET":  # อัปโหลด PDF อยู่ในหน้านำเข้ารวม (ปุ่มเปิดไฟล์เดียวกับ CSV / Excel)
        return _import_page({"customer_id": request.args.get("customer_id", type=int),
                             "qc_id": request.args.get("qc_id", type=int), "default_date": None})
    if request.form.get("action") == "read":
        if not FlaskForm().validate_on_submit():
            error = ServiceError("แบบฟอร์มหมดอายุ กรุณาลองใหม่")
        else:
            try:
                doc = pdf_import.upload(request.files.get("pdf"))
            except ServiceError as e:
                error = e
            else:
                v = pdf_import.form_values(doc, shops, request.form.get("customer_id"), request.form.get("qc_id"))
                return _intake_page(v, shops, doc=doc)
        return _import_page({"customer_id": request.form.get("customer_id", type=int),
                             "qc_id": request.form.get("qc_id", type=int), "default_date": None}, error=error, status=400)
    # บันทึก: อ่าน PDF จาก storage อีกครั้ง (ไม่เชื่อข้อมูลเอกสารจากฟอร์ม)
    try:
        doc = pdf_import.load(request.form.get("doc_token", ""))
    except ServiceError as e:
        flash(e.message, "danger")
        return redirect(url_for("repairs.import_pdf"))
    v = _intake_values(None)
    extra = [("PHOTO", doc["photos"])] if request.form.get("doc_photos") and doc["photos"] else []
    repair, warning, error, status = _save_intake(v, shops, extra=tuple(extra), doc=doc)
    if repair is not None:
        if request.form.get("then") == "next":
            return redirect(url_for("repairs.import_pdf", customer_id=repair.customer_id, qc_id=repair.qc_id or None))
        return redirect(url_for("repairs.detail", repair_id=repair.id))
    return _intake_page(v, shops, None, warning, error, status, doc=doc)


@bp.get("/repairs/import-pdf/file")
@require_permission("repairs", "create")
def import_pdf_file():
    """ไฟล์ PDF ที่อ่านไว้ (ยังไม่บันทึก) สำหรับแสดงตัวอย่างในหน้า"""
    try:
        doc = pdf_import.load(request.args.get("t", ""), with_photos=False)
    except ServiceError:
        abort(404)
    resp = current_app.response_class(doc["raw"], mimetype="application/pdf")
    resp.headers["Content-Disposition"] = "inline"
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["Content-Security-Policy"] = "frame-ancestors 'self'; default-src 'none'"
    resp.headers["X-Frame-Options"] = "SAMEORIGIN"
    return resp


@bp.get("/repairs/import-pdf/photo/<int:n>")
@require_permission("repairs", "create")
def import_pdf_photo(n: int):
    """รูปประกอบในเอกสารที่อ่านไว้ (ยังไม่บันทึก)"""
    try:
        doc = pdf_import.load(request.args.get("t", ""))
        name, data = doc["photos"][n]
    except (ServiceError, IndexError):
        abort(404)
    resp = current_app.response_class(data, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "private, max-age=300"
    return resp


def _import_options() -> dict:
    f = request.form
    day = None
    try:
        day = sheet_import.parse_date(f.get("default_date", "")) if f.get("default_date") else None
    except ValueError:
        pass
    as_int = lambda k: to_id(f.get(k))  # noqa: E731
    return {"customer_id": as_int("customer_id"), "qc_id": as_int("qc_id"), "default_date": day, "mode": _import_mode()}


def _import_mode() -> str:
    """ประเภทไฟล์ที่นำเข้า: งานซ่อมใหม่ (ค่าเริ่มต้น) / เครื่องเคลม"""
    return sheet_import.CLAIM if request.values.get("mode") == sheet_import.CLAIM else sheet_import.REPAIR


def _import_lot(text: str, opts: dict) -> dict:
    """ชื่อล็อตจากหัวชีต: ชีตใหม่ (หัวชีตเปลี่ยน) → เติมชื่อล็อตและวันที่รับให้ · ชีตเดิม → ใช้ค่าที่ผู้ใช้แก้ไว้"""
    title = import_lots.sheet_title(text)
    lot = {"title": title, "ref": import_lots.clean_ref(request.form.get("lot_ref")), "date": None, "previous": []}
    if title != request.form.get("lot_title_seen", ""):
        ref, day_text = import_lots.lot_fields(text)  # แถว Lot | 6 | วันที่ | 07-12-69 (เทมเพลต)
        lot["ref"] = ref or (import_lots.clean_ref(title) if import_lots.has_title(text) else "")
        if opts["default_date"] and opts["default_date"].isoformat() == request.form.get("lot_date_seen"):
            opts["default_date"] = None  # วันที่นี้ระบบเติมจากไฟล์ก่อนหน้า ไม่ใช่ผู้ใช้เลือก → ใช้ของไฟล์ใหม่
        day = import_lots.title_date(day_text, local_today()) or import_lots.title_date(title, local_today())
        if day and opts["default_date"] is None:
            opts["default_date"] = lot["date"] = day
    return lot


def _edited_sheet(text: str) -> tuple[str, bool]:
    """ค่าที่แก้ในตารางตัวอย่าง → (ข้อความชีตใหม่, ต่างจากที่ตรวจไว้ไหม)

    ข้อมูลต้นทางเปลี่ยนหลังตรวจ (เปิดไฟล์ใหม่) → ใช้ข้อมูลใหม่ (ตารางเดิมเป็นของไฟล์เก่า)
    """
    if sheet_import.text_sig(text) != request.form.get("checked_text"):
        return text, True
    cells = sheet_import.cells_from_form(request.form)
    if sheet_import.cells_sig(cells) == request.form.get("checked_rows"):
        return text, False
    return sheet_import.rebuild(text, cells), True


@bp.route("/repairs/import", methods=["GET", "POST"])
@require_permission("repairs", "create")
def import_sheet():
    """แท็บ 2: เพิ่มหลายเครื่องจากไฟล์ / Google Sheet → ดูตัวอย่าง แก้ไข/ลบแถว → นำเข้า"""
    preview, error, status = None, None, 200
    lot = {"title": "", "ref": "", "date": None, "previous": []}
    text = request.form.get("sheet_text", "")
    opts = _import_options() if request.method == "POST" else {
        "customer_id": request.args.get("customer_id", type=int), "qc_id": None, "default_date": None,
        "mode": _import_mode()}
    sheet_url = (request.form.get("sheet_url") or "").strip()
    if request.method == "POST":
        if not FlaskForm().validate_on_submit():
            error, status = ServiceError("แบบฟอร์มหมดอายุ กรุณาลองใหม่"), 400
        elif request.form.get("action") == "fetch":  # ดึงจากลิงก์ Google Sheet → แสดงตัวอย่าง
            try:
                fetched = gsheet.fetch(sheet_url)
                sheet_import.check_format(fetched)
                text = fetched
            except ServiceError as e:
                error, status = e, 400
                if not request.form.get("source_file"):
                    text = ""  # ข้อมูลค้างเป็นของชีตก่อนหน้า ไม่ใช่ลิงก์นี้ → ไม่แสดงว่าอัปโหลดแล้ว
                elif "checked_rows" in request.form:  # มีไฟล์เปิดอยู่ → คงไฟล์และค่าที่แก้ในตารางไว้
                    try:
                        text = _edited_sheet(text)[0]
                    except ServiceError:
                        pass
        action = request.form.get("action")
        if error is None and action in ("preview", "recheck", "import"):
            try:
                sheet_import.check_format(text)
            except ServiceError as e:
                error, status, text, action = e, 400, "", None
        if error is None and action in ("recheck", "import") and "checked_rows" in request.form:
            try:
                text, changed = _edited_sheet(text)
            except ServiceError as e:
                error, status = e, 400
            else:
                if action == "import" and changed:  # แก้แล้วยังไม่ได้ตรวจ → ตรวจใหม่ให้เห็นผลก่อน ยังไม่บันทึก
                    action = "recheck"
                    flash("มีการแก้ไขข้อมูล ระบบตรวจสอบใหม่ให้แล้ว — ดูผลตรวจด้านล่าง แล้วกดนำเข้าอีกครั้ง", "warning")
        lot = _import_lot(text, opts)
        if error is None and action == "import":
            try:
                source, source_name = "PASTE", None
                if request.form.get("source_file"):  # มีชื่อไฟล์ = ข้อมูลมาจากไฟล์ (ดึงลิงก์สำเร็จจะล้างชื่อไฟล์)
                    source, source_name = "CSV", request.form.get("source_file", "")[:255]
                elif sheet_import.sheet_id(sheet_url):
                    source, source_name = "GSHEET", sheet_import.sheet_id(sheet_url)
                result = sheet_import.run(text, opts["customer_id"], opts["qc_id"], opts["default_date"],
                                          current_user.id, source=source, source_name=source_name, mode=opts["mode"])
            except ServiceError as e:
                error, status = e, 400
            else:
                import_lots.tag(result.batch_code, lot["title"], lot["ref"])
                session["import_result"] = {"created": result.created, "failed": result.failed, "claimed": result.claimed,
                                            "claim_new": result.claim_new, "batch": result.batch_code, "lot_ref": lot["ref"]}
                return redirect(url_for("repairs.import_sheet", done=1, mode=_mode_arg(opts)))
        if error is None or action in ("import", "recheck") or (action == "fetch" and text):
            preview = sheet_import.parse(text, opts["default_date"], opts["customer_id"], opts["mode"])
            unused = None if opts["default_date"] else import_lots.unused_date_notice(text, local_today())
            if unused:
                preview.notices.insert(0, unused)
            lot["previous"] = import_lots.previous(lot["ref"], sheet_import.sheet_id(sheet_url))
    # ผลนำเข้าล่าสุดเก็บไว้ใน session (ไม่ลบ) → กลับมาหน้านี้แล้วเห็นว่าเครื่องไหนยังไม่ติ๊กอาการ / ยังไม่แนบรูป
    done = session.get("import_result") if request.args.get("done") else None
    if done:
        batch = db.session.execute(select(ImportBatch).where(ImportBatch.batch_code == done.get("batch"))).scalar()
        done = {**done, "batch_id": batch.id if batch else None,
                "waiting": lot_move.waiting(batch) if can("repairs", "edit") else []}
        pages = paginate(select(Repair).where(Repair.id.in_([rid for rid, _ in done["created"]] or [0]),
                                              Repair.is_active.is_(True)).order_by(Repair.id))
        media = services.media_counts([r.id for r in pages.items])
        done = {**done, "pages": pages, "jobs": [{"repair": r, "media": media.get(r.id, 0)} for r in pages.items]}
    return _import_page(opts, text=text, preview=preview, error=error, status=status, done=done,
                        sheet_url=sheet_url, lot=lot)


def _mode_arg(opts: dict) -> str | None:
    """ใส่ ?mode=claim ในลิงก์เฉพาะตอนนำเข้าเครื่องเคลม (โหมดปกติไม่ต้องมี)"""
    return opts.get("mode") if opts.get("mode") == sheet_import.CLAIM else None


def _import_page(opts: dict, *, text: str = "", preview=None, error=None, status: int = 200, done=None,
                 sheet_url: str = "", lot: dict | None = None):
    """หน้านำเข้ารวม: ตารางหลายเครื่อง (Google Sheet / CSV / Excel) + แบบฟอร์มส่งมอบ PDF ทีละเครื่อง"""
    from_link = request.form.get("action") == "fetch" and error is None  # ดึงลิงก์ไม่สำเร็จ → ข้อมูลยังเป็นของไฟล์เดิม
    opts = {**opts, "mode": opts.get("mode") or sheet_import.REPAIR}  # หน้า PDF เรียกมาโดยไม่มีโหมด
    return render_template(
        "repairs/import_sheet.html", form=FlaskForm(), text=text, opts=opts, preview=preview, error=error,
        wrong_format=isinstance(error, sheet_import.WrongFormat), done=done, companies=intake.companies(opts["customer_id"]), qcs=master.named_list("qc", active_only=True),
        sheet_url=sheet_url,
        source_file="" if from_link else request.form.get("source_file", "")[:255],
        source_size="" if from_link else request.form.get("source_size", "")[:20],
        columns=sheet_import.columns_for(opts["mode"]), max_rows=sheet_import.MAX_ROWS, mode=opts["mode"],
        mode_arg=_mode_arg(opts),
        lot=lot or {"title": "", "ref": "", "date": None, "previous": []},
        edit_cells=sheet_import.edit_cells, text_sig=sheet_import.text_sig(text),
        model_names=[m.name for m in master.models(active_only=True)] if preview else [],
        shop_names=[s.name for s in master.named_list("shop", active_only=True)] if preview else [],
        template_rows=sheet_import.template_rows(opts["mode"]), accept=import_files.ACCEPT,
        template_lot=sheet_import.TEMPLATE_LOT,
    ), status


@bp.post("/repairs/import/file")
@require_permission("repairs", "create")
def import_file():
    """ไฟล์ตาราง (CSV / Excel) ที่เลือกในหน้านำเข้า → ข้อความตาราง (JSON) ไปใส่ในช่องข้อมูล
    ไฟล์ PDF ไม่ใช่ตาราง → ตอบ kind=pdf ให้หน้าเว็บส่งไปอ่านแบบฟอร์มส่งมอบแทน"""
    if not FlaskForm().validate_on_submit():
        return jsonify(error=translate("แบบฟอร์มหมดอายุ กรุณารีเฟรชหน้าแล้วลองใหม่")), 400
    f = request.files.get("import_file")
    try:
        if f is None or not f.filename:
            raise ServiceError("กรุณาเลือกไฟล์")
        data = f.read(import_files.MAX_BYTES + 1)
        if import_files.kind(f.filename, data[:8]) == "pdf":
            return jsonify(kind="pdf", error=translate("ไฟล์ PDF ใช้อ่านแบบฟอร์มส่งมอบ")), 400
        text = import_files.table_text(f.filename, data)
        sheet_import.check_format(text)
        return jsonify(kind="table", text=text, name=f.filename[:255])
    except sheet_import.WrongFormat as e:  # หน้าเว็บขึ้น modal อย่างเดียว ไม่แตะข้อมูลที่เปิดอยู่
        return jsonify(kind="format", error=translate(e.message)), 400
    except ServiceError as e:
        return jsonify(error=translate(e.message)), 400


@bp.get("/repairs/intake-history")
@require_permission("repairs", "view")
def intake_history():
    """ประวัติการรับเครื่องเข้าระบบรายวัน (ทีละเครื่อง / หลายเครื่อง / PDF)"""
    today = local_today()
    try:
        day = datetime.strptime(request.args.get("date", ""), "%Y-%m-%d").date()
    except ValueError:
        day = today
    day = min(day, today)
    kind = request.args.get("kind") if request.args.get("kind") in intake.HISTORY_KINDS else ""
    customer_id = request.args.get("customer_id", type=int)
    data = intake.history(day, kind, customer_id)
    keep = {"kind": kind or None, "customer_id": customer_id}  # ตัวกรองที่คงไว้ตอนเลื่อนวัน
    return render_template("repairs/intake_history.html", day=day, kind=kind, customer_id=customer_id, keep=keep,
                           kinds=intake.HISTORY_KINDS, companies=customer_services.companies(customer_id), today=today, prev_day=day - timedelta(days=1),
                           next_day=day + timedelta(days=1) if day < today else None, **data)


@bp.get("/repairs/import/template.<any(xlsx, csv):fmt>")
@require_permission("repairs", "create")
def import_template(fmt: str):
    mode = _import_mode()
    name = ("repair-claim-template." if mode == sheet_import.CLAIM else "repair-import-template.") + fmt
    if fmt == "xlsx":
        return _download(sheet_import.template_xlsx(mode), xlsx.MIME, name)
    return _download(sheet_import.template_csv(mode), "text/csv", name)


@bp.get("/repairs/api/lookup")
@require_permission("repairs", "create")
def api_lookup():
    """สแกน/พิมพ์ SN, IMEI, Barcode → ข้อมูลเครื่องเดิมสำหรับเติมฟอร์ม"""
    out = []
    for d in intake.lookup(request.args.get("q", "")):
        out.append({"id": d.id, "title": d.title, "customer_id": d.customer_id, "customer": d.customer.full_name,
                    "brand_id": d.brand_id, **{k: getattr(d, k) or "" for k in DEVICE_FIELDS},
                    "open": [{"code": r.repair_code, "status": r.status.name, "url": url_for("repairs.detail", repair_id=r.id)}
                             for r in services.open_repairs_for_device(d.id)]})
    return {"items": out}


@bp.post("/repairs/api/ocr")
@require_permission("repairs", "create")
@limiter.limit("30/minute")
def api_ocr():
    """อ่านรูปสติ๊กเกอร์หลังเครื่อง → ค่าที่จะเติมในฟอร์ม (รูปไม่ถูกเก็บในขั้นนี้ — เก็บตอนกดบันทึก)"""
    f = request.files.get("file")
    if not f or not f.filename:
        return {"error": "กรุณาเลือกรูป"}, 400
    raw = f.read(current_app.config["UPLOAD_MAX_BYTES"] + 1)
    if len(raw) > current_app.config["UPLOAD_MAX_BYTES"]:
        return {"error": "ไฟล์ใหญ่เกินกำหนด"}, 413
    models = [(m.id, m.name) for m in master.models(active_only=True)]
    try:
        data, text = ocr.read_sticker(raw, models)
    except ocr.OcrUnavailable as e:
        return {"error": e.message}, 503
    except ServiceError as e:
        return {"error": e.message}, 422
    fields = data.to_dict()
    return {"fields": fields, "found": len(fields), "text": text[:2000]}


@bp.post("/repairs/api/photo-search")
@require_permission("repairs", "view")
@limiter.limit("30/minute")
def api_photo_search():
    """ค้นหาด้วยรูปสติ๊กเกอร์หลังเครื่อง: OCR (Tesseract บนเซิร์ฟเวอร์ ไม่มีค่าใช้จ่าย) → SN/IMEI → งานซ่อมของเครื่องนั้น
    รูปไม่ถูกเก็บ และไม่บันทึกข้อความที่อ่านได้ลง log"""
    f = request.files.get("file")
    if not f or not f.filename:
        return {"error": "กรุณาถ่ายหรือเลือกรูป"}, 400
    raw = f.read(current_app.config["UPLOAD_MAX_BYTES"] + 1)
    if len(raw) > current_app.config["UPLOAD_MAX_BYTES"]:
        return {"error": "ไฟล์ใหญ่เกินกำหนด"}, 413
    try:
        data, _ = ocr.read_sticker(raw, [])
    except ocr.OcrUnavailable as e:
        return {"error": e.message}, 503
    except ServiceError as e:
        return {"error": e.message}, 422
    fields = data.to_dict()
    read = [v for v in (fields.get("imei1"), fields.get("imei2"), fields.get("serial_number")) if v]
    if not read:
        return {"found": False, "read": [],
                "message": "อ่าน SN / IMEI จากรูปไม่ได้ ลองถ่ายใหม่ให้ชัด ไม่เอียง ไม่มีแสงสะท้อน"}
    devices: dict[int, object] = {}
    for value in read:
        for d in intake.lookup(value):
            devices[d.id] = d
    if not devices:
        return {"found": False, "read": read, "message": "ไม่พบเครื่องนี้ในระบบ",
                "url": url_for("repairs.index", q=read[0], state="all")}
    repairs = list(db.session.execute(
        select(Repair).where(Repair.device_id.in_(list(devices)), Repair.is_active.is_(True)).order_by(Repair.received_at.desc(), Repair.id.desc())
        .limit(2)).unique().scalars())
    if len(repairs) == 1:
        url = url_for("repairs.detail", repair_id=repairs[0].id)
    elif len(devices) == 1 and not repairs:
        url = url_for("devices.detail", device_id=next(iter(devices)))
    else:
        url = url_for("repairs.index", q=read[0], state="all")
    return {"found": True, "read": read, "url": url}


# ---------------------------------------------------------------- detail / edit
@bp.get("/repairs/<int:repair_id>")
@require_permission("repairs", "view")
def detail(repair_id: int):
    repair = _get_or_404(repair_id)
    audit_rows = db.session.execute(
        select(AuditLog).where(
            or_(AuditLog.entity_type == "repair", AuditLog.entity_type == "repair_attachment"),
            AuditLog.entity_id == str(repair.id),
        ).order_by(AuditLog.id.desc()).limit(300)
    ).scalars().all()
    # log ลบรูปแบบเก่าเก็บเลขรูปไว้ใน entity_id → ตัดของงานอื่นที่เลขบังเอิญตรงกันออก
    audit_rows = [a for a in audit_rows if (a.before_data or {}).get("repair_id", repair.id) == repair.id]
    if not _sees_price():  # ประวัติที่มีราคา (แก้ราคาซ่อมจริง) ไม่แสดงให้คนที่ไม่มีสิทธิ์ดูราคา
        audit_rows = [a for a in audit_rows if not (a.summary or "").startswith("แก้ราคาซ่อมจริง")]
    statuses = [s for s in master.statuses(active_only=True)
                if s.id != repair.status_id and s.code not in (stock.PARTNER, stock.CLAIM)]
    return render_template(
        "repairs/detail.html", repair=repair, history=audit_rows, show_prices=_sees_price(), status_history=services.status_history(repair.id),
        notes=services.notes(repair.id), attachments=services.attachments(repair.id), statuses=statuses,
        doc_compare=pdf_import.compare(repair) if repair.source_doc else [], doc_labels=handover_pdf.LABELS,
        items_total=services.total_items(repair.items), final_price=export.final_price(repair), form=FlaskForm(),
        can_approve=can("repairs", "approve"), max_mb=current_app.config["UPLOAD_MAX_BYTES"] // (1024 * 1024),
        today=local_today(),
        move_lots=import_lots.choices(repair.import_batch_id, repair.customer_id)
        if (can_move := can("repairs", "edit") and not lot_move.blocked(repair)) else [], can_move=can_move,
        close_media=services.media_count(repair.id, "CLOSE"), techs=_techs(repair),
        closer_people=master.named_list("closer", active_only=True),
        log_until=log_retention.expires_at(repair), now=utcnow(),
        state=stock.state_of(repair), moves=stock.moves(repair_id=repair.id), kinds=stock.KINDS,
        partners=stock.partner_names(), claims=claims.for_repair(repair.id), claim_source=claims.source_of(repair.id),
        outcomes=claims.OUTCOMES, warranty_end=claims.warranty_end(repair) if repair.closed_at else None, warranty=claims.warranty_info(repair), case_fields=case_report.FIELDS, case_values=case_report.values(repair), case_edited=case_report.edited(repair), case_device=case_report.device_line(repair),
        **_detail_symptoms(repair),
    )


@bp.route("/repairs/<int:repair_id>/edit", methods=["GET", "POST"])
@require_permission("repairs", "edit")
def edit(repair_id: int):
    repair = _get_or_404(repair_id)
    if repair.is_deleted:
        flash(services.DELETED_MESSAGE, "warning")
        return redirect(url_for("repairs.detail", repair_id=repair.id))
    if repair.claim_count:
        flash("งานนี้เปิดเคลมแล้ว ข้อมูลเดิมแก้ไขไม่ได้ — บันทึกในกรอบเคลมแทน", "warning")
        return redirect(url_for("repairs.detail", repair_id=repair.id))
    if repair.is_closed:
        flash(services.CLOSED_MESSAGE, "warning")
        return redirect(url_for("repairs.detail", repair_id=repair.id))
    form = RepairForm(obj=repair)
    if request.method == "GET":
        form.received_at.data = to_local(repair.received_at).strftime(LOCAL_INPUT_FMT)
        form.estimated_price.data = "" if repair.estimated_price is None else str(repair.estimated_price)
        form.version.data = repair.version
        form.battery_health.data = "" if repair.battery_health is None else str(repair.battery_health)
    status = 200
    if request.method == "POST":
        if form.validate_on_submit():
            try:
                services.update_repair(repair.id, _data_priced(form, repair), _version(), current_user.id, can("repairs", "approve"))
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
    ctx = _form_context(repair.device, repair)
    ctx["due_value"] = request.form.get("due_date", "") if request.method == "POST" else (
        repair.due_date.isoformat() if repair.due_date else "")
    return render_template("repairs/form.html", form=form, customer=repair.customer, devices=[repair.device],
                           device=repair.device, repair=repair, warning=None, accessories=accessories,
                           **_symptom_state(repair, repair.device, ctx["faults"]), **ctx), status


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
    status_id = request.form.get("status_id", 0, type=int)
    version = _version()

    def run():
        repair = _get_or_404(repair_id)
        target = db.session.get(RepairStatus, status_id)
        closing = target is not None and target.is_closed and not repair.is_closed
        if closing:
            services.need_closer(request.form.get("closer_id", type=int))
        files = _uploads("close_files")  # รูป/วิดีโอตอนปิดงาน: ไม่บังคับ
        if repair.version != version:
            raise services.StaleVersion()
        if files:
            services.save_media(repair_id, services.prepare_media(files), current_user.id, "PHOTO",
                                "CLOSE" if closing else "WORK")
        return services.change_status(repair_id, status_id, request.form.get("note"), version,
                                      current_user.id, can("repairs", "approve"),
                                      request.form.get("closer_id", type=int))
    return _action(repair_id, run, "เปลี่ยนสถานะแล้ว")


@bp.post("/repairs/<int:repair_id>/technician")
@require_permission("repairs", "edit")
def assign_technician(repair_id: int):
    """เลือกช่างที่รับงานต่อ จากหน้างาน"""
    return _action(repair_id, lambda: services.assign_technician(
        repair_id, request.form.get("technician_id", type=int), _version(), current_user.id,
        can("repairs", "approve")), "บันทึกช่างที่รับงานต่อแล้ว")


@bp.post("/repairs/<int:repair_id>/items")
@require_permission("repairs", "edit")
def save_items(repair_id: int):
    """ติ๊กอาการ / รายการเพิ่มเติม / ราคาประเมิน จากหน้ารายละเอียดงาน (ข้อมูลอื่นของงานคงเดิม)"""
    def run():
        repair = _get_or_404(repair_id)
        data = services.data_from(repair)
        data.items = _merged_items(repair)
        if not _sees_price():
            data.estimated_price = _auto_estimate(data.items, repair.estimated_price)
        elif "estimated_price" in request.form:
            data.estimated_price = request.form.get("estimated_price", "")
        return services.update_repair(repair_id, data, _version(), current_user.id, can("repairs", "approve"))
    return _action(repair_id, run, "บันทึกอาการและราคาแล้ว")


@bp.post("/repairs/<int:repair_id>/price")
@require_permission("repairs", "approve")
def set_price(repair_id: int):
    return _action(repair_id, lambda: services.set_actual_price(
        repair_id, request.form.get("actual_price"), _version(), current_user.id, True), "บันทึกราคาซ่อมจริงแล้ว")


@bp.post("/repairs/<int:repair_id>/case-report")
@require_permission("repairs", "edit")
def save_case_report(repair_id: int):
    """รายละเอียดการซ่อมรายเครื่อง (กรอบท้ายหน้างาน) — แก้ได้แม้ปิดงานแล้ว (ใช้ส่งให้บริษัทพิจารณาหลังซ่อม)"""
    return _action(repair_id, lambda: case_report.save(repair_id, request.form, current_user.id), "บันทึกรายละเอียดการซ่อมแล้ว")


@bp.route("/repairs/<int:repair_id>/case-report.json", methods=["GET", "POST"])
@require_permission("repairs", "edit")
def case_report_data(repair_id: int):
    """ช่องพิมพ์ทีละเครื่องในหน้าใบสรุป: อ่าน / บันทึกเฉพาะช่องที่แก้ (CSRF ตรวจจาก header)"""
    repair = _get_or_404(repair_id)
    if request.method == "POST":
        try:
            repair = case_report.save(repair_id, request.form, current_user.id, partial=True)
        except ServiceError as e:
            return {"error": translate(e.message)}, 400
    return _case_report_json(repair)


def _shot_stages() -> tuple[str, ...]:
    return repair_summary.PHOTO_STAGES.get(request.args.get("shots"), case_report.STAGES)


def _case_report_json(repair):
    """edited = พิมพ์ไว้แล้ว · on = รูปที่ขึ้นในเอกสาร (ถ้าหัวข้อรูปไม่ได้ซ่อน)"""
    return {"values": case_report.values(repair), "device": case_report.device_line(repair), "edited": bool(case_report.edited(repair)),
            "hide": case_report.hidden(repair),
            "photos": [{"id": i, "on": on, "url": url_for("repairs.attachment", repair_id=repair.id, attachment_id=i, thumb=1)}
                       for i, on in case_report.photo_choices(repair, _shot_stages())]}


@bp.post("/repairs/<int:repair_id>/case-report/photos")
@require_permission("repairs", "edit")
def case_report_photos(repair_id: int):
    """แนบรูปประกอบเอกสารของเครื่องนี้จากหน้าใบสรุป (แนบได้แม้ปิดงานแล้ว) — เก็บเป็นรูปของงาน และขึ้นท้ายใบสรุปทันที"""
    _get_or_404(repair_id)
    try:
        prepared = services.prepare_media(_uploads("files"))
        if any(p.video for p in prepared):
            raise ValidationError("แนบในเอกสารได้เฉพาะรูปภาพ")
        services.save_media(repair_id, prepared, current_user.id, in_report=_shot_stages())
    except ServiceError as e:
        return {"error": translate(e.message)}, 400
    return _case_report_json(_get_or_404(repair_id))


@bp.post("/repairs/<int:repair_id>/notes")
@require_permission("repairs", "edit")
def add_note(repair_id: int):
    return _action(repair_id, lambda: services.add_note(repair_id, request.form.get("body", ""), current_user.id),
                   "เพิ่มหมายเหตุแล้ว")


@bp.post("/repairs/<int:repair_id>/notes/<int:note_id>")
@require_permission("repairs", "edit")
def edit_note(repair_id: int, note_id: int):
    return _action(repair_id, lambda: services.update_note(
        repair_id, note_id, request.form.get("body", ""), current_user.id, can("repairs", "approve")), "แก้หมายเหตุแล้ว")


@bp.post("/repairs/<int:repair_id>/notes/<int:note_id>/delete")
@require_permission("repairs", "edit")
def delete_note(repair_id: int, note_id: int):
    return _action(repair_id, lambda: services.delete_note(
        repair_id, note_id, current_user.id, can("repairs", "approve")), "ลบหมายเหตุแล้ว")


def _media_action(repair_id: int, fn, success: str):
    """หน้างานส่งด้วย fetch → ตอบ JSON (หน้าไม่โหลดใหม่) · ส่งฟอร์มธรรมดา → กลับหน้างานพร้อมข้อความ"""
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        return _action(repair_id, fn, success)
    _get_or_404(repair_id)
    if not FlaskForm().validate_on_submit():
        return jsonify(error=translate("แบบฟอร์มหมดอายุ กรุณารีเฟรชหน้าแล้วลองใหม่")), 400
    try:
        fn()
    except ServiceError as e:
        return jsonify(error=translate(e.message)), 400
    return jsonify(ok=True)


@bp.post("/repairs/<int:repair_id>/attachments")
@require_permission("repairs", "edit")
def upload(repair_id: int):
    files = _uploads("files")
    return _media_action(repair_id, lambda: services.add_attachments(repair_id, files, current_user.id),
                         "อัปโหลดไฟล์แล้ว")


@bp.post("/repairs/<int:repair_id>/attachments/<int:attachment_id>/delete")
@require_permission("repairs", "delete")
def delete_attachment(repair_id: int, attachment_id: int):
    return _media_action(repair_id, lambda: services.delete_attachment(repair_id, attachment_id, current_user.id),
                         "ลบรูปแล้ว")


@bp.post("/repairs/<int:repair_id>/attachments/<int:attachment_id>/remove")
@require_permission("repairs", "edit")
def remove_attachment(repair_id: int, attachment_id: int):
    """เอาไฟล์ที่ตัวเองอัปโหลดออก (อัปผิด) — ไม่ต้องมีสิทธิ์ลบ"""
    return _media_action(repair_id, lambda: services.remove_own_attachment(repair_id, attachment_id, current_user.id),
                         "ลบรูปแล้ว")


@bp.get("/repairs/<int:repair_id>/attachments/<int:attachment_id>")
@require_permission("repairs", "view")
def attachment(repair_id: int, attachment_id: int):
    """ส่งรูปให้เฉพาะผู้มีสิทธิ์ — R2: redirect ไป presigned URL อายุสั้น, local: ส่งไฟล์ตรง"""
    try:
        att = services.attachment_for(repair_id, attachment_id)
    except NotFound:
        abort(404)
    return send_attachment(att, bool(request.args.get("thumb")))


def send_attachment(att, thumb: bool = False):
    """ส่งไฟล์แนบ (ผู้เรียกตรวจสิทธิ์แล้ว) — ใช้ทั้งหน้างานและลิงก์ใบตรวจรับเครื่อง"""
    key = att.thumb_key if thumb and att.thumb_key else att.storage_key
    storage = get_storage()
    if hasattr(storage, "presigned_url"):
        resp = redirect(storage.presigned_url(key))
    elif att.is_video and hasattr(storage, "path_for"):
        # วิดีโอ: ส่งแบบรองรับ Range เพื่อให้กดเลื่อนดูได้
        resp = send_file(storage.path_for(key), mimetype=att.content_type, conditional=True)
    else:
        resp = current_app.response_class(storage.open(key), mimetype=att.content_type)
    resp.headers["Cache-Control"] = "private, max-age=300"
    return resp
