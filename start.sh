#!/usr/bin/env bash
# ELLA - one click on macOS / Linux. Same steps as start.bat.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/uvicorn ]; then
  echo "[ella] creating the python environment..."
  if command -v uv >/dev/null 2>&1; then
    uv venv .venv
    .venv/bin/uv pip install -r server/requirements.txt
  else
    python3 -m venv .venv
    .venv/bin/python -m pip install --upgrade pip
    .venv/bin/python -m pip install -r server/requirements.txt
  fi
fi

if [ ! -d web/node_modules ]; then
  echo "[ella] installing the HUD deps..."
  npm --prefix web install
fi

echo "[ella] building the HUD..."
npm run build

echo "[ella] starting on http://127.0.0.1:3000"
( sleep 2; (open http://127.0.0.1:3000 2>/dev/null || xdg-open http://127.0.0.1:3000 2>/dev/null) || true ) &
exec npm start
