"""Server-side pagination"""
from __future__ import annotations

from flask import current_app, request
from sqlalchemy import Select

from app.extensions import db


def get_page_args() -> tuple[int, int]:
    default = current_app.config["PER_PAGE_DEFAULT"]
    maximum = current_app.config["PER_PAGE_MAX"]
    page = request.args.get("page", 1, type=int) or 1
    per_page = request.args.get("per_page", default, type=int) or default
    return max(page, 1), min(max(per_page, 1), maximum)


def paginate(stmt: Select):
    page, per_page = get_page_args()
    return db.paginate(stmt, page=page, per_page=per_page, error_out=False, count=True)
