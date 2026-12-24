#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$SCRIPT_DIR/app"

# A build_venv.sh a .venv mappát készíti; a régebbi, kézzel létrehozott venv is jó.
# Az első olyan környezet indul, amelyikben a PySide6 is telepítve van.
VENV_PY=""
for dir in .venv venv; do
    py="$SCRIPT_DIR/$dir/bin/python"
    if [ -x "$py" ] && "$py" -c \
        'import importlib.util as u, sys; sys.exit(u.find_spec("PySide6") is None)' 2>/dev/null; then
        VENV_PY="$py"
        break
    fi
done

if [ -z "$VENV_PY" ]; then
    echo "HIBA: nincs használható virtuális környezet (.venv vagy venv, benne a PySide6-tal)." >&2
    echo "  Létrehozás: ./build_venv.sh" >&2
    exit 1
fi

cd "$APP_DIR"

exec "$VENV_PY" ./main.py
