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
fi

exec "$@"
