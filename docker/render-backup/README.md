# สำรอง / กู้คืนฐานข้อมูล (Render Cron Job `backoffice-db-backup`)

ทุกวัน 02:00 น. (เวลาไทย) Cron Job จะรัน `mysqldump` (MySQL 8.4) จาก `backoffice-mysql`
แล้ว gzip และอัปโหลดไปที่ `R2_BACKUP_BUCKET/mysql/backoffice-<UTC time>.sql.gz`

- ไฟล์สำรองมีข้อมูลส่วนบุคคลของลูกค้า: bucket ต้องเป็น **private** (ห้ามเปิด Public access / r2.dev)
- ลบไฟล์เก่า: ตั้ง Lifecycle rule ใน Cloudflare → R2 → bucket → Settings → Object lifecycle rules
  (prefix `mysql/`, ลบเมื่ออายุ 30 วัน) สคริปต์นี้ไม่ลบไฟล์เอง
- ถ้า dump ไม่ครบ (ไม่มีบรรทัด `-- Dump completed`) งานจะจบด้วย error และไม่อัปโหลด → Render แจ้ง cron failed

## ทดสอบกู้คืน (ไม่แตะฐานข้อมูลจริง)

1. Render → `backoffice-db-backup` → Settings → **Command** ใส่
   `python3.12 /usr/local/bin/dbbackup.py restore latest --into backoffice_restore_test` → Save
2. กด **Trigger Run** แล้วดู Logs ต้องเห็น
   `restore ok: mysql/... -> backoffice_restore_test (tables N, triggers N, alembic ...)`
   (ฐานข้อมูลปลายทางมีตารางอยู่แล้ว สคริปต์จะไม่ยอมเขียนทับ ถ้าไม่ใส่ `--force`)
3. คืนค่า **Command** เป็นค่าว่าง (กลับไปใช้ `backup` ตาม Dockerfile) → Save
4. ลบฐานข้อมูลทดสอบ: Render → `backoffice-mysql` → Shell
   `mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "DROP DATABASE backoffice_restore_test"`

## กู้คืนจริง (ฐานข้อมูลเสีย / ลบผิด)

1. Render → `nextgen-backoffice-prod` → **Suspend** (หยุดไม่ให้มีการเขียนข้อมูลระหว่างกู้)
2. เลือกไฟล์: ตั้ง Command ของ cron เป็น `python3.12 /usr/local/bin/dbbackup.py list` → Trigger Run → ดู key ใน Logs
3. กู้เข้าฐานข้อมูลใหม่ก่อน (เช่น `backoffice_restored`) ด้วยคำสั่ง restore ข้างบน แล้วตรวจข้อมูล
4. สลับให้เว็บใช้ฐานข้อมูลที่กู้: ใน Shell ของ `backoffice-mysql` ให้สิทธิ์ผู้ใช้แอปก่อน
   `mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "GRANT ALL ON backoffice_restored.* TO 'backoffice'@'%'"`
   แล้วแก้ env `DB_NAME` ของเว็บเป็น `backoffice_restored`
   (หรือกู้ทับ `backoffice` ตรง ๆ ด้วย `--into backoffice --force` — เขียนทับทุกตารางในไฟล์สำรอง)
5. Resume เว็บ → ตรวจ /healthz, ล็อกอิน, รายการงานซ่อม → คืนค่า Command ของ cron
