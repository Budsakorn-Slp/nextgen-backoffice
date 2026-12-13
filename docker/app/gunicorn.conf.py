"""Gunicorn สำหรับ container (อยู่หลัง Nginx)"""
import os

bind = "0.0.0.0:8000"
workers = int(os.getenv("GUNICORN_WORKERS", "3"))
threads = int(os.getenv("GUNICORN_THREADS", "2"))
timeout = int(os.getenv("GUNICORN_TIMEOUT", "90"))   # OCR / PDF ใช้เวลาได้ถึง ~30 วินาที
graceful_timeout = 30
keepalive = 5
max_requests = 1000            # รีไซเคิล worker กันหน่วยความจำบวม
max_requests_jitter = 100
accesslog = "-"
errorlog = "-"
forwarded_allow_ips = "*"      # เชื่อ X-Forwarded-* จาก Nginx ใน network ภายในเท่านั้น
