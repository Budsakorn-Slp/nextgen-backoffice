# Repair Management System — production image (Gunicorn)
# build:  docker build -t backoffice .
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FLASK_APP=wsgi.py \
    FLASK_ENV=production \
    TZ=UTC

# tesseract-ocr = OCR อ่านรูปสติ๊กเกอร์ (ภาษาอังกฤษ)
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /app/instance/uploads /app/logs \
    && chown -R app:app /app/instance /app/logs \
    && chmod +x /app/docker/app/entrypoint.sh
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

ENTRYPOINT ["/app/docker/app/entrypoint.sh"]
CMD ["gunicorn", "-c", "docker/app/gunicorn.conf.py", "wsgi:app"]
