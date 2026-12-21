"""หน้าใบตรวจรับเครื่องที่บริษัทเปิดจากลิงก์ (ไม่ต้องเข้าสู่ระบบ · อ่านอย่างเดียว · ไม่มีราคา)"""
from __future__ import annotations

from flask import Blueprint, Response, render_template, request
from flask_login import current_user

from app.core.pagination import paginate_list
from app.extensions import limiter
from app.modules.repairs import export, intake_pdf, intake_report
from app.modules.repairs.routes import send_attachment
from app.modules.settings import companies as issuers

bp = Blueprint("share", __name__, url_prefix="/s")


@bp.after_request
def _private(response):
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "no-referrer"
    if "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


def _gone():
    return render_template("repairs/share.html", link=None), 404


@bp.get("/<token>")
@limiter.limit("120/minute")
def view(token: str):
    link = intake_report.open_link(token)
    if link is None:
        return _gone()
    everyone = intake_report.link_repairs(link)
    q = request.args.get("q", "")[:100]
    found = intake_report.search(everyone, q)
    page = paginate_list(found)
    html = render_template("repairs/share.html", link=link, token=token, q=q, total=len(everyone), pagination=page,
                           first=(page.page - 1) * page.per_page + 1, devices=intake_report.devices(page.items),
                           found=found, order={r.id: i for i, r in enumerate(everyone, 1)}, info=intake_report.doc_info(everyone), company=issuers.for_document(None))
    if not current_user.is_authenticated and "page" not in request.args and not q:  # นับเฉพาะคนนอกที่เปิดลิงก์
        intake_report.viewed(link)
    return html


@bp.get("/<token>/media/<int:attachment_id>")
@limiter.limit("1200/minute")
def media(token: str, attachment_id: int):
    link = intake_report.open_link(token)
    att = intake_report.link_media(link, attachment_id) if link else None
    if att is None:
        return _gone()
    return send_attachment(att, bool(request.args.get("thumb")))


@bp.get("/<token>/pdf")
@limiter.limit("6/minute")
def pdf(token: str):
    link = intake_report.open_link(token)
    repairs = intake_report.link_repairs(link) if link else []
    if not repairs:
        return _gone()
    return Response(intake_pdf.build(repairs), mimetype="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{export.filename("intake-report", "pdf")}"',
        "Cache-Control": "no-store"})
