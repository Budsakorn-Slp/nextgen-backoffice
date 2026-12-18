from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from app.core.exceptions import ServiceError
from app.core.forms import apply_service_error
from app.core.pagination import paginate
from app.core.rbac import is_super_admin, require_permission
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.auth.models import LoginLog
from app.modules.users import repository as repo
from app.modules.users import services
from app.modules.users.forms import ConfirmForm, ResetPasswordForm, UserCreateForm, UserEditForm
from app.modules.users.services import UserData

bp = Blueprint("users", __name__, url_prefix="/users", template_folder="templates")


def _actor():
    return current_user._get_current_object()


def _get_or_404(user_id: int):
    user = repo.get(user_id)
    if user is None:
        abort(404)
    return user


def _role_choices():
    return [(0, "— เลือกบทบาท —")] + [(r.id, r.name) for r in services.assignable_roles(_actor())]


@bp.get("")
@require_permission("users", "view")
def index():
    q = request.args.get("q", "").strip()
    role_id = request.args.get("role_id", type=int)
    status = request.args.get("status", "")
    pagination = paginate(repo.search_stmt(q=q or None, role_id=role_id, status=status or None))
    from app.modules.rbac.models import Role

    roles = db.session.execute(select(Role).order_by(Role.id)).scalars().all()
    return render_template("users/index.html", pagination=pagination, roles=roles,
                           filters={"q": q, "role_id": role_id, "status": status})


@bp.route("/new", methods=["GET", "POST"])
@require_permission("users", "create")
def create():
    form = UserCreateForm()
    form.role_id.choices = _role_choices()
    if form.validate_on_submit():
        try:
            user = services.create_user(
                UserData(username=form.username.data, full_name=form.full_name.data, email=form.email.data,
                         phone=form.phone.data, role_id=form.role_id.data),
                form.password.data,
                _actor(),
            )
        except ServiceError as e:
            apply_service_error(form, e)
            return render_template("users/form.html", form=form, user=None), 400
        flash(f"สร้างผู้ใช้ {user.username} แล้ว ผู้ใช้ต้องเปลี่ยนรหัสผ่านเมื่อเข้าสู่ระบบครั้งแรก", "success")
        return redirect(url_for("users.detail", user_id=user.id))
    return render_template("users/form.html", form=form, user=None), (400 if form.errors else 200)


@bp.get("/<int:user_id>")
@require_permission("users", "view")
def detail(user_id: int):
    user = _get_or_404(user_id)
    logins = db.session.execute(
        select(LoginLog).where(LoginLog.user_id == user.id).order_by(LoginLog.id.desc()).limit(10)
    ).scalars().all()
    history = db.session.execute(
        select(AuditLog).where(AuditLog.entity_type == "user", AuditLog.entity_id == str(user.id))
        .order_by(AuditLog.id.desc()).limit(20)
    ).scalars().all()
    return render_template("users/detail.html", user=user, logins=logins, history=history,
                           reset_form=ResetPasswordForm(), confirm_form=ConfirmForm(),
                           can_delete=is_super_admin() and user.id != current_user.id and user.deleted_at is None)


@bp.route("/<int:user_id>/edit", methods=["GET", "POST"])
@require_permission("users", "edit")
def edit(user_id: int):
    user = _get_or_404(user_id)
    form = UserEditForm(obj=user)
    form.role_id.choices = _role_choices()
    if user.role_id not in {c[0] for c in form.role_id.choices}:
        form.role_id.choices.append((user.role_id, user.role.name))
    if form.validate_on_submit():
        try:
            services.update_user(
                user.id,
                UserData(full_name=form.full_name.data, email=form.email.data, phone=form.phone.data,
                         role_id=form.role_id.data),
                _actor(),
            )
        except ServiceError as e:
            apply_service_error(form, e)
            return render_template("users/form.html", form=form, user=user), 400
        flash("บันทึกข้อมูลผู้ใช้แล้ว", "success")
        return redirect(url_for("users.detail", user_id=user.id))
    return render_template("users/form.html", form=form, user=user), (400 if form.errors else 200)


@bp.post("/<int:user_id>/active")
@require_permission("users", "edit")
def set_active(user_id: int):
    _get_or_404(user_id)
    form = ConfirmForm()
    if not form.validate_on_submit():
        abort(400)
    active = request.form.get("active") == "1"
    try:
        user = services.set_active(user_id, active, _actor())
        flash(f"{'เปิด' if active else 'ปิด'}การใช้งาน {user.username} แล้ว", "success")
    except ServiceError as e:
        flash(e.message, "danger")
    return redirect(url_for("users.detail", user_id=user_id))


@bp.post("/<int:user_id>/reset-password")
@require_permission("users", "edit")
def reset_password(user_id: int):
    user = _get_or_404(user_id)
    form = ResetPasswordForm()
    if form.validate_on_submit():
        try:
            services.reset_password(user_id, form.new_password.data, _actor(), force_change=form.force_change.data)
            flash(f"ตั้งรหัสผ่านใหม่ของ {user.username} แล้ว" + (" ผู้ใช้ต้องตั้งรหัสใหม่เมื่อเข้าสู่ระบบ"
                                                             if form.force_change.data else ""), "success")
        except ServiceError as e:
            flash(e.message, "danger")
    else:
        for errors in form.errors.values():
            for msg in errors:
                flash(msg, "danger")
    return redirect(url_for("users.detail", user_id=user_id))


@bp.post("/<int:user_id>/unlock")
@require_permission("users", "edit")
def unlock(user_id: int):
    _get_or_404(user_id)
    form = ConfirmForm()
    if not form.validate_on_submit():
        abort(400)
    try:
        user = services.unlock(user_id, _actor())
        flash(f"ปลดล็อกบัญชี {user.username} แล้ว", "success")
    except ServiceError as e:
        flash(e.message, "danger")
    return redirect(url_for("users.detail", user_id=user_id))


@bp.post("/<int:user_id>/delete")
@require_permission("users", "edit")
def delete(user_id: int):
    """ลบบัญชีผู้ใช้ — เฉพาะ SUPER_ADMIN (ตรวจฝั่ง server ไม่ใช่แค่ซ่อนปุ่ม)"""
    if not is_super_admin():
        abort(403)
    _get_or_404(user_id)
    form = ConfirmForm()
    if not form.validate_on_submit():
        abort(400)
    try:
        username, hard = services.delete_user(user_id, _actor())
    except ServiceError as e:
        flash(e.message, "danger")
        return redirect(url_for("users.detail", user_id=user_id))
    flash(f"ลบผู้ใช้ {username} แล้ว" + ("" if hard else " (เก็บประวัติเดิมไว้)")
          + f" — สร้างผู้ใช้ชื่อ {username} ใหม่ได้", "success")
    return redirect(url_for("users.index"))
