# Test Cases — Core Features (ระบบรับเครื่อง/ติดตามงานซ่อม)

ขอบเขต: เฉพาะ core feature ของ flow งานจริง
**เข้าสู่ระบบ → บริษัท/QC → รับเครื่อง (สแกน/OCR) → ติ๊กอาการจากใบราคา YB → งานซ่อม/สถานะ → ปิดงาน → Export CSV/PDF**
รวมใบราคา (price list), อุปกรณ์, ข้อมูลหลักที่ใช้ใน flow, แดชบอร์ด/ตารางสถานะ

ไม่อยู่ในขอบเขต: จัดการผู้ใช้/บทบาท (users, rbac), หน้า audit log, ตั้งค่าระบบ, CLI, R2 storage, logging

Coverage วัดเฉพาะโมดูล core (ดู `.coveragerc`) เป้าหมาย ≥ 90% — `fail_under = 90`

วิธีรัน (ต้องเปิด MySQL ใน Docker ก่อน):

```powershell
.venv\Scripts\python -m pytest --cov --cov-config=.coveragerc
```

คอลัมน์ "Test" = ชื่อฟังก์ชัน test ที่ครอบเคส (`tests/test_core_cases.py` = ชุดใหม่, ไฟล์อื่น = ชุดเดิม)

---

## 1. AUTH — เข้าสู่ระบบ / สิทธิ์

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| AUTH-01 | login ด้วย username/password ถูกต้อง | redirect หน้าแรก, บันทึก login log | `test_auth.py::test_login_success_and_logged` |
| AUTH-02 | username ตัวพิมพ์ใหญ่/เล็กต่างกัน | login ได้ | `test_auth.py::test_login_username_is_case_insensitive` |
| AUTH-03 | รหัสผ่านผิด / ไม่มี user | ข้อความ error เดียวกัน (ไม่บอกว่าผิดอะไร) | `test_wrong_password_generic_error`, `test_unknown_user_same_message` |
| AUTH-04 | ใส่ผิดเกินจำนวนครั้ง | บัญชีถูกล็อก | `test_account_locks_after_max_failures` |
| AUTH-05 | user ถูกปิดใช้งาน | login ไม่ได้ | `test_inactive_user_cannot_login` |
| AUTH-06 | POST login ไม่มี CSRF | ถูกปฏิเสธ | `test_login_without_csrf_rejected` |
| AUTH-07 | `?next=` ชี้ออกนอกเว็บ | ไม่ redirect ออกนอก | `test_open_redirect_blocked` |
| AUTH-08 | logout ต้องเป็น POST | GET ไม่ logout | `test_logout_requires_post` |
| AUTH-09 | ผู้ใช้ต้องเปลี่ยนรหัสครั้งแรก | ถูกบังคับไปหน้าเปลี่ยนรหัส | `test_must_change_password_forces_redirect` |
| AUTH-10 | เปิดหน้าที่ต้อง login โดยไม่ login | redirect ไป /login | `test_core_cases.py::test_auth_10_anonymous_redirected_to_login` |
| AUTH-11 | QC (STAFF) เรียกหน้าที่ไม่มีสิทธิ์ (ข้อมูลหลัก, export, ลบรูป) | 403 | `test_core_cases.py::test_auth_11_staff_forbidden_pages`, `test_export_needs_permission`, `test_staff_cannot_set_price_or_delete_images` |

## 2. COMPANY — บริษัทที่ส่งซ่อม / QC

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| CO-01 | เพิ่มบริษัทด่วนจากหน้า /companies (ไม่ใส่เบอร์) | สร้างลูกค้า CORPORATE รหัส C69-xxxxx | `test_core_cases.py::test_co_01_quick_add_company` |
| CO-02 | เพิ่มบริษัทเบอร์ซ้ำ | 409 แสดงคำเตือน, ยืนยันแล้วบันทึกได้ | `test_core_cases.py::test_co_02_company_duplicate_phone_warning` |
| CO-03 | เพิ่มบริษัทชื่อว่าง / CSRF หมดอายุ | 400 ไม่บันทึก | `test_core_cases.py::test_co_03_company_invalid_and_csrf` |
| CO-04 | รหัสลูกค้ารันต่อเนื่อง, เบอร์ normalize | C69-00001, C69-00002 | `test_customer_code_sequence_and_audit` |
| CO-05 | เบอร์ซ้ำต้องยืนยัน (service) | NeedsConfirmation | `test_duplicate_phone_requires_confirmation` |
| CO-06 | หน้าเพิ่ม/แก้ลูกค้า: prefill จากคำค้น, return_to=intake, ปิด/เปิดใช้งาน, API ค้นหา | ทำงานตามเงื่อนไข | `test_core_cases.py::test_co_06_customer_form_flows` |
| CO-07 | รายชื่อ QC (master_data kind qc) แสดงในหน้ารับเครื่อง | มีชื่อ QC | `test_qc_list_menu_and_edit_keeps_intake_fields` |

## 3. DEVICE — อุปกรณ์

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| DV-01 | เพิ่มเครื่องให้ลูกค้า (หน้าเว็บ) | บันทึก + redirect หน้าเครื่อง | `test_core_cases.py::test_dv_01_create_device_via_routes` |
| DV-02 | เพิ่มเครื่อง return_to=intake | redirect ไปหน้ารับเครื่องพร้อม device_id | `test_dv_01_create_device_via_routes` |
| DV-03 | IMEI ซ้ำเครื่องอื่น | 409 ต้องยืนยัน | `test_core_cases.py::test_dv_03_duplicate_imei_warning_route` |
| DV-04 | ข้อมูลผิด: ไม่มียี่ห้อ, รุ่นไม่ตรงยี่ห้อ, ไม่มีรุ่น, IMEI ไม่ใช่ตัวเลข, IMEI1=IMEI2, ลูกค้าปิดใช้งาน | ValidationError | `test_core_cases.py::test_dv_04_device_validation` |
| DV-05 | แก้ไขเครื่อง / ย้ายเจ้าของ / ปิด-เปิดใช้งาน | บันทึก + audit | `test_core_cases.py::test_dv_05_edit_transfer_active_routes` |
| DV-06 | ย้ายไปลูกค้าเดิม / ลูกค้าที่ปิดอยู่ | แจ้ง error | `test_dv_05_edit_transfer_active_routes` |
| DV-07 | API ค้นหาเครื่อง (< 2 ตัวอักษร = ว่าง) | JSON รายการ | `test_core_cases.py::test_dv_07_device_api_and_404` |
| DV-08 | ย้ายเครื่องแล้วงานเดิมยังเป็นของลูกค้าเดิม | ไม่เปลี่ยน | `test_transfer_keeps_customer_on_old_repairs` |

## 4. INTAKE — รับเครื่อง (หน้าเดียว)

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| IN-01 | รับเครื่องใหม่ + ติ๊กรายการจากใบราคา + แนบรูป | สร้างเครื่อง + งาน, ราคาจากใบราคา YB, รูปเก็บถูก kind | `test_intake.py::test_new_device_with_prices_and_photos` |
| IN-02 | เครื่องเดิม (SN/IMEI ตรง) | ใช้เครื่องเดิม ไม่สร้างซ้ำ | `test_intake.py` (หลายเคส) |
| IN-03 | เครื่องเป็นของบริษัทอื่น | 409 ต้องยืนยัน แล้วย้ายเจ้าของ | `test_device_of_other_company_needs_confirmation_then_moves` |
| IN-04 | ไม่เลือกบริษัท / CSRF หมดอายุ | 400 | `test_core_cases.py::test_in_04_intake_errors` |
| IN-05 | "บันทึกแล้วรับเครื่องถัดไป" (then=next) | กลับหน้ารับเครื่องพร้อมบริษัท/QC เดิม | `test_core_cases.py::test_in_05_intake_next_and_bad_photo` |
| IN-06 | แนบไฟล์ที่ไม่ใช่รูป | งานยังบันทึก + แจ้งเตือนรูปไม่ได้แนบ | `test_in_05_intake_next_and_bad_photo` |
| IN-07 | สแกน SN/IMEI lookup | คืนข้อมูลเครื่อง + งานค้าง | `test_core_cases.py::test_in_07_lookup_api` |
| IN-08 | OCR สติ๊กเกอร์ (stub) / ไม่มี Tesseract / ไม่ใช่รูป / ไฟล์ใหญ่ | 200 / 503 / 422 / 413 | `test_ocr.py::*`, `test_core_cases.py::test_in_08_ocr_limits` |
| IN-09 | Tesseract: ไม่พบโปรแกรม, timeout, exit code ≠ 0, รูปเล็ก/ใหญ่ | ข้อความ error ที่เหมาะสม | `test_core_cases.py::test_in_09_tesseract_errors` |
| IN-10 | ค้นหาด้วยรูป (photo search): อ่านไม่ได้, ไม่พบเครื่อง, พบ 1 งาน, พบเครื่องแต่ไม่มีงาน, หลายงาน | message/URL ตามกรณี | `test_core_cases.py::test_in_10_photo_search` |
| IN-11 | หน้า import Google Sheet (แท็บ 2) | 200 | `test_in_04_intake_errors` |

## 5. REPAIR — งานซ่อม / สถานะ / ปิดงาน

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| RP-01 | สร้างงาน: รหัส R6912-0001, สถานะเริ่มต้น, ประวัติสถานะ, snapshot ราคา | ตามสเปก | `test_create_repair_code_status_history_and_snapshot` |
| RP-02 | เครื่องมีงานค้าง | ต้องยืนยัน | `test_open_repair_on_same_device_needs_confirmation` |
| RP-03 | ข้อมูลงานผิด: SOH, วันอนาคต, ร้าน/QC/ช่างไม่มีจริง, ร้านปิด, รายการมีราคาแต่ไม่มีชื่อ, เกิน 20 รายการ, เครื่องปิดใช้งาน | ValidationError | `test_validation`, `test_core_cases.py::test_rp_03_repair_validation_more` |
| RP-04 | เปลี่ยนสถานะ / ปิดงาน / เปิดงานใหม่ต้องมีสิทธิ์ approve + เหตุผล | ตามกฎ | `test_status_change_close_and_reopen_rules`, `test_core_cases.py::test_rp_04_status_rules_more` |
| RP-05 | แก้ไขงานที่ปิดแล้วต้องมีสิทธิ์ approve | PermissionDenied / redirect | `test_update_closed_repair_requires_approve`, `test_core_cases.py::test_rp_05_edit_routes` |
| RP-06 | แก้ไขงานผ่านหน้าเว็บ (รายการซ่อม, อุปกรณ์ที่ให้มา, version ชนกัน) | บันทึก / 400 | `test_rp_05_edit_routes` |
| RP-07 | ราคาซ่อมจริง (approve เท่านั้น) + audit | ตามกฎ | `test_actual_price_requires_approve_and_is_audited` |
| RP-08 | หมายเหตุ / ประวัติ append-only | แก้/ลบไม่ได้ | `test_history_and_notes_are_append_only`, `test_rp_08_notes_attachments_more` |
| RP-09 | แนบรูป: ตัด EXIF, ปฏิเสธไฟล์ปลอม, ไฟล์ว่าง/ใหญ่/kind ผิด/เกินจำนวน, ลบแบบซ่อน, ดู thumbnail | ตามกฎ | `test_attachment_processing_strips_exif_and_rejects_fakes`, `test_core_cases.py::test_rp_08_notes_attachments_more` |
| RP-10 | ดูรูปของงานอื่น | 404 | `test_attachment_of_other_repair_is_404` |

## 6. PRICE — ใบราคาซ่อม YB / ข้อมูลหลัก

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| PR-01 | นำเข้าใบราคา YB (CSV) | 14 รายการ × 24 รุ่น | `test_load_yb_price_list` |
| PR-02 | นำเข้าใบราคาผิด: ว่าง, ไม่มียี่ห้อ, ไม่มีรุ่น, ราคาไม่ใช่ตัวเลข | ValidationError ไม่บันทึกอะไร | `test_core_cases.py::test_pr_02_load_price_list_errors` |
| PR-03 | QC เพิ่มรายการซ่อม (รหัสอัตโนมัติ / กำหนดเอง / รหัสผิด / ซ้ำ) | ตามกฎ | `test_core_cases.py::test_pr_03_price_list_add_item` |
| PR-04 | แก้ราคาทีละรุ่น / ไม่มีอะไรเปลี่ยน / ราคาผิด | flash ตามผล | `test_core_cases.py::test_pr_04_price_item_edit` |
| PR-05 | ลบราคา 1 รุ่น / ทั้งหมด → บันทึกผู้ลบในประวัติ | ประวัติแสดงผู้ลบ | `test_core_cases.py::test_pr_05_price_delete_history` |
| PR-06 | รหัสอ้างอิง (R001…) ไม่แสดงในหน้าผู้ใช้ | ไม่พบรหัสใน HTML | `test_intake.py::test_new_device_with_prices_and_photos` |
| PR-07 | ข้อมูลหลัก: ยี่ห้อ/รุ่น/ร้าน/อาการ/QC เพิ่ม-แก้-ซ้ำ, ผูกอาการกับราคา, หน้าราคาเดิม | ตามกฎ | `test_master_data_pages`, `test_core_cases.py::test_pr_07_master_data_routes` |
| PR-08 | สถานะงาน: เพิ่ม/แก้, สีผิด, ลำดับผิด, รหัสซ้ำ, ปิดสถานะระบบไม่ได้ | ตามกฎ | `test_core_cases.py::test_pr_08_status_master` |

## 7. LIST / DASHBOARD

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| DB-01 | สถิติแดชบอร์ดตรงกับตัวกรองรายการ | ตรงกัน | `test_dashboard.py::test_stats_match_list_filters` |
| DB-02 | งานค้าง (stale) > 7 วัน, งานของฉัน, กรองรุ่น | ตามสเปก | `test_scope_mine_and_model_filter` |
| DB-03 | QC (ไม่มี dashboard.view) เห็นตารางสถานะ | status board | `test_staff_overview_is_status_table` |
| DB-04 | ค้นหาจากแถบบน → รายการงาน / ลูกค้า / ผู้ใช้ / หน้าแรก ตามสิทธิ์ | redirect ตามสิทธิ์ | `test_search_redirects`, `test_core_cases.py::test_db_04_search_and_health` |
| DB-05 | healthz | `{"status":"ok"}` | `test_db_04_search_and_health` |
| DB-06 | แจ้งเตือนบัญชีล็อก/ยังไม่ตั้งรหัส, กิจกรรมล่าสุด | รายการแจ้งเตือน | `test_core_cases.py::test_db_06_alerts_and_activity` |

## 8. EXPORT

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| EX-01 | Export CSV ตามตัวกรอง | เฉพาะงานที่กรอง | `test_export.py::test_export_csv_follows_filter` |
| EX-02 | กันสูตร Excel (formula injection) | ใส่ `'` นำหน้า | `test_csv_formula_injection_guard` |
| EX-03 | Export PDF รายการ + ใบงานรายเครื่อง | เป็น PDF | `test_export_pdf_list_and_job` |
| EX-04 | Export PDF พร้อมคำอธิบายตัวกรอง (สถานะ, ช่วงวันที่รับ/ปิด, QC, คำค้น) | PDF + audit | `test_core_cases.py::test_ex_04_export_with_filters_and_limit` |
| EX-05 | ข้อมูลเกินจำนวนสูงสุด | redirect + เตือนให้กรองก่อน | `test_ex_04_export_with_filters_and_limit` |
| EX-06 | ไม่มีสิทธิ์ export | 403 | `test_export_needs_permission` |

---

## ผลการทดสอบ (14/12/2569)

- รันทั้งชุด: **154 passed, 0 failed** (ชุดเดิม 123 + ชุดใหม่ `tests/test_core_cases.py` 31)
- Coverage เฉพาะ core: **97.6%** (3,094 statements, ไม่ถูกรัน 75) — ผ่านเกณฑ์ 90%

| โมดูล | Coverage |
|---|---|
| repairs (routes / services / intake / export / filters / images) | 93–100% |
| master_data (ใบราคา, ข้อมูลหลัก) | 94–99% |
| devices | 97–100% |
| customers (บริษัท) | 95–97% |
| auth | 94–96% |
| home (แดชบอร์ด / ตารางสถานะ) | 97–100% |
| services/ocr.py | 99% |

บรรทัดที่เหลือส่วนใหญ่เป็นกิ่ง "แบบฟอร์มหมดอายุ" ใน route ซึ่งไปไม่ถึงจริง เพราะ `CSRFProtect` ตอบ 400 ก่อนถึง route
(ผู้ใช้เห็นหน้า error ของ `CSRFError` handler แทน) และกิ่งกันพลาดบางจุด
