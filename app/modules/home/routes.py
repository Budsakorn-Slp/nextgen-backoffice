from __future__ import annotations

from flask import Blueprint, render_template
from flask_login import login_required

bp = Blueprint("home", __name__, template_folder="templates")


@bp.get("/")
@login_required
def index():
    # Dashboard จริงจะทำใน Phase 4 — ตอนนี้แสดงทางลัดตามสิทธิ์ของผู้ใช้
    return render_template("home/index.html")


@bp.get("/healthz")
def healthz():
    """health check สำหรับ load balancer / monitoring (ไม่เปิดเผยข้อมูลภายใน)"""
    from sqlalchemy import text

    from app.extensions import db

    try:
        db.session.execute(text("SELECT 1"))
        return {"status": "ok"}, 200
    except Exception:
        return {"status": "db_error"}, 503
