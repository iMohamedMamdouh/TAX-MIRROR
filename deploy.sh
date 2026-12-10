#!/usr/bin/env bash
# One-command production deploy (run on the server as the deploy user, from the repository checkout):
#   ./deploy.sh
# git pull → build images → start the database → back up (if a database exists) → migrate →
# merge the corpus into its volume + ingest → restart the app → wait until /ready answers.
# Zero manual steps; stops at the first failure and leaves the running version in place.
# Options (environment): SKIP_PULL=1 (deploy the checkout as it is), SKIP_BACKUP=1, SKIP_INGEST=1,
#   DEPLOY_BRANCH=<branch> (default: the branch that is checked out).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
COMPOSE=(docker compose -f docker-compose.prod.yml --env-file .env)

step() { echo; echo "==> $*"; }
fail() { echo "deploy: $*" >&2; exit 1; }

# --- Preflight: the settings production cannot run without (values are never printed) -------------
[ -f .env ] || fail ".env is missing. Copy .env.example to .env and fill it in (DEPLOY.md, step 4)."
command -v docker >/dev/null || fail "docker is not installed (DEPLOY.md, step 2)."
docker compose version >/dev/null 2>&1 || fail "the docker compose plugin is missing (DEPLOY.md, step 2)."

# A missing key prints nothing (and must not stop the script under pipefail).
env_value() { { grep -E "^$1=" .env || true; } | tail -n1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"; }
need() {
  local v; v="$(env_value "$1")"
  [ -n "$v" ] || fail "$1 is empty in .env"
  case "$v" in change-me*|*example.com) fail "$1 in .env still has the example value";; esac
}
need APP_DOMAIN
need POSTGRES_USER
need POSTGRES_PASSWORD
need POSTGRES_DB
need JWT_SECRET
[ "$(env_value JWT_SECRET | wc -c)" -gt 32 ] || fail "JWT_SECRET must be at least 32 characters (openssl rand -hex 32)"
[ -n "$(env_value LLM_API_KEY)" ] || [ "$(env_value LLM_PROVIDER)" = "none" ] \
  || echo "deploy: warning: LLM_API_KEY is empty — the assistant will answer from templates only (degraded mode)."

# --- 1. Code -------------------------------------------------------------------------------------------
if [ "${SKIP_PULL:-0}" != "1" ]; then
  step "git pull"
  BRANCH="${DEPLOY_BRANCH:-$(git rev-parse --abbrev-ref HEAD)}"
  git fetch --prune origin "$BRANCH"
  git checkout -q "$BRANCH"
  git merge --ff-only "origin/$BRANCH"
fi
APP_RELEASE="$(git rev-parse --short HEAD)"
export APP_RELEASE
echo "release $APP_RELEASE"

# --- 2. Build (the running containers keep serving meanwhile) ----------------------------------------------
step "build images"
"${COMPOSE[@]}" build --pull

# --- 3. Database up, back up before touching the schema ---------------------------------------------------
step "database"
"${COMPOSE[@]}" up -d --wait db
if [ "${SKIP_BACKUP:-0}" != "1" ] && "${COMPOSE[@]}" ps --status running --services | grep -qx backend; then
  step "backup before migrating"
  "$ROOT/deploy/backup.sh"
fi

# --- 4. Migrate (one-off container from the new image) --------------------------------------------------------
step "migrate"
"${COMPOSE[@]}" run --rm --no-deps backend alembic upgrade head

# --- 5. Corpus: merge the image's corpus into the volume, then index new/changed sources -------------------------
step "corpus"
"${COMPOSE[@]}" run --rm --no-deps backend python -m app.knowledge.seed --from /app/corpus
if [ "${SKIP_INGEST:-0}" != "1" ]; then
  # Unchanged sources are skipped by hash. A failed source is reported but does not block the deploy.
  "${COMPOSE[@]}" run --rm --no-deps backend python -m app.knowledge.ingest \
    || echo "deploy: warning: some sources failed to ingest; see the output above (search still works for the rest)."
fi

# --- 6. Restart the app on the new images and wait for readiness -----------------------------------------------
step "restart"
"${COMPOSE[@]}" up -d --remove-orphans --wait --wait-timeout 600

step "check"
"${COMPOSE[@]}" exec -T backend python -c \
  "import urllib.request,json; print(json.load(urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=10)))"
docker image prune -f >/dev/null
echo
echo "deployed $APP_RELEASE → https://$(env_value APP_DOMAIN)  (uptime: /health, /ready)"
