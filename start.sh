#!/usr/bin/env bash
# Start the backend and the frontend together for local testing (no Docker). Ctrl+C stops both.
#   ./start.sh
# First run: backend/.venv must exist (README "Run without Docker") and backend/.env must hold your settings.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"

if [ ! -x "$BACKEND/.venv/bin/python" ]; then
  echo "backend/.venv is missing. Create it once:"
  echo "  cd backend && python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt"
  exit 1
fi
if [ ! -f "$BACKEND/.env" ]; then
  echo "backend/.env is missing. Copy .env.example to backend/.env and fill in the key (never commit it)."
  exit 1
fi
if ! command -v npm >/dev/null 2>&1; then
  echo "npm is missing. Install Node 22 (for example: brew install node@22)."
  exit 1
fi

if ! command -v ffprobe >/dev/null 2>&1; then
  echo "warning: ffmpeg is not installed. Voice notes still work, but their length is only checked after"
  echo "         transcription. Install it once:  brew install ffmpeg   (Ubuntu: sudo apt install ffmpeg)"
fi

cd "$BACKEND"
echo "→ database migrations"
.venv/bin/alembic upgrade head >/dev/null

echo "→ backend on http://localhost:8000"
.venv/bin/uvicorn app.main:app --reload --port 8000 &
BACK_PID=$!

cd "$FRONTEND"
if [ ! -d node_modules ]; then
  echo "→ installing frontend packages (first run only)"
  npm install
fi
echo "→ frontend on http://localhost:5173"
npm run dev &
FRONT_PID=$!

cleanup() {
  echo
  echo "Stopping..."
  kill "$BACK_PID" "$FRONT_PID" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

echo
echo "Open http://localhost:5173 (assistant) and http://localhost:5173/staff (staff console). Ctrl+C to stop."
wait
