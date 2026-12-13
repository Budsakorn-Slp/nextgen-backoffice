"""คำสั่ง CLI

    flask rbac sync                         เพิ่ม permission / role / setting เริ่มต้นที่ยังไม่มี
    flask users create-superadmin           สร้างผู้ดูแลระบบสูงสุด (ถามรหัสผ่านแบบซ่อน)
    flask master-data load-prices FILE      นำเข้าตารางราคาซ่อม (CSV: รายการ × รุ่น)
    flask storage check                     ทดสอบการเชื่อมต่อ storage (อัปโหลด/อ่าน/ลบไฟล์ทดสอบ)
"""
from __future__ import annotations

import os
import uuid

import click
from flask import Flask
from flask.cli import AppGroup
from sqlalchemy import select

rbac_cli = AppGroup("rbac", help="จัดการสิทธิ์")
users_cli = AppGroup("users", help="จัดการผู้ใช้")
storage_cli = AppGroup("storage", help="ตรวจสอบ storage")
master_cli = AppGroup("master-data", help="ข้อมูลหลัก")


@rbac_cli.command("sync")
def rbac_sync():
    from app.modules.master_data.services import seed_defaults
    from app.modules.rbac.services import sync_catalog
    from app.modules.settings.services import sync_defaults

    stats = sync_catalog()
    added = sync_defaults()
    click.echo(f"รุ่นอุปกรณ์เพิ่ม {seed_defaults()}")
    click.echo(f"permissions เพิ่ม {stats['permissions_added']}, roles เพิ่ม {stats['roles_added']}, settings เพิ่ม {added}")


@users_cli.command("create-superadmin")
@click.option("--username", required=True)
@click.option("--full-name", required=True)
@click.option("--email", default=None)
@click.option("--password-env", default=None,
              help="อ่านรหัสผ่านจาก environment variable นี้ (ไม่ใส่ = ถามแบบซ่อน)")
@click.option("--no-force-change", is_flag=True, help="ไม่บังคับเปลี่ยนรหัสผ่านเมื่อ login ครั้งแรก")
def create_superadmin(username, full_name, email, password_env, no_force_change):
    from app.core import audit
    from app.core.audit import AuditAction
    from app.core.db import transaction
    from app.core.passwords import hash_password, validate_password_policy
    from app.core.permissions_catalog import SUPER_ADMIN
    from app.extensions import db
    from app.modules.rbac.models import Role
    from app.modules.users import repository as repo
    from app.modules.users.models import User

    username = username.strip().lower()
    if repo.get_by_username(username):
        raise click.ClickException(f"มีผู้ใช้ {username} อยู่แล้ว")
    role = db.session.execute(select(Role).where(Role.code == SUPER_ADMIN)).scalar_one_or_none()
    if role is None:
        raise click.ClickException("ยังไม่มี role SUPER_ADMIN — รัน `flask rbac sync` ก่อน")

    if password_env:
        password = os.environ.get(password_env)
        if not password:
            raise click.ClickException(f"ไม่พบค่า {password_env}")
    else:
        password = click.prompt("รหัสผ่าน", hide_input=True, confirmation_prompt=True)
    validate_password_policy(password, username=username)

    with transaction():
        user = User(username=username, full_name=full_name, email=(email or None), role_id=role.id,
                    password_hash=hash_password(password), is_active=True,
                    must_change_password=not no_force_change)
        db.session.add(user)
        db.session.flush()
        audit.log(AuditAction.CREATE, "user", user.id, after={"username": username, "role": SUPER_ADMIN},
                  summary=f"สร้างผู้ดูแลระบบสูงสุด {username} (CLI)", only_changes=False)
    click.echo(f"สร้าง SUPER_ADMIN '{username}' แล้ว")


@storage_cli.command("check")
def storage_check():
    from app.services.storage import get_storage

    storage = get_storage()
    key = f"healthcheck/{uuid.uuid4().hex}.txt"
    data = "storage check ทดสอบ".encode()
    storage.save(key, data, "text/plain; charset=utf-8")
    assert storage.open(key) == data, "อ่านไฟล์กลับมาไม่ตรงกับที่เขียน"
    storage.delete(key)
    assert not storage.exists(key), "ลบไฟล์ไม่สำเร็จ"
    click.echo(f"storage '{storage.backend}' OK (put/get/delete)")


@master_cli.command("load-prices")
@click.argument("csv_path", type=click.Path(exists=True, dir_okay=False))
@click.option("--brand", default="Apple", show_default=True)
def load_prices(csv_path: str, brand: str) -> None:
    import csv

    from app.core.exceptions import ServiceError
    from app.modules.master_data.services import load_price_list

    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    try:
        result = load_price_list(rows, None, brand)
    except ServiceError as e:
        raise click.ClickException(e.message) from e
    click.echo(f"เพิ่มอาการ {result['faults_added']}, ราคาที่เปลี่ยน {result['prices_changed']}")


def register_cli(app: Flask) -> None:
    app.cli.add_command(master_cli)
    app.cli.add_command(rbac_cli)
    app.cli.add_command(users_cli)
    app.cli.add_command(storage_cli)
