#!/usr/bin/env bash
# build_venv.sh – fejlesztői virtuális környezet (.venv) létrehozása / frissítése
# ---------------------------------------------------------------------------------
# KÖZÖS SZKRIPT: minden saját projektben ugyanez a tartalom. A projektek közti
# különbséget csak a requirements.txt adja. Ha itt módosítasz, a többi projektben
# is cseréld le (a verziószám alapján könnyű ellenőrizni).
#
# Használat:
#   ./build_venv.sh          meglévő .venv frissítése, ha nincs vagy törött: újraépítés
#   ./build_venv.sh --uj     a .venv mindenképp újraépül (tiszta telepítés)
#
# Mit csinál:
#   1. Mindig a RENDSZER Pythonjával dolgozik (akkor is, ha egy venv aktív).
#   2. Ellenőrzi a meglévő .venv-et: ha más mappában készült (pl. a projekt
#      átkerült ~/Projects-helyi → ~/Projects), vagy a Pythonja nem indul,
#      újraépíti – a venv abszolút útvonalakat tárol, áthelyezve nem működik.
#   3. pip frissítése, requirements.txt telepítése, gyors importellenőrzés.
#
# Indítható: terminálból, a mellette lévő build_venv.desktop-pal, vagy a
# PyStudio Mini „Telepítés” gombjával / Futtatás menüjéből.

BUILD_VENV_VERSION="1.0"

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV_DIR="$SCRIPT_DIR/.venv"
REQ_FILE="requirements.txt"
PROJECT="$(basename "$SCRIPT_DIR")"

REBUILD=0
for arg in "$@"; do
    case "$arg" in
        --uj|--new) REBUILD=1 ;;
        -h|--help) sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Ismeretlen kapcsoló: $arg (súgó: --help)" >&2; exit 2 ;;
    esac
done

echo "==> ${PROJECT}: fejlesztői venv (build_venv.sh ${BUILD_VENV_VERSION})"

# --- 1. Rendszer-Python (egy aktív venv python3-ja nem jó alap) ----------------
if [ -x /usr/bin/python3 ]; then
    PYTHON_BIN=/usr/bin/python3
elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3)"
else
    echo "HIBA: nincs python3 (sudo apt install python3)." >&2
    exit 1
fi
echo "    Rendszer-Python: $PYTHON_BIN ($("$PYTHON_BIN" -c 'import platform; print(platform.python_version())'))"

if ! "$PYTHON_BIN" -c "import venv, ensurepip" >/dev/null 2>&1; then
    echo "HIBA: hiányzik a python3-venv csomag." >&2
    echo "  Telepítés: sudo apt install python3-venv" >&2
    exit 1
fi

if [ ! -f "$REQ_FILE" ]; then
    echo "HIBA: nincs ${REQ_FILE} itt: ${SCRIPT_DIR}" >&2
    exit 1
fi

# --- 2. A meglévő .venv épsége ---------------------------------------------------
# Üres szöveg = ép; különben az ok.
venv_problem() {
    local py="$VENV_DIR/bin/python"
    if [ ! -x "$py" ]; then
        echo "nincs benne futtatható Python"
        return
    fi
    local prefix
    if ! prefix="$("$py" -c 'import sys; print(sys.prefix)' 2>/dev/null)"; then
        echo "a Pythonja nem indul (pl. frissült a rendszer-Python)"
        return
    fi
    if [ "$(realpath "$prefix")" != "$(realpath "$VENV_DIR")" ]; then
        echo "máshol készült: $prefix"
        return
    fi
    # A pip indítója a létrehozáskori abszolút útvonalat tartalmazza
    if [ -f "$VENV_DIR/bin/pip" ] && ! head -n 3 "$VENV_DIR/bin/pip" | grep -qF "$VENV_DIR/bin/python"; then
        echo "a pip egy másik (régi) mappában készült venv-re mutat"
        return
    fi
    if ! "$py" -m pip --version >/dev/null 2>&1; then
        echo "nincs benne működő pip"
        return
    fi
}

if [ -e "$VENV_DIR" ]; then
    if [ "$REBUILD" -eq 1 ]; then
        echo "==> A .venv újraépítése (--uj)"
    else
        problem="$(venv_problem)"
        if [ -n "$problem" ]; then
            echo "==> A meglévő .venv nem használható: $problem"
            echo "    Újraépítem."
            REBUILD=1
        else
            echo "==> Meglévő .venv rendben, frissítem"
        fi
    fi
    if [ "$REBUILD" -eq 1 ]; then
        # Csak a projekt saját .venv mappáját töröljük (abszolút, ellenőrzött útvonal)
        case "$VENV_DIR" in
            "$SCRIPT_DIR/.venv") rm -rf -- "$SCRIPT_DIR/.venv" ;;
            *) echo "HIBA: váratlan venv-útvonal: $VENV_DIR" >&2; exit 1 ;;
        esac
    fi
fi

if [ ! -e "$VENV_DIR" ]; then
    echo "==> Új .venv létrehozása"
    "$PYTHON_BIN" -m venv --prompt "$PROJECT" "$VENV_DIR"
fi

# --- 3. Csomagok -------------------------------------------------------------------
echo "==> pip frissítése"
"$VENV_DIR/bin/python" -m pip install --upgrade pip -q

echo "==> ${REQ_FILE} telepítése"
"$VENV_DIR/bin/python" -m pip install -r "$REQ_FILE"

if grep -qi '^ *pyside6' "$REQ_FILE"; then
    echo "==> Gyors ellenőrzés (PySide6)"
    "$VENV_DIR/bin/python" -c "import PySide6; print('    PySide6 OK:', PySide6.__version__)"
fi

echo
echo "Kész: $VENV_DIR"
if [ -f main.py ]; then
    echo "Indítás:    .venv/bin/python main.py"
fi
echo "Aktiválás:  source .venv/bin/activate"
