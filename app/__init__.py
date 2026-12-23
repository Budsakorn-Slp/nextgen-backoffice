"""App factory"""
from __future__ import annotations

import os

from flask import Flask, request
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import get_config
from app.extensions import csrf, db, limiter, login_manager, migrate


def create_app(config_name: str | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(get_config(config_name))

    if not app.config.get("SECRET_KEY"):
        raise RuntimeError("SECRET_KEY ยังไม่ได้ตั้งค่าใน .env")

    # อยู่หลัง Nginx: เชื่อ X-Forwarded-* ตามจำนวน proxy ที่กำหนด
    proxies = int(os.getenv("TRUSTED_PROXY_COUNT", "0") or 0)
    if proxies:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies, x_proto=proxies, x_host=proxies)

    # ---- extensions ----
    db.init_app(app)
    from app import models as _models  # noqa: F401  (ลงทะเบียน model ทั้งหมด)

    migrate.init_app(app, db, compare_type=True)
    csrf.init_app(app)
    limiter.init_app(app)
    login_manager.init_app(app)

    # ---- core ----
    from app.core.errors import init_errors
    from app.core.logging_setup import init_logging
    from app.core.security import init_security
    from app.core.i18n import init_i18n
    from app.core.template_helpers import init_template_helpers

    init_logging(app)
    init_security(app)
    init_errors(app)
    init_template_helpers(app)
    init_i18n(app)
    _static_cache_busting(app)

    # ---- modules ----
    from app.modules import register_modules

    register_modules(app)

    from app.modules.repairs.log_retention import init_log_retention

    init_log_retention(app)

    # ---- CLI ----
    from app.cli import register_cli

    register_cli(app)

    return app


def _static_cache_busting(app: Flask) -> None:
    """ต่อ ?v=<เวลาแก้ไขไฟล์> ท้าย URL ไฟล์ static — deploy แล้วเบราว์เซอร์/Nginx ไม่ใช้ CSS/JS เก่า"""
    cache: dict[str, int] = {}

    @app.url_defaults
    def _add_version(endpoint, values):
        if endpoint != "static" or "filename" not in values or "v" in values:
            return
        name = values["filename"]
        if app.debug or name not in cache:
            try:
                cache[name] = int(os.stat(os.path.join(app.static_folder, name)).st_mtime)
            except OSError:
                return
        values["v"] = cache[name]

    @app.after_request
    def _cache_static(resp):
        """ไฟล์ static ไม่ต้องถามเซิร์ฟเวอร์ซ้ำทุกหน้า (หน้าถัดไปขึ้นเร็ว ฟอนต์ไม่กระพริบ)
        — เฉพาะ URL ที่ ?v= ตรงกับไฟล์ตอนนี้ (ไฟล์เปลี่ยน = URL เปลี่ยน) และฟอนต์ ซึ่งไม่เคยแก้"""
        if request.endpoint != "static" or resp.status_code not in (200, 304):
            return resp
        name = (request.view_args or {}).get("filename", "")
        if name.endswith(".woff2"):
            resp.headers["Cache-Control"] = "public, max-age=2592000"
        elif request.args.get("v"):
            try:
                current = int(os.stat(os.path.join(app.static_folder, name)).st_mtime)
            except OSError:
                return resp
            if request.args["v"] == str(current):
                resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp
