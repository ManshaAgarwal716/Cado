#!/bin/bash
set -euo pipefail
curl --noproxy '*' --fail --silent --show-error --max-time 5 "http://127.0.0.1:${CADO_SEARCH_PORT:-8888}/healthz"
printf '\nLocal SearXNG process is healthy. Test an actual query in Cado Settings → Integrations.\n'
