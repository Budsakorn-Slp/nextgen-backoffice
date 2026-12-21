"""Performance — ใส่ข้อมูลจำนวนมากครั้งเดียวต่อไฟล์ (ไม่ล้างฐานข้อมูลก่อนทุกเทสต์)"""
from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def clean_db():
    yield


PERF_JOBS = int(os.getenv("PERF_JOBS", "2000"))
