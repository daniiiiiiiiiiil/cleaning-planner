#!/bin/sh
set -eu

CERT_DIR="/etc/nginx/certs"
CERT_FILE="$CERT_DIR/server.crt"
KEY_FILE="$CERT_DIR/server.key"
TLS_SAN="${TLS_SAN:-DNS:localhost,IP:127.0.0.1}"

mkdir -p "$CERT_DIR"

if [ ! -s "$CERT_FILE" ] || [ ! -s "$KEY_FILE" ]; then
  echo "[nginx] Сертификат не найден — создаю самоподписанный для локального запуска."
  echo "[nginx] Для production замените /etc/nginx/certs/server.crt и server.key настоящими."
  openssl req -x509 -nodes -newkey rsa:2048 -days 825 \
    -keyout "$KEY_FILE" -out "$CERT_FILE" \
    -subj "/CN=${TLS_CN:-localhost}" \
    -addext "subjectAltName=$TLS_SAN" >/dev/null 2>&1
  chmod 600 "$KEY_FILE"
fi

exec nginx -g 'daemon off;'
