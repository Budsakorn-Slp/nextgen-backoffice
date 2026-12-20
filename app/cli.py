"""คำสั่ง CLI

    flask rbac sync                         เพิ่ม permission / role / setting เริ่มต้นที่ยังไม่มี
    flask users create-superadmin           สร้างผู้ดูแลระบบสูงสุด (ถามรหัสผ่านแบบซ่อน)
    flask master-data load-prices FILE      นำเข้าตารางราคาซ่อม (CSV: รายการ × รุ่น)
    flask storage check                     ทดสอบการเชื่อมต่อ storage (อัปโหลด/อ่าน/ลบไฟล์ทดสอบ)
    flask logs purge [--yes]                ลบ log งานซ่อมที่พ้น 6 เดือนหลังซ่อมสำเร็จ (ไม่ใส่ --yes = ดูจำนวน)
    flask data export FILE                  ส่งออกข้อมูลตั้งต้น (บริษัท, QC, ผู้ใช้, ใบราคา ...) ไม่รวมเครื่อง/งานซ่อม/log
    flask data restore FILE --yes           นำข้อมูลที่ export ไว้เข้าเครื่องใหม่ (แทนที่ตารางข้อมูลตั้งต้นทั้งหมด)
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
data_cli = AppGroup("data", help="ย้ายข้อมูลตั้งต้นระหว่างเครื่อง")
logs_cli = AppGroup("logs", help="อายุ log ของงานซ่อม")
lots_cli = AppGroup("lots", help="ล็อตรับเข้า / ส่งคืน (หลังบ้าน)")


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


# ---------------------------------------------------------------- ย้ายข้อมูลตั้งต้นขึ้นเครื่องใหม่
# ตารางที่ย้าย: ข้อมูลหลัก + ผู้ใช้/สิทธิ์ + บริษัท — ไม่ย้ายเครื่อง งานซ่อม รูป และ log
DATA_TABLES = [
    "roles", "permissions", "role_permissions", "users", "system_settings", "document_sequences",
    "brands", "device_models", "fault_types", "condition_checks", "repair_shops", "repair_statuses",
    "model_fault_prices", "qc_people", "customers",
]
JOB_TABLES = ["devices", "repairs"]
# ตารางที่เพิ่มทีหลัง: ไฟล์เก่าไม่มี → ข้าม (คงค่าที่ระบบสร้างไว้) แทนที่จะปฏิเสธทั้งไฟล์
OPTIONAL_TABLES = ["issuer_companies", "closers", "closer_wages"]


def _encode(value):
    import base64
    from datetime import date, datetime
    from decimal import Decimal

    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode()
    return value


def _decode(column, value):
    import base64
    from datetime import date, datetime
    from decimal import Decimal

    from sqlalchemy import types

    if value is None:
        return None
    t = column.type
    if isinstance(t, types.DateTime):
        return datetime.fromisoformat(value)
    if isinstance(t, types.Date):
        return date.fromisoformat(value)
    if isinstance(t, types.Numeric) and not isinstance(t, types.Float | types.Integer):
        return Decimal(value)
    if isinstance(t, types.LargeBinary):
        return base64.b64decode(value)
    return value


def _company_prices(data: dict) -> None:
    """ไฟล์จากก่อนมีใบราคาแยกบริษัท: ราคาไม่มี customer_id → คัดลอกให้ทุกบริษัท (ลูกค้านิติบุคคล) ในไฟล์"""
    src = data["tables"].get("model_fault_prices")
    if not src or "customer_id" in src["columns"]:
        return
    cust = data["tables"].get("customers") or {"columns": [], "rows": []}
    cc = cust["columns"]
    companies = [r[cc.index("id")] for r in cust["rows"]
                 if "customer_type" not in cc or r[cc.index("customer_type")] == "CORPORATE"]
    keep = [i for i, c in enumerate(src["columns"]) if c != "id"]
    src["rows"] = [[r[i] for i in keep] + [cid] for cid in companies for r in src["rows"]]
    src["columns"] = [src["columns"][i] for i in keep] + ["customer_id"]


def _alembic_version():
    from sqlalchemy import text

    from app.extensions import db

    return db.session.execute(text("SELECT version_num FROM alembic_version")).scalar()


def _same_or_older(file_rev, current_rev) -> bool:
    """ไฟล์จากเวอร์ชันเดียวกัน หรือเก่ากว่า (อยู่ในสายของเวอร์ชันเครื่องนี้) → นำเข้าได้
    คอลัมน์ที่เพิ่มทีหลังจะได้ค่าเริ่มต้นของมัน; ไฟล์จากเวอร์ชันที่ใหม่กว่า/ไม่รู้จัก → ไม่รับ"""
    if not file_rev or not current_rev:
        return False
    if file_rev == current_rev:
        return True
    from alembic.script import ScriptDirectory
    from flask import current_app

    script = ScriptDirectory.from_config(current_app.extensions["migrate"].migrate.get_config())
    return any(rev.revision == file_rev for rev in script.iterate_revisions(current_rev, "base"))


@data_cli.command("export")
@click.argument("path", type=click.Path(dir_okay=False))
def data_export(path: str) -> None:
    """เขียนไฟล์ .json.gz (มีข้อมูลบริษัทและ hash รหัสผ่าน — เก็บเป็นความลับ ห้าม commit)"""
    import gzip
    import json

    from sqlalchemy import JSON, MetaData, Table

    from app.extensions import db

    out = {"alembic": _alembic_version(), "tables": {}}
    for name in DATA_TABLES + OPTIONAL_TABLES:
        table = Table(name, MetaData(), autoload_with=db.engine)
        cols = [c.name for c in table.columns]
        rows = db.session.execute(table.select().order_by(*table.primary_key.columns)).all()
        out["tables"][name] = {"columns": cols, "rows": [[_encode(v) for v in r] for r in rows],
                               "json": [c.name for c in table.columns if isinstance(c.type, JSON)]}
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    click.echo(", ".join(f"{n} {len(t['rows'])}" for n, t in out["tables"].items()))


@data_cli.command("restore")
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
@click.option("--yes", is_flag=True, help="ยืนยันว่าจะแทนที่ข้อมูลตั้งต้นทั้งหมดในฐานข้อมูลนี้")
@click.option("--if-empty", is_flag=True,
              help="โหลดเฉพาะครั้งแรก (ยังไม่มีผู้ใช้ในระบบ) — ใช้กับเครื่องจริง ไม่ทับข้อมูลที่แก้ไขไว้แล้ว")
def data_restore(path: str, yes: bool, if_empty: bool) -> None:
    """แทนที่ตารางข้อมูลตั้งต้นด้วยข้อมูลจากไฟล์ — ใช้กับเครื่องใหม่ที่ยังไม่มีงานซ่อมเท่านั้น"""
    import gzip
    import json

    from sqlalchemy import JSON, MetaData, Table, func, select, text

    from app.extensions import db

    if not yes:
        raise click.ClickException("คำสั่งนี้แทนที่ผู้ใช้ บริษัท และใบราคาทั้งหมด — ใส่ --yes เพื่อยืนยัน")
    if if_empty:
        users = Table("users", MetaData(), autoload_with=db.engine)
        if db.session.execute(select(func.count()).select_from(users)).scalar():
            click.echo("มีผู้ใช้ในระบบแล้ว — ข้ามการโหลดข้อมูลตั้งต้น")
            return
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    current = _alembic_version()
    if not _same_or_older(data.get("alembic"), current):
        raise click.ClickException(f"เวอร์ชันฐานข้อมูลไม่ตรงกัน (ไฟล์ {data.get('alembic')}, "
                                   f"เครื่องนี้ {current}) — รัน flask db upgrade ให้ตรงกันก่อน")
    for name in JOB_TABLES:
        table = Table(name, MetaData(), autoload_with=db.engine)
        if db.session.execute(select(func.count()).select_from(table)).scalar():
            raise click.ClickException(f"ตาราง {name} มีข้อมูลแล้ว — ใช้คำสั่งนี้กับเครื่องใหม่เท่านั้น")
    missing = [n for n in DATA_TABLES if n not in data["tables"]]
    if missing:
        raise click.ClickException("ไฟล์ไม่มีตาราง: " + ", ".join(missing))
    _company_prices(data)
    try:
        db.session.execute(text("SET FOREIGN_KEY_CHECKS=0"))
        for name in DATA_TABLES + [n for n in OPTIONAL_TABLES if n in data["tables"]]:
            table = Table(name, MetaData(), autoload_with=db.engine)
            src = data["tables"][name]
            unknown = [c for c in src["columns"] if c not in table.columns]
            if unknown:
                raise click.ClickException(f"ตาราง {name} ไม่มีคอลัมน์ " + ", ".join(unknown))
            cols = [table.columns[c] for c in src["columns"]]
            db.session.execute(table.delete())
            # MariaDB เก็บ JSON เป็นข้อความ (มี CHECK json_valid) → แปลงเป็นข้อความ JSON ก่อนบันทึก
            as_text = {c for c in src.get("json", []) if not isinstance(table.columns[c].type, JSON)}
            rows = [{c.name: (json.dumps(v, ensure_ascii=False) if c.name in as_text and v is not None
                              else _decode(c, v)) for c, v in zip(cols, row)} for row in src["rows"]]
            if rows:
                db.session.execute(table.insert(), rows)
        db.session.execute(text("SET FOREIGN_KEY_CHECKS=1"))
        db.session.commit()
    except Exception:
        db.session.rollback()
        db.session.execute(text("SET FOREIGN_KEY_CHECKS=1"))
        raise
    click.echo(", ".join(f"{n} {len(t['rows'])}" for n, t in data["tables"].items()))


@logs_cli.command("purge")
@click.option("--yes", is_flag=True, help="ลบจริง (ไม่ใส่ = แสดงจำนวนเท่านั้น)")
def logs_purge(yes: bool) -> None:
    """ลบ log ของงานที่ซ่อมสำเร็จเกิน 6 เดือน (เว็บทำให้เองวันละครั้ง)"""
    from app.modules.repairs import log_retention

    if not yes:
        click.echo(f"พ้นกำหนด {log_retention.due_count()} งาน — ใส่ --yes เพื่อลบ log ถาวร")
        return
    jobs = logs = 0
    while True:
        j, n = log_retention.purge()
        if not j:
            break
        jobs, logs = jobs + j, logs + n
    click.echo(f"ลบ log ของ {jobs} งาน ({logs} รายการ)")


@lots_cli.command("close")
@click.option("--today", is_flag=True, help="ตัดล็อตของวันนี้ด้วย (ปกติตัดเฉพาะล็อตที่พ้นวันแล้ว)")
def lots_close(today: bool) -> None:
    """ตัดล็อตที่ยังเปิดอยู่ → ออกรหัสล็อต / รหัสเคส"""
    from app.core.db import transaction
    from app.modules.repairs import lots

    with transaction():
        n = lots.close_due(include_today=today)
    click.echo(f"ตัดล็อต {n} ล็อต")


@lots_cli.command("trace")
@click.argument("code")
def lots_trace(code: str) -> None:
    """รหัสล็อต / รหัสเคส / เลขงาน (R...) / เลขเอกสาร → งานและประวัติล็อต"""
    from sqlalchemy import or_, select

    from app.extensions import db
    from app.modules.repairs import lots
    from app.modules.repairs.models import Repair

    ids = set(db.session.execute(lots.repair_ids_for(code)).scalars())
    ids |= set(db.session.execute(select(Repair.id).where(
        or_(Repair.repair_code == code.upper(), Repair.external_ref == code))).scalars())
    if not ids:
        click.echo("ไม่พบ")
        return
    for rid in sorted(ids):
        r = db.session.get(Repair, rid)
        click.echo(f"{r.repair_code}  ref={r.external_ref or '-'}  {r.customer.full_name}  {r.device.model_name}")
        for t in lots.trace(rid):
            click.echo(f"   {t['direction']:3} {t['lot_date']} {t['status']:6} lot={t['lot_code'] or '-'} "
                       f"case={t['case_code'] or '-'} ext={t['external_key'] or '-'}")


def register_cli(app: Flask) -> None:
    app.cli.add_command(data_cli)
    app.cli.add_command(logs_cli)
    app.cli.add_command(lots_cli)
    app.cli.add_command(master_cli)
    app.cli.add_command(rbac_cli)
    app.cli.add_command(users_cli)
    app.cli.add_command(storage_cli)
