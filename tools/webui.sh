#!/usr/bin/env bash
# Start the work page (docs/WEBUI.md):  bash tools/webui.sh [--port 7860]
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="${I2L_ROOT:-$REPO}"
for PY in "$ROOT/env/bin/python" "$ROOT/env/Scripts/python.exe" "$ROOT/env/python.exe"; do
  [ -x "$PY" ] && exec "$PY" "$REPO/webui/server.py" "$@"
done
echo "python not found in $ROOT/env (bash tools/install.sh)" >&2; exit 1
