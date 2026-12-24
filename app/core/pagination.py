"""Server-side pagination (ค่าเริ่มต้นหน้าละ PER_PAGE_DEFAULT รายการ)"""
from __future__ import annotations

from typing import Any

from flask import current_app, request
from flask_sqlalchemy.pagination import Pagination
from sqlalchemy import Select

from app.extensions import db


PAGE_MAX = 1_000_000  # เลขหน้าใน URL ใหญ่เกิน BIGINT ทำให้ฐานข้อมูล error


def get_page_args(param: str = "page", default: int | None = None) -> tuple[int, int]:
    default = default or current_app.config["PER_PAGE_DEFAULT"]
    maximum = current_app.config["PER_PAGE_MAX"]
    page = request.args.get(param, 1, type=int) or 1
    per_page = request.args.get("per_page", default, type=int) or default
    return min(max(page, 1), PAGE_MAX), min(max(per_page, 1), maximum)


def paginate(stmt: Select, param: str = "page", per_page: int | None = None):
    """param = ชื่อ query param ของเลขหน้า (หน้าที่มีหลายตารางใช้คนละชื่อ)"""
    page, per_page = get_page_args(param, per_page)
    result = db.paginate(stmt, page=page, per_page=per_page, error_out=False, count=True)
    if result.total and page > result.pages:  # เลขหน้าเกิน (เช่น ลบรายการสุดท้ายของหน้า) → หน้าสุดท้ายที่มีข้อมูล
        result = db.paginate(stmt, page=result.pages, per_page=per_page, error_out=False, count=True)
    return result


class ListPagination(Pagination):
    """แบ่งหน้าให้รายการที่อยู่ในหน่วยความจำแล้ว (ใช้กับ pager macro ได้เหมือนกัน)"""

    def _query_items(self) -> list[Any]:
        return self._query_args["rows"][self._query_offset:self._query_offset + self.per_page]

    def _query_count(self) -> int:
        return len(self._query_args["rows"])


def paginate_list(rows: list, param: str = "page", per_page: int | None = None) -> ListPagination:
    """per_page = ค่าเริ่มต้นของหน้านี้ (?per_page= ใน URL ยังใช้แทนได้)"""
    page, per_page = get_page_args(param, per_page)
    last = max((len(rows) + per_page - 1) // per_page, 1)
    return ListPagination(page=min(page, last), per_page=per_page, error_out=False, rows=rows)
