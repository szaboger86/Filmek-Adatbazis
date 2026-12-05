#!/usr/bin/env python3

"""
Súgó ablakok:
- HelpTopicsDialog: Súgó → Témakörök (bal oldalt témalista, jobb oldalt a leírás)
- DatabaseLocationsDialog: Súgó → Adatbázisok helye (forráskód / előzetes / stabil)
"""

from __future__ import annotations

from pathlib import Path

from config import APP_VERSION_DISPLAY, DB_PATH, IS_INSTALLED, ROOT
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QListWidget,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

# A telepített csomagok adatmappái (ld. config.py és packaging/deb/build_deb.sh).
STABLE_DB_PATH = Path.home() / ".local" / "share" / "FilmekAdatbazis" / "movies.db"
PREVIEW_DB_PATH = Path.home() / ".local" / "share" / "FilmekAdatbazis-Preview" / "movies.db"
SOURCE_DB_SUFFIX = Path("_appdata") / "dev" / "movies.db"


# ---------------------------------------------------------------------
# Témakörök
# ---------------------------------------------------------------------

TOPICS: list[tuple[str, str]] = [
    (
        "Áttekintés",
        """
        <h2>Áttekintés</h2>
        <p>A Filmek Adatbázis helyben, internet nélkül tartja nyilván a filmjeidet és
        sorozataidat: hol vannak tárolva, mekkorák, milyen minőségűek, megnézted-e őket.</p>
        <p>A bal oldali gombokkal három oldal között válthatsz:</p>
        <ul>
            <li><b>Kezdőoldal</b> – a legutóbb hozzáadott címek és decemberben az ünnepi ajánló.</li>
            <li><b>Adatbázis</b> – az összes film és sorozat, kártya- vagy lista nézetben.</li>
            <li><b>Tárolók</b> – a merevlemezek / meghajtók listája, amelyeken a filmek vannak.</li>
        </ul>
        <p>A menüsor: <b>Fájl</b> (Új, Beállítások, Kilépés), <b>Adatok</b> (Importálás,
        Exportálás), <b>Súgó</b>.</p>
        """,
    ),
    (
        "Kezdőoldal",
        """
        <h2>Kezdőoldal</h2>
        <ul>
            <li><b>Legutóbb hozzáadott</b> – az elmúlt 7 napban felvett címek, a legújabb elöl.
                Egy hét után a cím magától lekerül a listáról.</li>
            <li><b>Ünnepi ajánló</b> – decemberben megjelennek a <i>Karácsony</i> és
                <i>Szilveszter</i> jelöléssel ellátott címek. A Beállításokban kapcsolható.</li>
        </ul>
        <p>Egy címre kattintva megnyílik a Részletek ablak.</p>
        """,
    ),
    (
        "Adatbázis: kártyák és lista",
        """
        <h2>Adatbázis nézet</h2>
        <p>Az eszköztár gombjával válthatsz <b>Kártyanézet</b> és <b>Lista nézet</b> között;
        az app megjegyzi a választást.</p>
        <h3>Kártyanézet</h3>
        <ul>
            <li>Egy kártya egy <b>cím</b>: a többrészes film részei és a sorozat évadai
                ugyanazon a kártyán összesítve látszanak.</li>
            <li>A kártyán: műfaj, felbontás, időtartam (többrészes filmnél a részek összege),
                összméret, tároló és hogy <b>lejátszható-e TV-n</b>.</li>
            <li>Gombok: <b>Részletek</b>, <b>Új rész ehhez</b>, <b>Törlés (teljes cím)</b>.</li>
            <li>A borítókép megjelenítése a Beállításokban kapcsolható.</li>
        </ul>
        <h3>Lista nézet</h3>
        <ul>
            <li>Minden rész / évad külön sor; az oszlopfejlécre kattintva rendezhető.</li>
            <li>Dupla kattintás: Részletek. Jobb klikk vagy a <b>Szerkesztés…</b> gomb: szerkesztő.</li>
        </ul>
        """,
    ),
    (
        "Keresés és szűrők",
        """
        <h2>Keresés és szűrők</h2>
        <ul>
            <li><b>Keresés</b> – gépelés közben szűr címre, műfajra, tárolási helyre,
                felbontásra, hangsávra, feliratra és szolgáltatóra.</li>
            <li><b>Típus</b> – Mind / Filmek / Sorozatok.</li>
            <li><b>Minőség</b> – 4K, 1080p, 720p, SD (több is bejelölhető).</li>
            <li><b>Időszakos</b> – Karácsonyi, Szilveszteri.</li>
        </ul>
        <p>A szűrők és a keresés együtt érvényesülnek. Az állapotsor <i>Filmek / TV-Sorozat</i>
        számlálója mindig a teljes adatbázist mutatja, a szűrőktől függetlenül.</p>
        """,
    ),
    (
        "Új film / sorozat felvétele",
        """
        <h2>Új film vagy sorozat</h2>
        <p><b>Fájl → Új</b>: a varázsló lépésenként kéri be az adatokat (típus, cím, év, műfaj,
        időtartam, méret, tároló, felbontás, hang, felirat, borító…).</p>
        <ul>
            <li><b>Film:</b> ha többrészes, add meg a részek számát – minden rész külön sort kap.</li>
            <li><b>Sorozat:</b> add meg az évadok számát – minden évad külön sort kap, a méretet
                és a tárolót utána a szerkesztőben évadonként töltheted ki.</li>
            <li>Meglévő címhez újabb részt a kártya <b>Új rész ehhez</b> gombjával vehetsz fel.</li>
        </ul>
        """,
    ),
    (
        "Szerkesztés",
        """
        <h2>Szerkesztés</h2>
        <p>A szerkesztő a Részletek ablak <b>Szerkesztés…</b> gombjával vagy a lista nézetből nyílik.</p>
        <h3>Többrészes film és sorozat</h3>
        <ul>
            <li>Felül az <b>általános adatok</b> vannak (cím, év, műfaj, felbontás, szereplők…) –
                ezek a cím <b>összes</b> részére / évadára érvényesek.</li>
            <li>Alul a <b>Részek / Évadok táblázat</b>: soronként a rész-specifikus adatok
                (cím, időtartam, méret, tárolás, hang, felirat).</li>
            <li><b>Tárolás beállítása</b>: egyszerre több sorra is megadható tartománnyal,
                pl. <code>1-5</code> vagy <code>1-3, 6</code>.</li>
        </ul>
        <h3>Időtartam</h3>
        <ul>
            <li>Elég <b>percben</b> beírni, pl. <code>105</code> – az app átváltja:
                <code>1 óra 45 perc (105 perc)</code>.</li>
            <li>Többrészes filmnél részenként adható meg; a kártya és az adatlap az összeget is
                kiírja.</li>
            <li>Sorozatnál nincs időtartam, ott évadonként a méret és a tároló számít.</li>
        </ul>
        <h3>Egyéb mezők</h3>
        <ul>
            <li><b>Szinkronhangok (főszereplők)</b>: szereplő – színész – magyar hang táblázat.</li>
            <li><b>Már megnézve</b>, <b>Értékelés (0–10)</b>, <b>Megjegyzés</b>, <b>IMDB</b>.</li>
            <li><b>Időszakos</b>: Karácsony / Szilveszter jelölés (szűrőhöz és ünnepi ajánlóhoz).</li>
            <li><b>Borítókép</b>: tallózással választható, az app a saját mappájába másolja.</li>
        </ul>
        """,
    ),
    (
        "Részletek ablak",
        """
        <h2>Részletek ablak</h2>
        <p>A fejléc (borító, cím, év) rögzített, alatta fülek:</p>
        <ul>
            <li><b>Áttekintés</b> – műfaj, időtartam, összméret, és többrészes címnél a
                <b>részek / évadok táblázata</b> (filmnél időtartam, méret, tároló, TV;
                sorozatnál részek száma, méret, tároló, TV).</li>
            <li><b>Videó</b>, <b>Hang / felirat</b> – technikai adatok.</li>
            <li><b>Szinkronhangok</b> – a főszereplők magyar hangjai.</li>
            <li><b>Megjegyzés</b> – szabad szöveg; a <b>Mentés</b> gombbal menthető.</li>
        </ul>
        <p>A <b>Szerkesztés…</b> gomb a szerkesztőt nyitja meg; mentés után az adatlap frissül.</p>
        """,
    ),
    (
        "Tárolók és TV-s lejátszhatóság",
        """
        <h2>Tárolók</h2>
        <ul>
            <li>A <b>Tárolók</b> oldalon az <b>Új felvétele</b> gomb varázslója kéri be a tároló
                nevét és fájlrendszerét (pl. NTFS, exFAT).</li>
            <li>A <b>Beállítások → TV által ismert fájlrendszerek</b> alatt adható meg, mit tud
                olvasni a TV. Ebből számolja az app a <b>Lejátszható TV-n</b> jelzést.</li>
            <li>A jelzés akkor működik, ha a filmnél megadott <i>Tárolás</i> megegyezik egy
                felvett tároló nevével (kis-/nagybetű, szóköz és a kezdő <code>/</code> nem számít).</li>
        </ul>
        <p>A tárolók listája az adatbázis része, ezért a forráskódból futtatott és a telepített
        példányokban külön-külön kell felvenni (ld. <i>Súgó → Adatbázisok helye</i>).</p>
        """,
    ),
    (
        "Importálás, exportálás, mentés",
        """
        <h2>Importálás és exportálás</h2>
        <ul>
            <li><b>Adatok → Exportálás…</b> – a teljes adatbázist egy SQLite fájlba menti a
                megadott helyre. Ez a legegyszerűbb biztonsági mentés.</li>
            <li><b>Adatok → Importálás…</b> – egy korábban exportált adatbázis-fájl betöltése.</li>
        </ul>
        <p>Az adatbázis egyetlen fájl (<code>movies.db</code>); a helyét a
        <i>Súgó → Adatbázisok helye</i> mutatja.</p>
        """,
    ),
    (
        "Szinkronizálás két gép között (GitHub)",
        """
        <h2>Szinkronizálás két gép között</h2>
        <p>Két gépen ugyanazokat a filmeket láthatod: a program egy <b>saját, privát
        GitHub-tárolón</b> keresztül tartja egyformán az adatokat (a borítókkal együtt).</p>
        <h3>Beállítás (gépenként egyszer)</h3>
        <ol>
            <li>Kell egy <b>SSH-kulcs</b>, ami hozzá van adva a GitHub-fiókodhoz.</li>
            <li>Egy <b>privát</b>, üres tároló a GitHubon (README nélkül), pl.
                <i>filmekadatbazis-adat</i>. A <i>Tároló létrehozása a GitHubon…</i> gomb
                megnyitja a létrehozó oldalt.</li>
            <li><b>Adatok → Szinkronizálás (GitHub)…</b>: a cím (pl.
                <code>git@github.com:felhasznalo/filmekadatbazis-adat.git</code>),
                <i>Kapcsolat ellenőrzése</i>, majd <i>Bekötés</i>.</li>
        </ol>
        <h3>Működés</h3>
        <ul>
            <li>Indításkor, módosítás után fél perccel, 5 percenként és kilépéskor
                magától szinkronizál (kikapcsolható: ekkor a <i>Szinkronizálás most</i>
                gombbal megy).</li>
            <li>Az állapotsor bal oldalán látszik az állapot; kattintásra nyílik az ablak.</li>
            <li>Ha mindkét gépen dolgoztál, a program <b>filmenként</b> összefésüli a
                változásokat: az új filmek és a különböző mezők módosításai mindkét gépről
                megmaradnak.</li>
            <li>Ha ugyanannak a filmnek ugyanazt a mezőjét írtad át mindkét gépen
                (<b>ütközés</b>), megkérdezi, melyik változat maradjon. <i>Később döntök</i>
                esetén semmi nem változik.</li>
            <li>A másik gépről jött adat beírása előtt mindig <b>biztonsági mentés</b>
                készül (az utolsó 10 marad; a szinkron ablakból megnyitható a mappájuk).</li>
            <li>A stabil, az előzetes és a forrásból futtatott változat <b>külön ágon</b>
                szinkronizál, így a próbák nem keverednek a valódi adatokkal.</li>
        </ul>
        <h3>Ürítés („Mindent töröl”) bekötött szinkronnál</h3>
        <ul>
            <li><b>Csak a helyi adatok</b> – ezen a gépen ürít, és leválasztja a szinkront;
                a GitHub és a többi gép érintetlen. Újrabekötéskor a filmek visszajönnek.</li>
            <li><b>Csak a GitHubon lévő adatok</b> – a GitHubról törli az adatokat (a korábbi
                állapotaikkal együtt), ez a gép leválik, a helyi filmek maradnak. A többi gépet
                is le kell választani, különben visszatöltik az adataikat.</li>
            <li><b>Mindenhol</b> – ürít, és a szinkron a GitHubra és a többi gépre is átviszi
                (azok rákérdeznek, előtte biztonsági mentés készül).</li>
        </ul>
        <p>A stabil változatban a GitHubot érintő törléshez a <b>TÖRLÉS</b> szót is be kell
        gépelni.</p>
        <p>A beállítások (téma, nézet, stb.) nem utaznak – ezek gépenként külön vannak.</p>
        """,
    ),
    (
        "Beállítások",
        """
        <h2>Beállítások</h2>
        <p><b>Fájl → Beállítások…</b></p>
        <ul>
            <li><b>Megjelenés</b> – alapértelmezett nézet mód, téma (klasszikus / modern),
                kártyanézet (borító a kártyán, kiemelés rámutatáskor).</li>
            <li><b>Kezdőoldal</b> – ünnepi ajánló.</li>
            <li><b>Tárolók</b> – a TV által ismert fájlrendszerek.</li>
            <li><b>Naplózás</b> – konzol / fájl naplózás, naplófájl helye.</li>
        </ul>
        <p>A napló a <b>Súgó → Log megnyitása</b> menüpontból is megnézhető.</p>
        """,
    ),
]


class HelpTopicsDialog(QDialog):
    """Súgó → Témakörök: bal oldalt témalista, jobb oldalt a kiválasztott téma."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Súgó – Témakörök")
        self.resize(900, 600)

        root = QVBoxLayout(self)
        body = QHBoxLayout()
        root.addLayout(body, 1)

        self.topic_list = QListWidget(self)
        self.topic_list.setFixedWidth(240)
        self.topic_list.addItems([title for title, _html in TOPICS])
        body.addWidget(self.topic_list)

        self.browser = QTextBrowser(self)
        self.browser.setOpenExternalLinks(True)
        body.addWidget(self.browser, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close, self)
        buttons.button(QDialogButtonBox.Close).setText("Bezárás")
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

        self.topic_list.currentRowChanged.connect(self._show_topic)
        self.topic_list.setCurrentRow(0)

    def _show_topic(self, row: int) -> None:
        if 0 <= row < len(TOPICS):
            self.browser.setHtml(TOPICS[row][1])


# ---------------------------------------------------------------------
# Adatbázisok helye
# ---------------------------------------------------------------------


def _source_db_path() -> Path | None:
    """A forráskódos futtatás adatbázisa – csak forráskódból futva ismert pontosan."""
    return None if IS_INSTALLED else ROOT / SOURCE_DB_SUFFIX


def database_locations_html() -> str:
    current = Path(DB_PATH)
    source = _source_db_path()

    def row(label: str, path: Path | None, fallback: str = "") -> str:
        if path is None:
            return (
                f"<tr><td><b>{label}</b></td><td><code>{fallback}</code></td>"
                "<td>innen nem állapítható meg</td></tr>"
            )
        state = "megvan" if path.exists() else "nincs ilyen fájl"
        mark = " &nbsp;◀ <b>most ezt használod</b>" if path == current else ""
        return f"<tr><td><b>{label}</b></td><td><code>{path}</code>{mark}</td><td>{state}</td></tr>"

    return f"""
    <h2>Adatbázisok helye</h2>
    <p>Az app attól függően használ más-más adatbázist, hogy honnan fut. A három példány
    <b>egymástól független</b>: amit az egyikben felveszel vagy módosítasz (filmek, tárolók,
    megnézve jelölés…), az a másik kettőben nem jelenik meg.</p>
    <table border="0" cellspacing="0" cellpadding="6">
        <tr><th align="left">Futtatás</th><th align="left">Adatbázis fájl</th>
            <th align="left">Állapot</th></tr>
        {row("Forráskódból (dev)", source, "&lt;projektmappa&gt;/" + str(SOURCE_DB_SUFFIX))}
        {row("Telepített előzetes (preview)", PREVIEW_DB_PATH)}
        {row("Telepített stabil (main)", STABLE_DB_PATH)}
    </table>
    <p>Jelenlegi verzió: <b>{APP_VERSION_DISPLAY}</b><br>
    Most használt adatbázis: <code>{current}</code></p>
    <p>Adatok átvitele egyik példányból a másikba: <b>Adatok → Exportálás…</b> az egyikben,
    majd <b>Adatok → Importálás…</b> a másikban.</p>
    """


class DatabaseLocationsDialog(QDialog):
    """Súgó → Adatbázisok helye."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Súgó – Adatbázisok helye")
        self.resize(820, 420)

        root = QVBoxLayout(self)
        browser = QTextBrowser(self)
        browser.setHtml(database_locations_html())
        browser.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        root.addWidget(browser, 1)

        row = QHBoxLayout()
        btn_open = QPushButton("Jelenlegi adatbázis mappájának megnyitása", self)
        btn_open.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(DB_PATH).parent)))
        )
        row.addWidget(btn_open)
        row.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, self)
        buttons.button(QDialogButtonBox.Close).setText("Bezárás")
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        root.addLayout(row)
