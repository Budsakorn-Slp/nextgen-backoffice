"""Jinja filters / globals ที่ใช้ทุกหน้า"""
from __future__ import annotations

import json
from urllib.parse import urlencode

from flask import Flask, current_app, request

from app.core import timeutil
from app.core.permissions_catalog import ACTION_LABELS, MODULES
from app.core.rbac import can


def init_template_helpers(app: Flask) -> None:
    tz = lambda: current_app.config["APP_TIMEZONE"]  # noqa: E731

    @app.template_filter("thai_date")
    def _thai_date(value):
        return timeutil.format_thai_date(value, tz())

    @app.template_filter("thai_datetime")
    def _thai_datetime(value, seconds=False):
        return timeutil.format_thai_datetime(value, tz(), seconds=seconds)

    @app.template_filter("local_date")
    def _local_date(value):
        """datetime UTC → date ตามเวลาไทย (ใช้คำนวณอายุงาน)"""
        return timeutil.to_local(value).date() if value else None

    @app.template_filter("audit_value")
    def _audit_value(value):
        if value is None or value == "":
            return "—"
        if isinstance(value, bool):
            return "ใช่" if value else "ไม่ใช่"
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

    app.jinja_env.globals.update(
        can=can,
        url_with=url_with,
        MODULES=MODULES,
        ACTION_LABELS=ACTION_LABELS,
    )
