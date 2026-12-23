"""Request hooks ด้านความปลอดภัย: request id, security headers, บังคับเปลี่ยนรหัสผ่าน"""
from __future__ import annotations

import uuid
from urllib.parse import urlsplit

from flask import Flask, g, redirect, request, session, url_for
from flask.sessions import SecureCookieSessionInterface
from flask_login import current_user

# endpoint ที่เข้าได้แม้ผู้ใช้ยังต้องเปลี่ยนรหัสผ่าน
_ALLOWED_WHEN_MUST_CHANGE = {"auth.change_password", "auth.logout", "static"}

CSP = "; ".join(
    [
        "default-src 'self'",
        "img-src 'self' data: blob: https://*.r2.cloudflarestorage.com",
        "media-src 'self' blob: https://*.r2.cloudflarestorage.com",
        "style-src 'self'",
        "script-src 'self'",
        "font-src 'self'",
        "connect-src 'self'",
        "frame-ancestors 'none'",
        "form-action 'self'",
        "base-uri 'self'",
        "object-src 'none'",
    ]
)


def safe_next(target: str | None) -> str | None:
    """ปลายทางหลัง login / เปลี่ยนภาษา: อนุญาตเฉพาะ path ภายในระบบ (กัน open redirect)

    เบราว์เซอร์มอง /\\evil.com และ /<Tab>/evil.com เป็น //evil.com → ตัดทิ้งทั้ง backslash และอักขระควบคุม
    """
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in target):
        return None
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return None
    return target


# ชื่อที่ url_for ใช้เอง — ถ้ามากับ URL ของผู้ใช้แล้วส่งต่อตรง ๆ หน้าจะพัง (500) หรือเปลี่ยนลิงก์ทั้งหน้าได้
_URL_FOR_NAMES = {"endpoint", "_anchor", "_method", "_scheme", "_external"}


def link_args(args, *skip: str) -> dict:
    """query string ของหน้านี้ → ส่งต่อให้ url_for(**…) ได้อย่างปลอดภัย (skip = ชื่อที่ผู้เรียกใส่เองอยู่แล้ว)"""
    return {k: v for k, v in args.items() if k not in _URL_FOR_NAMES and k not in skip}


def to_id(value) -> int | None:
    """รหัสจากฟอร์ม / URL → int · ไม่ใช่เลข 0–9 ล้วน (เช่น "²" ที่ isdigit() ผ่านแต่ int() พัง) หรือยาวเกิน BIGINT = None"""
    text = str(value or "").strip()
    return int(text) if text.isascii() and text.isdigit() and len(text) < 19 else None


_ASSETS = {"static", "i18n_js"}  # ไฟล์ประกอบหน้า ไม่ต้องเริ่ม session


class PageSessionInterface(SecureCookieSessionInterface):
    """ต่ออายุคุกกี้ session เฉพาะตอนเปิดหน้าเว็บ / ส่งฟอร์ม ไม่ใช่ตอนโหลดฟอนต์ รูป หรือ JSON

    ไฟล์พวกนี้โหลดพร้อมกันหลายไฟล์ ถ้าตอบช้ากว่าหน้าใหม่ คุกกี้เก่าจะทับคุกกี้ใหม่ → "แบบฟอร์มหมดอายุ" หลัง login
    """

    def save_session(self, app, session, response):
        if not session.modified and request.method in ("GET", "HEAD") and response.mimetype != "text/html":
            if session.accessed and request.endpoint != "static":  # static เหมือนกันทุกคน — Vary: Cookie ทำให้ cache ใช้ไม่ได้
                response.vary.add("Cookie")
            return
        super().save_session(app, session, response)


def init_security(app: Flask) -> None:
    app.session_interface = PageSessionInterface()

    @app.before_request
    def _assign_request_id():
        g.request_id = request.headers.get("X-Request-ID", "")[:36] or str(uuid.uuid4())

    @app.before_request
    def _session_policy():
        # session หมดอายุตาม PERMANENT_SESSION_LIFETIME (นับจากการใช้งานล่าสุด)
        # (ตั้งซ้ำ = นับว่า session เปลี่ยน แล้วส่งคุกกี้ทุกครั้ง จึงตั้งเฉพาะครั้งแรก)
        if request.endpoint not in _ASSETS and not session.permanent:
            session.permanent = True

    @app.before_request
    def _force_password_change():
        if (
            request.endpoint not in _ALLOWED_WHEN_MUST_CHANGE  # เช็กก่อน: ไฟล์ static ไม่ต้องอ่าน session / DB
            and current_user.is_authenticated
            and current_user.must_change_password
        ):
            return redirect(url_for("auth.change_password"))
        return None

    @app.after_request
    def _security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
        response.headers["X-Request-ID"] = g.get("request_id", "")
        if request.endpoint != "static" and current_user.is_authenticated:
            # หน้าที่ login แล้วห้าม cache (กันข้อมูลค้างใน browser/proxy) · static ไม่มีข้อมูลลูกค้า ใช้ cache ได้
            response.headers["Cache-Control"] = "no-store"
        if not app.debug and request.is_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response
