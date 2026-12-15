# สำรองฐานข้อมูลทุกวัน (Render Cron Job): mysqldump 8.4 ตัวเดียวกับเซิร์ฟเวอร์ → gzip → Cloudflare R2
FROM mysql:8.4
RUN microdnf install -y python3.12 python3.12-pip \
    && python3.12 -m pip install --no-cache-dir boto3==1.44.23 \
    && microdnf clean all
COPY dbbackup.py /usr/local/bin/dbbackup.py
# ไม่ให้ entrypoint ของ mysql ไปเปิดเซิร์ฟเวอร์
ENTRYPOINT []
CMD ["python3.12", "/usr/local/bin/dbbackup.py", "backup"]
