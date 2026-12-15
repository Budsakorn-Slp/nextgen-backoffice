"""สำรอง / กู้คืนฐานข้อมูล MySQL ไป-กลับ Cloudflare R2 (Render Cron Job)

  python3 dbbackup.py backup                      # mysqldump → gzip → R2 (ใช้ใน Cron Job ทุกวัน)
  python3 dbbackup.py list                        # รายการไฟล์สำรองใน R2 (ใหม่สุดอยู่ล่าง)
  python3 dbbackup.py restore <key|latest> --into <db> [--force]
                                                  # โหลดไฟล์จาก R2 แล้วกู้คืนเข้าฐานข้อมูล <db>

ตัวแปร: DB_HOST DB_PORT DB_NAME DB_USER DB_PASSWORD
        R2_ENDPOINT R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY R2_BACKUP_BUCKET (ไม่ใส่ = R2_BUCKET)
        BACKUP_PREFIX (ค่าเริ่ม mysql/)
ไฟล์สำรองมีข้อมูลส่วนบุคคลของลูกค้า — bucket ต้อง private; ลบไฟล์เก่าใช้ Lifecycle rule ของ R2
"""
import argparse
import datetime as dt
import gzip
import os
import shutil
import subprocess
import sys
import tempfile

import boto3

DONE_MARK = b"-- Dump completed"


def env(name, default=None):
    value = os.environ.get(name, default)
    if value in (None, ""):
        sys.exit(f"missing env {name}")
    return value


def r2():
    return boto3.client(
        "s3",
        endpoint_url=env("R2_ENDPOINT"),
        aws_access_key_id=env("R2_ACCESS_KEY_ID"),
        aws_secret_access_key=env("R2_SECRET_ACCESS_KEY"),
        region_name="auto",
    )


def bucket():
    return os.environ.get("R2_BACKUP_BUCKET") or env("R2_BUCKET")


def prefix():
    return os.environ.get("BACKUP_PREFIX", "mysql/")


def mysql_args(admin=False):
    # รหัสผ่านส่งทาง MYSQL_PWD (ไม่โผล่ใน ps / log)
    # กู้คืนเข้าฐานข้อมูลใหม่ต้องสร้าง database ได้ → ใช้ root ถ้ามี DB_ROOT_PASSWORD
    if admin and os.environ.get("DB_ROOT_PASSWORD"):
        user, pw = "root", os.environ["DB_ROOT_PASSWORD"]
    else:
        user, pw = env("DB_USER"), env("DB_PASSWORD")
    os.environ["MYSQL_PWD"] = pw
    return ["-h", env("DB_HOST"), "-P", os.environ.get("DB_PORT", "3306"), "-u", user]


def cmd_backup(_):
    db = env("DB_NAME")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    key = f"{prefix()}{db}-{stamp}.sql.gz"
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "dump.sql.gz")
        dump = subprocess.Popen(
            ["mysqldump", *mysql_args(), "--single-transaction", "--quick", "--routines",
             "--triggers", "--events", "--no-tablespaces", "--set-gtid-purged=OFF",
             "--default-character-set=utf8mb4", "--databases", db],
            stdout=subprocess.PIPE,
        )
        tail = b""
        with gzip.open(path, "wb") as out:
            for chunk in iter(lambda: dump.stdout.read(1 << 20), b""):
                out.write(chunk)
                tail = (tail + chunk)[-4096:]
        if dump.wait() != 0:
            sys.exit(f"mysqldump failed (exit {dump.returncode})")
        if DONE_MARK not in tail:
            sys.exit("dump incomplete (no completion marker)")
        size = os.path.getsize(path)
        r2().upload_file(path, bucket(), key, ExtraArgs={"ContentType": "application/gzip"})
    print(f"backup ok: {key} ({size} bytes)")


def backups():
    items = []
    for page in r2().get_paginator("list_objects_v2").paginate(Bucket=bucket(), Prefix=prefix()):
        items += page.get("Contents", [])
    return sorted(items, key=lambda o: o["Key"])


def cmd_list(_):
    for o in backups():
        print(f"{o['Key']}\t{o['Size']}\t{o['LastModified']:%Y-%m-%d %H:%M}")


def cmd_restore(args):
    key = args.key
    if key == "latest":
        items = backups()
        if not items:
            sys.exit("no backups found")
        key = items[-1]["Key"]
    target = args.into
    conn = mysql_args(admin=True)
    tables = subprocess.run(
        ["mysql", *conn, "-N", "-e",
         f"SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='{target}'"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    if tables not in ("", "0") and not args.force:
        sys.exit(f"database {target} has {tables} tables — refuse to overwrite (use --force)")
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "dump.sql.gz")
        r2().download_file(bucket(), key, path)
        subprocess.run(["mysql", *conn, "-e",
                        f"CREATE DATABASE IF NOT EXISTS `{target}` CHARACTER SET utf8mb4"], check=True)
        # ไฟล์ dump มี CREATE DATABASE / USE ของชื่อเดิม → ตัดออกให้ลงฐานข้อมูลปลายทาง
        load = subprocess.Popen(["mysql", *conn, "--default-character-set=utf8mb4", target],
                                stdin=subprocess.PIPE)
        with gzip.open(path, "rb") as f:
            for line in f:
                if line.startswith((b"CREATE DATABASE ", b"USE `")):
                    continue
                load.stdin.write(line)
        load.stdin.close()
        if load.wait() != 0:
            sys.exit(f"restore failed (exit {load.returncode})")
    summary = subprocess.run(
        ["mysql", *conn, "-N", "-e",
         f"SELECT (SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='{target}'),"
         f" (SELECT COUNT(*) FROM information_schema.triggers WHERE trigger_schema='{target}'),"
         f" (SELECT version_num FROM `{target}`.alembic_version LIMIT 1)"],
        check=True, capture_output=True, text=True,
    ).stdout.split()
    print(f"restore ok: {key} -> {target} (tables {summary[0]}, triggers {summary[1]}, "
          f"alembic {summary[2] if len(summary) > 2 else '-'})")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backup").set_defaults(fn=cmd_backup)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    r = sub.add_parser("restore")
    r.add_argument("key", help="key ใน R2 หรือ latest")
    r.add_argument("--into", required=True, help="ชื่อฐานข้อมูลปลายทาง")
    r.add_argument("--force", action="store_true", help="ยอมเขียนทับฐานข้อมูลที่มีตารางอยู่แล้ว")
    r.set_defaults(fn=cmd_restore)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    shutil.which("mysqldump") or sys.exit("mysqldump not found")
    main()
