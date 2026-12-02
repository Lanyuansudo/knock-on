#!/bin/sh
# 登录后把网页容器拉起来。OrbStack 可能比这项更晚就绪，所以会等一会儿。
set -eu
ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-/usr/bin:/bin}"
export PATH
i=0
while ! docker info >/dev/null 2>&1; do
  i=$((i + 1))
  if [ "$i" -gt 24 ]; then
    echo "Docker 还没就绪" >&2
    exit 1
  fi
  sleep 5
done
docker compose up -d --no-build
