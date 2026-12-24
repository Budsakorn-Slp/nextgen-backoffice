"""Gunicorn สำหรับ container (อยู่หลัง Nginx)"""
import os

bind = f"0.0.0.0:{os.getenv('PORT', '8000')}"  # Render ส่ง PORT มาให้
workers = int(os.getenv("GUNICORN_WORKERS", "3"))
threads = int(os.getenv("GUNICORN_THREADS", "2"))
timeout = int(os.getenv("GUNICORN_TIMEOUT", "90"))   # OCR / PDF ใช้เวลาได้ถึง ~30 วินาที
graceful_timeout = 30
keepalive = 5
limit_request_line = 8190      # ลิงก์ที่เลือกเครื่องเองหลายร้อยเครื่องยาวเกินค่าเริ่มต้น (4094)
max_requests = 1000            # รีไซเคิล worker กันหน่วยความจำบวม
max_requests_jitter = 100
accesslog = "-"
errorlog = "-"
forwarded_allow_ips = "*"      # เชื่อ X-Forwarded-* จาก Nginx ใน network ภายในเท่านั้น
