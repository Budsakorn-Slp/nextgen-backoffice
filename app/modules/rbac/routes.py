from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from app.core.exceptions import NotFound, ServiceError
from app.core.forms import apply_service_error
from app.core.permissions_catalog import SUPER_ADMIN
from app.core.rbac import can, is_super_admin, require_permission
from app.modules.rbac import services
from app.modules.rbac.forms import RoleCreateForm, RoleEditForm
from app.modules.rbac.services import RoleData

bp = Blueprint("rbac", __name__, url_prefix="/roles", template_folder="templates")


def _actor():
    return current_user._get_current_object()


def _get_or_404(role_id: int):
    try:
        return services.get_role(role_id)
    except NotFound:
        abort(404)


def _editable(role) -> bool:
    if not can("roles", "edit"):
        return False
    if role.code == SUPER_ADMIN and not is_super_admin():
        return False
    return not (role.id == current_user.role_id and not is_super_admin())


@bp.get("")
@require_permission("roles", "view")
def index():
    return render_template("rbac/index.html", rows=services.list_roles_with_counts())


@bp.route("/new", methods=["GET", "POST"])
@require_permission("roles", "create")
def create():
    form = RoleCreateForm()
    grants = can("roles", "edit")  # ให้สิทธิ์ตามแม่แบบได้เฉพาะคนที่แก้สิทธิ์บทบาทได้อยู่แล้ว
    templates = services.templates()
    if request.method == "GET":  # เปิดหน้ามา เลือกแม่แบบแรกที่ยังไม่ได้ใช้ให้ก่อน
        form.template.data = next((t["code"] for t in templates if not t["used"]), "")
    if form.validate_on_submit():
        template = form.template.data or None
        try:
            role = services.create_role(
                RoleData(code=template or form.code.data, name=form.name.data, description=form.description.data,
                         template=template if grants else None), _actor()
            )
        except ServiceError as e:
            if template and e.field == "code":
                e.field = "template"
            apply_service_error(form, e)
        else:
            if template and grants:
                flash(f"สร้างบทบาท {role.name} แล้ว พร้อมสิทธิ์ตามแม่แบบ — ปรับเพิ่ม/ลดได้ด้านล่าง", "success")
            else:
                flash(f"สร้างบทบาท {role.name} แล้ว — เลือกด้านล่างว่าทำอะไรได้บ้าง", "success")
            return redirect(url_for("rbac.detail", role_id=role.id))
    return render_template("rbac/create.html", form=form, templates=templates, grants=grants), (
        400 if form.errors else 200)


@bp.route("/<int:role_id>", methods=["GET", "POST"])
@require_permission("roles", "view")
def detail(role_id: int):
    role = _get_or_404(role_id)
    editable = _editable(role)
    form = RoleEditForm(obj=role)

    if request.method == "POST":
        if not can("roles", "edit"):
            abort(403)
        if form.validate_on_submit():
            keys = set(request.form.getlist("perm"))
            try:
                services.update_role(
                    role.id,
                    RoleData(name=form.name.data, description=form.description.data, is_active=form.is_active.data),
                    keys,
                    _actor(),
                )
            except ServiceError as e:
                apply_service_error(form, e)
                return render_template(
                    "rbac/detail.html", role=role, form=form, editable=editable,
                    matrix=services.permission_matrix(), templates=services.templates(), granted=keys,
                ), 400
            flash("บันทึกบทบาทและสิทธิ์แล้ว", "success")
            return redirect(url_for("rbac.detail", role_id=role.id))

    return render_template(
        "rbac/detail.html", role=role, form=form, editable=editable,
        matrix=services.permission_matrix(), templates=services.templates(), granted=services.role_permission_keys(role),
    )
