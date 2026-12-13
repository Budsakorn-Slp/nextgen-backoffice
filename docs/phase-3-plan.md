# Phase 3 — งานซ่อม (Repair Management) และประวัติงานซ่อม

## 1. ขอบเขต

| ทำใน Phase 3 | ยังไม่ทำ (Phase ถัดไป) |
|---|---|
| รับเครื่อง: ค้นหาลูกค้า → เลือก/เพิ่มอุปกรณ์ → กรอกอาการ ในหน้าเดียว | Dashboard งานซ่อมเต็มรูปแบบ + ตัวกรองขั้นสูง (Phase 4) |
| รหัสงานซ่อม, วันรับเครื่อง, อาการ, อุปกรณ์ที่ให้มา, สภาพเครื่อง, ผู้รับ, ช่าง | นำเข้าจาก Google Sheets (Phase 5) — เตรียมช่อง `external_ref` ไว้ |
| สถานะงานซ่อมจาก Master Data + ประวัติเปลี่ยนสถานะทุกครั้ง | OCR (Phase 6) |
| ราคาประเมิน / ราคาซ่อมจริง (แยกสิทธิ์แก้ราคา) | ใบเสนอราคา + PDF (Phase 7) |
| รายการอาการเสีย (repair_items) + Master ประเภทอาการเสีย + ราคาตามรุ่น×อาการ | รายงาน/Export (Phase 8) |
| รูปภาพประกอบ (อัปโหลด / ถ่ายจากกล้องมือถือ) เก็บใน R2 แบบ private | |
| หมายเหตุภายใน (เพิ่มได้ ไม่ให้แก้ย้อนหลัง) | |
| ประวัติงานซ่อมในหน้าลูกค้าและหน้าอุปกรณ์ | |

## 2. Database Schema (ร่าง)

- **repair_statuses**: code (UNIQUE), name, color, sort_order, is_initial, is_closed, is_active, is_system  
  ตั้งต้น 6 สถานะตามสเปก (RECEIVED … CLOSED_FAIL) — สถานะระบบแก้ชื่อ/สีได้ แต่ห้ามลบหรือเปลี่ยน code
- **fault_types**: name (UNIQUE), sort_order, is_active
- **model_fault_prices**: model_id, fault_type_id, price DECIMAL(12,2), is_active, UNIQUE(model_id, fault_type_id)
- **repairs**:
  - repair_code (UNIQUE), received_at
  - customer_id, device_id (FK)
  - problem_description, accessories, condition_note
  - received_by_id, technician_id
  - status_id, status_changed_at, closed_at
  - estimated_price, actual_price DECIMAL(12,2)
  - external_ref (UNIQUE, nullable — สำหรับ Sheets)
  - version (กันบันทึกทับกัน), created/updated_by
  - Index: (status_id, received_at), (technician_id, status_id), customer_id, device_id
- **repair_items**: repair_id, fault_type_id (nullable), description, price (snapshot ตอนเลือก), sort_order
- **repair_status_history** *(append-only trigger)*: repair_id, from_status_id, to_status_id, changed_by_id, changed_at, note
- **repair_notes** *(append-only trigger)*: repair_id, body, created_by_id, created_at
- **repair_attachments**: repair_id, storage_key, original_name, content_type, size_bytes, uploaded_by_id, created_at, deleted_at/deleted_by_id (ลบแบบซ่อน)

ความสัมพันธ์: ลูกค้า 1 → อุปกรณ์หลายเครื่อง → อุปกรณ์ 1 → งานซ่อมหลายครั้ง  
งานซ่อมเก็บ `customer_id` ของเจ้าของ ณ วันรับเครื่อง → ย้ายเจ้าของเครื่องภายหลัง ประวัติเดิมไม่เปลี่ยน

## 3. Flow

1. **รับเครื่อง** `/repairs/new`
   1. ค้นหาลูกค้า (API Phase 2) ถ้าไม่พบ → เพิ่มลูกค้าในหน้าต่างเดียวกัน (ตามสิทธิ์)
   2. เลือกเครื่องของลูกค้า หรือเพิ่มเครื่องใหม่ ระบบใช้การตรวจ IMEI ซ้ำแบบเดียวกับ Phase 2
   3. กรอกอาการ ระบบเลือกอาการแล้วแนะนำราคาจาก model_fault_prices (แก้ได้) แล้วบันทึก
   4. ทั้งหมดอยู่ใน transaction เดียว ได้รหัสงาน แล้วสร้างประวัติสถานะแรก (RECEIVED)
2. **เปลี่ยนสถานะ**:
   - ล็อกแถวก่อนเปลี่ยน (`SELECT … FOR UPDATE`)
   - ตรวจ `version` ที่ส่งมากับฟอร์ม ถ้ามีคนเปลี่ยนก่อนแล้ว ให้แจ้งให้โหลดใหม่
   - บันทึก history + audit
3. **ราคา**: แก้ราคาจริงต้องมีสิทธิ์ `repairs.approve` (ดูคำถามข้อ 4) ทุกครั้งบันทึกเป็น audit ก่อน/หลัง
4. **รูปภาพ**:
   - ตรวจชนิดไฟล์จากเนื้อไฟล์ (magic bytes) ไม่ใช่จากนามสกุล
   - จำกัดขนาด แปลงเป็น WebP ลบ EXIF (มีตำแหน่ง GPS)
   - storage key ไม่มีข้อมูลส่วนตัว
   - แสดงผ่าน presigned URL อายุสั้น

## 4. จุดเสี่ยง / กรณีข้อมูลซ้ำ

| กรณี | วิธีจัดการ |
|---|---|
| รับเครื่องเดิมซ้ำโดยไม่ตั้งใจ | ถ้าเครื่องนั้นมีงานที่ยังไม่ปิด แสดงคำเตือนพร้อมลิงก์ งานต้องยืนยันก่อนสร้าง (ไม่บล็อก) |
| สองคนเปลี่ยนสถานะ/แก้ราคาพร้อมกัน | row lock + version |
| เปิดงานที่ปิดแล้วกลับมา | ดูคำถามข้อ 3 |
| ราคา master เปลี่ยนภายหลัง | repair_items เก็บราคา snapshot |
| รูปมี GPS / ข้อมูลส่วนตัว | ลบ EXIF, bucket private, presigned URL |
| ไฟล์ปลอมนามสกุล | ตรวจ magic bytes + เปิดด้วย Pillow ได้จริง |
| ประวัติสถานะถูกแก้ย้อนหลัง | trigger กัน UPDATE/DELETE |
| ลบงานซ่อม | ไม่มีการลบจริง — ใช้สถานะยกเลิก (ถ้าต้องการ) |

## 5. ไฟล์ที่จะสร้าง / แก้ไข

**สร้างใหม่**
- `app/modules/repairs/` — models, repository, services (intake, status, pricing, notes), forms, routes, api
- `app/modules/repairs/attachments.py` — ตรวจ/แปลงรูป + storage
- `app/modules/master_data/` เพิ่ม: fault types, ราคาตามรุ่น×อาการ, สถานะงานซ่อม
- `app/templates/repairs/*`, `app/static/js/repair_intake.js`
- migration Phase 3 (+ trigger append-only), seed สถานะ
- `tests/test_repairs.py`, `tests/test_repair_attachments.py`

**แก้ไข**
- `app/models.py`, `app/modules/__init__.py`, `base.html` (เมนูงานซ่อม)
- หน้าลูกค้า/อุปกรณ์ (แท็บประวัติงานซ่อม)
- `app/cli.py` (seed)
- `requirements.txt` (Pillow)

## 6. คำตอบจากผู้ใช้

- รหัสงานซ่อม: `R6912-0001` (ปี พ.ศ. 2 หลัก + เดือน, เริ่มนับใหม่ทุกเดือน)
- ผู้รับผิดชอบ: เลือกร้านซ่อม (Master Data เช่น YB) + ผู้ดูแลงานที่เป็นผู้ใช้ในระบบ ไม่บังคับทั้งคู่
- งานที่ปิดแล้ว: เปิดกลับมาได้เฉพาะผู้มีสิทธิ์ `repairs.approve` และต้องใส่เหตุผล
- ราคาซ่อมจริง: แก้ได้เฉพาะผู้มีสิทธิ์ `repairs.approve` (ราคาประเมินให้ผู้รับเครื่องใส่ได้)

## 7. สรุปผล Phase 3 (เสร็จแล้ว)

**ตารางใหม่** (migration `197d48eaf589`)
- `repair_shops`, `fault_types`, `model_fault_prices`, `repair_statuses`
- `repairs`, `repair_items`, `repair_status_history`, `repair_notes`, `repair_attachments`
- trigger กันแก้/ลบ `repair_status_history` และ `repair_notes`

**งานซ่อม**
- รับเครื่อง 2 ขั้น
  1. ค้นหาลูกค้าเดิม ถ้าไม่พบ เพิ่มลูกค้าใหม่แล้วกลับมาหน้ารับเครื่องให้อัตโนมัติ
  2. เลือกเครื่อง (หรือเพิ่มเครื่องใหม่แล้วกลับมา) แล้วกรอกอาการ รายการซ่อม อุปกรณ์ที่ให้มา สภาพเครื่อง ร้านซ่อม และผู้ดูแลงาน
- ราคาอ้างอิงตามรุ่น×อาการถูกใส่ให้อัตโนมัติ แก้ได้ และเก็บเป็น snapshot ในงาน
- ถ้าเครื่องเดิมยังมีงานที่ยังไม่ปิด จะเตือนและต้องยืนยันก่อน
- เปลี่ยนสถานะได้ บันทึกสถานะก่อน/หลัง ผู้ทำ เวลา และหมายเหตุ ทุกครั้ง
- กันสองคนบันทึกทับกันด้วย row lock + version
- แก้ราคาซ่อมจริง และเปิดงานที่ปิดแล้ว ต้องมีสิทธิ์อนุมัติ ทุกครั้งบันทึกใน audit
- หมายเหตุภายใน เพิ่มได้อย่างเดียว แก้หรือลบย้อนหลังไม่ได้
- รูปภาพ
  - ตรวจว่าเป็นรูปจริง แปลงเป็น WebP และลบ EXIF/GPS
  - ทำรูปย่อ เก็บใน storage แบบ private
  - แสดงผ่าน route ที่ตรวจสิทธิ์ (R2 ใช้ presigned URL)
  - ลบแบบซ่อน ต้องมีสิทธิ์ `repairs.delete`
- หน้าลูกค้าและหน้าอุปกรณ์แสดงประวัติงานซ่อม งานเก่ายังผูกกับเจ้าของ ณ วันรับเครื่อง แม้ย้ายเจ้าของเครื่องภายหลัง
- รายการงานซ่อม ค้นได้ด้วยเลขที่งาน ชื่อ เบอร์ IMEI/Serial และกรองด้วยสถานะ งานเปิด/ปิด และร้าน

**Master Data**
- แท็บ: ยี่ห้อและรุ่น / อาการเสีย / ราคาซ่อม / สถานะงานซ่อม / ร้านซ่อม
- ตั้งต้น 6 สถานะ, 12 อาการ และร้าน YB
- ราคาซ่อมยังว่างอยู่ ต้องให้ผู้ใช้กรอกตามใบราคา

**การทดสอบ** — pytest 90 ผ่าน (Phase 3 เพิ่ม 15)
- รหัสงาน และราคา snapshot
- เตือนงานค้าง
- กติกาเปิด/ปิดงาน และ version ชนกัน
- สิทธิ์แก้ราคา
- ตารางที่แก้ย้อนหลังไม่ได้ (trigger)
- ค้นหา
- ย้ายเจ้าของเครื่อง
- รูป: ลบ EXIF, ปฏิเสธไฟล์ปลอม, ไฟล์ดีปนไฟล์เสียแล้วไม่บันทึกเลย, เปิดรูปข้ามงานไม่ได้
- flow ผ่านหน้าเว็บ และสิทธิ์ STAFF

**ข้อจำกัดที่ยังมี**
- ไม่รองรับไฟล์ HEIC จาก iPhone โดยตรง (ส่วนใหญ่เบราว์เซอร์แปลงเป็น JPEG ให้ตอนอัปโหลด)
- อัปโหลดรูปทำใน request ยังไม่ใช้ background worker (พิจารณาใน Phase 8 ถ้าช้า)
- Dashboard งานซ่อมและตัวกรองตามช่วงวันที่/ช่าง อยู่ใน Phase 4
