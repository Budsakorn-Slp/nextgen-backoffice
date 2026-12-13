# Phase 2 — Customer Management และ Device Management

## 1. ขอบเขต

| ทำใน Phase 2 | ไม่ทำ (รอ Phase ถัดไป) |
|---|---|
| ข้อมูลลูกค้า (Customer Master): ค้นหา, สร้าง, แก้ไข, Active/Inactive, ประวัติการแก้ไข | ตัวงานซ่อม (Phase 3) — หน้าลูกค้าเตรียมช่อง "ประวัติงานซ่อม" ไว้ |
| ระบบกันลูกค้าซ้ำ (เบอร์โทร / ชื่อ / รหัสอ้างอิงภายนอก) | Import Google Sheets (Phase 5) |
| ข้อมูลอุปกรณ์: ยี่ห้อ, รุ่น, ความจุ, สี, IMEI 1/2, Serial Number | OCR (Phase 6) |
| ค้นหาอุปกรณ์ด้วย IMEI / SN / รุ่น / ลูกค้า | |
| Master Data ยี่ห้อ + รุ่น (จำเป็นสำหรับการเลือกอุปกรณ์) | ประเภทอาการเสีย + ราคาซ่อม (Phase 3) |
| ตัวออกเลขเอกสาร (Running number) ใช้ร่วมกับงานซ่อม / ใบเสนอราคาในอนาคต | |
| JSON API ค้นหาลูกค้า / อุปกรณ์ (ให้หน้ารับเครื่องใน Phase 3 เรียกใช้) | |

## 2. Database Schema

### document_sequences — ตัวออกเลขเอกสาร (ใช้ร่วมกันทุกเอกสาร)
| คอลัมน์ | ชนิด | หมายเหตุ |
|---|---|---|
| id | BIGINT PK | |
| seq_key | VARCHAR(50) | `customer`, `repair`, `quotation` |
| period | VARCHAR(10) | เช่น `2569` หรือ `256912` หรือ `ALL` (รีเซ็ตเลขตามช่วงเวลา) |
| next_value | BIGINT | |
| | UNIQUE(seq_key, period) | ออกเลขด้วย `SELECT ... FOR UPDATE` → ไม่ซ้ำแม้กดพร้อมกัน |

### customers
| คอลัมน์ | ชนิด | หมายเหตุ |
|---|---|---|
| id | BIGINT PK | |
| customer_code | VARCHAR(20) UNIQUE | ระบบออกให้อัตโนมัติ แก้ไม่ได้ |
| customer_type | VARCHAR(20) | INDIVIDUAL / CORPORATE |
| full_name | VARCHAR(200) | ชื่อ-นามสกุล หรือชื่อบริษัท |
| phone | VARCHAR(30) | เบอร์ที่ผู้ใช้กรอก (แสดงผล) |
| phone_normalized | VARCHAR(20) INDEX | ตัวเลขล้วน, +66 → 0 (ใช้ค้นหา/ตรวจซ้ำ) |
| alt_phone, alt_phone_normalized | | เบอร์สำรอง (INDEX) |
| email | VARCHAR(255) NULL | |
| tax_id, branch_code | VARCHAR NULL | สำหรับลูกค้านิติบุคคล (ใบเสนอราคา Phase 7) |
| address, subdistrict, district, province, postal_code | | |
| line_id | VARCHAR(100) NULL | |
| external_ref | VARCHAR(50) NULL INDEX | รหัสจากระบบ/บริษัทต้นทาง (ถ้ามี) |
| note | TEXT NULL | หมายเหตุ |
| is_active | BOOLEAN | |
| created_by_id, updated_by_id, created_at, updated_at | | |
| | INDEX(full_name) | ค้นหาด้วยชื่อ (prefix + contains) |

### brands / device_models (Master Data)
- `brands`: id, name UNIQUE, sort_order, is_active
- `device_models`: id, brand_id FK, name, sort_order, is_active, UNIQUE(brand_id, name)
- seed: Apple — iPhone 12 ถึง 17 Pro Max ตามตารางราคาที่ส่งมา

### devices
| คอลัมน์ | ชนิด | หมายเหตุ |
|---|---|---|
| id | BIGINT PK | **ไม่ใช้ IMEI เป็น PK** |
| customer_id | FK → customers | เจ้าของปัจจุบัน |
| brand_id | FK → brands | |
| model_id | FK → device_models NULL | NULL ได้ถ้ายังไม่มีรุ่นใน Master |
| model_text | VARCHAR(100) NULL | รุ่นตามที่กรอก (กรณียังไม่มีใน Master) |
| capacity | VARCHAR(20) NULL | 128GB / 256GB / 512GB / 1TB |
| color | VARCHAR(50) NULL | |
| imei1, imei2, serial_number | VARCHAR NULL | ค่าที่แสดงผล |
| note | TEXT NULL | |
| is_active | BOOLEAN | |
| created/updated by/at | | |

### device_identifiers — ใช้ค้นหา IMEI / SN อย่างรวดเร็ว
| คอลัมน์ | ชนิด | หมายเหตุ |
|---|---|---|
| id | BIGINT PK | |
| device_id | FK → devices | |
| id_type | VARCHAR(10) | IMEI / SERIAL |
| value_normalized | VARCHAR(32) | ตัวพิมพ์ใหญ่ ไม่มีช่องว่าง/ขีด |
| | INDEX(value_normalized), UNIQUE(device_id, id_type, value_normalized) | **ไม่ UNIQUE ทั้งระบบ** — ค่าซ้ำข้ามเครื่องได้ แต่ระบบจะเตือน |

> devices เก็บค่าที่แสดง ส่วน device_identifiers ใช้ค้นหา — service อัปเดตทั้งสองที่ใน transaction เดียวกัน

## 3. Flow การทำงาน

**ค้นหาก่อนสร้าง (ตาม requirement)**
1. หน้า "เพิ่มลูกค้า" เริ่มด้วยช่องค้นหา (เบอร์ / ชื่อ / รหัส) → แสดงลูกค้าที่ตรงกัน
2. ถ้าเจอ → เลือกใช้ลูกค้ารายนั้น ไม่สร้างใหม่
3. ถ้าไม่เจอ → กรอกฟอร์มลูกค้าใหม่ → ก่อนบันทึก service ตรวจซ้ำอีกรอบ (ดูข้อ 4)

**อุปกรณ์**
- เพิ่มอุปกรณ์จากหน้าลูกค้า (อุปกรณ์ผูกกับลูกค้าเสมอ)
- ก่อนบันทึก ตรวจ IMEI/SN ซ้ำ → ถ้าพบเครื่องอื่นที่มีค่าเดียวกัน แสดงรายการและให้ผู้ใช้ยืนยัน (อาจเป็นเครื่องเดิมที่เปลี่ยนเจ้าของ หรือพิมพ์ผิด)
- ย้ายเจ้าของเครื่องได้ (บันทึก audit) — งานซ่อมเก่ายังอ้างลูกค้าเดิม

## 4. จุดเสี่ยง / กรณีข้อมูลซ้ำ

| กรณี | วิธีจัดการ |
|---|---|
| เบอร์เดียวกันพิมพ์ต่างรูปแบบ (`093-698-1460`, `+66936981460`) | normalize ก่อนเก็บและค้นหา |
| ลูกค้าคนเดิมถูกสร้างซ้ำ | ตรวจเบอร์ (หลัก+สำรอง) ก่อนบันทึก — ดูคำถามข้อ 3 |
| ครอบครัวใช้เบอร์เดียวกัน | ไม่ใส่ UNIQUE ที่เบอร์ใน DB (ให้ service จัดการตามนโยบาย) |
| IMEI พิมพ์ผิด (เช่นในใบส่งซ่อม 14/11 แถว 35 มี 14 หลัก) | ตรวจ 15 หลัก + Luhn checksum → เตือน |
| IMEI ซ้ำข้ามเครื่อง | ไม่บล็อก แต่เตือนและให้ยืนยัน, ไม่ถือว่าเป็นงานเดียวกันอัตโนมัติ |
| ลบลูกค้าที่มีประวัติ | ไม่มีการลบจริง ใช้ Active/Inactive |
| รหัสลูกค้าซ้ำเมื่อสร้างพร้อมกัน | ออกเลขด้วย row lock + UNIQUE constraint |
| ค้นหาชื่อภาษาไทยในข้อมูลจำนวนมาก | `LIKE` + server-side pagination (พอสำหรับหลักแสนแถว) ถ้าช้าค่อยเพิ่ม FULLTEXT ngram |

## 5. ไฟล์ที่จะสร้าง / แก้ไข

**สร้างใหม่**
- `app/core/sequences.py`, `app/core/normalize.py` (เบอร์, IMEI, SN)
- `app/modules/customers/` — models, repository, services, forms, routes, api
- `app/modules/devices/` — models, repository, services, forms, routes, api
- `app/modules/master_data/` — brands, models (CRUD)
- `app/templates/customers/*`, `devices/*`, `master_data/*`, `app/static/js/lookup.js`
- migration Phase 2 + seed รุ่น iPhone
- `tests/test_customers.py`, `tests/test_devices.py`, `tests/test_master_data.py`

**แก้ไข**
- `app/modules/__init__.py` (ลงทะเบียน blueprint), `app/models.py`, `base.html` (เมนู), `home/index.html` (ทางลัด), `app/cli.py` (seed รุ่น)

## 6. สรุปผล Phase 2 (เสร็จแล้ว)

**คำตอบที่ได้จากผู้ใช้**
- เลข CNE ไม่ใช่รหัสลูกค้า ใช้เป็นโน้ตบนเครื่องไว้สแกน จึงเก็บที่อุปกรณ์ (`devices.tag_code`) และค้นหาได้
- รหัสลูกค้ารูปแบบ `C69-00001` ขึ้นต้นใหม่ทุกปี พ.ศ.
- เบอร์ซ้ำ: เตือนและต้องติ๊กยืนยันก่อนบันทึก
- ลูกค้ามีทั้งบุคคลธรรมดาและนิติบุคคล (เลขผู้เสียภาษี + รหัสสาขา)

**สิ่งที่ทำ**
- ตาราง `customers`, `devices`, `device_identifiers`, `brands`, `device_models`, `document_sequences` (migration `a6b89d4af7d8`)
- ลูกค้า: ค้นหา (ชื่อ, เบอร์บางส่วน, รหัส, LINE, อีเมล), เพิ่ม, แก้ไข, เปิด/ปิดการใช้งาน, ดูประวัติการเปลี่ยนแปลง
- อุปกรณ์: เพิ่มจากหน้าลูกค้า, ค้นหาด้วย IMEI/Serial/เลขสติกเกอร์บางส่วน, แก้ไข, ย้ายเจ้าของ, เปิด/ปิดการใช้งาน
- ยี่ห้อ/รุ่น: เพิ่ม, แก้ชื่อ, ปิดใช้งาน มีรุ่น iPhone 12–17 ตั้งต้น 24 รุ่น (`flask rbac sync`)
- คำเตือนต้องยืนยัน (`app/core/warnings.py`) ผูกกับข้อมูลที่ซ้ำแต่ละรายการ ถ้าเปลี่ยนข้อมูลจนเกิดคำเตือนใหม่ ต้องยืนยันใหม่
- API `/api/customers/search`, `/api/devices/search` ตอบ 401 JSON เมื่อยังไม่ login
- แถบค้นหาด้านบนพาไปค้นลูกค้า

**การทดสอบ** — pytest 75 ผ่าน (รวมของ Phase 1) ครอบคลุม: เลขรหัสต่อเนื่อง, เบอร์ซ้ำ (หลัก/สำรอง), ยืนยันผิดรายการต้องถูกปฏิเสธ, IMEI ซ้ำ/เลขท้ายผิด, ซิงก์ดัชนีเมื่อแก้ไข, รุ่นต้องตรงยี่ห้อ, ย้ายเจ้าของ, สิทธิ์ STAFF, API 401

**ข้อจำกัดที่ยังมี**
- ยังไม่มีการ merge ลูกค้าที่ซ้ำกัน (ต้องแก้ด้วยมือ / ปิดใช้งานรายที่ซ้ำ)
- ค้นหาใช้ `LIKE` ถ้าข้อมูลถึงหลายแสนแถวควรพิจารณา FULLTEXT ngram
- ยังไม่มีการนำเข้าลูกค้าจาก Google Sheets (อยู่ใน Phase การนำเข้า)
