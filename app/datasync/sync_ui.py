"""Az adatszinkron felülete: vezérlő (időzítés, háttérszál), állapotjelző, szinkron- és
ütközés-ablak.

Működés röviden:
- Indításkor és utána 5 percenként szinkronizál (letölt, és ha kell, feltölt).
- Módosítás után 30 másodperc nyugalom múlva feltölt.
- Kilépéskor, ha van fel nem töltött változás, gyorsan feltölti (összefésülés nélkül).
- Ha a másik gépről jött valami, filmenként összefésül; ütközésnél megkérdezi, melyik
  változat maradjon. Az adatbázisba írás előtt mindig biztonsági másolat készül.
"""

from __future__ import annotations

import json
import shutil
import socket
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

import shiboken6
from config import (
    APP_DATA_DIR,
    APP_NAME,
    APP_ORG,
    LOGGER,
    SYNC_BRANCH,
    SYNC_DIR,
    USER_COVER_DIR,
    resolve_cover_path,
)
from PySide6.QtCore import QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import engine, snapshot

# A QSettings közös a stabil és a forrásból futtatott változatnál: a kulcsok ezért águnként
# külön vannak, hogy egy dev-próba ne állítsa át a valódi szinkront.
_PREFIX = f"sync/{SYNC_BRANCH}"
URL_KEY = f"{_PREFIX}/url"
AUTO_KEY = f"{_PREFIX}/auto"
EVENTS_KEY = f"{_PREFIX}/events"
LAST_OK_KEY = f"{_PREFIX}/last_ok"
LAST_DOWN_KEY = f"{_PREFIX}/last_download"

LOCAL_POLL_MS = 2000  # a helyi változások figyelése
IDLE_UPLOAD_MS = 30_000  # ennyi nyugalom után tölt fel
PERIODIC_MS = 5 * 60_000  # időzített szinkron (a másik gép változásai)
RETRY_MS = 4000  # ha épp nem lehet beírni (pl. nyitott szerkesztőablak)
EVENT_LIMIT = 80
BACKUP_KEEP = 10
BACKUP_DIR = APP_DATA_DIR / "sync_mentesek"

STAMP = "%Y-%m-%d %H:%M"
COLORS = {
    "online": "#2e9d4f",
    "offline": "#888888",
    "error": "#d9534f",
    "busy": "#3a7bd5",
    "unset": "#888888",
}

FIELD_LABELS = {
    "title": "cím",
    "year": "év",
    "end_year": "záró év",
    "part": "rész/évad",
    "type": "típus",
    "genre": "műfaj",
    "genre_general": "műfaj",
    "genre_official": "hivatalos műfaj",
    "duration": "időtartam",
    "size": "méret",
    "storage_location": "tároló",
    "format": "formátum",
    "format_type": "formátum típusa",
    "director": "rendező",
    "audio_tracks": "hangsávok",
    "subtitle_tracks": "feliratok",
    "notes": "megjegyzés",
    "cover_path": "borító",
    "watched": "megnézve",
    "rating": "értékelés",
    "actors": "szereplők",
    "dub_voices": "szinkronhangok",
    "imdb": "IMDb",
    "orig_title": "eredeti cím",
    "storage_breakdown": "tárolási bontás",
    "total_size_gb": "összméret",
    "episodes_count": "epizódok száma",
    "parts_count": "részek száma",
    "is_completed": "befejezett",
    "seasonal_type": "időszakos",
    "provider": "szolgáltató",
    "name": "név",
    "filesystem": "fájlrendszer",
    "tv_playable": "TV-n lejátszható",
}


def _settings() -> QSettings:
    return QSettings(APP_ORG, APP_NAME)


def _resolve(ref: str) -> Path | None:
    return resolve_cover_path(ref)


class _Runner(QObject):
    """Egy függvény futtatása háttérszálon; a finished(eredmény) a fő szálon érkezik."""

    finished = Signal(object)

    def start(self, fn, *args) -> None:
        def work():
            try:
                result = fn(*args)
            except Exception as exc:  # noqa: BLE001 – a felület ne omoljon össze
                LOGGER.exception("Szinkron: váratlan hiba")
                result = engine.Prepared(False, str(exc))
            self.finished.emit(result)

        threading.Thread(target=work, daemon=True).start()


class SyncController(QObject):
    """A főablak adatszinkronja. A főablaktól: dbm (DatabaseManager), statusBar(),
    on_sync_data_changed() – az oldalak újratöltése, ha a másik gépről jött adat."""

    state_changed = Signal()

    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.host = socket.gethostname()
        self.repo: Path = SYNC_DIR
        self.branch = SYNC_BRANCH
        self.state = "unset"
        self.message = ""
        self._runner: _Runner | None = None
        self._quit_done = False
        self._manual = False
        self._conflict_postponed = False  # „Később döntök” után az automatikus kör nem kérdez újra

        s = _settings()
        try:
            self.events: list[list[str]] = json.loads(s.value(EVENTS_KEY, "[]") or "[]")
        except ValueError:
            self.events = []
        self.last_ok: str = s.value(LAST_OK_KEY, "") or ""
        try:
            self.last_download: list = json.loads(s.value(LAST_DOWN_KEY, "[]") or "[]")
        except ValueError:
            self.last_download = []

        # A helyi változások figyelése: a DatabaseManager kapcsolatának total_changes
        # számlálója minden beíráskor nő (új film, szerkesztés, törlés, tároló).
        self._synced_conn = None
        self._synced_changes = -1
        self._mark_synced()
        self._last_seen = (id(self._synced_conn), self._synced_changes)
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(IDLE_UPLOAD_MS)
        self._idle.timeout.connect(lambda: self.start_sync(manual=False))
        self._poll = QTimer(self)
        self._poll.setInterval(LOCAL_POLL_MS)
        self._poll.timeout.connect(self._poll_local)
        self._periodic = QTimer(self)
        self._periodic.setInterval(PERIODIC_MS)
        self._periodic.timeout.connect(lambda: self.start_sync(manual=False))

        self.indicator = QToolButton()
        self.indicator.setAutoRaise(True)
        self.indicator.setCursor(Qt.CursorShape.PointingHandCursor)
        self.indicator.clicked.connect(self.show_dialog)

        self.state = "online" if self.configured() else "unset"
        self._refresh_indicator()
        self._poll.start()
        if self.configured():
            self._periodic.start()
            if self.auto_enabled():
                QTimer.singleShot(1500, lambda: self.start_sync(manual=False))

    # ------------------------------------------------------------ állapot

    def configured(self) -> bool:
        return bool(_settings().value(URL_KEY, "")) and engine.is_initialized(self.repo)

    def auto_enabled(self) -> bool:
        return _settings().value(AUTO_KEY, True, bool)

    def set_auto(self, on: bool) -> None:
        _settings().setValue(AUTO_KEY, bool(on))
        self._refresh_indicator()

    @property
    def busy(self) -> bool:
        return self._runner is not None

    def current_url(self) -> str:
        return str(_settings().value(URL_KEY, "") or "")

    def _changes(self) -> int:
        conn = getattr(self.window.dbm, "conn", None)
        return conn.total_changes if conn is not None else 0

    def _mark_synced(self) -> None:
        self._synced_conn = getattr(self.window.dbm, "conn", None)
        self._synced_changes = self._changes()

    def has_local_changes(self) -> bool:
        conn = getattr(self.window.dbm, "conn", None)
        return conn is not self._synced_conn or self._changes() != self._synced_changes

    def _log(self, kind: str, text: str) -> None:
        stamp = datetime.now().strftime(STAMP)
        self.events.insert(0, [stamp, kind, text])
        del self.events[EVENT_LIMIT:]
        _settings().setValue(EVENTS_KEY, json.dumps(self.events, ensure_ascii=False))
        log = LOGGER.warning if kind == "error" else LOGGER.info
        log("Szinkron: %s", text)

    def _set_state(self, state: str, message: str = "") -> None:
        self.state, self.message = state, message
        self._refresh_indicator()
        self.state_changed.emit()

    def _refresh_indicator(self) -> None:
        pending = self.has_local_changes()
        texts = {
            "online": "Szinkron: kész" + (" · van fel nem töltött változás" if pending else ""),
            "offline": "Szinkron: nincs kapcsolat",
            "error": "Szinkron-hiba",
            "busy": "Szinkronizálás…",
            "unset": "Szinkron: nincs beállítva",
        }
        dot = {"online": "●", "offline": "○", "error": "⚠", "busy": "⟳", "unset": "○"}[self.state]
        if self.state == "online" and not self.auto_enabled():
            texts["online"] = "Szinkron: kézi" + (
                " · van fel nem töltött változás" if pending else ""
            )
        self.indicator.setText(f"{dot} {texts[self.state]}")
        self.indicator.setStyleSheet(f"color: {COLORS[self.state]}; padding: 0 6px;")
        tip = ["Kattints a részletekért és a beállításért."]
        if self.last_ok:
            tip.insert(0, f"Utolsó sikeres szinkron: {self.last_ok}")
        if self.message and self.state in ("error", "offline"):
            tip.insert(0, self.message.splitlines()[0])
        self.indicator.setToolTip("\n".join(tip))

    def _poll_local(self) -> None:
        conn = getattr(self.window.dbm, "conn", None)
        changes = (id(conn), self._changes())
        if changes != self._last_seen:
            self._last_seen = changes
            self._refresh_indicator()
            if self.configured() and self.auto_enabled():
                self._idle.start()  # újraindul: a nyugalmi idő a legutolsó módosítástól számít

    # ------------------------------------------------------------ beállítás

    def apply_url(self, url: str) -> tuple[bool, str]:
        url = url.strip()
        if not url:
            return False, "Add meg a tároló címét."
        ok, err = engine.setup(self.repo, url, self.branch)
        if not ok:
            return False, err
        _settings().setValue(URL_KEY, url)
        self._log("info", f"Bekötve: {url} (ág: {self.branch})")
        self._periodic.start()
        self._set_state("online")
        return True, ""

    def disconnect_sync(self) -> tuple[bool, str]:
        """Szinkron leválasztása ezen a gépen: a szinkronmappa és a beállítások törlése.
        Az adatbázis (a filmek), a biztonsági mentések és a GitHubon lévő adatok maradnak."""
        if self.busy:
            return False, "Épp szinkronizál – várd meg, amíg befejezi."
        repo = self.repo.resolve()
        # Biztonsági őr: csak az adatmappán belüli, „sync” nevű mappát töröljük
        if repo.name != "sync" or repo.parent != APP_DATA_DIR.resolve():
            return False, f"Váratlan szinkronmappa, nem törlöm: {repo}"
        self._idle.stop()
        self._periodic.stop()
        try:
            if repo.exists():
                shutil.rmtree(repo)
        except OSError as exc:
            return False, f"A szinkronmappa nem törölhető: {exc}"
        _settings().remove(_PREFIX)
        self.events, self.last_ok, self.last_download = [], "", []
        self._conflict_postponed = False
        LOGGER.info("Szinkron: leválasztva (%s)", repo)
        self._set_state("unset")
        return True, ""

    def delete_remote_data(self) -> tuple[bool, str]:
        """A GitHubon lévő adatok (ennek az ágnak) törlése, majd leválasztás ezen a gépen –
        különben a következő szinkron a helyi adatokat visszatöltené."""
        if self.busy:
            return False, "Épp szinkronizál – várd meg, amíg befejezi."
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok, err = engine.wipe_remote(self.repo, self.branch)
        finally:
            QApplication.restoreOverrideCursor()
        if not ok:
            self._log("error", "A GitHubon lévő adatok törlése nem sikerült: " + err)
            return False, err
        LOGGER.info("Szinkron: a GitHubon lévő adatok törölve (%s ág)", self.branch)
        return self.disconnect_sync()

    def backup_now(self) -> Path | None:
        """Biztonsági mentés (pl. ürítés előtt); hiba esetén None."""
        try:
            return self._backup_db()
        except (sqlite3.Error, OSError):
            LOGGER.exception("Szinkron: biztonsági mentés nem sikerült")
            return None

    # ------------------------------------------------------------ szinkron

    def start_sync(self, manual: bool) -> None:
        if not self.configured() or self.busy:
            return
        if not manual and not self.auto_enabled():
            return
        if QApplication.activeModalWidget() is not None and not manual:
            # Nyitott szerkesztő / varázsló alatt nem nyúlunk az adatbázishoz: később
            QTimer.singleShot(RETRY_MS, lambda: self.start_sync(manual=False))
            return
        self._idle.stop()
        self._manual = manual
        try:
            local = snapshot.export_db(self.window.dbm.conn)
        except sqlite3.Error as exc:
            self._fail(f"Az adatbázis nem olvasható: {exc}")
            return
        self._export_conn = self.window.dbm.conn
        self._export_changes = self._changes()
        self._run(engine.prepare, self._prepared, self.repo, self.branch, local, _resolve)

    def _run(self, fn, done, *args) -> None:
        self._runner = _Runner()
        self._runner.finished.connect(lambda result: self._finished(done, result))
        self._set_state("busy")
        self._runner.start(fn, *args)

    def _finished(self, done, result) -> None:
        self._runner = None
        done(result)

    def _fail(self, message: str) -> None:
        offline = engine.is_network_error(message)
        self._set_state("offline" if offline else "error", message)
        if not offline or self._manual:
            self._log("error", message)
        if self._manual and not offline:
            QMessageBox.warning(self.window, "Szinkron", message)

    def _ok(self) -> None:
        self.last_ok = datetime.now().strftime(STAMP)
        _settings().setValue(LAST_OK_KEY, self.last_ok)
        self._set_state("online")

    def _prepared(self, result: engine.Prepared) -> None:
        if not result.ok:
            self._fail(result.message)
            return
        if not result.needs_apply:
            if self._export_conn is self.window.dbm.conn:
                self._synced_conn, self._synced_changes = self._export_conn, self._export_changes
            if result.uploaded:
                self._log("ok", "Feltöltve a GitHubra.")
            elif self._manual:
                self._log("info", "Nincs új adat egyik gépen sem.")
            self._ok()
            return
        self._apply_and_finish(result)

    def _apply_and_finish(self, result: engine.Prepared) -> None:
        merge = result.merge
        assert merge is not None
        choice = None
        if merge.conflicts and self._conflict_postponed and not self._manual:
            self._set_state(
                "error",
                "Ütközés: dönteni kell, melyik változat maradjon. "
                "Kattints ide, majd „Szinkronizálás most”.",
            )
            return
        if merge.conflicts:
            choice = ConflictDialog.ask(
                self.window, merge.conflicts, result.remote_host, result.remote_when
            )
            if choice is None:
                self._log("info", f"Ütközés ({len(merge.conflicts)} tétel) – később döntök.")
                self._conflict_postponed = True
                self._set_state(
                    "error",
                    "Ütközés: dönteni kell, melyik változat maradjon. "
                    "Kattints ide, majd „Szinkronizálás most”.",
                )
                return
            merge = snapshot.merge(result.base, result.local, result.remote, prefer=choice)

        # Közben változott-e az adatbázis (vagy nyílt-e szerkesztőablak)? Akkor elölről.
        if (
            self.window.dbm.conn is not self._export_conn
            or self._changes() != self._export_changes
            or QApplication.activeModalWidget() is not None
        ):
            self._set_state("online")
            QTimer.singleShot(RETRY_MS, lambda: self.start_sync(manual=self._manual))
            return

        before = snapshot.movie_count(result.local)
        after = snapshot.movie_count(merge.data)
        if before >= 10 and after < before // 2:
            answer = QMessageBox.warning(
                self.window,
                "Szinkron – sok törlés",
                f"A szinkron után {before} helyett csak {after} tétel maradna.\n\n"
                "Biztosan ez a cél? (Előtte biztonsági másolat készül.)",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._log("info", "Szinkron megszakítva (túl sok törlés lett volna).")
                self._set_state("error", "Megszakítva: túl sok tétel tűnt volna el.")
                return

        try:
            backup = self._backup_db()
            snapshot.apply_to_db(self.window.dbm.conn, merge.data)
        except (sqlite3.Error, OSError, snapshot.SnapshotError) as exc:
            self._fail(f"Az adatok beírása nem sikerült – a helyi adatbázis változatlan.\n\n{exc}")
            return
        self._mark_synced()
        self._last_seen = (id(self._synced_conn), self._synced_changes)
        self._conflict_postponed = False

        lines = []
        if not merge.changed_from_remote and not result.first_download:
            lines.append("tartalmi változás nem volt")
        if result.first_download and not merge.changed_from_remote:
            lines.append("első bekötés – a két gép adatai egyeztek")
        elif merge.changed_from_remote:
            lines.append(f"{merge.changed_from_remote} tétel jött vagy változott a másik gépről")
        lines += [f"új azonosítót kapott: {name}" for name in merge.renumbered]
        if merge.conflicts:
            side = "az itteni" if choice == "local" else "a másik gépé"
            lines.append(f"{len(merge.conflicts)} ütköző tételnél {side} változat maradt")
        source = result.remote_host or "másik gép"
        self.last_download = [datetime.now().strftime(STAMP), source, lines]
        _settings().setValue(LAST_DOWN_KEY, json.dumps(self.last_download, ensure_ascii=False))
        self._log("ok", f"Letöltve ({source}): " + "; ".join(lines) + f" · mentés: {backup.name}")
        note = "\n".join(f"- {line}" for line in lines)
        self.window.on_sync_data_changed()
        self._run(
            engine.finish,
            self._finished_upload,
            self.repo,
            self.branch,
            merge.data,
            result.remote_sha,
            USER_COVER_DIR,
            _resolve,
            note,
        )

    def _finished_upload(self, result) -> None:
        if not result.ok:
            self._fail(result.message)
            return
        if getattr(result, "covers_installed", 0):
            self._log("info", f"{result.covers_installed} borító jött a másik gépről.")
            self.window.on_sync_data_changed()
        if result.uploaded:
            self._log("ok", "Az összefésült állapot feltöltve.")
        self._ok()

    def _backup_db(self) -> Path:
        """Biztonsági másolat az adatbázisról a beírás előtt (az utolsó BACKUP_KEEP marad)."""
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        target = BACKUP_DIR / f"movies-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
        dest = sqlite3.connect(target)
        try:
            self.window.dbm.conn.backup(dest)
        finally:
            dest.close()
        olds = sorted(BACKUP_DIR.glob("movies-*.db"))
        for old in olds[:-BACKUP_KEEP]:
            try:
                old.unlink()
            except OSError:
                pass
        return target

    def sync_on_quit(self) -> None:
        """Kilépéskor: ha van fel nem töltött változás, gyors feltöltés (összefésülés nélkül).
        Ha nem sikerül, a változás helyben megmarad, és a következő indításkor felmegy."""
        if self._quit_done or not self.configured() or not self.auto_enabled() or self.busy:
            return
        self._quit_done = True
        self._poll.stop()
        self._idle.stop()
        self._periodic.stop()
        if not self.has_local_changes() and not engine.unpushed_count(self.repo, self.branch):
            return
        self.window.statusBar().showMessage("Feltöltés a GitHubra kilépés előtt…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        try:
            local = snapshot.export_db(self.window.dbm.conn)
            result = engine.upload_only(self.repo, self.branch, local, _resolve)
        except Exception as exc:  # noqa: BLE001
            result = engine.Prepared(False, str(exc))
        finally:
            QApplication.restoreOverrideCursor()
        if result.ok:
            if result.uploaded:
                self._log("ok", "Kilépés előtt feltöltve.")
            return
        self._log("error", "Kilépéskor nem sikerült feltölteni: " + result.message.splitlines()[0])
        QMessageBox.warning(
            self.window,
            "Szinkron",
            "A változások nem kerültek fel a GitHubra.\n\n"
            "Ezen a gépen megmaradnak, és a következő indításkor felmennek – addig a másik "
            "gép nem látja őket.\n\n" + result.message.splitlines()[0],
        )

    # ------------------------------------------------------------ ablak

    def show_dialog(self) -> None:
        SyncDialog(self, self.window).exec()


# ====================================================================== ablakok


def _value_text(value) -> str:
    if value is None or value == "":
        return "–"
    text = str(value).replace("\n", " ")
    return text if len(text) <= 60 else text[:57] + "…"


class ConflictDialog(QDialog):
    """Ütközés: ugyanazt a filmet mindkét gépen másképp módosították."""

    def __init__(
        self,
        parent: QWidget,
        conflicts: list[snapshot.Conflict],
        remote_host: str,
        remote_when: str,
    ) -> None:
        super().__init__(parent)
        self.choice: str | None = None
        self.setWindowTitle("Szinkron – ütközés")
        self.resize(760, 480)
        layout = QVBoxLayout(self)
        other = remote_host or "a másik gép"
        when = f" ({remote_when})" if remote_when else ""
        intro = QLabel(
            f"<b>{len(conflicts)} tételt</b> ezen a gépen és a(z) <b>{other}</b>{when} gépen is "
            "módosítottál, ugyanazon a ponton. Válaszd ki, melyik változat maradjon.<br>"
            "Minden más változás (új filmek, más mezők módosítása) mindkét gépről megmarad."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        tree = QTreeWidget()
        tree.setColumnCount(3)
        tree.setHeaderLabels(
            ["Tétel / mező", f"Ezen a gépen ({socket.gethostname()})", f"A másik gépen ({other})"]
        )
        for c in conflicts:
            item = QTreeWidgetItem([c.label, "", ""])
            if c.deleted_side == "local":
                item.setText(1, "törölve")
                item.setText(2, "módosítva")
            elif c.deleted_side == "remote":
                item.setText(1, "módosítva")
                item.setText(2, "törölve")
            else:
                for f in c.fields:
                    QTreeWidgetItem(
                        item,
                        [
                            FIELD_LABELS.get(f, f),
                            _value_text((c.local or {}).get(f)),
                            _value_text((c.remote or {}).get(f)),
                        ],
                    )
            tree.addTopLevelItem(item)
            item.setExpanded(True)
        tree.resizeColumnToContents(0)
        tree.setColumnWidth(1, 240)
        layout.addWidget(tree, 1)

        note = QLabel(
            "A nem választott változat sem vész el: a GitHubos adat-tároló "
            "történetében és a helyi biztonsági mentésben megmarad."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        layout.addWidget(note)

        buttons = QHBoxLayout()
        keep_local = QPushButton("Az itteni marad")
        keep_remote = QPushButton("A másik gépé marad")
        later = QPushButton("Később döntök")
        keep_local.setAutoDefault(False)
        keep_remote.setAutoDefault(False)
        later.setDefault(True)  # egy véletlen Enter ne döntsön
        keep_local.clicked.connect(lambda: self._pick("local"))
        keep_remote.clicked.connect(lambda: self._pick("remote"))
        later.clicked.connect(self.reject)
        buttons.addWidget(keep_local)
        buttons.addWidget(keep_remote)
        buttons.addStretch(1)
        buttons.addWidget(later)
        layout.addLayout(buttons)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()

    @classmethod
    def ask(cls, parent, conflicts, remote_host: str, remote_when: str) -> str | None:
        dlg = cls(parent, conflicts, remote_host, remote_when)
        dlg.exec()
        return dlg.choice


class SyncPanel(QWidget):
    """A szinkron beállítása és állapota – a szinkron-ablakban és a Beállítások
    „Szinkronizálás” lapján is ez jelenik meg. A gombjai azonnal hatnak."""

    def __init__(self, controller: SyncController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.c = controller
        self._editing = False  # bekötött állapotban a cím szerkesztése („Cím módosítása”)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # --- Sáv: bekötve / nincs bekötve – elsőre látszódjon
        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.banner)

        # --- Beállítás (lépésenként egymás alatt: a hosszabb magyarázat így nem vágódik le)
        setup_box = QGroupBox("GitHub-tároló")
        box = QVBoxLayout(setup_box)

        def step_row(label: QLabel, *widgets) -> QHBoxLayout:
            row = QHBoxLayout()
            label.setMinimumWidth(130)
            row.addWidget(label)
            for w in widgets:
                row.addWidget(w)
            return row

        def hint(text: str) -> QLabel:
            lbl = QLabel(text)
            lbl.setWordWrap(True)
            lbl.setContentsMargins(136, 0, 0, 6)
            lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            return lbl

        self.step1_label = QLabel("<b>1.</b> Privát tároló")
        self.step1_button = QPushButton("Tároló létrehozása a GitHubon…")
        self.step1_button.clicked.connect(
            lambda: QDesktopServices.openUrl(
                QUrl("https://github.com/new?name=filmekadatbazis-adat&visibility=private")
            )
        )
        row1 = step_row(self.step1_label, self.step1_button)
        row1.addStretch(1)
        box.addLayout(row1)
        self.step1_hint = hint("Privát legyen, README nélkül (pl. <i>filmekadatbazis-adat</i>).")
        box.addWidget(self.step1_hint)

        self.step2_label = QLabel("<b>2.</b> SSH-kulcs")
        self.step2_button = QPushButton("SSH-kulcsok a GitHubon…")
        self.step2_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/settings/keys"))
        )
        row2 = step_row(self.step2_label, self.step2_button)
        row2.addStretch(1)
        box.addLayout(row2)
        self.step2_hint = hint(
            "Ha ezen a gépen egy másik program (pl. a Szoftver-Tervező) már SSH-val "
            "szinkronizál a GitHubra, ez kész – kihagyható. A kulcs a géphez tartozik, "
            "nem a programhoz."
        )
        box.addWidget(self.step2_hint)

        self.step3_label = QLabel()
        self.url_edit = QLineEdit(controller.current_url())
        self.url_edit.setMinimumWidth(360)
        self.url_edit.setPlaceholderText("git@github.com:felhasznalo/filmekadatbazis-adat.git")
        box.addLayout(step_row(self.step3_label, self.url_edit))

        url_buttons = QHBoxLayout()
        url_buttons.addSpacing(136)
        self.check_button = QPushButton("Kapcsolat ellenőrzése")
        self.check_button.clicked.connect(self._check)
        self.save_button = QPushButton("Bekötés")
        self.save_button.clicked.connect(self._save)
        self.edit_button = QPushButton("Cím módosítása")
        self.edit_button.clicked.connect(self._start_edit)
        self.cancel_button = QPushButton("Mégse")
        self.cancel_button.clicked.connect(self._cancel_edit)
        self.disconnect_button = QPushButton("Szinkron leválasztása…")
        self.disconnect_button.clicked.connect(self._disconnect)
        for b in (self.check_button, self.save_button, self.edit_button, self.cancel_button):
            url_buttons.addWidget(b)
        url_buttons.addStretch(1)
        url_buttons.addWidget(self.disconnect_button)
        box.addLayout(url_buttons)

        self.check_label = hint("")
        box.addWidget(self.check_label)
        layout.addWidget(setup_box)

        # --- Állapot
        state_box = QGroupBox("Állapot")
        form = QFormLayout(state_box)
        self.where_label = QLabel(f"{controller.host} · <b>{controller.branch}</b> ág")
        self.where_label.setToolTip(
            "A stabil (main), az előzetes (preview) és a forrásból futtatott (dev) "
            "változat külön ágon szinkronizál, hogy a próbák ne keveredjenek."
        )
        self.state_label = QLabel()
        self.last_label = QLabel()
        self.remote_label = QLabel()
        self.down_label = QLabel()
        self.down_label.setWordWrap(True)
        self.message_label = QLabel()
        self.message_label.setWordWrap(True)
        form.addRow("Ez a gép:", self.where_label)
        form.addRow("Állapot:", self.state_label)
        form.addRow("Utolsó sikeres szinkron:", self.last_label)
        form.addRow("A GitHubon legutóbb:", self.remote_label)
        form.addRow("Legutóbb letöltve:", self.down_label)
        form.addRow("", self.message_label)
        self.auto_check = QCheckBox(
            "Automatikus szinkron (indításkor, módosítás után, 5 percenként és kilépéskor)"
        )
        self.auto_check.setChecked(controller.auto_enabled())
        self.auto_check.toggled.connect(controller.set_auto)
        form.addRow(self.auto_check)
        state_buttons = QHBoxLayout()
        self.sync_button = QPushButton("Szinkronizálás most")
        self.sync_button.clicked.connect(lambda: self.c.start_sync(manual=True))
        backups = QPushButton("Biztonsági mentések mappája")
        backups.clicked.connect(self._open_backups)
        state_buttons.addWidget(self.sync_button)
        state_buttons.addWidget(backups)
        state_buttons.addStretch(1)
        form.addRow(state_buttons)
        layout.addWidget(state_box)

        # --- Események
        self.events_box = QGroupBox("Események")
        ev_layout = QVBoxLayout(self.events_box)
        self.events = QListWidget()
        self.events.setWordWrap(True)
        self.events.setMinimumHeight(90)
        ev_layout.addWidget(self.events)
        layout.addWidget(self.events_box, 1)

        # Az állapotváltozás-jelzés egy önálló függvényre megy (nem a panel metódusára):
        # a panel bezárásakor (Qt már törölte) így biztonságosan leválasztható.
        def on_state() -> None:
            if shiboken6.isValid(self):
                self._refresh()

        def detach(*_args) -> None:
            try:
                controller.state_changed.disconnect(on_state)
            except Exception:  # noqa: BLE001 – már nincs kötve
                pass

        controller.state_changed.connect(on_state)
        self.destroyed.connect(detach)
        self._refresh()
        if not controller.configured() and not self.url_edit.text():
            QTimer.singleShot(0, self._suggest_url)

    # ------------------------------------------------------------ műveletek

    def _set_check(self, text: str, ok: bool | None = None) -> None:
        color = {True: COLORS["online"], False: COLORS["error"]}.get(ok)
        self.check_label.setText(f"<span style='color:{color}'>{text}</span>" if color else text)
        self.check_label.setVisible(bool(text))

    def _suggest_url(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            url = engine.suggested_url()
        finally:
            QApplication.restoreOverrideCursor()
        if url and not self.url_edit.text():
            self.url_edit.setText(url)
            self._set_check(
                "Javasolt cím (a gépen lévő SSH-kulcs GitHub-felhasználójából). "
                "Ellenőrizd, majd nyomd meg a <b>Bekötés</b> gombot – addig nincs elmentve."
            )

    def _check(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok, err = engine.check_url(self.url_edit.text().strip())
        finally:
            QApplication.restoreOverrideCursor()
        self._set_check("✔ A tároló elérhető." if ok else err, ok)

    def _save(self) -> None:
        was_configured = self.c.configured()
        ok, err = self.c.apply_url(self.url_edit.text())
        if not ok:
            self._set_check(err, False)
            return
        self._editing = False
        self._set_check(
            "✔ Cím módosítva." if was_configured else "✔ Bekötve – indul az első szinkron.", True
        )
        self._refresh()
        self.c.start_sync(manual=True)

    def _start_edit(self) -> None:
        self._editing = True
        self._refresh()
        self.url_edit.setFocus()

    def _cancel_edit(self) -> None:
        self._editing = False
        self.url_edit.setText(self.c.current_url())
        self._set_check("")
        self._refresh()

    def _disconnect(self) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Szinkron leválasztása")
        box.setText("Leválasztod ezt a gépet a GitHubos szinkronról?")
        box.setInformativeText(
            "Törlődik a helyi szinkronmappa és a szinkron beállításai (cím, események).\n\n"
            "Megmarad: a filmjeid ezen a gépen, a biztonsági mentések, és a GitHubon lévő "
            "adatok. Később ugyanígy újra beköthető."
        )
        yes = box.addButton("Leválasztás", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("Mégse", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is not yes:
            return
        ok, err = self.c.disconnect_sync()
        if not ok:
            self._set_check(err, False)
            return
        self._editing = False
        self.url_edit.clear()
        self._set_check("Leválasztva. Újra bekötéshez add meg a címet, majd Bekötés.", True)
        self._refresh()

    def _open_backups(self) -> None:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(BACKUP_DIR)))

    # ------------------------------------------------------------ megjelenítés

    def _refresh(self) -> None:
        c = self.c
        configured = c.configured()
        if configured:
            self.banner.setText(
                f"<div style='background:#1f3b2a; color:#9fe0b4; padding:6px;'>"
                f"✔ <b>Bekötve</b> – {c.current_url()}</div>"
            )
        else:
            self.banner.setText(
                "<div style='background:#4a3412; color:#ffcf8a; padding:6px;'>"
                "⚠ <b>Még nincs bekötve.</b> Az alábbi lépések után a <b>Bekötés</b> gomb "
                "menti a címet és indítja az első szinkront.</div>"
            )
        # A létrehozás / SSH lépései csak bekötés előtt kellenek
        for w in (
            self.step1_label,
            self.step1_button,
            self.step1_hint,
            self.step2_label,
            self.step2_button,
            self.step2_hint,
        ):
            w.setVisible(not configured)
        self.step3_label.setText("Tároló címe" if configured else "<b>3.</b> Tároló címe")
        editable = not configured or self._editing
        self.url_edit.setReadOnly(not editable)
        self.check_button.setVisible(editable)
        self.save_button.setVisible(editable)
        self.save_button.setText("Mentés" if configured else "Bekötés")
        self.save_button.setDefault(not configured)
        self.edit_button.setVisible(configured and not self._editing)
        self.cancel_button.setVisible(configured and self._editing)
        self.disconnect_button.setVisible(configured and not self._editing)
        self.disconnect_button.setEnabled(not c.busy)
        if not self.check_label.text():
            self.check_label.setVisible(False)

        self.state_label.setText(
            f"<span style='color:{COLORS[c.state]}'>{c.indicator.text()}</span>"
        )
        self.last_label.setText(c.last_ok or "–")
        who, when = ("", "")
        if configured and not c.busy:
            who, when = engine.last_sync_info(c.repo, c.branch)
        self.remote_label.setText(f"{who}, {when}" if who else "–")
        if c.last_download:
            stamp, source, lines = c.last_download
            self.down_label.setText(f"{source}, {stamp}: " + "; ".join(lines))
        else:
            self.down_label.setText("–")
        show_msg = c.state in ("error", "offline") and bool(c.message)
        self.message_label.setText(
            f"<span style='color:{COLORS['error']}'>{c.message}</span>" if show_msg else ""
        )
        self.message_label.setVisible(show_msg)
        self.sync_button.setEnabled(configured and not c.busy)
        self.auto_check.setEnabled(configured)

        self.events.clear()
        icons = {"ok": "✔", "info": "ⓘ", "error": "⚠"}
        for stamp, kind, text in c.events:
            item = QListWidgetItem(f"{stamp}  {icons.get(kind, '•')}  {text}")
            if kind == "error":
                item.setForeground(Qt.GlobalColor.red)
            self.events.addItem(item)
        if not c.events:
            self.events.addItem("Még nincs esemény.")


class SyncDialog(QDialog):
    """Adatok → Szinkronizálás (GitHub): a SyncPanel egy önálló ablakban."""

    def __init__(self, controller: SyncController, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Adatok szinkronizálása (GitHub)")
        self.resize(780, 640)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Két gép között a filmjeidet (a borítókkal együtt) egy <b>saját, privát "
            "GitHub-tárolón</b> keresztül tarthatod egyformán."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.panel = SyncPanel(controller, self)
        layout.addWidget(self.panel, 1)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = QPushButton("Bezárás")
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)


__all__ = ["SyncController", "SyncDialog", "SyncPanel", "ConflictDialog"]
