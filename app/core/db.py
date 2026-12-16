"""Database helpers"""
from __future__ import annotations

from contextlib import contextmanager

from app.extensions import db

_ATOMIC = "atomic_depth"


@contextmanager
def transaction():
    """commit เมื่อสำเร็จ / rollback ทั้งหมดเมื่อเกิด exception

    ใช้ใน service layer เพื่อให้ข้อมูลที่เกี่ยวข้องกัน (เช่น ข้อมูลหลัก + audit log)
    ถูกบันทึกพร้อมกันหรือไม่ถูกบันทึกเลย

    ถ้าอยู่ภายใน atomic() จะไม่ commit เอง — แค่ flush แล้วให้ atomic() commit/rollback ทีเดียว
    """
    if db.session.info.get(_ATOMIC):
        yield db.session
        db.session.flush()
        return
    try:
        yield db.session
        db.session.commit()
    except BaseException:
        db.session.rollback()
        raise


@contextmanager
def atomic():
    """รวมหลาย service call (ที่แต่ละตัวใช้ transaction()) ให้เป็น transaction เดียว

    เช่น รับเครื่อง = สร้างเครื่อง + สร้างงาน — ถ้าสร้างงานไม่สำเร็จ เครื่องที่เพิ่งสร้างต้องไม่ค้างอยู่
    """
    info = db.session.info
    if info.get(_ATOMIC):
        info[_ATOMIC] += 1
        try:
            yield db.session
        finally:
            info[_ATOMIC] -= 1
        return
    info[_ATOMIC] = 1
    try:
        yield db.session
        db.session.commit()
    except BaseException:
        db.session.rollback()
        raise
    finally:
        info.pop(_ATOMIC, None)
