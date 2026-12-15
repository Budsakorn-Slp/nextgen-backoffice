#!/bin/sh
# รอฐานข้อมูล → อัปเดต schema + สิทธิ์/ข้อมูลตั้งต้น → รันแอป
set -e

if [ "${SKIP_MIGRATE:-0}" != "1" ]; then
  echo "waiting for database ${DB_HOST}:${DB_PORT:-3306} ..."
  python - <<'PY'
import os, socket, sys, time
host, port = os.environ.get("DB_HOST", "db"), int(os.environ.get("DB_PORT", "3306"))
for _ in range(60):
    try:
        socket.create_connection((host, port), timeout=2).close()
        sys.exit(0)
    except OSError:
        time.sleep(2)
sys.exit("database not reachable")
PY
  flask db upgrade
  flask rbac sync
  # ข้อมูลตั้งต้น (ผู้ใช้ สิทธิ์ บริษัท ใบราคา) จาก `flask data export` — โหลดครั้งแรกครั้งเดียว
  # (--if-empty: มีผู้ใช้แล้วจะข้าม ไม่ทับข้อมูลจริง) ใช้เสร็จแล้วลบตัวแปร SEED_DATA_B64 ออกได้
  if [ -n "$SEED_DATA_B64" ]; then
    echo "$SEED_DATA_B64" | base64 -d > /tmp/seed.json.gz
    flask data restore /tmp/seed.json.gz --yes --if-empty || echo "seed restore skipped"
    rm -f /tmp/seed.json.gz
  fi
fi

exec "$@"
