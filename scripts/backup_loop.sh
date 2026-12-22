#!/bin/sh
# Ежедневная резервная копия PostgreSQL (формат custom) с хранением 30 дней.
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
INTERVAL="${BACKUP_INTERVAL_SECONDS:-86400}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"

mkdir -p "$BACKUP_DIR"

while true; do
  ts="$(date -u +%Y%m%d-%H%M%S)"
  target="$BACKUP_DIR/office-$ts.dump"
  partial="$target.part"

  if pg_dump --format=custom --no-owner --no-privileges --file="$partial"; then
    mv "$partial" "$target"
    echo "[backup] $(date -u +%Y-%m-%dT%H:%M:%SZ) создана резервная копия: $target"
  else
    rm -f "$partial"
    echo "[backup] $(date -u +%Y-%m-%dT%H:%M:%SZ) ОШИБКА: pg_dump не удался" >&2
  fi

  # Оставляем копии не старше 30 суток (примерно 30 ежедневных файлов).
  find "$BACKUP_DIR" -maxdepth 1 -type f -name 'office-*.dump' -mtime +"$((RETENTION_DAYS - 1))" -exec rm -f {} +

  sleep "$INTERVAL"
done
