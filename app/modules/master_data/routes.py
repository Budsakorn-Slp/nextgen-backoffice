from __future__ import annotations

import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import atomic, transaction
from app.core.exceptions import ServiceError, ValidationError
from app.core.pagination import paginate_list
from app.core.rbac import can, require_permission
from app.core.security import link_args, to_id
from app.modules.master_data import services
from app.modules.settings import companies as issuers

bp = Blueprint("master_data", __name__, url_prefix="/master-data", template_folder="templates")


PER_PAGE = 25  # ข้อมูลหลัก: เห็นได้เยอะต่อหน้า


def _editing() -> bool:
    """โหมดแก้ไขทั้งหน้า (?edit=1) — เฉพาะคนที่มีสิทธิ์แก้"""
    return request.args.get("edit") == "1" and can("master_data", "edit")


def _typed(prefix: str = "") -> dict[int, dict[str, str]]:
    """ช่องในฟอร์มแก้ไขทั้งหน้า: <prefix>name_<id> / active_<id> / fault_<id> → {id: {name, active, fault}}"""
    out: dict[int, dict[str, str]] = {}
    for key, value in request.form.items():
        hit = re.fullmatch(re.escape(prefix) + r"(name|active|fault)_(\d{1,18})", key)
        if hit:
            out.setdefault(int(hit[2]), {})[hit[1]] = value
    return out


def _save_rows(items: list, typed: dict, update) -> int:
    """บันทึกแถวที่เปลี่ยน (ชื่อ / ใช้งาน) — ผิดแถวเดียว = ไม่บันทึกเลย (เรียกภายใน atomic)"""
    n = 0
    for item in items:
        row = typed.get(item.id)
        if not row:
            continue
        label = item.name  # อ่านไว้ก่อน — บันทึกพังแล้ว object หมดอายุ อ่านซ้ำไม่ได้
        name = row.get("name", label)
        active = row.get("active", "1" if item.is_active else "0") == "1"
        if " ".join(name.split()) == label and active == item.is_active:
            continue
        try:
            update(item.id, name, active)
        except ServiceError as e:
            raise ValidationError(f"{label}: {e.message}") from e
        n += 1
    return n


def _view_url(**extra) -> str:
    """หน้าเดิม (ตัวกรอง / เลขหน้าเดิม) แบบดูอย่างเดียว"""
    here = request.view_args or {}
    args = link_args(request.args, "edit", *here) | extra
    return url_for(request.endpoint.removesuffix("_save"), **here, **args)


def _save_url() -> str:
    """ปุ่มบันทึกทั้งหมด → /save ของหน้านี้ (ตัวกรอง / เลขหน้าเดิมไปด้วย)"""
    here = request.view_args or {}
    return url_for(request.endpoint.removesuffix("_save") + "_save", **here, **link_args(request.args, *here))


def _saved(n: int) -> None:
    flash(f"บันทึกแล้ว {n} รายการ" if n else "ไม่มีรายการที่เปลี่ยน", "success")


def _bad_form() -> None:
    flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")


def _list_filters() -> dict:
    return {k: request.args.get(k, "").strip() for k in ("q", "status")}


def _filtered(items: list, filters: dict) -> list:
    """กรองรายการข้อมูลหลักตามชื่อ (ไม่สนตัวพิมพ์ / เว้นวรรค) และการใช้งาน"""
    flat = lambda v: "".join((v or "").lower().split())  # noqa: E731
    q = flat(filters["q"])
    return [i for i in items if q in flat(i.name)
            and (filters["status"] not in ("active", "inactive") or i.is_active == (filters["status"] == "active"))]


@bp.get("")
@bp.route("/save", methods=["GET", "POST"], endpoint="index_save")
@require_permission("master_data", "view")
def index():
    """ยี่ห้อ + รุ่น: ตารางดูอย่างเดียว → ดินสอแก้ไขทั้งหน้า → บันทึกทีเดียว"""
    if request.method == "GET" and request.endpoint.endswith("_save"):  # ลิงก์ในหน้าที่บันทึกไม่ผ่าน
        return redirect(_view_url(edit=1))
    brands = services.brands()
    brand_id = request.args.get("brand_id", type=int) or (brands[0].id if brands else None)
    filters = _list_filters()
    pagination = paginate_list(_filtered(services.models(brand_id) if brand_id else [], filters), per_page=PER_PAGE)
    form, typed, typed_brands = FlaskForm(), {}, {}
    if request.method == "POST":
        if not can("master_data", "edit"):
            abort(403)
        typed, typed_brands = _typed(), _typed("b_")
        if form.validate_on_submit():
            try:
                with atomic():
                    n = _save_rows(brands, typed_brands, services.update_brand)
                    n += _save_rows(pagination.items, typed, services.update_model)
                _saved(n)
                return redirect(_view_url())
            except ServiceError as e:
                flash(e.message, "danger")
        else:
            _bad_form()
    brand = next((b for b in brands if b.id == brand_id), None)
    return render_template("master_data/index.html", brands=brands, pagination=pagination, brand_id=brand_id,
                           brand_name=brand.name if brand else None, filters=filters, form=form,
                           editing=_editing() or bool(typed or typed_brands), typed=typed,
                           typed_brands=typed_brands, save_url=_save_url(), view_url=_view_url())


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


# ---------------------------------------------------------------- ร้านซ่อม / อาการเสีย
NAMED_TITLES = {"shop": "ร้านซ่อม / ที่ส่งต่อ", "fault": "รายการซ่อม (ใบราคา)", "condition": "อาการที่ติ๊กตอนรับเครื่อง",
                "qc": "คนรับงาน / QC", "closer": "คนปิดงาน"}


@bp.get("/<any(shop, fault, condition, qc, closer):kind>")
@bp.route("/<any(shop, fault, condition, qc, closer):kind>/save", methods=["GET", "POST"], endpoint="named_index_save")
@require_permission("master_data", "view")
def named_index(kind: str):
    if request.method == "GET" and request.endpoint.endswith("_save"):  # ลิงก์ในหน้าที่บันทึกไม่ผ่าน
        return redirect(_view_url(edit=1))
    faults = services.named_list("fault", active_only=True) if kind == "condition" else []
    filters = _list_filters()
    pagination = paginate_list(_filtered(services.named_list(kind), filters), per_page=PER_PAGE)
    form, typed = FlaskForm(), {}
    if request.method == "POST":
        if not can("master_data", "edit"):
            abort(403)
        typed = _typed()
        if form.validate_on_submit():
            try:
                with atomic():
                    n = _save_rows(pagination.items, typed,
                                   lambda i, name, active: services.update_named(kind, i, name, active))
                    if kind == "condition":
                        n += _save_faults(pagination.items, typed)
                _saved(n)
                return redirect(_view_url())
            except ServiceError as e:
                flash(e.message, "danger")
        else:
            _bad_form()
    return render_template("master_data/named.html", kind=kind, title=NAMED_TITLES[kind], filters=filters,
                           pagination=pagination, form=form, faults=faults, editing=_editing() or bool(typed), typed=typed,
                           save_url=_save_url(), view_url=_view_url())


def _save_faults(items: list, typed: dict) -> int:
    """อาการ → รายการซ่อมที่ใช้คิดราคา (เฉพาะแถวที่เปลี่ยน)"""
    n = 0
    for item in items:
        raw = typed.get(item.id, {}).get("fault")
        if raw is None:
            continue
        fault_id, label = to_id(raw), item.name
        if fault_id != item.fault_type_id:
            try:
                services.set_condition_fault(item.id, fault_id)
            except ServiceError as e:
                raise ValidationError(f"{label}: {e.message}") from e
            n += 1
    return n


def _run_named(action, success: str, kind: str):
    if FlaskForm().validate_on_submit():
        try:
            action()
            flash(success, "success")
        except ServiceError as e:
            flash(e.message, "danger")
    else:
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    return redirect(url_for("master_data.named_index", kind=kind))


@bp.post("/<any(shop, fault, condition, qc, closer):kind>")
@require_permission("master_data", "create")
def named_create(kind: str):
    return _run_named(lambda: services.create_named(kind, request.form.get("name", "")), "เพิ่มแล้ว", kind)


@bp.post("/<any(shop, fault, condition, qc, closer):kind>/<int:item_id>")
@require_permission("master_data", "edit")
def named_update(kind: str, item_id: int):
    return _run_named(
        lambda: services.update_named(kind, item_id, request.form.get("name", ""), request.form.get("is_active") == "1"),
        "บันทึกแล้ว", kind,
    )


@bp.post("/condition/<int:item_id>/fault")
@require_permission("master_data", "edit")
def condition_fault(item_id: int):
    return _run_named(lambda: services.set_condition_fault(item_id, request.form.get("fault_type_id", type=int)),
                      "บันทึกการผูกราคาแล้ว", "condition")


# ---------------------------------------------------------------- ราคาตามรุ่น × อาการ
@bp.route("/prices", methods=["GET", "POST"])
@require_permission("price_list", "view")  # หน้าราคา = ใบราคา (คนที่ไม่มีสิทธิ์ดูราคาต้องไม่เห็น)
def prices():
    faults = services.named_list("fault")
    brands = services.brands()
    fault_id = request.values.get("fault_id", type=int) or (faults[0].id if faults else None)
    brand_id = request.values.get("brand_id", type=int) or (brands[0].id if brands else None)
    company = services.price_company(request.values.get("customer_id", type=int))
    customer_id = company.id if company else None
    form = FlaskForm()
    if request.method == "POST":
        if not can("price_list", "edit"):
            abort(403)
        if not customer_id:
            flash("ยังไม่มีบริษัท — เพิ่มบริษัท (ลูกค้านิติบุคคล) ก่อนใส่ราคา", "warning")
        elif form.validate_on_submit() and fault_id:
            raw = {k[6:]: v for k, v in request.form.items() if k.startswith("price_") and to_id(k[6:]) is not None}
            try:
                n = services.save_prices(fault_id, raw, current_user.id, customer_id)
                flash(f"บันทึกราคาแล้ว ({n} รุ่นที่เปลี่ยน)", "success")
                return redirect(url_for("master_data.prices", fault_id=fault_id, brand_id=brand_id,
                                        customer_id=customer_id))
            except ServiceError as e:
                flash(e.message, "danger")
        else:
            flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    models = services.models(brand_id) if brand_id else []
    current = services.prices_for_fault(fault_id, customer_id) if fault_id else {}
    return render_template("master_data/prices.html", faults=faults, brands=brands, fault_id=fault_id,
                           brand_id=brand_id, models=models, current=current, form=form,
                           companies=services.price_companies(), company=company)


# ---------------------------------------------------------------- สถานะงานซ่อม
@bp.get("/statuses")
@bp.route("/statuses/save", methods=["GET", "POST"], endpoint="statuses_save")
@require_permission("master_data", "view")
def statuses():
    """เปิด/ปิดสถานะหลายรายการแล้วบันทึกทีเดียว (เปิดก่อน แล้วค่อยปิด — กันกฎ "ต้องเหลือสถานะปิดงานอย่างน้อย 1")"""
    if request.method == "GET" and request.endpoint.endswith("_save"):  # ลิงก์ในหน้าที่บันทึกไม่ผ่าน
        return redirect(_view_url(edit=1))
    rows = services.statuses()
    pagination = paginate_list(rows, per_page=PER_PAGE)
    form, typed = FlaskForm(), {}
    if request.method == "POST":
        if not can("master_data", "edit"):
            abort(403)
        typed = _typed()
        if form.validate_on_submit():
            wanted = {s.id: typed[s.id]["active"] == "1" for s in pagination.items
                      if "active" in typed.get(s.id, {}) and (typed[s.id]["active"] == "1") != s.is_active}
            try:
                with atomic():
                    for sid in sorted(wanted, key=lambda k: not wanted[k]):
                        services.set_status_active(sid, wanted[sid], current_user.id)
                _saved(len(wanted))
                return redirect(_view_url())
            except ServiceError as e:
                flash(e.message, "danger")
        else:
            _bad_form()
    return render_template("master_data/statuses.html", statuses=rows, pagination=pagination, form=form,
                           editing=_editing() or bool(typed), typed=typed, save_url=_save_url(), view_url=_view_url())


def _run_status(action, success: str):
    if FlaskForm().validate_on_submit():
        try:
            action()
            flash(success, "success")
        except ServiceError as e:
            flash(e.message, "danger")
    else:
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    return redirect(url_for("master_data.statuses"))


@bp.post("/statuses")
@require_permission("master_data", "create")
def status_create():
    f = request.form
    return _run_status(lambda: services.create_status(f.get("name", ""), f.get("is_closed") == "1", current_user.id),
                       "เพิ่มสถานะแล้ว")


@bp.post("/statuses/<int:status_id>")
@require_permission("master_data", "edit")
def status_update(status_id: int):
    active = request.form.get("is_active") == "1"
    return _run_status(lambda: services.set_status_active(status_id, active, current_user.id),
                       "เปิดใช้งานสถานะแล้ว" if active else "ปิดใช้งานสถานะแล้ว")


# ---------------------------------------------------------------- ใบราคาซ่อม (QC เพิ่มรายการ/ราคาได้)
def _brand(brands) -> int | None:
    return request.values.get("brand_id", type=int) or (brands[0].id if brands else None)


def _price_company():
    """บริษัทของใบราคาที่กำลังดู (?customer_id=) → (บริษัท | None, รายการบริษัท)"""
    return services.price_company(request.values.get("customer_id", type=int)), services.price_companies()


@bp.route("/price-list", methods=["GET", "POST"])
@require_permission("price_list", "view")
def price_list():
    """ใบราคาของบริษัท: แถว = รายการซ่อม, คอลัมน์ = รุ่น — พิมพ์แก้ในตารางได้หลายช่องแล้วบันทึกทีเดียว"""
    brands = services.brands()
    brand_id = _brand(brands)
    company, companies = _price_company()
    form, typed = FlaskForm(), {}
    if request.method == "POST":
        if not can("price_list", "edit"):
            abort(403)
        for key, value in request.form.items():  # ช่องราคา = p_<รายการ>_<รุ่น>
            part = key.split("_")
            if len(part) == 3 and part[0] == "p" and to_id(part[1]) is not None and to_id(part[2]) is not None:
                typed[int(part[1]), int(part[2])] = value
        if not company or company.id != request.form.get("customer_id", type=int):
            flash("ไม่พบบริษัท", "danger")  # ห้ามบันทึกลงใบราคาของบริษัทอื่นแทน
        elif form.validate_on_submit():
            try:
                n = services.save_price_table(typed, current_user.id, company.id)
                flash(f"บันทึกราคาแล้ว ({n} ช่องที่เปลี่ยน)" if n else "ไม่มีราคาที่เปลี่ยน", "success")
                return redirect(url_for("master_data.price_list", customer_id=company.id, brand_id=brand_id,
                                        page=request.args.get("page", type=int)))
            except ServiceError as e:
                flash(e.message, "danger")
        else:
            flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    models = list(reversed(services.models(brand_id, active_only=True))) if brand_id else []
    faults = paginate_list(services.named_list("fault", active_only=True), per_page=PER_PAGE)
    editing = (request.args.get("edit") == "1" or bool(typed)) and can("price_list", "edit")
    return render_template("master_data/price_list.html", brands=brands, brand_id=brand_id, models=models,
                           faults=faults.items, pagination=faults, editing=editing,
                           matrix=services.price_matrix(company.id if company else None), typed=typed,
                           company=company, companies=companies, form=form)


PRINT_MODELS = {"a4": 12, "a3": 25}  # รุ่นต่อแผ่น (แนวนอน)
PRINT_ROWS = 28  # รายการต่อแผ่น (เกินนี้ → แบ่งแผ่นเท่า ๆ กัน)
PRINT_DENSE = 18  # รายการต่อแผ่นเกินนี้ → แถวเตี้ยลงให้จบในแผ่นเดียว
PRINT_FILL = 10  # มีรายการตั้งแต่เท่านี้ → ยืดตารางให้เต็มแผ่น (น้อยกว่านี้แถวจะสูงเกิน)


@bp.get("/price-list/print")
@require_permission("price_list", "view")
def price_list_print():
    """ใบราคาของบริษัททั้งใบ สำหรับพิมพ์ / บันทึก PDF — ทุกรายการที่เปิดใช้ (ยังไม่มีราคาก็แสดง) × รุ่นที่มีราคา

    size=a3 = กระดาษ A3 · blank=1 = เว้นช่องราคาว่างไว้ (ราคาในระบบไม่เปลี่ยน)"""
    from app.modules.repairs.filters import local_today
    customer = next((c for c in services.price_companies() if c.id == request.args.get("customer_id", type=int)), None)
    brands = services.brands()
    brand = next((b for b in brands if b.id == _brand(brands)), None)
    if customer is None or brand is None:  # ห้ามพิมพ์ใบราคาของบริษัทอื่นแทน
        abort(404)
    size = "a3" if request.args.get("size") == "a3" else "a4"
    blank = request.args.get("blank") == "1"
    matrix = services.price_matrix(customer.id)
    every_model = list(reversed(services.models(brand.id, active_only=True)))
    faults = services.named_list("fault", active_only=True)
    models = [m for m in every_model if any(matrix.get(m.id, {}).get(f.id) for f in faults)]
    if blank and not models:  # ยังไม่เคยใส่ราคา → ใบเปล่าของทุกรุ่น
        models = every_model
    models = models if faults else []
    per = PRINT_MODELS[size]
    parts = -(-len(faults) // PRINT_ROWS) or 1
    rows = -(-len(faults) // parts) or 1
    sheets = [(models[i:i + per], faults[j:j + rows])
              for j in range(0, len(faults), rows) for i in range(0, len(models), per)]
    html = render_template("master_data/price_list_print.html", customer=customer, brand_id=brand.id, brand_name=brand.name, matrix=matrix,
                           sheets=sheets, size=size, blank=blank, fill=rows >= PRINT_FILL, dense=rows > PRINT_DENSE,
                           company=issuers.for_document(None), today=local_today())
    with transaction():
        audit.log(AuditAction.EXPORT, "price_list", customer.id, actor_id=current_user.id, only_changes=False,
                  after={"format": f"print {size.upper()}" + (" ไม่ใส่ราคา" if blank else ""), "models": len(models), "items": len(faults)}, summary=f"พิมพ์ใบราคา {customer.full_name}")
    return html


@bp.post("/price-list/defaults")
@require_permission("price_list", "edit")
def price_defaults():
    """บริษัทที่ยังไม่มีราคา (สร้างไว้ก่อนมีราคาเริ่มต้น) → ใส่ราคาเริ่มต้นให้"""
    customer_id = request.form.get("customer_id", type=int)
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    else:
        try:
            n = services.fill_default_prices(customer_id or 0, current_user.id)
            flash(f"ใส่ราคาเริ่มต้นแล้ว {n} ราคา — แก้ราคาของบริษัทนี้ได้เลย" if n else "ไม่มีราคาเริ่มต้นให้ใส่",
                  "success" if n else "warning")
        except ServiceError as e:
            flash(e.message, "danger")
    return redirect(url_for("master_data.price_list", customer_id=customer_id,
                            brand_id=request.form.get("brand_id", type=int)))


@bp.post("/price-list/copy")
@require_permission("price_list", "edit")
def price_copy():
    """คัดลอกใบราคาของอีกบริษัทมาแทนใบราคาของบริษัทนี้ทั้งหมด"""
    to_id = request.form.get("customer_id", type=int)
    brand_id = request.form.get("brand_id", type=int)
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    else:
        try:
            n = services.copy_prices(request.form.get("from_customer_id", type=int) or 0, to_id or 0, current_user.id)
            flash(f"คัดลอกใบราคาแล้ว ({n} ราคา)", "success")
        except ServiceError as e:
            flash(e.message, "danger")
    return redirect(url_for("master_data.price_list", customer_id=to_id, brand_id=brand_id))


@bp.route("/price-list/<int:fault_id>", methods=["GET", "POST"])
@require_permission("price_list", "view")
def price_item(fault_id: int):
    """แก้ราคารายการเดียว ทีละรุ่น + ลบราคา + ประวัติว่าใครแก้/ลบ"""
    try:
        fault = services.get_fault(fault_id)
    except ServiceError:
        abort(404)
    brands = services.brands()
    brand_id = _brand(brands)
    company, companies = _price_company()
    customer_id = company.id if company else None
    form, raw = FlaskForm(), {}
    if request.method == "POST":
        if not can("price_list", "edit"):
            abort(403)
        if not customer_id:
            flash("ยังไม่มีบริษัท — เพิ่มบริษัท (ลูกค้านิติบุคคล) ก่อนใส่ราคา", "warning")
        elif form.validate_on_submit():
            raw = {k[6:]: v for k, v in request.form.items() if k.startswith("price_") and to_id(k[6:]) is not None}
            try:
                n = services.save_prices(fault.id, raw, current_user.id, customer_id)
                flash(f"บันทึกราคาแล้ว ({n} รุ่นที่เปลี่ยน)" if n else "ไม่มีราคาที่เปลี่ยน", "success")
                return redirect(url_for("master_data.price_item", fault_id=fault.id, brand_id=brand_id,
                                        customer_id=customer_id))
            except ServiceError as e:
                flash(e.message, "danger")
        else:
            flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    models = list(reversed(services.models(brand_id, active_only=True))) if brand_id else []
    return render_template("master_data/price_item.html", fault=fault, brands=brands, brand_id=brand_id,
                           models=models, current=services.prices_for_fault(fault.id, customer_id), form=form,
                           typed=raw,  # บันทึกไม่ผ่าน → คงค่าที่พิมพ์ไว้
                           history=services.price_history(fault.id), company=company, companies=companies)


@bp.post("/price-list/<int:fault_id>/delete")
@require_permission("price_list", "edit")
def price_delete(fault_id: int):
    brand_id = request.form.get("brand_id", type=int)
    customer_id = request.form.get("customer_id", type=int)
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    else:
        model_id = request.form.get("model_id", type=int)
        try:
            n = services.delete_prices(fault_id, None if request.form.get("all") == "1" else [model_id or 0],
                                       current_user.id, customer_id or 0)
            flash(f"ลบราคาแล้ว {n} รุ่น (บันทึกประวัติผู้ลบไว้แล้ว)" if n else "ไม่มีราคาให้ลบ", "success")
        except ServiceError as e:
            flash(e.message, "danger")
    return redirect(url_for("master_data.price_item", fault_id=fault_id, brand_id=brand_id, customer_id=customer_id))


@bp.post("/price-list/items")
@require_permission("price_list", "create")
def price_list_add():
    brand_id = request.form.get("brand_id", type=int)
    customer_id = request.form.get("customer_id", type=int)
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
        return redirect(url_for("master_data.price_list", brand_id=brand_id, customer_id=customer_id))
    try:
        fault = services.create_fault(request.form.get("name", ""), request.form.get("code"))
    except ServiceError as e:
        flash(e.message, "danger")
        return redirect(url_for("master_data.price_list", brand_id=brand_id, customer_id=customer_id))
    flash(f"เพิ่มรายการ {fault.name} แล้ว — ใส่ราคาแต่ละรุ่นด้านล่าง", "success")
    return redirect(url_for("master_data.price_item", fault_id=fault.id, brand_id=brand_id, customer_id=customer_id))
