"""หน้าล็อต / ยอดเครื่อง / ส่งต่อ / ส่งคืน / log และปุ่มเคลมของหน้างาน"""
from __future__ import annotations

import re

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm

from app.core.exceptions import NotFound, ServiceError
from app.core.pagination import paginate
from app.core.rbac import can, require_permission
from app.core.security import to_id
from app.extensions import db
from app.modules.customers import services as customer_services
from app.modules.repairs import claims, services, stock
from app.modules.repairs.models import Repair

bp = Blueprint("stock", __name__)


@bp.get("/stock")
@require_permission("repairs", "view")
def index():
    """ล็อตทั้งหมด: รับมากี่เครื่อง ตอนนี้อยู่ที่ไหนบ้าง · กดการ์ดยอด (?state=) = รายเครื่องของกลุ่มนั้น"""
    customer_id = request.args.get("customer_id", type=int)
    everything = request.args.get("show") == "all"
    state = request.args.get("state") if request.args.get("state") in stock.GROUPS else None
    pages = paginate(stock.units_stmt(state, customer_id) if state else stock.lots_stmt(customer_id, everything))
    return render_template("stock/index.html", pagination=pages, counts={} if state else stock.lot_counts([x.id for x in pages.items]),
                           state=state, states=stock.STATES, state_of=stock.state_of, symptoms=stock.symptoms,
                           totals=stock.totals(customer_id), partner_stock=stock.partner_totals(customer_id), customer_id=customer_id, everything=everything,
                           companies=customer_services.companies(customer_id))


@bp.get("/stock/lots/<int:lot_id>")
@require_permission("repairs", "view")
def lot(lot_id: int):
    """ทุกเครื่องในล็อต + เลือกเครื่องเพื่อส่งต่อ / รับคืน / ส่งคืนบริษัท"""
    try:
        row = stock.get_lot(lot_id)
    except NotFound:
        abort(404)
    units = stock.lot_units(lot_id)
    state = request.args.get("state") if request.args.get("state") in stock.STATES else None
    return render_template("stock/lot.html", lot=row, counts=stock.lot_counts([lot_id])[lot_id], state=state,
                           units=[(r, s) for r, s in units if state in (None, s)], states=stock.STATES,
                           missing=[r for r, s in units if s not in (stock.FIXED, stock.RETURNED)],
                           moves=paginate(stock.moves_stmt(lot_id=lot_id)), kinds=stock.KINDS, symptoms=stock.symptoms,
                           partners=stock.partner_names(), form=FlaskForm())


@bp.get("/stock/log")
@require_permission("repairs", "view")
def log():
    """ตารางการเคลื่อนไหวทั้งหมด (รับเข้า ส่งต่อ รับคืน ส่งคืน เคลม)"""
    customer_id, kind = request.args.get("customer_id", type=int), request.args.get("kind")
    return render_template("stock/log.html", pagination=paginate(stock.moves_stmt(kind, customer_id)), kinds=stock.KINDS,
                           kind=kind, customer_id=customer_id, companies=customer_services.companies(customer_id))


@bp.get("/stock/docs/<code>.xlsx")
@require_permission("repairs", "view")
def document(code: str):
    if not re.fullmatch(r"(PT|RT)\d{4}-\d{4,}", code):
        abort(404)
    try:
        data = stock.document_xlsx(stock.document(code))
    except NotFound:
        abort(404)
    return Response(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{code}.xlsx"'})


def _run(back: str, fn):
    """ทำรายการแล้วกลับหน้าเดิม — fn คืนข้อความสำเร็จ"""
    if not FlaskForm().validate_on_submit():
        flash("แบบฟอร์มหมดอายุ กรุณาลองใหม่", "warning")
    else:
        try:
            flash(fn(), "success")
        except ServiceError as e:
            flash(e.message, "danger")
    return redirect(back)


@bp.post("/stock/action")
@require_permission("repairs", "edit")
def action():
    lot_id, repair_id = request.form.get("lot_id", type=int), request.form.get("repair_id", type=int)
    back = (url_for("stock.lot", lot_id=lot_id) if lot_id
            else url_for("repairs.detail", repair_id=repair_id) if repair_id else url_for("stock.index"))
    ids = [i for v in request.form.getlist("repair_ids") if (i := to_id(v)) is not None]
    if repair_id and not lot_id:
        ids = [repair_id]
    note, what = request.form.get("note"), request.form.get("action")

    def run():
        if what == "send":
            doc, n = stock.send_to_partner(ids, request.form.get("partner_name"), note, current_user.id)
            return f"ส่งต่อแล้ว {n} เครื่อง เลขใบส่ง {doc}"
        if what == "receive":
            return f"รับคืนจากร้านแล้ว {stock.receive_from_partner(ids, note, current_user.id)} เครื่อง"
        if what == "return_lot" and lot_id:
            doc, n = stock.return_to_company(stock.returnable_ids(lot_id), note, current_user.id)
            return f"ส่งคืนบริษัทแล้ว {n} เครื่อง เลขใบส่งคืน {doc}"
        if what == "return":
            doc, n = stock.return_to_company(ids, note, current_user.id)
            return f"ส่งคืนบริษัทแล้ว {n} เครื่อง เลขใบส่งคืน {doc}"
        raise ServiceError("ไม่รู้จักรายการที่เลือก")
    return _run(back, run)


def _repair(repair_id: int) -> str:
    if db.session.get(Repair, repair_id) is None:
        abort(404)
    return url_for("repairs.detail", repair_id=repair_id)


@bp.post("/repairs/<int:repair_id>/undo-return")
@require_permission("repairs", "edit")
def undo_return(repair_id: int):
    def run():
        stock.undo_return(repair_id, current_user.id, can("repairs", "approve"))
        return "ยกเลิกการส่งคืนแล้ว"
    return _run(_repair(repair_id), run)


@bp.post("/repairs/<int:repair_id>/claims")
@require_permission("repairs", "edit")
def open_claim(repair_id: int):
    def run():
        claims.open_claim(repair_id, request.form.get("symptom"), current_user.id)
        return "เปิดเคลมแล้ว"
    return _run(_repair(repair_id) + "#claim", run)


@bp.post("/repairs/<int:repair_id>/claims/<int:claim_id>")
@require_permission("repairs", "edit")
def save_claim(repair_id: int, claim_id: int):
    """บันทึกอาการ / หมายเหตุ / รูปของรอบเคลม และปิดเคลม (ถ้ากดปุ่มปิด)"""
    def run():
        if request.form.get("action") == "close":  # ตรวจก่อนบันทึก จะได้ไม่บันทึกครึ่งเดียว
            services.need_closer(request.form.get("closer_id", type=int))
        faults = [i for v in request.form.getlist("claim_faults") if (i := to_id(v)) is not None]
        files = [f for f in request.files.getlist("claim_files") if f and f.filename]
        prepared = services.prepare_media(files) if files else []
        claims.save_claim(repair_id, claim_id, faults, request.form.get("claim_note"), current_user.id)
        if prepared:
            services.save_media(repair_id, prepared, current_user.id, claim_id=claim_id)
        if request.form.get("action") != "close":
            return "บันทึกเคลมแล้ว"
        claim = claims.close_claim(repair_id, claim_id, request.form.get("outcome", ""), request.form.get("close_note"),
                                   request.form.get("closer_id", type=int), current_user.id)
        if claim.new_repair:
            return f"ปิดเคลมแล้ว และเปิดงานซ่อมใหม่ {claim.new_repair.repair_code}"
        return "ปิดเคลมแล้ว"
    return _run(_repair(repair_id) + "#claim", run)
