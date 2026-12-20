"""ลงทะเบียน blueprint ของทุกโมดูล — เพิ่มโมดูลใหม่ที่นี่"""
from flask import Flask


def register_modules(app: Flask) -> None:
    from app.modules.audit.routes import bp as audit_bp
    from app.modules.auth.routes import bp as auth_bp
    from app.modules.customers.routes import bp as customers_bp
    from app.modules.devices.routes import bp as devices_bp
    from app.modules.home.routes import bp as home_bp
    from app.modules.master_data.routes import bp as master_bp
    from app.modules.rbac.routes import bp as rbac_bp
    from app.modules.repairs.routes import bp as repairs_bp
    from app.modules.repairs.share import bp as share_bp
    from app.modules.repairs.stock_routes import bp as stock_bp
    from app.modules.settings.routes import bp as settings_bp
    from app.modules.users.routes import bp as users_bp
    from app.modules.wages.routes import bp as wages_bp

    for bp in (auth_bp, home_bp, users_bp, rbac_bp, settings_bp, audit_bp, customers_bp, devices_bp, master_bp, repairs_bp,
               share_bp, wages_bp, stock_bp):
        app.register_blueprint(bp)
