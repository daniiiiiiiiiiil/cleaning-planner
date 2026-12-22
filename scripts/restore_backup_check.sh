#!/bin/sh
# Проверка восстановления резервной копии в отдельную временную БД.
# Использование: docker compose exec backup sh /scripts/restore_backup_check.sh /backups/office-20261222-120000.dump
# Скрипт не перезаписывает рабочую базу: создаётся отдельная БД RESTORE_DB (по умолчанию office_restore_check).
set -eu

DUMP_FILE="${1:-}"
if [ -z "$DUMP_FILE" ] || [ ! -f "$DUMP_FILE" ]; then
  echo "Укажите существующий файл дампа: sh restore_backup_check.sh /backups/office-YYYYMMDD-HHMMSS.dump" >&2
  exit 2
fi

RESTORE_DB="${RESTORE_DB:-office_restore_check}"
export PGHOST="${PGHOST:-db}"
export PGPORT="${PGPORT:-5432}"
export PGUSER="${PGUSER:-office}"
export PGPASSWORD="${PGPASSWORD:-office_local_password}"

echo "[restore-check] Проверяем дамп: $DUMP_FILE"
pg_restore --list "$DUMP_FILE" >/dev/null

echo "[restore-check] Пересоздаём временную БД $RESTORE_DB (рабочая БД не затрагивается)"
psql -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"$RESTORE_DB\" WITH (FORCE);"
psql -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"$RESTORE_DB\";"

echo "[restore-check] Восстанавливаем копию..."
pg_restore --no-owner --no-privileges --exit-on-error -d "$RESTORE_DB" "$DUMP_FILE"

echo "[restore-check] Контрольные суммы восстановленной БД:"
psql -d "$RESTORE_DB" -v ON_ERROR_STOP=1 -c "SELECT
    (SELECT count(*) FROM users) AS users,
    (SELECT count(*) FROM template_zones) AS zones,
    (SELECT count(*) FROM cleaning_items) AS items,
    (SELECT count(*) FROM cleanings) AS cleanings,
    (SELECT count(*) FROM notifications) AS notifications;"
psql -d "$RESTORE_DB" -v ON_ERROR_STOP=1 -tAc "SELECT CASE
    WHEN (SELECT count(*) FROM alembic_version) > 0 THEN 'OK: схема и данные восстановлены, alembic_version на месте'
    ELSE 'ОШИБКА: нет alembic_version' END;"
echo "[restore-check] Готово. Временную БД можно удалить: DROP DATABASE $RESTORE_DB WITH (FORCE);"
