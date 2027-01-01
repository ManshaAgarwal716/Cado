#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  echo 'Install Docker Desktop for Mac and start it, then rerun search/start.sh.' >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo 'Start Docker Desktop and wait until its engine is running, then rerun search/start.sh.' >&2
  exit 1
fi
umask 077
if [[ ! -f .env ]]; then
  printf 'CADO_SEARXNG_SECRET=%s\n' "$(openssl rand -hex 32)" > .env
fi
docker compose up -d --wait --wait-timeout 120
./health.sh
