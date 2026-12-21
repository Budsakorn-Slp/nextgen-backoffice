"""Unit test — ฟังก์ชันล้วน ไม่แตะฐานข้อมูล (รันเร็ว: pytest -m unit)

ปิด fixture `clean_db` (autouse ใน tests/conftest.py ที่ล้างฐานข้อมูลก่อนทุกเทสต์) สำหรับโฟลเดอร์นี้
"""
from __future__ import annotations

import pytest
from flask import Flask


@pytest.fixture(autouse=True)
def clean_db():
    yield


@pytest.fixture
def bare_app():
    """แอป Flask เปล่า (ไม่มีฐานข้อมูล) สำหรับฟังก์ชันที่อ่าน current_app.config"""
    app = Flask(__name__)
    app.config.update(ARGON2_TIME_COST=1, ARGON2_MEMORY_COST=8192, ARGON2_PARALLELISM=1,
                      PASSWORD_MIN_LENGTH=4, APP_TIMEZONE="Asia/Bangkok", SECRET_KEY="unit")
    with app.app_context():
        yield app
