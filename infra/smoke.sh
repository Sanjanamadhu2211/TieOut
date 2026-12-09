#!/bin/sh
# Usage: infra/smoke.sh https://tieout.example.com
set -eu

base=${1:?usage: smoke.sh <base url>}
base=${base%/}

check() {
  attempt=1
  while [ "$attempt" -le 20 ]; do
    if curl -fsS -o /dev/null --max-time 10 "$base$1"; then
      echo "ok $1"
      return 0
    fi
    attempt=$((attempt + 1))
    sleep 3
  done
  echo "failed $1" >&2
  return 1
}

check /
check /api/healthz
