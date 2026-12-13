"""ลงทะเบียน blueprint ของทุกโมดูล — เพิ่มโมดูลใหม่ที่นี่"""
from flask import Flask


def register_modules(app: Flask) -> None:
    from app.modules.audit.routes import bp as audit_bp
    from app.modules.auth.routes import bp as auth_bp
    from app.modules.home.routes import bp as home_bp
    from app.modules.rbac.routes import bp as rbac_bp
    from app.modules.settings.routes import bp as settings_bp
    from app.modules.users.routes import bp as users_bp

    for bp in (auth_bp, home_bp, users_bp, rbac_bp, settings_bp, audit_bp):
        app.register_blueprint(bp)
