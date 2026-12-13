# Phase 1 — Project Structure, Database, Login และ RBAC

## 1. ขอบเขต Phase 1

| ทำใน Phase 1 | ไม่ทำ (รอ Phase ถัดไป) |
|---|---|
| โครงโปรเจกต์ Flask แบบ Modular Monolith | Customer / Device / Repair |
| การเชื่อม MySQL 8.4 + Migration (Alembic) | Import, OCR, Quotation |
| Login / Logout / Session ที่ปลอดภัย | Dashboard จริง (มีแค่หน้า Home เปล่า) |
| RBAC: roles, permissions, สิทธิ์ราย Module + Action | |
| จัดการผู้ใช้ และตารางสิทธิ์ของแต่ละ Role (หน้า Admin) | |
| audit_logs, login_logs, system_settings | |
| โมดูล storage (Local / R2) เป็นโครงพื้นฐาน | การอัปโหลดรูปงานซ่อม (Phase 3) |

## 2. Technology ที่เลือก

| เรื่อง | เลือก | เหตุผล |
|---|---|---|
| Python | 3.14 | ยังได้รับการซัพพอร์ต และไลบรารีรองรับครบ |
| ORM | SQLAlchemy 2.x | ป้องกัน SQL Injection ด้วย parameter binding และมี Connection Pool ในตัว |
| Migration | Alembic (ผ่าน Flask-Migrate) | ติดตามการเปลี่ยน schema เป็นเวอร์ชันได้ |
| MySQL Driver | PyMySQL | เป็น pure Python ติดตั้งง่ายทั้งบน Windows และ Linux |
| Auth | Flask-Login | จัดการ session |
| Password hash | Argon2id (argon2-cffi) | มาตรฐานที่แนะนำในปัจจุบัน |
| CSRF / Form | Flask-WTF | ป้องกัน CSRF ทุกฟอร์มและทุก AJAX POST |
| Rate limit | Flask-Limiter | จำกัดการลองรหัสผ่านซ้ำ (brute force) ที่หน้า login |
| Template | Jinja2 + Bootstrap 5 + jQuery | ตาม requirement และ escape อัตโนมัติเพื่อกัน XSS |
| Test | pytest + ฐานข้อมูล MySQL สำหรับทดสอบโดยเฉพาะ | ทดสอบกับ DB จริง ไม่ใช้ SQLite แทน |

## 3. โครงสร้างโฟลเดอร์

```
backoffice-management/
├─ app/
│  ├─ __init__.py            # create_app() — app factory
│  ├─ config.py              # Dev / Test / Prod config อ่านค่าจาก .env
│  ├─ extensions.py          # db, migrate, login_manager, csrf, limiter
│  ├─ core/                  # ส่วนที่ทุกโมดูลใช้ร่วมกัน
│  │  ├─ models/base.py      # Base model, TimestampMixin
│  │  ├─ rbac.py             # @require_permission(module, action)
│  │  ├─ audit.py            # audit_service.log(...)
│  │  ├─ errors.py           # error handler 400/403/404/500
│  │  ├─ pagination.py       # server-side pagination
│  │  └─ security.py         # security headers, session hardening
│  ├─ modules/
│  │  ├─ auth/               # routes.py, services.py, repository.py, forms.py, templates/
│  │  ├─ users/              # จัดการผู้ใช้
│  │  ├─ rbac/               # จัดการ role และตารางสิทธิ์ (permission matrix)
│  │  ├─ settings/           # system_settings
│  │  └─ audit/              # หน้าดู audit log (อ่านอย่างเดียว)
│  ├─ services/storage/      # LocalStorage, R2Storage, factory
│  ├─ templates/             # layout.html, partials
│  └─ static/                # css, js, vendor (Bootstrap/jQuery เก็บในโปรเจกต์ ไม่ใช้ CDN)
├─ migrations/               # Alembic
├─ scripts/                  # seed_rbac.py, create_superadmin.py, check_storage.py
├─ tests/
├─ docs/
├─ docker-compose.yml        # MySQL 8.4 สำหรับ dev
├─ wsgi.py                   # entry point ของ Gunicorn
├─ requirements.txt
└─ .env / .env.example
```

ภายในแต่ละโมดูลแบ่งชั้นดังนี้:
- **routes**: รับ request, ตรวจสิทธิ์, validate input
- **services**: business logic และการจัดการ transaction
- **repository**: query ฐานข้อมูล
- **models**: ORM

## 4. Database Schema (Phase 1)

ทุกตารางใช้ `InnoDB`, `utf8mb4` และ `utf8mb4_0900_ai_ci` เก็บเวลาเป็น UTC ในชนิด `DATETIME(6)` และแปลงเป็นเวลา Asia/Bangkok ตอนแสดงผล

### roles
| คอลัมน์ | ชนิด | หมายเหตุ |
|---|---|---|
| id | BIGINT PK AI | |
| code | VARCHAR(50) UNIQUE | SUPER_ADMIN, ADMIN, STAFF |
| name | VARCHAR(100) | |
| description | VARCHAR(255) NULL | |
| is_system | BOOLEAN | role ของระบบ ห้ามลบ |
| is_active | BOOLEAN | |
| created_at, updated_at | DATETIME(6) | |

### permissions
| คอลัมน์ | ชนิด | หมายเหตุ |
|---|---|---|
| id | BIGINT PK AI | |
| module | VARCHAR(50) | users, roles, customers, devices, repairs, ... |
| action | VARCHAR(30) | view, create, edit, delete, import, export, approve |
| description | VARCHAR(255) | |
| | UNIQUE(module, action) | |

### role_permissions
| คอลัมน์ | ชนิด | หมายเหตุ |
|---|---|---|
| role_id | FK → roles | PK(role_id, permission_id) |
| permission_id | FK → permissions | |
| granted_by | FK → users NULL | |
| granted_at | DATETIME(6) | |

### users
| คอลัมน์ | ชนิด | หมายเหตุ |
|---|---|---|
| id | BIGINT PK AI | |
| username | VARCHAR(50) UNIQUE | เก็บเป็นตัวพิมพ์เล็ก |
| email | VARCHAR(255) UNIQUE NULL | |
| full_name | VARCHAR(150) | |
| phone | VARCHAR(20) NULL | |
| password_hash | VARCHAR(255) | Argon2id |
| role_id | FK → roles | |
| is_active | BOOLEAN | ปิดการใช้งานแทนการลบ |
| must_change_password | BOOLEAN | บังคับเปลี่ยนรหัสหลัง login ครั้งแรก หรือหลังถูก reset |
| failed_login_count | INT | |
| locked_until | DATETIME(6) NULL | |
| last_login_at | DATETIME(6) NULL | |
| session_version | INT | เพิ่มค่าเมื่อเปลี่ยนรหัสหรือ role เพื่อให้ session เก่าหลุดทันที |
| created_by, updated_by | FK → users NULL | |
| created_at, updated_at | DATETIME(6) | |

### login_logs (เพิ่มได้อย่างเดียว)
id, user_id NULL, username_attempted, success, failure_reason, ip_address, user_agent, created_at
INDEX(user_id, created_at), INDEX(ip_address, created_at)

### audit_logs (เพิ่มได้อย่างเดียว)
| คอลัมน์ | ชนิด | หมายเหตุ |
|---|---|---|
| id | BIGINT PK AI | |
| actor_user_id | FK → users NULL | |
| action | VARCHAR(50) | CREATE, UPDATE, DELETE, STATUS_CHANGE, LOGIN, PERMISSION_CHANGE, ... |
| entity_type | VARCHAR(50) | user, role, customer, repair, ... |
| entity_id | VARCHAR(64) | |
| before_data | JSON NULL | |
| after_data | JSON NULL | เก็บเฉพาะฟิลด์ที่เปลี่ยน และไม่เก็บ password_hash |
| ip_address, user_agent, request_id | | |
| created_at | DATETIME(6) | |
| | INDEX(entity_type, entity_id, created_at), INDEX(actor_user_id, created_at) | |

ป้องกันการแก้ไขย้อนหลังด้วย 2 ชั้น:
- ไม่มี route หรือ service ใดที่ UPDATE หรือ DELETE ข้อมูลในตารางนี้
- มี **MySQL trigger** ที่ปฏิเสธคำสั่ง UPDATE และ DELETE บน `audit_logs` และ `login_logs`

### system_settings
id, key VARCHAR(100) UNIQUE, value JSON, description, updated_by, updated_at

## 5. RBAC Flow

1. ทุก route ใช้ decorator `@require_permission("users", "edit")` ซึ่งตรวจที่ backend ทุกครั้ง
2. role `SUPER_ADMIN` ผ่านทุกสิทธิ์ ส่วน role อื่นตรวจจากตาราง `role_permissions`
3. ใน template ใช้ `{% if can('users','edit') %}` เพื่อซ่อนปุ่ม แต่เป็นเพียงความสะดวกของ UI เท่านั้น การป้องกันจริงอยู่ที่ backend
4. สิทธิ์ของ user ถูก cache ไว้ตลอด request เดียว ไม่ query ซ้ำทุกครั้งที่ตรวจ
5. การแก้ตารางสิทธิ์ทุกครั้งจะถูกบันทึกลง audit_logs เป็น action `PERMISSION_CHANGE` พร้อมรายการสิทธิ์ก่อนและหลังแก้

## 6. จุดเสี่ยง / กรณีข้อมูลซ้ำ

| ความเสี่ยง | วิธีป้องกัน |
|---|---|
| username หรือ email ซ้ำ | UNIQUE constraint + แปลงเป็นตัวพิมพ์เล็กก่อนบันทึก + validate ที่ service |
| SUPER_ADMIN คนสุดท้ายถูกปิดการใช้งานหรือถูกเปลี่ยน role จนไม่มีใครเข้า Admin ได้ | service ตรวจและปฏิเสธการกระทำนั้น |
| ผู้ใช้ให้สิทธิ์ตัวเองเพิ่ม | เฉพาะผู้ที่มีสิทธิ์ `roles.edit` จึงแก้ตารางสิทธิ์ได้ และ ADMIN แก้ role SUPER_ADMIN ไม่ได้ |
| ลองรหัสผ่านซ้ำ ๆ (brute force) | rate limit ต่อ IP + ล็อกบัญชีชั่วคราวเมื่อผิด 5 ครั้ง |
| Session fixation หรือ session ค้างหลังเปลี่ยนรหัส | สร้าง session ใหม่เมื่อ login และใช้ `session_version` ตัด session เก่า |
| มีคนแก้ audit log | ใช้ trigger + ไม่มี endpoint สำหรับแก้ไข |
| secret รั่ว | อ่านจาก `.env` เท่านั้น และ `.gitignore` กันไม่ให้ commit |

## 7. การทดสอบ Phase 1

- login สำเร็จ / รหัสผิด / บัญชีถูกปิด / บัญชีถูกล็อก
- เรียก route ที่ไม่มีสิทธิ์ต้องได้ 403 รวมถึงการยิง request ตรงโดยไม่ผ่านปุ่มบนหน้าเว็บ
- POST ที่ไม่มี CSRF token ต้องถูกปฏิเสธ
- สร้าง user ด้วย username ซ้ำต้องถูกปฏิเสธ
- ปิดการใช้งาน SUPER_ADMIN คนสุดท้ายต้องถูกปฏิเสธ
- คำสั่ง UPDATE หรือ DELETE บน audit_logs ต้องถูก trigger ปฏิเสธ
- ตรวจการเชื่อมต่อ storage (R2)

---

## 8. สรุปผล Phase 1 (13/12/2569)

**ทำเสร็จ**
- โครงโปรเจกต์ Modular Monolith, app factory, config แยก dev/test/prod
- MySQL 8.4 (Docker) + Alembic migration รุ่นแรก + trigger append-only บน `audit_logs`, `login_logs`
- Login / Logout / เปลี่ยนรหัสผ่าน (Argon2id, lockout 5 ครั้ง/15 นาที, rate limit, CSRF, session_version)
- RBAC: 13 โมดูล × action (43 สิทธิ์) + role SUPER_ADMIN / ADMIN / STAFF + หน้าแก้ตารางสิทธิ์
- จัดการผู้ใช้: ค้นหา/กรอง/แบ่งหน้า, สร้าง, แก้ไข, เปิด-ปิด, รีเซ็ตรหัส, ปลดล็อก
- ตั้งค่าระบบ (ข้อมูลกิจการ, VAT, จำนวนวันงานค้าง), หน้า Audit Log + Login Log
- Storage: Local + Cloudflare R2 (`flask storage check` ผ่าน)
- Test 53 รายการผ่านทั้งหมด (MySQL จริง)

**ข้อจำกัด/ยกไป Phase ถัดไป**
- ยังไม่มี Export audit log (Phase 8), Dashboard จริง (Phase 4)
- Rate limit ใช้ memory storage — production หลาย worker ต้องใช้ Redis
