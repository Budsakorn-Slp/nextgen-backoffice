"""Database helpers"""
from __future__ import annotations

from contextlib import contextmanager

from app.extensions import db


@contextmanager
def transaction():
    """commit เมื่อสำเร็จ / rollback ทั้งหมดเมื่อเกิด exception

    ใช้ใน service layer เพื่อให้ข้อมูลที่เกี่ยวข้องกัน (เช่น ข้อมูลหลัก + audit log)
    ถูกบันทึกพร้อมกันหรือไม่ถูกบันทึกเลย
    """
    try:
        yield db.session
        db.session.commit()
    except BaseException:
        db.session.rollback()
        raise
