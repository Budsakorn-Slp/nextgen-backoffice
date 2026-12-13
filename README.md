# Repair Management System (Backoffice)

ระบบบริหารจัดการงานรับเครื่องซ่อม — Flask + MySQL 8.4 + Bootstrap 5 (Modular Monolith)

สถานะ: **Phase 1 เสร็จ** (โครงโปรเจกต์, ฐานข้อมูล, Login, RBAC, Audit Log, Settings, Storage) — ดู [docs/phase-1-plan.md](docs/phase-1-plan.md)

## เริ่มต้นใช้งาน (Windows / dev)

ต้องมี: Python 3.14, Docker Desktop

```powershell
# 1) MySQL 8.4 (ข้อมูลเก็บใน docker volume)
docker compose --env-file .env up -d

# 2) Python env
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt

# 3) สร้างตาราง + ข้อมูลเริ่มต้น
$env:FLASK_APP = "wsgi.py"
.\.venv\Scripts\python -m flask db upgrade
.\.venv\Scripts\python -m flask rbac sync
.\.venv\Scripts\python -m flask users create-superadmin --username <ชื่อ> --full-name "<ชื่อ-นามสกุล>"

# 4) รัน
.\.venv\Scripts\python -m flask run --port 5000
```

> **หมายเหตุ Windows:** เครื่องที่เปิด Smart App Control / Application Control จะบล็อกไฟล์ `.pyd` ของ SQLAlchemy
> และ `flask.exe` — ให้เรียกผ่าน `python -m flask` และติดตั้ง SQLAlchemy แบบ pure-Python:
> `$env:DISABLE_SQLALCHEMY_CEXT=1; .\.venv\Scripts\python -m pip install --force-reinstall --no-deps --no-binary sqlalchemy sqlalchemy==2.1.10`
> (บน Linux production ไม่ต้องทำ)

ค่าตั้งค่าทั้งหมดอยู่ใน `.env` (ดูตัวอย่างที่ `.env.example`) — **ห้าม commit `.env`**

## คำสั่งที่ใช้บ่อย

| คำสั่ง | ใช้ทำอะไร |
|---|---|
| `python -m flask db migrate -m "..."` | สร้าง migration ใหม่หลังแก้ model (ตรวจไฟล์ทุกครั้งก่อน upgrade) |
| `python -m flask db upgrade` | อัปเดต schema |
| `python -m flask rbac sync` | เพิ่ม permission / role / setting ใหม่ที่ยังไม่มี (ไม่ทับสิทธิ์ที่แก้ไว้แล้ว) |
| `python -m flask storage check` | ทดสอบการเชื่อมต่อ storage (R2/local) |
| `python -m pytest` | รัน test (ใช้ฐานข้อมูล `backoffice_test` แยกต่างหาก) |

## โครงสร้าง

```
app/
  core/            ส่วนกลาง: rbac, audit, security, errors, pagination, passwords, timeutil
  modules/<name>/  แต่ละโมดูลแยก routes / services / repository / models / forms
  services/storage Local + Cloudflare R2 (เก็บ storage_key ในฐานข้อมูล ไม่เก็บ URL)
  templates/       Jinja2 + Bootstrap 5 (ไม่มี inline script — CSP เข้มงวด)
migrations/        Alembic (+ trigger กัน UPDATE/DELETE บน audit_logs, login_logs)
tests/             pytest กับ MySQL จริง
```

## หลักการสำคัญ

- **ตรวจสิทธิ์ที่ backend ทุก route** ด้วย `@require_permission(module, action)` — การซ่อนปุ่มเป็นแค่ UI
- **SUPER_ADMIN** ผ่านทุกสิทธิ์; role อื่นกำหนดได้จากหน้า "บทบาทและสิทธิ์" มีผลทันที
- **Audit log** บันทึกใน transaction เดียวกับข้อมูลจริง, ไม่เก็บรหัสผ่าน, แก้/ลบย้อนหลังไม่ได้ (DB trigger)
- **Session**: เปลี่ยนรหัส / ถูกรีเซ็ต / ถูกปิดบัญชี / เปลี่ยน role → session เดิมหลุดทันที (`session_version`)
- **เวลา**: เก็บ UTC ในฐานข้อมูล แสดงเป็นเวลาไทย ปี พ.ศ.

## Production (สรุป — รายละเอียดใน Phase 8)

- Gunicorn: `gunicorn -w 4 -b 127.0.0.1:8000 wsgi:app` หลัง Nginx (ตั้ง `TRUSTED_PROXY_COUNT=1`)
- ตั้ง `FLASK_ENV=production`, `SECRET_KEY` ใหม่, `SESSION_COOKIE_SECURE=true`, ใช้ HTTPS
- `RATELIMIT_STORAGE_URI` ควรเป็น Redis เมื่อรันหลาย worker
- แยก MySQL user สำหรับ migration (DDL) กับ user ที่แอปใช้ (DML เท่านั้น)
