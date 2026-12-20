"""การตั้งค่าแอป อ่านค่าจาก .env — ไม่ hard-code secret ในโค้ด"""
from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def _bool(name: str, default: bool = False) -> bool:
    value = _env(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    value = _env(name)
    return int(value) if value is not None else default


def _db_uri(db_name: str) -> str:
    user = quote_plus(_env("DB_USER", "") or "")
    password = quote_plus(_env("DB_PASSWORD", "") or "")
    host = _env("DB_HOST", "127.0.0.1")
    port = _env("DB_PORT", "3306")
    return f"mysql+pymysql://{user}:{password}@{host}:{port}/{db_name}?charset=utf8mb4"


class BaseConfig:
    SECRET_KEY = _env("SECRET_KEY")

    # ---- Database ----
    SQLALCHEMY_DATABASE_URI = _db_uri(_env("DB_NAME", "backoffice"))
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_size": _int("DB_POOL_SIZE", 10),
        "max_overflow": _int("DB_MAX_OVERFLOW", 20),
        "pool_recycle": 1800,      # ตัด connection เก่าก่อน MySQL wait_timeout
        "pool_pre_ping": True,     # ตรวจ connection ก่อนใช้งาน
        "connect_args": {"init_command": "SET time_zone = '+00:00'"},
    }

    # ---- Session / Cookie ----
    SESSION_COOKIE_NAME = "bo_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", True)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=_int("SESSION_HOURS", 8))
    REMEMBER_COOKIE_DURATION = timedelta(seconds=0)  # ไม่ใช้ remember-me

    # ---- CSRF ----
    WTF_CSRF_TIME_LIMIT = None  # token ผูกกับ session และหมดอายุพร้อม session

    # ---- Rate limit ----
    RATELIMIT_STORAGE_URI = _env("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_HEADERS_ENABLED = True
    LOGIN_RATE_LIMIT = _env("LOGIN_RATE_LIMIT", "10 per minute")

    # ---- Login policy ----
    LOGIN_MAX_FAILED = _int("LOGIN_MAX_FAILED", 5)
    LOGIN_LOCK_MINUTES = _int("LOGIN_LOCK_MINUTES", 15)
    PASSWORD_MIN_LENGTH = _int("PASSWORD_MIN_LENGTH", 4)  # ผู้ใช้ขอ 4 ตัวขึ้นไป (13/12/2569)
    ARGON2_TIME_COST = 3
    ARGON2_MEMORY_COST = 65536  # KiB
    ARGON2_PARALLELISM = 4

    # ---- Locale ----
    APP_TIMEZONE = _env("APP_TIMEZONE", "Asia/Bangkok")

    # ---- Upload / Storage ----
    # รูปต้นฉบับรับได้ถึงขนาดนี้ (ระบบย่อให้ไฟล์ที่เก็บไม่เกิน 6 MB) · วิดีโอ MP4/MOV ไม่เกิน 200 MB และ 1 นาที 30 วินาที
    UPLOAD_MAX_BYTES = _int("UPLOAD_MAX_BYTES", 30 * 1024 * 1024)
    VIDEO_MAX_BYTES = _int("VIDEO_MAX_BYTES", 200 * 1024 * 1024)
    # ทั้งคำขอ (หน้ารับเครื่องแนบรูปจากมือถือได้หลายรูปพร้อมกัน) — ขนาดต่อไฟล์ยังจำกัดด้วย UPLOAD_MAX_BYTES
    MAX_CONTENT_LENGTH = _int("MAX_REQUEST_BYTES", 260 * 1024 * 1024)
    # ช่องข้อความในฟอร์มรวมกัน (ตารางตัวอย่างก่อนนำเข้า 300 เครื่อง × 11 ช่อง ภาษาไทย ใหญ่กว่าค่าเริ่มต้น 500 KB)
    MAX_FORM_MEMORY_SIZE = 8 * 1024 * 1024
    STORAGE_BACKEND = _env("STORAGE_BACKEND", "local")
    # ---- OCR (Tesseract) — ว่าง = หาใน PATH / ตำแหน่งติดตั้งมาตรฐานของ Windows
    TESSERACT_CMD = _env("TESSERACT_CMD")
    OCR_TIMEOUT = _int("OCR_TIMEOUT", 30)
    LOCAL_STORAGE_PATH = str((BASE_DIR / (_env("LOCAL_STORAGE_PATH", "./instance/uploads") or "")).resolve())
    R2_ENDPOINT = _env("R2_ENDPOINT")
    R2_ACCESS_KEY_ID = _env("R2_ACCESS_KEY_ID")
    R2_SECRET_ACCESS_KEY = _env("R2_SECRET_ACCESS_KEY")
    R2_BUCKET = _env("R2_BUCKET")
    R2_PRESIGN_EXPIRES = _int("R2_PRESIGN_EXPIRES", 300)

    # ---- Pagination ----
    PER_PAGE_DEFAULT = 10
    PER_PAGE_MAX = 100

    # ---- Logging ----
    LOG_DIR = str(BASE_DIR / "logs")
    LOG_LEVEL = _env("LOG_LEVEL", "INFO")

    TESTING = False
    DEBUG = False


class DevelopmentConfig(BaseConfig):
    DEBUG = True
    TEMPLATES_AUTO_RELOAD = True  # `flask run` ปิด debug ทิ้ง ทำให้หน้าเว็บที่แก้ไม่ขึ้นจนกว่าจะเปิดเซิร์ฟเวอร์ใหม่
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)


class TestingConfig(BaseConfig):
    TESTING = True
    SECRET_KEY = "test-secret-key-not-for-production"
    SQLALCHEMY_DATABASE_URI = _db_uri(_env("TEST_DB_NAME", "backoffice_test"))
    SESSION_COOKIE_SECURE = False
    RATELIMIT_ENABLED = False
    # ลดต้นทุน hash เพื่อให้ test เร็ว (ใช้เฉพาะ test เท่านั้น)
    ARGON2_TIME_COST = 1
    ARGON2_MEMORY_COST = 8192
    ARGON2_PARALLELISM = 1
    STORAGE_BACKEND = "local"
    LOG_PURGE_AUTO = False  # ทดสอบเรียก purge เอง


class ProductionConfig(BaseConfig):
    SESSION_COOKIE_SECURE = True
    RATELIMIT_STORAGE_URI = _env("RATELIMIT_STORAGE_URI", "memory://")


CONFIGS = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}


def get_config(name: str | None = None) -> type[BaseConfig]:
    name = name or _env("FLASK_ENV", "production")
    return CONFIGS.get(name, ProductionConfig)
