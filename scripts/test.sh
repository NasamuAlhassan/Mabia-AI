#!/usr/bin/env bash
# Both halves. The frontend suite is small and covers exactly one thing -- the
# offline outbox -- because that is the piece whose failure loses a household's
# record permanently, and it is not reachable from the Python tests.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"

cd "$root/backend"
# A venv keeps its programs in bin/ on Linux and macOS and in Scripts/ on Windows.
# The first Python that runs: on Windows "python3" may be a Store placeholder.
pick_python() { for c in python3 python; do "$c" -c '' >/dev/null 2>&1 && { echo "$c"; return; }; done; echo "no working python found" >&2; exit 1; }
py="$(pick_python)"
[ -d .venv ] || { "$py" -m venv .venv; fresh=1; }
bin=.venv/bin; [ -d "$bin" ] || bin=.venv/Scripts
[ -z "${fresh:-}" ] || "$bin/python" -m pip install -q -r requirements.txt
"$bin/python" -m pytest tests/ -q

cd "$root/frontend"
if command -v node >/dev/null 2>&1; then
  node --test test/*.test.mjs
else
  echo "node not found — skipping the offline outbox tests" >&2
fi
