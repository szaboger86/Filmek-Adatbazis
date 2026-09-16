#!/usr/bin/env bash
set -euo pipefail

BASE_PACKAGE_NAME="filmek-adatbazis"
PACKAGE_NAME="$BASE_PACKAGE_NAME"

# Ha a build-select.sh egy git ágból hívta ezt a szkriptet (BUILD_BRANCH),
# és az nem a 'main', teljesen külön, egymás mellett telepíthető csomagot
# építünk: külön csomagnév, külön parancs, külön menübejegyzés, külön
# adatmappa -- így a preview build nem tudja felülírni vagy összekeverni
# a stabil telepítést.
IS_PREVIEW_BUILD=0
if [[ -n "${BUILD_BRANCH:-}" && "$BUILD_BRANCH" != "main" ]]; then
    PACKAGE_NAME="${BASE_PACKAGE_NAME}-${BUILD_BRANCH}"
    IS_PREVIEW_BUILD=1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

# Verziószám kiolvasása a config.py-ból (egyetlen forrás az igazságra)
VERSION=$(grep -oP '(?<=APP_VERSION = ")[^"]+' "$PROJECT_DIR/app/config.py")

if [[ -z "$VERSION" ]]; then
    echo "HIBA: nem sikerült kiolvasni az APP_VERSION-t a config.py-ból!" >&2
    exit 1
fi

# Build csatorna kiolvasása a config.py-ból (stable / preview / dev) — ez kerül a .deb nevébe
CHANNEL=$(grep -oP '(?<=APP_BUILD_CHANNEL = ")[^"]+' "$PROJECT_DIR/app/config.py")

if [[ -z "$CHANNEL" ]]; then
    echo "HIBA: nem sikerült kiolvasni az APP_BUILD_CHANNEL-t a config.py-ból!" >&2
    exit 1
fi


BUILD_DIR="$SCRIPT_DIR/build"
ROOT_DIR="$SCRIPT_DIR/root"
DIST_DIR="$PROJECT_DIR/dist"

PACKAGE_DIR="$BUILD_DIR/package"
DEBIAN_DIR="$PACKAGE_DIR/DEBIAN"

echo "Projekt könyvtár: $PROJECT_DIR"
echo "Csomag neve: $PACKAGE_NAME"
echo "Verzió: $VERSION"

rm -rf "$BUILD_DIR"
mkdir -p "$PACKAGE_DIR"
mkdir -p "$DEBIAN_DIR"
mkdir -p "$DIST_DIR"

# Alap root fájlok másolása
cp -a "$ROOT_DIR/." "$PACKAGE_DIR/"


# Preview build esetén a root/ alól bemásolt, fix nevű fájlokat (parancs,
# menübejegyzés) átnevezzük/testreszabjuk az egyedi csomagnévre, az APT
# forrás- és kulcsfájlokat pedig egyáltalán nem tesszük bele (azok csak
# a hivatalos, main-ről épülő csomaghoz tartoznak).
if [[ "$IS_PREVIEW_BUILD" -eq 1 ]]; then
    # Parancs átnevezése, és a benne lévő útvonal igazítása az új
    # /usr/share/$PACKAGE_NAME/ könyvtárhoz.
    mv "$PACKAGE_DIR/usr/bin/$BASE_PACKAGE_NAME" "$PACKAGE_DIR/usr/bin/$PACKAGE_NAME"
    sed -i "s#/usr/share/${BASE_PACKAGE_NAME}/#/usr/share/${PACKAGE_NAME}/#g" \
        "$PACKAGE_DIR/usr/bin/$PACKAGE_NAME"

    # Saját, elkülönített adatmappa-nevet állítunk be a parancsban, hogy
    # a config.py NE a stabil verzió film-adatbázisát használja.
    sed -i "/^exec /i export FILMEK_DATA_DIR_NAME=\"FilmekAdatbazis-Preview\"" \
        "$PACKAGE_DIR/usr/bin/$PACKAGE_NAME"

    # Menübejegyzés átnevezése és testreszabása (más név/parancs/ikon,
    # hogy a menüben egyértelműen megkülönböztethető legyen a stabiltól).
    mv "$PACKAGE_DIR/usr/share/applications/${BASE_PACKAGE_NAME}.desktop" \
       "$PACKAGE_DIR/usr/share/applications/${PACKAGE_NAME}.desktop"
    sed -i \
        -e "s/^Name=.*/Name=Filmek-Adatbázis (Előzetes)/" \
        -e "s/^Exec=.*/Exec=${PACKAGE_NAME}/" \
        -e "s/^Icon=.*/Icon=${PACKAGE_NAME}/" \
        "$PACKAGE_DIR/usr/share/applications/${PACKAGE_NAME}.desktop"

    # Az APT forrás- és kulcsfájl csak a hivatalos (main) csomagba kerüljön,
    # nehogy két csomag ugyanazt a fájlt akarja telepíteni.
        rm -rf "$PACKAGE_DIR/etc" "$PACKAGE_DIR/usr/share/keyrings"
fi

# App másolása
mkdir -p "$PACKAGE_DIR/usr/share/$PACKAGE_NAME"
mkdir -p "$PACKAGE_DIR/usr/share/doc/$PACKAGE_NAME"

cp -a "$PROJECT_DIR/app" "$PACKAGE_DIR/usr/share/$PACKAGE_NAME/"
cp -a "$PROJECT_DIR/cover" "$PACKAGE_DIR/usr/share/$PACKAGE_NAME/" 2>/dev/null || true
cp -a "$PROJECT_DIR/database" "$PACKAGE_DIR/usr/share/$PACKAGE_NAME/" 2>/dev/null || true
cp -a "$PROJECT_DIR/ikonok" "$PACKAGE_DIR/usr/share/$PACKAGE_NAME/" 2>/dev/null || true
cp -a "$PROJECT_DIR/settings.json" "$PACKAGE_DIR/usr/share/$PACKAGE_NAME/" 2>/dev/null || true
cp -a "$PROJECT_DIR/requirements.txt" "$PACKAGE_DIR/usr/share/$PACKAGE_NAME/" 2>/dev/null || true
cp -a "$PROJECT_DIR/README.md" "$PACKAGE_DIR/usr/share/doc/$PACKAGE_NAME/README.md" 2>/dev/null || true

# Ikon telepítése hicolor alá, ha létezik
ICON_SRC="$PROJECT_DIR/ikonok/sajat/movies2.png"
ICON_DEST="$PACKAGE_DIR/usr/share/icons/hicolor/256x256/apps"

if [[ -f "$ICON_SRC" ]]; then
    mkdir -p "$ICON_DEST"
    cp "$ICON_SRC" "$ICON_DEST/$PACKAGE_NAME.png"
fi

# Dokumentáció könyvtár
mkdir -p "$PACKAGE_DIR/usr/share/doc/$PACKAGE_NAME"

# DEBIAN/control — control.in sablonból generálva, VERSION behelyettesítve
sed -e "s/@VERSION@/$VERSION/" -e "s/@PACKAGE_NAME@/$PACKAGE_NAME/" "$SCRIPT_DIR/control.in" > "$DEBIAN_DIR/control"

# Jogosultságok
chmod 755 "$PACKAGE_DIR/usr/bin/$PACKAGE_NAME"

# Python cache törlése
# Python cache fájlok eltávolítása a csomagból
find "$PACKAGE_DIR" -type d -name "__pycache__" -prune -exec rm -rf {} +
find "$PACKAGE_DIR" -type f -name "*.pyc" -delete
find "$PACKAGE_DIR" -type f -name "*.pyo" -delete

# Csomag építése
# A kimeneti fájl neve mindig a BASE_PACKAGE_NAME-et, a verziószámot és a
# build csatornát tartalmazza (pl. filmek-adatbazis-10.2.1-preview.deb),
# függetlenül attól, hogy a csomag belső neve (PACKAGE_NAME) ettől eltér-e
# (ld. IS_PREVIEW_BUILD fent — az csak a párhuzamos telepíthetőséghez kell).
OUTPUT_FILE="$DIST_DIR/${BASE_PACKAGE_NAME}-${VERSION}-${CHANNEL}.deb"


dpkg-deb --root-owner-group --build "$PACKAGE_DIR" "$OUTPUT_FILE"

echo
echo "======================================"
echo "  Csomag elkészült (v$VERSION)"
echo "======================================"
echo "  Fájl: $OUTPUT_FILE"
echo "  Méret: $(du -h "$OUTPUT_FILE" | cut -f1)"
echo "======================================"
echo
echo "Telepítéshez:"
echo "  sudo dpkg -i $OUTPUT_FILE"
echo
