#!/bin/sh
# Usage: infra/deploy.sh v1.2.3
# Run on the server from the synced checkout (/opt/tieout). The release
# workflow calls it over ssh, and calls it again with the previous tag to roll back.
set -eu

tag=${1:?usage: deploy.sh <tag>}
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root/infra"

export TIEOUT_TAG=$tag

compose() {
  docker compose -f docker-compose.prod.yml "$@"
}

compose pull
compose run --rm migrate
compose up -d --wait --wait-timeout 300

current=$(cat "$root/.current_tag" 2>/dev/null || true)
if [ -n "$current" ] && [ "$current" != "$tag" ]; then
  printf '%s\n' "$current" > "$root/.previous_tag"
fi
printf '%s\n' "$tag" > "$root/.current_tag"
echo "deployed $tag"
