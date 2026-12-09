#!/bin/sh
# Daily backup, run as root on the server. Cron line:
#   15 3 * * * BACKUP_BUCKET=tieout-backups /opt/tieout/infra/backup.sh >> /var/log/tieout-backup.log 2>&1
set -eu

: "${BACKUP_BUCKET:?set BACKUP_BUCKET to the S3 bucket name}"
cd "$(dirname "$0")"

stamp=$(date -u +%Y%m%dT%H%M%SZ)
dump=$(mktemp)
trap 'rm -f "$dump"' EXIT

# Dump to a file first: piping straight into gzip would hide a failed pg_dump.
docker compose -f docker-compose.prod.yml exec -T db pg_dump -U tieout -d tieout --no-owner > "$dump"
gzip -c "$dump" | aws s3 cp - "s3://$BACKUP_BUCKET/tieout-$stamp.sql.gz"
echo "backed up to tieout-$stamp.sql.gz"
