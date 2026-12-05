#!/usr/bin/env python3

# ------------- #
#   Config      #
# ------------- #


"""
Központi konfiguráció:
- Alap adatok (app név / verzió)
- elérési utak
- DB_PATH

- logolásNaplózás (log)
- Feature kapcsolók (Beállítások ablakból használd!!)
- UI konstansok

# ⚠️ BUILD ELŐTT ELLENŐRIZD: IS_INSTALLED logika lent (~35. sor körül) —
# lásd részletes megjegyzést az "App adatkönyvtár" szekciónál.

"""


# Importok:

import logging
import os
import shutil
from configparser import ConfigParser, NoOptionError, NoSectionError
from logging.handlers import RotatingFileHandler
from pathlib import Path

# -- Importok vége ----------


# ---------------- Alap adatok ----------------

# Előzetes (preview) build esetén a csomagoló szkript külön adatmappa-nevet
# állíthat be (FILMEK_DATA_DIR_NAME környezeti változó), hogy a preview build
# ne nyúljon a stabil verzió film-adatbázisához.
APP_NAME = os.environ.get("FILMEK_DATA_DIR_NAME", "FilmekAdatbazis")  # ez kerül: ~/.local/share/<APP_NAME>/
APP_DISPLAY_NAME = "Filmek Adatbázis"

APP_VERSION = "10.4.0"

# Build csatorna jelölése: "stable" / "preview" / "dev" — ez alapján kapja az ablakcím
# és a Névjegy a megfelelő jelzést. Ágváltásnál csak ezt az egy sort kell módosítani.
APP_BUILD_CHANNEL = "preview"  # "stable" | "preview" | "dev"

if APP_BUILD_CHANNEL == "preview":
    APP_VERSION_DISPLAY = f"{APP_VERSION} - Előzetes"
elif APP_BUILD_CHANNEL == "dev":
    APP_VERSION_DISPLAY = f"{APP_VERSION} - DEV"
else:
    APP_VERSION_DISPLAY = APP_VERSION


APP_ORG = "Filmekadatbazis"


# ------------------------------------ Projekt elérési utak ------------------------------------

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
IS_INSTALLED = str(ROOT).startswith("/usr/share/filmek-adatbazis")

# ------------------------------------ App adatkönyvtár ------------------------------------

# ⚠️ FONTOS — build előtt mindig ellenőrizd ezt a logikát!
#
# IS_INSTALLED dönti el, hogy az app hova ír adatot:
#   - True  (telepített .deb-ből fut) → ~/.local/share/FilmekAdatbazis/movies.db
#   - False (VS Code / terminál / dev futtatás) → <projekt>/_appdata/dev/movies.db
#
# A döntés kizárólag az ROOT elérési útjából derül ki:
#   IS_INSTALLED = str(ROOT).startswith("/usr/share/filmek-adatbazis")
#
# Ha a .deb csomagolás telepítési útvonala valaha megváltozik (pl. más
# csomagolási struktúra, más base path), ezt a stringet ITT kell átírni,
# különben a telepített app is a dev _appdata mappát próbálná használni
# (vagy fordítva).
#
# A First Run Wizard / QSettings-alapú db_path felülírás szándékosan ki lett
# véve erről az ágról (lásd: docs/windows-first-run-wizard.md) — Linuxon a
# DB helye mindig ez a fix logika dönti el, a felhasználó nem választhat.

if IS_INSTALLED:
    APP_DATA_DIR = Path.home() / ".local" / "share" / APP_NAME
else:
    APP_DATA_DIR = ROOT / "_appdata" / "dev"


ICON_PATH = ROOT / "ikonok" / "filmek.ico"
PROVIDERS_DIR = ROOT / "ikonok" / "providers"
COVER_DIR = ROOT / "cover"  # a programmal együtt érkező borítók (telepítve: csak olvasható)


APP_DATA_DIR.mkdir(parents=True, exist_ok=True)

CONFIG_PATH = APP_DATA_DIR / "Movies7.conf"
DB_PATH = APP_DATA_DIR / "movies.db"
LOG_DIR = APP_DATA_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

# Saját borítómappa az adatmappában: ide kerülnek a szinkronnal a másik gépről jött
# borítók, és ide másolódnak az új borítók, ha a COVER_DIR nem írható (telepített program).
USER_COVER_DIR = APP_DATA_DIR / "cover"

# Adatszinkron (GitHub): a szinkronmappa (önálló git-repó) és az ág, csatornánként külön,
# hogy a dev / előzetes próbák ne keveredjenek a valódi adatokkal.
SYNC_DIR = APP_DATA_DIR / "sync"
SYNC_BRANCH = {"stable": "main", "preview": "preview"}.get(APP_BUILD_CHANNEL, "dev")


# Globális ConfigParser példány
config: ConfigParser = ConfigParser()
config.read(CONFIG_PATH)


print("COVER_DIR:", COVER_DIR)
print("APP_DATA_DIR:", APP_DATA_DIR)
print("DB_PATH:", DB_PATH)


# ---------------- NAPLÓZÁS ----------------------------------------------------------------

# Környezeti változókkal:
#   FILMEK_LOG_CONSOLE = 0/1
#   FILMEK_LOG_FILE    = 0/1
#   FILMEK_LOG_LEVEL   = DEBUG/INFO/WARNING/ERROR

LOG_TO_CONSOLE = os.environ.get("FILMEK_LOG_CONSOLE", "1") == "1"
LOG_TO_FILE = os.environ.get("FILMEK_LOG_FILE", "1") == "1"  # ALAPBÓL: ÍRJON FÁJLBA
LOG_LEVEL = os.environ.get("FILMEK_LOG_LEVEL", "DEBUG")

LOGGER = logging.getLogger("FilmekAdatbazis")

# ahova írunk
LOG_DIR = APP_DATA_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_PATH = LOG_DIR / "app.log"

if not LOGGER.handlers:
    LOGGER.setLevel(getattr(logging, LOG_LEVEL, logging.DEBUG))
    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")

    if LOG_TO_CONSOLE:
        ch = logging.StreamHandler()
        ch.setFormatter(fmt)
        LOGGER.addHandler(ch)

    if LOG_TO_FILE:
        fh = RotatingFileHandler(
            LOG_PATH,
            maxBytes=2_000_000,
            backupCount=5,
            encoding="utf-8",
        )
        fh.setFormatter(fmt)
        LOGGER.addHandler(fh)

# UI-specifikus logger (pl. kártyák építése közben)
ui = LOGGER.getChild("ui")  # == "FilmekAdatbazis.ui"
ui.propagate = True  # (alapból is True, de legyen egyértelmű)
ui.setLevel(LOGGER.level)

# ---------------- Feature kapcsolók (ki/be) ----------------

# Ha True: Új → többoldalas varázsló (AddItemWizard)
# Ha False: Új → egyszerű EditDialog
USE_WIZARD_FOR_NEW = True

# Ha True: minden ikon kikapcsolva (debug / ha hiányoznak ikonfájlok)
PANIC_NO_ICONS = False

# Ha False: a kártyákon nem rajzol extra provider badge-eket (csak a fejléc emoji/ikon marad)
ENABLE_PROVIDER_BADGES = True


# Ha True: a kártyákon megjelenik a borítókép (ha van a COVER_DIR-ben)
# Ha False: borító nélkül rajzoljuk a kártyát
SHOW_COVER_ON_CARD = True



# Ha True: megjelenik a "Technikai adatok" tab a Részletek ablakban (fejlesztői/debug infó)
DEV_MODE = False

# ---------------- UI / Kártya / Gomb konstansok ----------------

# -- Kártya méretek --
CARD_WIDTH_MIN = 320
CARD_HEIGHT_FIXED = 190
CARD_PADDING = 12
BADGE_SPACING_LEFT = 60

# -- Ikon méretek --
ICON_SIZE_PROVIDER = 28
ICON_SIZE_STORAGE = 22
ICON_SIZE_TYPE = 26

# -- Gomb méretek --
BUTTON_HEIGHT = 34
BUTTON_ICON_SIZE = 18

# -- Színek, betűk, margók (későbbi finomhangoláshoz) --
COLOR_BG_CARD = "#2f2f2f"
COLOR_BORDER_CARD = "#3f3f3f"
FONT_SIZE_TITLE = 16
FONT_SIZE_META = 13

# -- Borító hiányában kiírt szöveg --
NO_COVER_TEXT = "Nincs kép"


def get_bool(section: str, key: str, fallback: bool = False) -> bool:
    """Biztonságos bool olvasás a Movies7.conf-ból."""
    try:
        return config.getboolean(section, key)
    except (NoSectionError, NoOptionError, ValueError):
        return fallback


def set_bool(section: str, key: str, value: bool) -> None:
    """Bool beállítása a Movies7.conf-ban."""
    if not config.has_section(section):
        config.add_section(section)
    config.set(section, key, "true" if value else "false")


def save_config() -> None:
    """Jelenlegi config tartalom kiírása a CONFIG_PATH-ra."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with CONFIG_PATH.open("w", encoding="utf-8") as f:
        config.write(f)


# Kényelmi gatterek:


def is_cover_enabled() -> bool:
    # régi default: SHOW_COVER_ON_CARD = True → fallback=True
    return get_bool("General", "show_cover_on_card", fallback=True)


def is_provider_badges_enabled() -> bool:
    return get_bool("General", "enable_provider_badges", fallback=True)


def is_wizard_enabled() -> bool:
    return get_bool("General", "use_wizard_for_new", fallback=True)


# ---------- Borítóképek segédfüggvény ----------------


def normalize_cover_path(path: str | Path | None) -> str:
    """
    Borítóútvonal mentéshez.

    Ha a kiválasztott kép a COVER_DIR alatt van, csak relatív útvonalat mentünk.
    Egyébként marad az abszolút útvonal.
    """
    if not path:
        return ""

    p = Path(path).expanduser()

    for base in (COVER_DIR, USER_COVER_DIR):
        try:
            return str(p.resolve().relative_to(base.resolve()))
        except ValueError:
            continue
    return str(p)


def resolve_cover_path(path: str | Path | None) -> Path | None:
    """
    Borítóútvonal feloldása megjelenítéshez.

    - üres érték → None
    - abszolút útvonal → az eredeti Path
    - relatív útvonal → COVER_DIR / relatív útvonal
    """
    if not path:
        return None

    p = Path(str(path).strip()).expanduser()

    if not str(p):
        return None

    if p.is_absolute():
        if not p.exists():
            # Másik gépről jött film: a borító a szinkronnal a saját borítómappába került
            fallback = USER_COVER_DIR / p.name
            if fallback.exists():
                return fallback
        return p

    user = USER_COVER_DIR / p
    if user.exists():
        return user
    return COVER_DIR / p


def ensure_cover_in_dir(path: str | Path | None) -> str:
    """
    Biztosítja, hogy a borítókép a COVER_DIR alatt legyen, és relatív
    útvonalat ad vissza mentéshez.

    - üres érték → ""
    - ha a fájl már a COVER_DIR alatt van (vagy relatív útvonalként meg van
      adva) → csak normalizálunk, NEM másolunk (elkerüljük a felesleges
      duplikálást szerkesztéskor, ha a kép nem változott)
    - ha a fájl a COVER_DIR-en KÍVÜL van → bemásoljuk a COVER_DIR-be,
      megtartva az eredeti fájlnevet; névütközés esetén "_1", "_2", stb.
      számlálót fűzünk hozzá

    Ezt a függvényt csak a VÉGLEGES mentéskor (pl. wizard "Befejezés" vagy
    EditDialog "Mentés" gombja) szabad hívni – nem a fájl kiválasztásakor,
    hogy megszakított (Mégse-vel zárt) műveletek után ne maradjanak árva
    másolt fájlok a COVER_DIR-ben.
    """
    if not path:
        return ""

    p = Path(str(path)).expanduser()

    # Ha már a COVER_DIR / USER_COVER_DIR alatt van → nincs teendő, csak normalizálunk.
    for base in (COVER_DIR, USER_COVER_DIR):
        try:
            return str(p.resolve().relative_to(base.resolve()))
        except ValueError:
            continue

    if not p.is_absolute():
        # Relatív, de nem oldható fel a COVER_DIR alá – hagyjuk, ahogy van.
        return str(p)

    if not p.is_file():
        # Forrásfájl nem létezik (törölték/áthelyezték tallózás óta) –
        # nincs mit másolni, az eredeti értéket adjuk vissza változatlanul.
        LOGGER.warning("Borítókép forrásfájl nem található: %s", p)
        return str(p)

    # Telepített programnál a COVER_DIR (/usr/share/...) nem írható: a saját borítómappába.
    dest_dir = COVER_DIR
    try:
        COVER_DIR.mkdir(parents=True, exist_ok=True)
        if not os.access(COVER_DIR, os.W_OK):
            dest_dir = USER_COVER_DIR
    except OSError:
        dest_dir = USER_COVER_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)

    target = dest_dir / p.name
    if target.resolve() != p.resolve():
        stem, suffix = p.stem, p.suffix
        counter = 1
        while target.exists() or (dest_dir != COVER_DIR and (COVER_DIR / target.name).exists()):
            target = dest_dir / f"{stem}_{counter}{suffix}"
            counter += 1

        try:
            shutil.copy2(p, target)
            LOGGER.info("Borítókép bemásolva: %s -> %s", p, target)
        except OSError:
            LOGGER.exception("Borítókép másolása sikertelen: %s -> %s", p, target)
            return str(p)

    return target.name
