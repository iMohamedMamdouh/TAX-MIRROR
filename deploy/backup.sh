#!/usr/bin/env bash
# Nightly backup (run by cron as the deploy user; see DEPLOY.md):
#   1. pg_dump of the whole database (custom format, compressed): approved rule/bracket versions from the
#      update workflow, audit log, handoff cases, staff accounts, knowledge chunks.
#   2. rules_data/ as the image ships it (rule + bracket JSON files).
#   3. the corpus manifest (sources.json) and reviewed transcripts from the production corpus volume.
#   4. a JSON export of the published rule/bracket registry (files + workflow), readable without Postgres.
# Files older than BACKUP_KEEP_DAYS (default 7) are deleted. Nothing here contains .env or any secret.
#
#   deploy/backup.sh                     # → /home/deploy/backups
#   BACKUP_DIR=/mnt/x deploy/backup.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# Settings: environment first, then .env (only these two names are read from it), then defaults.
env_value() { { grep -E "^$1=" "$ROOT/.env" 2>/dev/null || true; } | tail -n1 | cut -d= -f2- | tr -d '"'"'"; }
BACKUP_DIR="${BACKUP_DIR:-$(env_value BACKUP_DIR)}"
BACKUP_DIR="${BACKUP_DIR:-/home/deploy/backups}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-$(env_value BACKUP_KEEP_DAYS)}"
KEEP_DAYS="${KEEP_DAYS:-7}"
COMPOSE=(docker compose -f "$ROOT/docker-compose.prod.yml" --env-file "$ROOT/.env")
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

umask 077
mkdir -p "$BACKUP_DIR"
cd "$ROOT"

log() { echo "$(date -u +%FT%TZ) backup: $*"; }

# 1. Database. Credentials stay inside the db container (its own environment), never on the command line.
DB_FILE="$BACKUP_DIR/db-$STAMP.dump"
# shellcheck disable=SC2016  # expanded inside the container, on purpose
"${COMPOSE[@]}" exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --compress=6 --no-owner' \
  > "$DB_FILE.part"
# A dump that pg_restore cannot list is not a backup.
"${COMPOSE[@]}" exec -T db pg_restore --list < "$DB_FILE.part" > /dev/null
mv "$DB_FILE.part" "$DB_FILE"
log "database → $DB_FILE ($(du -h "$DB_FILE" | cut -f1))"

# 2 + 3 + 4. Rules data, corpus manifest + transcripts, registry export — one archive.
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
"${COMPOSE[@]}" exec -T backend tar -C /app -cf - rules_data | tar -C "$WORK" -xf -
mkdir -p "$WORK/corpus"
# shellcheck disable=SC2016
"${COMPOSE[@]}" exec -T backend sh -c 'cd "${CORPUS_DIR:-/app/corpus}" && tar -cf - sources.json $( [ -d transcripts ] && echo transcripts )' \
  | tar -C "$WORK/corpus" -xf -
"${COMPOSE[@]}" exec -T backend python -m app.updates.export_registry > "$WORK/registry-export.json"
DATA_FILE="$BACKUP_DIR/data-$STAMP.tar.gz"
tar -C "$WORK" -czf "$DATA_FILE.part" .
mv "$DATA_FILE.part" "$DATA_FILE"
log "rules_data + corpus manifest + registry export → $DATA_FILE"

# Rotation.
find "$BACKUP_DIR" -maxdepth 1 -type f \( -name 'db-*.dump' -o -name 'data-*.tar.gz' \) -mtime +"$((KEEP_DAYS - 1))" -delete
find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.part' -mmin +60 -delete
log "kept $(find "$BACKUP_DIR" -maxdepth 1 -name 'db-*.dump' | wc -l) database backups (≤ $KEEP_DAYS days)"
