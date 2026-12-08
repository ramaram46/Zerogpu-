#!/usr/bin/env bash
set -euo pipefail

LISTEN_PORT="${PORT:-7860}"
if ! [[ "${LISTEN_PORT}" =~ ^[0-9]{2,5}$ ]]; then
  LISTEN_PORT="7860"
fi

sed "s/listen 0.0.0.0:7860;/listen 0.0.0.0:${LISTEN_PORT};/g" \
  /home/user/deploy/nginx.conf > /tmp/zerogpu_nginx_runtime.conf

exec /usr/sbin/nginx -c /tmp/zerogpu_nginx_runtime.conf -g "daemon off;"
