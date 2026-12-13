"""Declarative base, naming convention และ mixin ที่ทุก model ใช้ร่วมกัน"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import MetaData
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.timeutil import utcnow

# ชื่อ constraint คงที่ ทำให้ migration อ่านง่ายและ drop/alter ได้แน่นอน
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# เวลาเก็บเป็น UTC (naive) ความละเอียดระดับ microsecond
UtcDateTime = DATETIME(fsp=6)


class Base(DeclarativeBase):
    # หมายเหตุ: ทุกคอลัมน์ datetime ต้องระบุ mapped_column(UtcDateTime) เอง
    # (Flask-SQLAlchemy 3.1 + SQLAlchemy 2.1 ไม่รองรับ type_annotation_map บน base)
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
