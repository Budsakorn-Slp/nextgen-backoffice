from __future__ import annotations

from urllib.parse import urlsplit

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.core.exceptions import ServiceError
from app.extensions import limiter, login_manager
from app.modules.auth import services
from app.modules.auth.forms import ChangePasswordForm, LoginForm

bp = Blueprint("auth", __name__, template_folder="templates")

login_manager.login_view = "auth.login"
login_manager.login_message = "กรุณาเข้าสู่ระบบก่อนใช้งาน"
login_manager.login_message_category = "warning"
login_manager.session_protection = "basic"


@login_manager.unauthorized_handler
def _unauthorized():
    """API ตอบ 401 เป็น JSON, หน้าเว็บ redirect ไป login"""
    if request.path.startswith("/api/"):
        return {"error": "กรุณาเข้าสู่ระบบ"}, 401
    flash("กรุณาเข้าสู่ระบบก่อนใช้งาน", "warning")
    next_path = request.full_path if request.query_string else request.path
    return redirect(url_for("auth.login", next=next_path))


def _safe_next(target: str | None) -> str | None:
    """อนุญาตเฉพาะ path ภายในระบบ (กัน open redirect)"""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return None
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return None
    return target


def _client() -> tuple[str | None, str | None]:
    return request.remote_addr, request.user_agent.string


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit(lambda: current_app.config["LOGIN_RATE_LIMIT"], methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("home.index"))

    form = LoginForm()
    if form.validate_on_submit():
        ip, ua = _client()
        user = services.authenticate(form.username.data, form.password.data, ip=ip, ua=ua)
        if user is None:
            flash(services.GENERIC_LOGIN_ERROR, "danger")
            return render_template("auth/login.html", form=form), 401

        next_url = _safe_next(request.args.get("next"))
        session.clear()  # เริ่ม session ใหม่หลัง login
        login_user(user)
        if user.must_change_password:
            flash("กรุณาตั้งรหัสผ่านใหม่ก่อนเริ่มใช้งาน", "warning")
            return redirect(url_for("auth.change_password"))
        return redirect(next_url or url_for("home.index"))

    return render_template("auth/login.html", form=form), (400 if form.errors else 200)


@bp.post("/logout")
@login_required
def logout():
    ip, ua = _client()
    services.record_logout(current_user._get_current_object(), ip=ip, ua=ua)
    logout_user()
    session.clear()
    flash("ออกจากระบบแล้ว", "info")
    return redirect(url_for("auth.login"))


@bp.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    form = ChangePasswordForm()
    if form.validate_on_submit():
        try:
            user = services.change_own_password(
                current_user._get_current_object(), form.current_password.data, form.new_password.data
            )
        except ServiceError as e:
            field = getattr(form, e.field, None) if e.field else None
            if field is not None:
                field.errors.append(e.message)
            else:
                flash(e.message, "danger")
            return render_template("auth/change_password.html", form=form), 400
        # session_version เปลี่ยนแล้ว — login ใหม่ใน session นี้ ส่วน session อื่นจะหลุด
        session.clear()
        login_user(user)
        flash("เปลี่ยนรหัสผ่านเรียบร้อยแล้ว", "success")
        return redirect(url_for("home.index"))
    return render_template("auth/change_password.html", form=form), (400 if form.errors else 200)
