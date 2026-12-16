# Test Cases — Core Features (ระบบรับเครื่อง/ติดตามงานซ่อม)

ขอบเขต: เฉพาะ core feature ของ flow งานจริง
**เข้าสู่ระบบ → บริษัท/QC → รับเครื่อง (ทีละเครื่อง หรือนำเข้าหลายเครื่องจาก Google Sheet) → ติ๊กอาการจากใบราคา YB → งานซ่อม/สถานะ/หมายเหตุ/กำหนดส่ง → ปิดงาน → Export CSV/PDF**
รวมใบราคา (price list), อุปกรณ์, ข้อมูลหลักที่ใช้ใน flow, หน้าภาพรวม (แท็บสถานะ), หลายภาษา (ไทย/อังกฤษ/จีน)

ไม่อยู่ในขอบเขต: จัดการผู้ใช้/บทบาท (users, rbac), หน้า audit log, ตั้งค่าระบบ, CLI, R2 storage, logging

Coverage วัดเฉพาะโมดูล core (ดู `.coveragerc`) เป้าหมาย ≥ 90% — `fail_under = 90`

วิธีรัน (ต้องเปิด MySQL ใน Docker ก่อน):

```powershell
.venv\Scripts\python -m pytest --cov --cov-config=.coveragerc
```

คอลัมน์ "Test" = ชื่อฟังก์ชัน test ที่ครอบเคส (`test_core_cases.py` = รอบแรก, `test_core_cases_v2.py` = รอบอัปเดต 14/12/2569, ไฟล์อื่น = ชุดที่มากับฟีเจอร์)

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
| AUTH-11 | QC (STAFF) เรียกหน้าที่ไม่มีสิทธิ์ (สถานะงาน, ราคาซ่อมจริง, export, ลบรูป) | 403 | `test_core_cases.py::test_auth_11_staff_forbidden_pages`, `test_export_needs_permission`, `test_staff_cannot_set_price_or_delete_images` |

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
| RP-08 | ประวัติสถานะ append-only | แก้/ลบไม่ได้ | `test_status_history_is_append_only`, `test_rp_08_notes_attachments_more` |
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

## 7. LIST / OVERVIEW (หน้าภาพรวม)

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| DB-01 | ตัวกรองรายการงาน (สถานะ, ร้าน, QC, วันที่, ค้าง) | ตรงตามเงื่อนไข | `test_dashboard.py::test_list_filters`, `test_bad_query_args_are_ignored`, `test_list_page_tolerates_bad_args` |
| DB-02 | งานค้าง (stale) > 7 วัน, งานของฉัน, กรองรุ่น | ตามสเปก | `test_scope_mine_and_model_filter` |
| DB-03 | หน้าภาพรวม: แท็บ ทั้งหมด/กำลังซ่อม/รอดำเนินการ/เกินกำหนด/เสร็จแล้ว + จำนวน + ค้นหา, เมนูสถิติถูกเอาออก | ตามสเปก | `test_overview_tabs_counts_and_search`, `test_stats_menu_removed`, `test_core_cases_v2.py::test_dd_02_overview_tabs_and_export_tab` |
| DB-04 | ค้นหาจากแถบบน → รายการงาน / ลูกค้า / ผู้ใช้ / หน้าแรก ตามสิทธิ์ | redirect ตามสิทธิ์ | `test_search_redirects`, `test_core_cases.py::test_db_04_search_and_health` |
| DB-05 | healthz: ปกติ / ฐานข้อมูลล่ม | 200 `ok` / 503 `db_error` | `test_db_04_search_and_health`, `test_core_cases_v2.py::test_ops_01_healthz_db_error` |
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
| EX-07 | Export ตามแท็บของหน้าภาพรวม (`?tab=`) | ได้เฉพาะงานในแท็บนั้น | `test_core_cases_v2.py::test_dd_02_overview_tabs_and_export_tab` |


## 9. NOTE / DUE DATE / ORI-NON — งานซ่อม (รอบอัปเดต)

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| NT-01 | เพิ่ม/แก้/ลบหมายเหตุภายในผ่านหน้าเว็บ | แก้ได้, ลบแบบซ่อน, ประวัติงานบันทึก "แก้/ลบหมายเหตุ" พร้อมผู้ทำ | `test_core_cases_v2.py::test_nt_01_note_edit_delete_routes_and_ownership`, `test_notes_edit_delete_are_audited` |
| NT-02 | QC แก้/ลบหมายเหตุของคนอื่น | ไม่ได้ (PermissionDenied) — ผู้มีสิทธิ์อนุมัติทำได้ | `test_nt_01_…`, `test_core_cases_v2.py::test_nt_02_note_rules_service` |
| NT-03 | แก้เป็นข้อความว่าง / ข้อความเดิม / หมายเหตุที่ลบแล้ว / ของงานอื่น | ValidationError / ไม่บันทึกซ้ำ / NotFound | `test_nt_02_note_rules_service` |
| DD-01 | ตั้งกำหนดส่ง (YYYY-MM-DD) ในหน้าแก้ไข | บันทึก + แสดงค่าเดิมในฟอร์ม | `test_core_cases_v2.py::test_dd_01_due_date_and_parts_origin_via_edit`, `test_due_date` |
| DD-02 | กำหนดส่งว่าง | ใช้ค่าเริ่มต้น = วันรับ + วันค้าง (ตั้งค่าระบบ) | `test_dd_01_…` |
| DD-03 | กำหนดส่งผิดรูปแบบ | 400 | `test_dd_01_…` |
| PO-01 | ORI/NON: รับ ori/non/แท้/ไม่แท้, ค่าผิด → 400, ไม่ส่งช่อง = คงค่าเดิม | ตามกฎ | `test_parts_origin_field`, `test_dd_01_…` |
| ED-01 | งานที่นำเข้าจากชีต ติ๊กอาการในหน้าแก้ไขได้ (ราคาเดิมคงไว้) | ราคาตามใบราคา / snapshot | `test_edit_tick_faults_for_imported_job` |
| ED-02 | ร้าน/QC/ผู้ดูแลที่ถูกปิดใช้งาน หรืออาการที่ไม่มีในรายการแล้ว ยังแสดงในงานเดิม | ไม่หลุดจากฟอร์ม | `test_dd_01_…`, `test_edit_assignee_card_is_name_and_date_and_keeps_shop` |

## 10. IMPORT — นำเข้าหลายเครื่องจาก Google Sheet / CSV

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| IM-01 | วางข้อมูลมีหัวตาราง / ไม่มีหัวตาราง | จับคู่รุ่น/ความจุ/สี/ร้าน/วันที่ ถูกต้อง | `test_sheet_import.py::test_parse_matches_models_shops_dates` |
| IM-02 | ดูตัวอย่างก่อน → ยังไม่บันทึก, กดนำเข้า → สร้างงานเฉพาะแถวที่ผ่าน | ตามสเปก | `test_preview_then_import` |
| IM-03 | วางชุดเดิมซ้ำ | แถวที่มีงานค้างถูกข้าม (กันนำเข้าซ้ำ) | `test_preview_then_import` |
| IM-04 | แถวผิด: รุ่นไม่มี, SN/IMEI ซ้ำในชีต, ไม่มีอาการ, อาการยาวเกิน, ร้านไม่มี, วันที่อ่านไม่ได้/อนาคต, IMEI ไม่ใช่ตัวเลข | แถวนั้นเป็น error | `test_parse_matches_models_shops_dates`, `test_core_cases_v2.py::test_im_01_parse_edge_cases` |
| IM-05 | คำเตือน: ORI/NON อ่านไม่ออก, ไม่มี SN/IMEI, IMEI checksum, วันที่เก่ากว่า 1 ปี, เครื่องมีในระบบแล้ว | นำเข้าได้ + แสดงคำเตือน | `test_im_01_parse_edge_cases` |
| IM-06 | IMEI 2 เลข (คอลัมน์ IMEI2), หมายเหตุ, เกิน MAX_ROWS | แยก IMEI1/2, ตัดที่ MAX_ROWS + แจ้ง | `test_im_01_parse_edge_cases` |
| IM-07 | ไม่เลือกบริษัท / ไม่มีแถวพร้อม / บริษัทปิดใช้งาน | error / แถวล้มเหลวแยกรายแถว ไม่ล้มทั้งชุด | `test_core_cases_v2.py::test_im_02_run_rules` |
| IM-08 | วันที่ตั้งต้น + QC ที่เลือก, วันที่ตั้งต้นผิดรูปแบบถูกเมิน | ใช้กับทุกแถว | `test_im_02_run_rules`, `test_core_cases_v2.py::test_im_03_import_route_options_and_errors` |
| IM-09 | ดาวน์โหลดเทมเพลต CSV / ต้อง login | 200 / redirect | `test_preview_then_import`, `test_import_needs_login` |
| GS-01 | ลิงก์ Google Sheet → URL export CSV (รองรับ gid, ลิงก์ publish) | ถูกต้อง | `test_google_sheet_link` |
| GS-02 | ลิงก์ไม่ใช่ Google / http / โดเมนปลอม / file:// | ปฏิเสธ (กัน SSRF) | `test_google_sheet_link`, `test_core_cases_v2.py::test_gs_01_fetch_errors_and_download` |
| GS-03 | ชีตไม่ได้แชร์ (ได้ HTML / 401-403-404 / ถูกพาไปหน้าล็อกอิน) | ข้อความ "ตั้งค่าแชร์เป็นทุกคนที่มีลิงก์" | `test_google_sheet_link`, `test_gs_01_…` |
| GS-04 | เน็ตล่ม / timeout / 5xx / ไฟล์ใหญ่เกิน 2 MB | ข้อความดึงไม่สำเร็จ / มากเกินไป | `test_gs_01_…`, `test_im_03_…` |

## 11. I18N — หลายภาษา

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| I18N-01 | สลับภาษา (cookie), ไม่ redirect ออกนอกเว็บ, ภาษาที่ไม่รู้จักถูกเมิน | ตามสเปก | `test_i18n.py::test_set_language_cookie_and_safe_redirect` |
| I18N-02 | หน้า login / หน้าหลักแสดงได้ 3 ภาษา | ข้อความแปล | `test_login_page_in_three_languages`, `test_pages_render_in_english` |
| I18N-03 | หน้า core ทุกหน้าเปิดได้ใน th/en/zh | 200 ทุกหน้า | `test_core_cases_v2.py::test_i18n_01_translate_and_catalog` |
| I18N-04 | ข้อความที่มีค่าแทรก, ข้อความที่ไม่มีคำแปล → ใช้ภาษาไทย | ตามสเปก | `test_translate_patterns_and_fallback`, `test_i18n_01_…` |
| I18N-05 | คำแปลครบทุก template/JS และ placeholder ตรงกัน | ครบ | `test_catalog_entries_complete_and_placeholders_match`, `test_every_template_and_js_string_is_translated` |

## 12. DEPLOY — ย้ายข้อมูลตั้งต้น / ระบบ production

| ID | กรณีทดสอบ | ผลที่คาดหวัง | Test |
|---|---|---|---|
| MIG-01 | `flask data export` → `flask data restore --yes` บนเครื่องใหม่ | บริษัท, QC, ผู้ใช้, ใบราคา ตรงกับต้นทาง (ทศนิยม/วันที่ไม่เพี้ยน) | `test_core_cases_v2.py::test_mig_01_data_export_restore_roundtrip` |
| MIG-02 | restore ไม่ใส่ `--yes` / เครื่องที่มีงานซ่อมแล้ว / ไฟล์คนละเวอร์ชัน schema / ไฟล์ขาดตาราง | ปฏิเสธ ไม่แตะข้อมูล | `test_mig_01_…` |
| DEP-01 | image production + MySQL image ของ Render (datadir โฟลเดอร์ย่อย) : migrate, rbac sync, restore, healthz | `{"status":"ok"}` | ทดสอบมือใน Docker (ดูผลด้านล่าง) |
| DEP-03 | test ทั้งชุดกับ MariaDB 11.8 (ฐานข้อมูลของ Render ฟรี) | ผ่านเหมือน MySQL 8.4 | รัน pytest ชี้ไป MariaDB (ดูผลด้านล่าง) |
| DEP-04 | image ฟรี (เว็บ + MariaDB, RAM 512 MB, CPU 0.5): migrate, โหลด seed, login, 8 หน้าหลัก, OCR สติ๊กเกอร์จริง, รับเครื่อง 1 งาน, export PDF | ผ่านทุกข้อ | ทดสอบมือใน Docker (ดูผลด้านล่าง) |
| DEP-02 | หลัง deploy: login แล้วเปิดหน้าหลัก/งานซ่อม/รับเครื่อง/นำเข้า/บริษัท/ใบราคา/QC, export CSV/PDF, สลับภาษา, Tesseract มีใน image | 200 ทุกหน้า, PDF/CSV ถูกชนิด | ทดสอบมือใน Docker (ดูผลด้านล่าง) |

## 13. CAM — กล้อง (มือถือ / คอมพิวเตอร์) · รูป · วิดีโอ

จุดที่มีกล้อง: ค้นหาด้วยรูปที่แถบด้านบน (ทุกหน้า), สติ๊กเกอร์ (OCR) / รูป / วิดีโอตอนรับเครื่อง, แนบไฟล์ระหว่างซ่อม, รูป / วิดีโอตอนปิดงาน
มือถือ / แท็บเล็ตใช้กล้องของระบบ (`capture="environment"`) · คอมพิวเตอร์เปิดหน้าต่างกล้องในหน้าเว็บ (`webcam.js`)

| ID | กรณีทดสอบ | ผลที่คาดหวัง | ทดสอบโดย |
|---|---|---|---|
| CAM-01 | ทุกหน้าที่มีกล้องมีช่องถ่ายรูป/วิดีโอครบ ชนิดไฟล์ถูก (รูป `image/*`, วิดีโอ `video/*`), webcam.js โหลดหลัง bootstrap, หน้า login ไม่มีกล้อง | ครบทุกจุด | `test_camera.py::test_cam_01_…`, `test_cam_01b_…` |
| CAM-02 | ข้อความในหน้าต่างกล้องแปล EN/ZH ครบ, กฎในสคริปต์ตรงกับเซิร์ฟเวอร์ (90 วินาที, MP4, ไม่อัดเสียง, มือถือใช้กล้องระบบ) | ไม่มีข้อความตกหล่น | `test_cam_02_…`, `test_cam_02b_…` |
| CAM-03 | วิดีโอ MP4 แบบที่ Chrome อัด (fragmented: moov + moof + mfra) อ่านความยาวได้, ≤ 90 วิ ผ่าน, เกิน → ไม่ผ่าน; รูป/วิดีโอ webcam ใช้ได้ทั้งรับเครื่อง ระหว่างซ่อม ปิดงาน (เก็บ kind/stage/ความยาวถูก) | เก็บถูก, วิดีโอยาวเกินถูกปฏิเสธ ไม่สร้างงาน | `test_cam_03_…`, `test_cam_03b_…`, `test_cam_03c_…` |
| CAM-04 | รูปจาก webcam → OCR สติ๊กเกอร์ และค้นหาด้วยรูป | อ่าน SN / IMEI / SOH ได้ | `test_cam_04_…` |
| CAM-05 | รูป/วิดีโอตอนรับเครื่องไม่บังคับ (ไม่แนบ / แนบแค่สติ๊กเกอร์ ก็บันทึกได้) · ปิดงานยังต้องแนบอย่างน้อย 1 ไฟล์ | ตามนั้น | `test_intake.py::test_intake_without_photos_or_videos`, `test_media.py::test_sticker_photo_alone_is_accepted`, `test_video_only_intake_and_close_needs_media` |
| CAM-10 | คอมพิวเตอร์: กดช่อง "ถ่ายรูป" → เปิดหน้าต่างกล้อง (ไม่ใช่หน้าต่างเลือกไฟล์) แสดงภาพสด, หัวข้อตรงชนิด (ถ่ายรูป / อัดวิดีโอ), ซ่อนปุ่มที่ไม่เกี่ยว | ตามนั้น | ทดสอบมือในเบราว์เซอร์ (กล้องจำลอง) |
| CAM-11 | มีกล้อง 2 ตัว: เลือกได้จากรายการ, จำกล้องที่เลือก เปิดครั้งต่อไปใช้ตัวเดิม · กล้อง 1 ตัว: รายการเลือกถูกปิด | ตามนั้น | ทดสอบมือ |
| CAM-12 | กล้องที่จำไว้ถูกถอดออก | ลืมกล้องเดิม แล้วเปิดกล้องตัวแรกให้เอง | ทดสอบมือ |
| CAM-13 | ถ่ายสติ๊กเกอร์จากกล้องคอมพิวเตอร์ | ได้ไฟล์ `webcam-วันที่.jpg` → OCR กรอกรุ่น ความจุ สี Model SOH SN IMEI ครบ, ปิดหน้าต่างและปิดกล้อง | ทดสอบมือ |
| CAM-14 | อัดวิดีโอ: ตัวนับเวลาเดิน, ระหว่างอัดถ่ายรูป/เปลี่ยนกล้องไม่ได้, กดหยุด → ได้ `.mp4` + พรีวิว | ตามนั้น | ทดสอบมือ |
| CAM-15 | อัดครบ 90 วินาที | หยุดอัดเองและได้ไฟล์ | ทดสอบมือ (เลื่อนเวลา) |
| CAM-16 | ปิดหน้าต่างระหว่างอัด | ไม่มีไฟล์ค้างในช่อง, กล้องถูกปิด | ทดสอบมือ |
| CAM-17 | ไม่อนุญาตกล้อง / ไม่พบกล้อง / กล้องถูกโปรแกรมอื่นใช้ / error อื่น | ข้อความบอกวิธีแก้แต่ละแบบ, ปุ่มถ่ายถูกปิด | ทดสอบมือ |
| CAM-18 | "เลือกไฟล์แทน" | ปิดหน้าต่างกล้อง แล้วเปิดหน้าต่างเลือกไฟล์ของเบราว์เซอร์ตามปกติ | ทดสอบมือ |
| CAM-19 | ครบวงจรผ่านเว็บ: รับเครื่องด้วยรูป+วิดีโอจาก webcam → แนบรูประหว่างซ่อม → ปิดงานด้วยวิดีโอ webcam → ค้นหาด้วยรูปที่แถบด้านบน | งานถูกสร้าง/ปิด, เก็บไฟล์ 4 ไฟล์ stage ถูก, ค้นหาเจองาน | ทดสอบมือ |
| CAM-20 | มือถือ (จอสัมผัส) | ไม่เปิดหน้าต่างกล้องของเว็บ ใช้กล้องของระบบ (`capture`) | ทดสอบมือ (จำลองมือถือ 375×812) |
| CAM-21 | ปุ่ม "สแกน" บาร์โค้ดบนคอมพิวเตอร์ที่ไม่มี BarcodeDetector | บอกให้ใช้เครื่องยิงบาร์โค้ด/พิมพ์ และเลื่อนไปช่องค้นหา | ทดสอบมือ |

## 14. PDF — รับเครื่องด้วยแบบฟอร์มส่งมอบอุปกรณ์ (PDF)

ไฟล์ทดสอบสร้างเองด้วย fpdf2 (ข้อมูลสมมติ) · เทสพื้นฐานอยู่ใน `test_pdf_import.py` · กรณีขอบอยู่ใน `test_pdf_lots_cases.py`

| ID | กรณีทดสอบ | ผลที่คาดหวัง | ทดสอบโดย |
|---|---|---|---|
| PDF-01 | อ่านหัวข้อ/ค่าในเอกสาร ต่อสระที่ pypdf แยก, ค่าหลายบรรทัด, "-" = ว่าง, SN ตัดช่องว่าง+ตัวใหญ่, IMEI 2 ตัว | อ่านถูกทุกช่อง | `test_parse_text_…`, `test_pdf_04_…` |
| PDF-02 | วันที่ส่งมอบ พ.ศ./ค.ศ., วันที่ไม่มีจริง | 2569 → 2026, วันผิด → ไม่ใช้ | `test_pdf_01_…` |
| PDF-03 | ไฟล์ไม่ใช่ PDF / PDF เสีย / ใหญ่เกิน 15 MB / ใส่รหัสผ่าน / ไม่ใช่แบบฟอร์มส่งมอบ / ไม่เลือกไฟล์ / ไม่มี CSRF | ข้อความบอกสาเหตุ (400) ไม่สร้างงาน | `test_read_pdf_…`, `test_pdf_02_…`, `test_pdf_10_…` |
| PDF-04 | รูปประกอบ: เฉพาะ JPEG, ตัดรูปซ้ำ, ข้ามรูปเล็ก/โลโก้ PNG, ไม่เกิน 12 รูป | ตามนั้น | `test_pdf_03_…` |
| PDF-05 | สิทธิ์: ไม่มีสิทธิ์รับเครื่อง → 403 ทั้งหน้า ไฟล์ และรูป; ไม่ login → ไปหน้า login | ตามนั้น | `test_pdf_11_…` |
| PDF-06 | เลือกบริษัทให้อัตโนมัติ: ผู้ส่งมอบ → บริษัท Partner; ผู้ใช้เลือกไว้ก่อน → ใช้ที่ผู้ใช้เลือก | ตามนั้น | `test_upload_review_…`, `test_pdf_12_…` |
| PDF-07 | รุ่นที่ไม่มีในข้อมูลหลัก → กรอกเป็นข้อความ บันทึกได้เมื่อเลือกยี่ห้อ | ตามนั้น | `test_pdf_13_…` |
| PDF-08 | วันที่รับ = วันส่งมอบ เฉพาะวันที่ผ่านมาแล้ว (วันนี้/อนาคต → ใช้เวลาบันทึก) | ตามนั้น | `test_upload_review_…`, `test_pdf_14_…` |
| PDF-09 | บันทึกไม่ผ่าน (ลืมเลือกบริษัท) / มีงานค้างต้องยืนยัน → เอกสารยังอยู่ ไม่ต้องอัปโหลดใหม่ แล้วบันทึกต่อได้ | ตามนั้น | `test_pdf_15_…`, `test_pdf_18_…` |
| PDF-10 | เอกสารเดียวกันรับได้ครั้งเดียว: อัปโหลดซ้ำ / เปิดสองแท็บแล้วบันทึกทั้งคู่ | ครั้งที่สองถูกปฏิเสธ ไม่มีงาน/ไฟล์เกิน | `test_upload_review_…`, `test_pdf_16_…` |
| PDF-11 | token ปลอม / ชี้ไฟล์อื่น / ไฟล์หาย / หมดอายุ 24 ชม. / รูปลำดับเกิน | กลับหน้าอัปโหลด หรือ 404 | `test_expired_…`, `test_pdf_17_…` |
| PDF-12 | บันทึก: เลข SR เป็นเลขอ้างอิงค้นหาได้, เก็บข้อมูลเอกสาร, แนบ PDF (DOC) + รูป, เปิดเอกสารจากหน้างานได้, key ไม่มีข้อมูลลูกค้า, ปุ่ม "รับเครื่องต่อ" | ตามนั้น | `test_upload_review_…`, `test_pdf_19_…` |
| PDF-13 | PDF ไม่นับเป็นไฟล์ตอนปิดงาน | ปิดงานไม่ได้จนกว่าจะแนบรูป/วิดีโอ | `test_pdf_19_…` |
| PDF-14 | เทียบข้อมูลงานกับเอกสาร (รุ่น ความจุ "128 GB"="128GB" สี ไม่สนตัวพิมพ์ SN IMEI) | ตรง/ไม่ตรงถูกต้อง | `test_compare_…`, `test_pdf_20_…` |
| PDF-15 | ข้อความในเอกสารมี HTML | แสดงเป็นข้อความ (escape) | `test_pdf_21_…` |
| PDF-16 | ไฟล์ตัวอย่าง: no-store, แสดงในกรอบเฉพาะเว็บเรา, CSP ปิดทุกอย่าง | ตามนั้น | `test_pdf_22_…` |
| PDF-17 | สองคนกดบันทึกเอกสารเดียวกัน "พร้อมกันจริง ๆ" | คนที่สองได้ข้อความแจ้ง ไม่ใช่ error | `test_pdf_23_…` ✅ แก้แล้ว |
| PDF-20 | ครบวงจรในเบราว์เซอร์: อัปโหลด → เห็น PDF + กรอกครบ → ติ๊กอาการ (ราคา 2,600) → บันทึก → หน้างานเทียบตรงทุกช่อง → เปิดเอกสาร → ค้นหาเลข SR → อัปโหลดซ้ำถูกปฏิเสธ | ตามนั้น | ทดสอบมือ |

## 15. LOT — ล็อตรับเข้า / ส่งคืน (หลังบ้าน)

| ID | กรณีทดสอบ | ผลที่คาดหวัง | ทดสอบโดย |
|---|---|---|---|
| LOT-01 | รูปแบบรหัส: ล็อต `YYYYMMDD-จำนวน-ลำดับ3หลัก`, เคส `ล็อต-ลำดับ` (≥ 2 หลัก) | ตามนั้น | `test_lots.py::test_codes_format` |
| LOT-02 | รับเครื่องทุกช่องทาง (ทีละเครื่อง / ชีต / PDF) เข้าล็อต IN ของบริษัทนั้นวันนั้น | 1 บริษัท 1 วัน 1 ล็อต | `test_receive_lots_…`, `test_lot_01_…`, `test_lot_02_…` |
| LOT-03 | ตัดล็อตเมื่อพ้นวัน: ล็อกจำนวน ออกรหัส, external_key = เลข SR-วันที่ | ตามนั้น | `test_receive_lots_…`, `test_lot_01_…` |
| LOT-04 | ลำดับล็อตของวันนับรวมทุกบริษัททุกทิศทาง | IN a=001, IN b=002, OUT a=003 | `test_lot_03_…` |
| LOT-05 | ปิดงาน → ล็อต OUT · เปิดงานใหม่วันเดียวกัน → ถอนออก · ถอนหมด → ล็อตปิดแบบไม่มีรหัส | ตามนั้น | `test_return_lot_…`, `test_lot_05_…` |
| LOT-06 | เปิดงานใหม่ "วันถัดไป" (ล็อตเมื่อวานควรตัดแล้ว) | ประวัติล็อต OUT เดิมต้องอยู่ | `test_lot_04_…` ✅ แก้แล้ว |
| LOT-07 | วันที่ล็อต = วันที่บันทึก ไม่ใช่วันที่รับย้อนหลัง | ตามนั้น | `test_lot_06_…` |
| LOT-08 | ค้นหาด้วยรหัสล็อต/เคส/SR-วันที่ เจองาน (ค้นแล้วตัดล็อตที่ค้างให้), ข้อความอื่นที่มี "-" หรือ SQL ไม่ error | ตามนั้น | `test_search_by_code_…`, `test_lot_07_…` |
| LOT-09 | ไม่แสดงรหัสล็อตบนหน้าจอ / รายการ / PDF / CSV | ไม่พบรหัส | `test_search_by_code_…`, `test_lot_09_…` |
| LOT-10 | CLI `flask lots close` (ไม่ตัดวันนี้ถ้าไม่ใส่ --today), `flask lots trace` ด้วยรหัสล็อต / เลขงาน (ตัวเล็กก็ได้) / เลข SR / ไม่พบ | ตามนั้น | `test_cli_close_…`, `test_lot_08_…` |
| LOT-11 | ปิดงาน 2 บริษัทพร้อมกันในวันที่ยังไม่มีล็อต OUT | ไม่ชนกัน (คำขอที่สองรอ lock) ได้ 2 ล็อต | `test_lots_concurrency.py` |
| LOT-12 | ย้ายข้อมูลตั้งต้น: ไฟล์ export ไม่พกล็อต, restore ยังปฏิเสธเครื่องที่มีงาน | ตามนั้น | `test_lot_10_…` |

---

## 16. IH / TAB / IMS — ประวัติการรับเครื่อง · แท็บรับเครื่อง · ตรวจช่องก่อนส่ง · ตรวจรูปแบบชีต

ไฟล์เทส: `tests/test_intake_round3.py` (+ `test_core_cases_v2.py::test_ih_01_…`, `test_im_04_…`)

| ID | กรณีทดสอบ | ผลที่คาดหวัง | ทดสอบโดย |
|---|---|---|---|
| FIX-01 | สองคน (คนละ session) อ่าน PDF เดียวกันแล้วกดบันทึกพร้อมกันจริง (สองเธรด บังคับจังหวะ) | คนแรกได้งาน คนที่สองได้ 400 "รับเข้าระบบแล้ว (งาน R…)" เอกสารยังอยู่ · งาน 1 · DOC 1 · ล็อต 1 | `test_fix_01_…` (รันซ้ำ 3 รอบผ่าน) |
| FIX-01b | หลังชนกันแบบ FIX-01 ไม่มีข้อมูลเครื่องค้าง | เครื่อง 1 รายการ | `test_fix_01b_…` ✅ (แก้แล้ว: เครื่อง+งานอยู่ transaction เดียว `atomic()`) |
| FIX-02 | เลขอ้างอิงซ้ำ → DuplicateError เฉพาะ external_ref, เลขยาวเกินตัดเหลือ 100 ตัว | ตามนั้น | `test_fix_02_…` |
| IH-01 | ประวัติรายวัน: ทีละเครื่อง / PDF = แถวละงาน, หลายเครื่อง = แถวละครั้งนำเข้า (สร้าง x / y, แถวที่ไม่ผ่าน), ยอดรวม, วันที่ผิด/อนาคต → วันนี้ | ตามนั้น | `test_ih_01_…`, `test_ih_10_…` |
| IH-02 | ขอบวันตามเวลาไทย (23:59 เมื่อวาน / 00:01 วันนี้), ปุ่มวันถัดไป | ตามนั้น | `test_ih_11_…` |
| IH-03 | สิทธิ์ (ดูอย่างเดียวเห็นแต่ไม่มีปุ่มรับเครื่อง, ไม่ login → login) และ escape ข้อความในแถวที่ไม่ผ่าน | ตามนั้น | `test_ih_12_…` |
| IH-04 | รายการซ่อม: คอลัมน์วันเวลารับเครื่อง (วันที่ + เวลา) ภาษาไทย พ.ศ. / อังกฤษ ค.ศ. | 12/12/2569 · 09:00 / 12/12/2026 | `test_ih_13_…` |
| TAB-01 | แท็บวิธีรับเครื่อง 3 หน้า: แท็บปัจจุบัน active + aria-current, มีไอคอนประวัติ · มือถือ 375 px แถวเดียว ไม่ล้นจอ ซ่อนไอคอน | ตามนั้น | `test_tab_01_…` + ทดสอบมือ |
| JSV-01 | ทีละเครื่อง: กดบันทึกโดยไม่มีบริษัท/รุ่น, SOH "abc", IMEI ไม่ใช่ตัวเลข | ไม่ส่งฟอร์ม, กรอบแดง+ข้อความ 4 ช่อง, เลื่อนไปช่องแรก, **รูปที่แนบยังอยู่** | ทดสอบมือ |
| JSV-02 | แก้ช่องแล้วกรอบแดงหายทันที · SOH "87%" ผ่าน | ตามนั้น | ทดสอบมือ |
| JSV-03 | error จากเซิร์ฟเวอร์ที่ระบุช่อง (บริษัทว่าง) | ช่องนั้นกรอบแดง + เลื่อนมาให้เห็น | ทดสอบมือ |
| IMS-01 | ชีตมีชื่อล็อตบนสุด + แถวรวมท้าย + เลือกวันที่รับไว้ | นำเข้าเฉพาะแถวเครื่อง, แถวรวมไม่นับเป็นไม่ผ่าน, ไม่เตือนวันที่ | `test_ims_01_…` |
| IMS-02 | หัวตารางอยู่ต่ำกว่า 5 บรรทัดแรก | เตือน "ไม่พบหัวตาราง" | `test_ims_02_…` |
| IMS-03 | ข้อมูลในคอลัมน์ที่เลยหัวตาราง (หัวสั้นกว่าข้อมูล) | ควรเตือนว่าไม่ได้นำเข้า | `test_ims_03_…` ✅ (แก้แล้ว: ตรวจทุกคอลัมน์ที่มีข้อมูล) |
| IMS-04 | ข้อความแจ้งรูปแบบชีต / IMEI ทุกแบบแปล EN/ZH ได้ | ครบ | `test_ims_04_…` |
| IMS-05 | ชีตตามเทมเพลต → ไม่มีกล่อง "รูปแบบชีตไม่ตรงกับเทมเพลต" · ชีตผิดรูปแบบ → กดไอคอนเปิดตัวอย่างเทมเพลต | ตามนั้น | `test_ims_05_…`, `test_im_04_…` + ทดสอบมือ |

## 17. VPR / PRC / BLK / UPD / LOTX / FILE — ราคาแยกบริษัท · สิทธิ์ดูราคา · ปิดหลายงาน · ล็อตจากหัวชีต · เปิดไฟล์ Excel/PDF

ไฟล์เทส: `tests/test_round5_cases.py` (+ ของเดิม `test_round4.py`, `test_import_lots.py`, `test_import_files.py`)

| ID | กรณีทดสอบ | ผลที่คาดหวัง | ทดสอบโดย |
|---|---|---|---|
| VPR-01 | คนไม่มีสิทธิ์ดูราคาเปิดงานที่มีรายการนอกใบราคา (ราคา 457) | ราคาต้องไม่อยู่ใน source ของหน้า | `test_vpr_01_…` ✅ (แก้แล้ว: คนไม่มีสิทธิ์ไม่มีช่องราคาในหน้าเลย) |
| VPR-02 | คนไม่มีสิทธิ์ดูราคา: หน้ารายละเอียด / แก้ไข / รายการ ไม่มีราคาจากใบราคา (รวมประวัติแก้ไข) | ไม่มี 2600 / 2,600 | `test_vpr_02_…` |
| VPR-03 | คนไม่มีสิทธิ์ดูราคาแต่งคำขอส่ง item_price=1 ให้รายการนอกใบราคา | ราคาเดิม 457 ต้องไม่เปลี่ยน | `test_vpr_03_…` ✅ (แก้แล้ว: ราคาที่ส่งมาไม่นับ ใช้ราคาเดิมของรายการ) |
| VPR-04 | คนไม่มีสิทธิ์ดูราคากดบันทึกอาการซ้ำ + ติ๊กเพิ่ม | ราคาเดิมคงอยู่, ราคาประเมิน = 457 + 2600 | `test_vpr_04_…` |
| PRC-01 | คัดลอกใบราคาจากบริษัทที่ยังไม่มีราคา | ควรปฏิเสธ ไม่ลบใบราคาปลายทาง | `test_prc_01_…` ✅ (แก้แล้ว: ปฏิเสธ "ยังไม่มีราคาในใบราคา") |
| PRC-02 | คัดลอกใบราคา A → B | B = ของ A ทั้งใบ, A ไม่เปลี่ยน | `test_prc_02_…` |
| PRC-03 | ลูกค้าบุคคล (ไม่มีใบราคา) รับงานพร้อมติ๊กอาการ | รับได้ ราคาว่าง ไม่ใช้ราคาบริษัทอื่น | `test_prc_03_…` |
| PRC-04 | บทบาทที่ดูใบราคาได้อย่างเดียว กดคัดลอก | ถูกปฏิเสธ ราคาไม่เปลี่ยน | `test_prc_04_…` |
| BLK-01 | ปิดหลายงาน | แต่ละงานเข้าล็อตส่งคืน (IN → OUT) | `test_blk_01_…` |
| BLK-02 | รหัสงานซ้ำ / งานที่ไม่มีจริง | ปิดครั้งเดียว ข้ามงานที่ไม่มี | `test_blk_02_…` |
| BLK-03 | เกิน 500 งาน | ปฏิเสธ "ไม่เกิน 500" | `test_blk_03_…` |
| BLK-04 | สถานะปิดงานที่ถูกปิดใช้งาน | ปฏิเสธ | `test_blk_04_…` |
| BLK-05 | "ทุกงานตามตัวกรอง" + แนบ repair_ids นอกตัวกรอง | ปิดเฉพาะตามตัวกรอง | `test_blk_05_…` |
| UPD-01 | หมายเหตุว่าง / ลบไฟล์ที่ไม่มี / งานที่ไม่มี | "แก้ไขล่าสุด" ไม่เปลี่ยน | `test_upd_01_…` |
| LOTX-01 | batch_id ที่ไม่มีจริง / ไม่ใช่ตัวเลข ในรายการ ใบสรุป CSV | 200 ไม่พัง | `test_lotx_01_…` |
| LOTX-02 | ชื่อล็อต / หัวชีตมี HTML | escape ทุกหน้า | `test_lotx_02_…` |
| LOTX-03 | ตัวเลือกล็อตตามบริษัท, ล็อตที่ไม่มีงานไม่แสดง (ยกเว้นที่เลือกอยู่), ความคืบหน้า | ตามนั้น | `test_lotx_03_…` |
| LOTX-04 | ใบสรุปเลือกล็อตของ B แต่ส่ง customer_id=A | ใช้บริษัทของล็อต (B) | `test_lotx_04_…` |
| LOTX-05 | เตือนนำเข้าซ้ำจาก Google Sheet เดียวกัน | เจอเฉพาะ GSHEET | `test_lotx_05_…` |
| LOTX-06 | หัวชีตหลายบรรทัด / หลายวันที่ / ตัวเลขคล้ายวันที่ | รวมด้วย " / ", ใช้วันแรกที่ไม่ใช่อนาคต | `test_lotx_06_…` |
| LOTX-07 | ชื่อล็อตว่าง | เก็บเป็น NULL แสดงรหัส IMP แทน | `test_lotx_07_…` |
| LOTX-08 | เลือกวันที่รับเองไว้แล้ว | หัวชีตไม่เขียนทับ | `test_lotx_08_…` |
| FILE-01 | Excel เซลล์วันที่มีเวลา (14/11/2026 10:30) | ควรอ่านเป็นวันที่ได้ | `test_file_01_…` ✅ (แก้แล้ว: เซลล์วันที่ใช้เฉพาะวันที่) |
| FILE-02 | Excel ชีตแรกว่าง | อ่านชีตถัดไป | `test_file_02_…` |
| FILE-03 | Excel 2,600 แถว | ตัดที่ 2,000 และหน้าตรวจแจ้งว่าเกิน | `test_file_03_…` |
| FILE-04 | แถวกว้าง 50 คอลัมน์ / แถวว่างท้าย | ตัดที่ 40 คอลัมน์ ตัดแถวว่าง | `test_file_04_…` |
| FILE-05 | อัปโหลด: PDF / CSV ที่เนื้อเป็น PDF / .docx / xlsx เสีย / ใหญ่เกิน / ไม่มี CSRF / CSV ปกติ | ตอบ JSON ตามชนิด หรือ 400 | `test_file_05_…` |
| FILE-06 | URL เดิม /repairs/import-pdf | เปิดหน้านำเข้ารวม (ปุ่มไฟล์เดียว) | `test_file_06_…` |
| FILE-07 | ข้อความผิดพลาดตอนเปิดไฟล์ แปล EN/ZH | มีคำแปล | `test_file_07_…`, `test_file_08_…` ✅ (แก้แล้ว: เพิ่มคำแปล + route แปลข้อความก่อนตอบ JSON) |
| VPR-05 | STAFF: หน้าใบราคา / ราคาตามรุ่น / เมนู / แท็บใบราคา | 403 และไม่มีลิงก์ ไม่มีราคา · สิทธิ์เริ่มต้นของ STAFF ไม่มี price_list / quotations / view_price | `test_vpr_05_…` |
| VPR-06 | STAFF เพิ่มรายการนอกใบราคาใหม่ พร้อมแต่งราคามา | รายการเดิมราคาเดิม, รายการใหม่ไม่มีราคา | `test_vpr_06_…` |
| VPR-07 | ผู้ดูแลแก้ราคารายการนอกใบราคา | แก้ได้ตามเดิม | `test_vpr_07_…` |
| FILE-09 | วางข้อความวันที่ที่มีเวลา "14/11/2026 10:30", "2026-11-14 08:05:09" | อ่านเป็นวันที่ | `test_file_09_…` |
| E2E-17 | เบราว์เซอร์: เปิด .xlsx ที่มีหัวชีต → ตรวจ → นำเข้า → รายการล็อต → ปิดงานที่เลือก · เปิด PDF จากปุ่มเดียวกัน | IMEI ครบ 15 หลัก, ชื่อล็อต + วันที่เติมให้, แถบล็อต "ปิดงานแล้ว 1 จาก 1", PDF ซ้ำถูกปฏิเสธพร้อมเลขงาน | ทดสอบมือ ✅ |

## ผลการทดสอบ (16/12/2569 — รอบ 298f9ec / fa4fb88 / f57abd7 / 43ab87a)

- รันทั้งชุด (บน `backoffice_test_qa`): **305 passed, 0 failed, 5 xfailed** · coverage ทั้งแอป **93%** (import_lots 98%, master_data.services 99%, repairs.services 98%, summary 96%, import_files 81% — ส่วน .xls จริงไม่มีไฟล์ตัวอย่าง)
- ❌ พบปัญหา 5 ข้อ: VPR-01, VPR-03, PRC-01, FILE-01, FILE-07 → ✅ แก้แล้วทั้งหมด (ดูผลรอบแก้ด้านล่าง)
- ทดสอบมือในเบราว์เซอร์ (`backoffice_e2e`, migrate ถึง e7c4a2f9b1d3): E2E-17 — **ผ่าน**
- ✅ ตัดสินใจแล้ว: STAFF ไม่เห็นราคาเลย (รับงาน + ติ๊กอาการเท่านั้น) — migration `f2c8d4a6b9e1` ถอน price_list / quotations / view_price ของ STAFF, หน้า `/master-data/prices` ใช้สิทธิ์ price_list, ซ่อนแท็บใบราคา · คนเห็นราคา = ผู้ดูแลระบบสูงสุด + บทบาทที่ผู้ดูแลเพิ่มสิทธิ์ให้เอง
- รอบแก้ (VPR-01/03, PRC-01, FILE-01/07 + STAFF ไม่เห็นราคา): **315 passed, 0 failed, 0 xfailed** · coverage 93%
  - เทสเดิมที่ให้ STAFF แก้ใบราคา (AUTH-11, PR-03/04/05, test_intake ใบราคา) เปลี่ยนไปใช้บทบาทผู้ดูแลใบราคา (fixture `pricer`) และตรวจว่า STAFF ได้ 403
  - migration `f2c8d4a6b9e1` ทดสอบ upgrade → downgrade → upgrade บน `backoffice_e2e` ผ่าน
- ข้อสังเกต: เปิดไฟล์ตอน session หมดอายุ ได้ข้อความกว้าง ๆ "เปิดไฟล์ไม่ได้" แทน "รีเฟรชหน้า" (CSRF ถูกตัดก่อนถึง route)

## ผลการทดสอบ (16/12/2569 — รอบ f43e09d / 5bd88eb / 8fbbf2a / 03d097d)

- รันทั้งชุด: **257 passed, 0 failed, 2 xfailed** · coverage ทั้งแอป **93.2%** (sheet_import 99%, intake 96%)
- หลังแก้ FIX-01b / IMS-03: **259 passed, 0 failed, 0 xfailed** · coverage 93% (intake 97%, sheet_import 99%)
  - รันบนฐานข้อมูลทดสอบแยก `backoffice_test_qa` เพราะมีอีก session รันเทสบน `backoffice_test` พร้อมกัน (ชนกันจน deadlock)
- ✅ LOT-06 และ PDF-17 ที่พบรอบก่อน แก้แล้วและเทสผ่าน รวมถึงทดสอบชนกันจริงสองเธรด (FIX-01)
- ทดสอบมือในเบราว์เซอร์ (`backoffice_e2e`): JSV-01…03, ประวัติการรับเครื่อง, แท็บบนมือถือ 375 px, กล่องเตือนรูปแบบชีต + ตัวอย่างเทมเพลต — **ผ่าน**
- ✅ FIX-01b (แก้แล้ว): เดิมชนกันแบบ FIX-01 แล้วมีข้อมูลเครื่อง SN ซ้ำค้าง — ตอนนี้ `intake.run` สร้าง/แก้เครื่องและสร้างงานใน `atomic()` เดียว งานไม่สำเร็จ = เครื่องไม่ถูกบันทึก
- ✅ IMS-03 (แก้แล้ว): เดิมคอลัมน์ข้อมูลที่เลยหัวตารางถูกตัดทิ้งเงียบ ๆ — ตอนนี้ขึ้น "คอลัมน์ที่ N ไม่มีหัวตาราง แต่มีข้อมูล … — ไม่ได้นำเข้า"
- ข้อสังเกต: หน้า "ยืนยันงานค้าง" (409) ยังทำให้รูปที่แนบหาย (ระบบบอกให้เลือกรูปใหม่) — การตรวจในเบราว์เซอร์ช่วยเฉพาะช่องที่ขาด

---

## ผลการทดสอบ (16/12/2569 — รอบ PDF + ล็อต, คอมมิต 3c9c4e1 / 22c64c7)

- รันทั้งชุด: **243 passed, 0 failed, 2 xfailed** (xfail = ปัญหาที่พบ เขียนเทสไว้ให้ผ่านเมื่อแก้แล้ว) · coverage ทั้งแอป **93.2%** (handover_pdf 97%, pdf_import 97%, lots 98%)
- PDF-20 ทดสอบมือในเบราว์เซอร์ (ฐานข้อมูล `backoffice_e2e`) — **ผ่าน**: งาน R6912-0002 วันที่รับ 12/12/2569 09:00, ราคา 2,600, ไฟล์ DOC + รูป 2, เทียบตรง 6/6, อัปโหลดซ้ำขึ้น "รับเข้าระบบแล้ว", `flask lots trace` เห็นล็อต IN
- ✅ LOT-06 (แก้แล้ว): `lots.withdraw` ตัดล็อตที่พ้นวันก่อนถอน — เปิดงานใหม่วันถัดไป ประวัติล็อตส่งคืนเมื่อวานยังอยู่
- ✅ PDF-17 (แก้แล้ว): เลข SR ใส่ตอนสร้างงานในคำสั่งเดียวกัน — คนที่สองได้ข้อความ "รับเข้าระบบแล้ว" ไม่มีงานซ้ำ
- ยังไม่ได้ทดสอบกับไฟล์แบบฟอร์มส่งมอบจริงของ InCover (ใช้ไฟล์ที่สร้างเลียนแบบหัวข้อ)

---

## ผลการทดสอบ (16/12/2569 — รอบกล้อง)

- รันทั้งชุด: **205 passed, 0 failed** (รวม `tests/test_camera.py` 8 test) · coverage core **97.2%**
- CAM-10 … CAM-21 ทดสอบมือในเบราว์เซอร์ (Chrome ในแอป) บนเครื่องนี้ ฐานข้อมูลแยก `backoffice_e2e` ใช้กล้องจำลอง 2 ตัวที่ฉายภาพสติ๊กเกอร์ — **ผ่านทุกข้อ**
  - CAM-13: OCR จากภาพกล้องกรอกครบ 7 ช่อง · CAM-19: เก็บไฟล์ PHOTO/INTAKE, VIDEO/INTAKE 3.2 วิ, PHOTO/WORK, VIDEO/CLOSE 2.4 วิ และงานถูกปิด
  - วิดีโอที่ Chrome อัดเป็น MP4 แบบ fragmented (moov + moof + mfra) และเขียนความยาวไว้ใน mvhd → เซิร์ฟเวอร์อ่านความยาวได้
- ยังไม่ได้ทดสอบกับกล้องจริง / มือถือจริง (กล้องจำลองแทน) และยังไม่ได้ลองบน Safari / Firefox

---

## ผลการทดสอบ (14/12/2569 — รอบอัปเดต)

- รันทั้งชุด: **179 passed, 0 failed, 0 skipped** (รวมชุดใหม่ `tests/test_core_cases_v2.py` 12 test)
- DEP-03: test 179 ข้อผ่านทั้งหมดบน MariaDB 11.8
- DEP-04 (image ฟรี จำกัด RAM 512 MB / CPU 0.5): ใช้ RAM ~305 MB, OCR อ่านสติ๊กเกอร์ได้ครบ 8 ช่องใน 0.6 วินาที, รับเครื่องและ export PDF ได้
- DEP-01/02 (Docker ในเครื่อง จำลอง Render): migrate + restore ข้อมูลจริง (บริษัท 2, QC 2, ผู้ใช้ 2, ราคา 336) ผ่าน, 10 หน้าหลักตอบ 200, export CSV/PDF ถูกชนิดไฟล์, Tesseract 5.5.0
- Coverage เฉพาะ core: **98.0%** (3,465 statements, ไม่ถูกรัน 70) — ผ่านเกณฑ์ 90%

| โมดูล | Coverage |
|---|---|
| repairs/routes.py, services.py, export.py, sheet_import.py, gsheet.py | 98–99% |
| repairs/intake.py, filters.py, images.py | 93–100% |
| master_data (ใบราคา, ข้อมูลหลัก) | 94–99% |
| devices / customers | 95–100% |
| auth | 94–96% |
| home (หน้าภาพรวม) | 100% |
| core/i18n.py | 95% |
| services/ocr.py | 99% |

บรรทัดที่เหลือส่วนใหญ่เป็นกิ่ง "แบบฟอร์มหมดอายุ" ใน route ซึ่งไปไม่ถึงจริง เพราะ `CSRFProtect` ตอบ 400 ก่อนถึง route
(ผู้ใช้เห็นหน้า error ของ `CSRFError` handler แทน) และกิ่งกันพลาดบางจุด
