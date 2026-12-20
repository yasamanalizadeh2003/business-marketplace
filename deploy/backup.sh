#!/usr/bin/env bash
# پشتیبان روزانه چارسو: پایگاه داده، فایل‌های آپلودی و .env
# با root اجرا شود (crontab ریشه، DEPLOY.md). ۱۴ روز آخر نگه داشته می‌شود.
# پشتیبان روی همان سرور کافی نیست؛ هر چند وقت یک نسخه را به جای دیگری منتقل کنید.
set -euo pipefail

BACKUP_DIR=/srv/charsoo/backups
DB_NAME=charsoo
STAMP=$(date +%F-%H%M)

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

sudo -u postgres pg_dump -Fc "$DB_NAME" > "$BACKUP_DIR/db-$STAMP.dump"
tar -czf "$BACKUP_DIR/files-$STAMP.tar.gz" -C /srv/charsoo media private_media app/.env

find "$BACKUP_DIR" -type f -mtime +14 -delete
echo "backup ok: $STAMP"
