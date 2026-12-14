#!/bin/sh
# เริ่ม MariaDB ในเครื่อง → สร้างฐานข้อมูล/ผู้ใช้ (รหัสสุ่มทุกครั้ง) → migrate → โหลดข้อมูลตั้งต้น → รันเว็บ
set -e

DATADIR=/var/lib/mysql
if [ ! -d "$DATADIR/mysql" ]; then
  mariadb-install-db --user=mysql --datadir="$DATADIR" --skip-test-db > /dev/null
fi
mkdir -p /run/mysqld && chown mysql:mysql /run/mysqld
mariadbd-safe --user=mysql --datadir="$DATADIR" > /dev/null 2>&1 &

for i in $(seq 1 60); do
  mariadb-admin ping --silent 2> /dev/null && break
  sleep 1
done

DB_PASSWORD=$(python -c 'import secrets; print(secrets.token_urlsafe(24))')
mariadb <<SQL
CREATE DATABASE IF NOT EXISTS backoffice CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'backoffice'@'127.0.0.1' IDENTIFIED BY '${DB_PASSWORD}';
ALTER USER 'backoffice'@'127.0.0.1' IDENTIFIED BY '${DB_PASSWORD}';
GRANT ALL PRIVILEGES ON backoffice.* TO 'backoffice'@'127.0.0.1';
FLUSH PRIVILEGES;
SQL

export DB_HOST=127.0.0.1 DB_PORT=3306 DB_NAME=backoffice DB_USER=backoffice DB_PASSWORD
if [ -z "$SECRET_KEY" ]; then
  SECRET_KEY=$(python -c 'import secrets; print(secrets.token_urlsafe(48))')
  export SECRET_KEY
fi

cd /app
flask db upgrade
flask rbac sync
if [ -n "$SEED_DATA_B64" ]; then
  echo "$SEED_DATA_B64" | base64 -d > /tmp/seed.json.gz
  flask data restore /tmp/seed.json.gz --yes || echo "seed restore skipped"
  rm -f /tmp/seed.json.gz
fi

chown -R app:app /app/logs /app/instance
exec runuser -u app -- gunicorn -c docker/app/gunicorn.conf.py wsgi:app
