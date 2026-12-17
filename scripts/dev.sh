#!/usr/bin/env bash
# One command to run the whole thing locally.
set -euo pipefail
cd "$(dirname "$0")/.."

# A venv keeps its programs in bin/ on Linux and macOS and in Scripts/ on Windows.
# The first Python that runs: on Windows "python3" may be a Store placeholder.
pick_python() { for c in python3 python; do "$c" -c '' >/dev/null 2>&1 && { echo "$c"; return; }; done; echo "no working python found" >&2; exit 1; }
bin_of() { if [ -d backend/.venv/bin ]; then echo backend/.venv/bin; else echo backend/.venv/Scripts; fi; }

if [ ! -d backend/.venv ]; then
  echo "Creating the Python environment..."
  "$(pick_python)" -m venv backend/.venv
  "$(bin_of)/python" -m pip install -q --upgrade pip
  "$(bin_of)/python" -m pip install -q -r backend/requirements.txt
fi
bin="$(cd "$(bin_of)" && pwd)"

# Without a signing key the API makes a random one per process, so every
# --reload would sign everyone out. One key for this session, kept in memory
# only, unless the environment or backend/.env already sets one.
if [ -z "${JWT_SECRET:-}" ] && ! grep -Eq '^[[:space:]]*JWT_SECRET[[:space:]]*=[[:space:]]*[^[:space:]]' backend/.env 2>/dev/null; then
  JWT_SECRET="$("$bin/python" -c 'import secrets; print(secrets.token_urlsafe(32))')"
  export JWT_SECRET
fi

if [ ! -d frontend/node_modules ]; then
  echo "Installing web dependencies..."
  (cd frontend && npm install --silent)
fi

echo "API   → http://127.0.0.1:8000  (docs at /docs)"
echo "Web   → http://localhost:5173"
echo "Sign in with +233200000001 / 1234"
echo

trap 'kill 0' EXIT
(cd backend && "$bin/python" -m uvicorn app.main:app --reload --port 8000) &
(cd frontend && npm run dev) &
wait
