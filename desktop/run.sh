#!/usr/bin/env bash
# Starts the bridge, then the tray app.
set -euo pipefail
cd "$(dirname "$0")/.."
node bridge/ella-bridge.js --lan &
BRIDGE=$!
trap 'kill $BRIDGE 2>/dev/null || true' EXIT
cd desktop
exec npx tauri dev
