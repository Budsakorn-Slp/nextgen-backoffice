# Render แบบฟรี (ทดสอบ): เว็บ + MariaDB ในเครื่องเดียว — ข้อมูลหายเมื่อเครื่องหลับ/restart/deploy ใหม่
# ข้อมูลตั้งต้น (บริษัท, QC, ผู้ใช้, ใบราคา) โหลดกลับอัตโนมัติจาก env SEED_DATA_B64 ทุกครั้งที่เริ่ม
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FLASK_APP=wsgi.py \
    FLASK_ENV=production \
    TZ=UTC

# tesseract-ocr = OCR อ่านรูปสติ๊กเกอร์, mariadb-server = ฐานข้อมูลในเครื่อง
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng mariadb-server \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
COPY docker/render-free/mariadb.cnf /etc/mysql/mariadb.conf.d/99-render-free.cnf
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /app/instance/uploads /app/logs \
    && chown -R app:app /app/instance /app/logs \
    && chmod +x /app/docker/render-free/start.sh

EXPOSE 8000
CMD ["/app/docker/render-free/start.sh"]
