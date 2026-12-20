from __future__ import annotations


from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm

from app.core.exceptions import ServiceError
from app.core.pagination import paginate_list
from app.core.rbac import can, require_permission
from app.modules.master_data import services

bp = Blueprint("master_data", __name__, url_prefix="/master-data", template_folder="templates")


def _list_filters() -> dict:
    return {k: request.args.get(k, "").strip() for k in ("q", "status")}


def _filtered(items: list, filters: dict) -> list:
    """กรองรายการข้อมูลหลักตามชื่อ (ไม่สนตัวพิมพ์ / เว้นวรรค) และการใช้งาน"""
    flat = lambda v: "".join((v or "").lower().split())  # noqa: E731
    q = flat(filters["q"])
    return [i for i in items if q in flat(i.name)
            and (filters["status"] not in ("active", "inactive") or i.is_active == (filters["status"] == "active"))]


@bp.get("")
@require_permission("master_data", "view")
def index():
    brands = services.brands()
    brand_id = request.args.get("brand_id", type=int) or (brands[0].id if brands else None)
    filters = _list_filters()
    pagination = paginate_list(_filtered(services.models(brand_id) if brand_id else [], filters))
    return render_template("master_data/index.html", brands=brands, pagination=pagination, brand_id=brand_id,
                           filters=filters, form=FlaskForm())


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
NAMED_TITLES = {"shop": "ร้านซ่อม", "fault": "รายการซ่อม (ใบราคา)", "condition": "อาการที่ติ๊กตอนรับเครื่อง",
                "qc": "คนรับงาน / QC", "closer": "คนปิดงาน"}


@bp.get("/<any(shop, fault, condition, qc, closer):kind>")
@require_permission("master_data", "view")
def named_index(kind: str):
    faults = services.named_list("fault", active_only=True) if kind == "condition" else []
    filters = _list_filters()
    return render_template("master_data/named.html", kind=kind, title=NAMED_TITLES[kind], filters=filters,
                           pagination=paginate_list(_filtered(services.named_list(kind), filters)), form=FlaskForm(), faults=faults)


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
            raw = {k[6:]: v for k, v in request.form.items() if k.startswith("price_") and k[6:].isdigit()}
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
@require_permission("master_data", "view")
def statuses():
    return render_template("master_data/statuses.html", statuses=services.statuses(), form=FlaskForm())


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
            if len(part) == 3 and part[0] == "p" and part[1].isdigit() and part[2].isdigit():
                typed[int(part[1]), int(part[2])] = value
        if not company or company.id != request.form.get("customer_id", type=int):
            flash("ไม่พบบริษัท", "danger")  # ห้ามบันทึกลงใบราคาของบริษัทอื่นแทน
        elif form.validate_on_submit():
            try:
                n = services.save_price_table(typed, current_user.id, company.id)
                flash(f"บันทึกราคาแล้ว ({n} ช่องที่เปลี่ยน)" if n else "ไม่มีราคาที่เปลี่ยน", "success")
                return redirect(url_for("master_data.price_list", customer_id=company.id, brand_id=brand_id))
            except ServiceError as e:
                flash(e.message, "danger")
        else:
            flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    models = list(reversed(services.models(brand_id, active_only=True))) if brand_id else []
    return render_template("master_data/price_list.html", brands=brands, brand_id=brand_id, models=models,
                           faults=services.named_list("fault", active_only=True),
                           matrix=services.price_matrix(company.id if company else None), typed=typed,
                           company=company, companies=companies, form=form)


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
            raw = {k[6:]: v for k, v in request.form.items() if k.startswith("price_") and k[6:].isdigit()}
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
