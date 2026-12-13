"""Error handlers — ตอบเป็น HTML หรือ JSON ตามชนิด request และไม่เปิดเผยรายละเอียดภายใน"""
from __future__ import annotations

from flask import Flask, g, jsonify, render_template, request
from flask_wtf.csrf import CSRFError
from werkzeug.exceptions import HTTPException

MESSAGES = {
    400: "คำขอไม่ถูกต้อง",
    401: "กรุณาเข้าสู่ระบบ",
    403: "คุณไม่มีสิทธิ์เข้าถึงส่วนนี้",
    404: "ไม่พบหน้าที่ต้องการ",
    405: "ไม่รองรับวิธีการเรียกนี้",
    413: "ไฟล์มีขนาดใหญ่เกินกำหนด",
    429: "มีการเรียกใช้งานถี่เกินไป กรุณารอสักครู่แล้วลองใหม่",
    500: "เกิดข้อผิดพลาดในระบบ",
}


def _wants_json() -> bool:
    if request.is_json or request.path.startswith("/api/"):
        return True
    best = request.accept_mimetypes.best_match(["application/json", "text/html"])
    return best == "application/json" and request.accept_mimetypes[best] > request.accept_mimetypes["text/html"]


def _respond(code: int, message: str | None = None):
    message = message or MESSAGES.get(code, "เกิดข้อผิดพลาด")
    request_id = g.get("request_id")
    if _wants_json():
        return jsonify(error=message, status=code, request_id=request_id), code
    return render_template("errors/error.html", code=code, message=message, request_id=request_id), code


def init_errors(app: Flask) -> None:
    @app.errorhandler(CSRFError)
    def _csrf(e):
        return _respond(400, "แบบฟอร์มหมดอายุหรือไม่ถูกต้อง กรุณาโหลดหน้าใหม่แล้วลองอีกครั้ง")

    @app.errorhandler(HTTPException)
    def _http(e: HTTPException):
        return _respond(e.code or 500)

    @app.errorhandler(Exception)
    def _unhandled(e: Exception):
        app.logger.exception("Unhandled error request_id=%s path=%s", g.get("request_id"), request.path)
        return _respond(500)
