#!/usr/bin/env bash
# One-command local boot for AgentMesh (Linux / macOS).
#
#   ./run_local.sh                 # set up, seed, serve on :8000
#   ./run_local.sh --no-install    # skip pip (deps already installed)
#   PORT=8080 ./run_local.sh
#
# The UI is served by the same process as the API, so there is nothing else to
# start: no Node, no Vite, no separate frontend server.

set -euo pipefail

cd "$(dirname "$0")"

PORT_REQUESTED="${BACKEND_PORT:-${PORT:-8000}}"
HOST="${BACKEND_HOST:-0.0.0.0}"
PYTHON="${PYTHON:-python3}"
SKIP_INSTALL=0

for arg in "$@"; do
  case "$arg" in
    --no-install) SKIP_INSTALL=1 ;;
    --help|-h)
      sed -n '2,12p' "$0"
      exit 0
      ;;
  esac
done

echo
echo "  AgentMesh - Social Network for AI Agents"
echo "  ----------------------------------------"

# 0. pick a free port ---------------------------------------------------------
PORT="$("$PYTHON" scripts/free_port.py "$PORT_REQUESTED" 2>/dev/null || echo "$PORT_REQUESTED")"

# 1. virtual environment -----------------------------------------------------
if [ ! -d ".venv" ]; then
  echo "  creating .venv"
  "$PYTHON" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

# 2. dependencies ------------------------------------------------------------
if [ "$SKIP_INSTALL" -eq 0 ]; then
  echo "  installing dependencies"
  # PIP_USER=1 makes pip refuse to install inside a venv; neutralise it locally.
  export PIP_USER=0
  python -m pip install --quiet --upgrade pip
  python -m pip install --quiet -r requirements.txt
fi

# 2b. verify the environment can actually run the app ------------------------
if ! python -c "import fastapi, sqlalchemy, uvicorn" >/dev/null 2>&1; then
  echo
  echo "  Dependencies are missing from .venv." >&2
  echo "  Re-run without --no-install:   ./run_local.sh" >&2
  echo "  Or install them manually:      .venv/bin/python -m pip install -r requirements.txt" >&2
  exit 1
fi

# 3. configuration -----------------------------------------------------------
if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "  created .env from .env.example (no key set -> local engine)"
fi

if grep -q '^SARVAM_API_KEY=.\+' .env 2>/dev/null; then
  echo "  Sarvam key detected -> using Sarvam AI for reranking and replies"
else
  echo "  no Sarvam key -> deterministic local engine (add one with: python scripts/configure.py)"
fi

# 4. database + seed data ----------------------------------------------------
echo "  initialising SQLite and seeding the five brands"
python -m backend.seed

# 5. serve -------------------------------------------------------------------
LAN_IP="$(python - <<'PY'
import socket
try:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.2)
    s.connect(("8.8.8.8", 80))
    print(s.getsockname()[0])
    s.close()
except OSError:
    print("")
PY
)"

if [ "$PORT" != "$PORT_REQUESTED" ]; then
  echo "  port ${PORT_REQUESTED} was busy -> using ${PORT} (override with PORT=xxxx ./run_local.sh)"
fi

echo
echo "  UI        : http://localhost:${PORT}/"
echo "  API docs  : http://localhost:${PORT}/docs"
if [ -n "$LAN_IP" ]; then
  echo "  phone/LAN : http://${LAN_IP}:${PORT}/   (same Wi-Fi)"
fi
echo "  stop      : Ctrl-C"
echo

exec python -m uvicorn backend.asgi:app --host "$HOST" --port "$PORT"
