"""Request hooks ด้านความปลอดภัย: request id, security headers, บังคับเปลี่ยนรหัสผ่าน"""
from __future__ import annotations

import uuid
from urllib.parse import urlsplit

from flask import Flask, g, redirect, request, session, url_for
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


def init_security(app: Flask) -> None:
    @app.before_request
    def _assign_request_id():
        g.request_id = request.headers.get("X-Request-ID", "")[:36] or str(uuid.uuid4())

    @app.before_request
    def _session_policy():
        # session หมดอายุตาม PERMANENT_SESSION_LIFETIME (นับจากการใช้งานล่าสุด)
        session.permanent = True

    @app.before_request
    def _force_password_change():
        if (
            current_user.is_authenticated
            and current_user.must_change_password
            and request.endpoint not in _ALLOWED_WHEN_MUST_CHANGE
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
        if current_user.is_authenticated:
            # หน้าที่ login แล้วห้าม cache (กันข้อมูลค้างใน browser/proxy)
            response.headers["Cache-Control"] = "no-store"
        if not app.debug and request.is_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response
