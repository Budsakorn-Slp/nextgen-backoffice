"""Jinja filters / globals ที่ใช้ทุกหน้า"""
from __future__ import annotations

import json
from urllib.parse import urlencode

from flask import Flask, current_app, request

from app.core import timeutil
from app.core.i18n import current_lang, translate
from app.core.permissions_catalog import ACTION_LABELS, MODULES
from app.core.rbac import can


EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def init_template_helpers(app: Flask) -> None:
    tz = lambda: current_app.config["APP_TIMEZONE"]  # noqa: E731

    def _ce(text: str) -> str:
        """ภาษาอื่นที่ไม่ใช่ไทย → ปี ค.ศ. (dd/mm/yyyy)"""
        if current_lang() == "th" or len(text) < 10 or not text[6:10].isdigit():
            return text
        return text[:6] + str(int(text[6:10]) - timeutil.BE_OFFSET) + text[10:]

    @app.template_filter("thai_date")
    def _thai_date(value):
        return _ce(timeutil.format_thai_date(value, tz()))

    @app.template_filter("thai_datetime")
    def _thai_datetime(value, seconds=False):
        return _ce(timeutil.format_thai_datetime(value, tz(), seconds=seconds))

    @app.template_filter("thai_short")
    def _thai_short(value):
        """วันที่แบบสั้น เช่น 14 ธ.ค. (เวลาไทย)"""
        if not value:
            return "-"
        d = timeutil.to_local(value) if hasattr(value, "hour") else value
        lang = current_lang()
        if lang == "zh":
            return f"{d.month}月{d.day}日"
        if lang == "en":
            return f"{d.day} {EN_MONTHS[d.month - 1]}"
        months = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
        return f"{d.day} {months[d.month - 1]}"

    @app.template_filter("local_date")
    def _local_date(value):
        """datetime UTC → date ตามเวลาไทย (ใช้คำนวณอายุงาน)"""
        return timeutil.to_local(value).date() if value else None

    from app.core import audit_view
    app.jinja_env.globals.update(audit_changes=audit_view.changes, audit_place=audit_view.place)

    @app.template_filter("audit_value")
    def _audit_value(value):
        if value is None or value == "":
            return "—"
        if isinstance(value, bool):
            return translate("ใช่" if value else "ไม่ใช่")
        if isinstance(value, (list, dict)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)

    def url_with(**changes) -> str:
        """URL หน้าปัจจุบันโดยเปลี่ยนเฉพาะบาง query param (ใช้กับ pagination/filter)"""
        args = request.args.to_dict(flat=True)
        for k, v in changes.items():
            if v is None or v == "":
                args.pop(k, None)
            else:
                args[k] = v
        query = urlencode(args)
        return f"{request.path}?{query}" if query else request.path

    @app.context_processor
    def _inject_now():
        return {"now_utc": timeutil.utcnow()}

    def last_edits(entity_type: str, items) -> dict:
        """{id: AuditLog ล่าสุด} ของรายการที่แสดงในหน้า — ใช้บอกว่าใครเพิ่ม/แก้ล่าสุด"""
        from sqlalchemy import func, select

        from app.extensions import db
        from app.modules.audit.models import AuditLog

        ids = [str(getattr(i, "id", i)) for i in items]
        if not ids:
            return {}
        latest = (select(func.max(AuditLog.id)).where(AuditLog.entity_type == entity_type, AuditLog.entity_id.in_(ids))
                  .group_by(AuditLog.entity_id))
        rows = db.session.execute(select(AuditLog).where(AuditLog.id.in_(latest))).unique().scalars()
        return {int(r.entity_id): r for r in rows}

    app.jinja_env.globals.update(
        can=can,
        last_edits=last_edits,
        url_with=url_with,
        MODULES=MODULES,
        ACTION_LABELS=ACTION_LABELS,
    )
