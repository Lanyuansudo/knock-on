#!/bin/sh
# 在 Mac 上启动研究台。容器通过 host.docker.internal:3920 调用它。
set -eu
ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
set -a
# shellcheck disable=SC1091
. ./scripts/.env
set +a
if [ -z "${KNOCK_DESK_TOKEN:-}" ]; then
  echo "scripts/.env 里没有 KNOCK_DESK_TOKEN" >&2
  exit 1
fi
export HTTPS_PROXY="${HTTPS_PROXY:-http://127.0.0.1:7897}"
export HTTP_PROXY="${HTTP_PROXY:-http://127.0.0.1:7897}"
export NO_PROXY="${NO_PROXY:-127.0.0.1,localhost}"
export NODE_USE_ENV_PROXY=1
unset NODE_OPTIONS CURSOR_BACKEND_URL CURSOR_API_BASE_URL || true
exec npx --yes "@grok/agent-sdk@0.7.3" serve \
  --dir "$ROOT/knock-on-desk" \
  --mode single \
  --host 0.0.0.0 \
  --port 3920 \
  --bearer-token "$KNOCK_DESK_TOKEN" \
  --dev
