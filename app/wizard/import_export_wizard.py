#!/usr/bin/env python3

"""
Importálás / Exportálás varázslók a Filmek Adatbázishoz.

Mindkét varázsló 3 oldalas, és csak a "Befejezés" gomb megnyomásakor
zárul le sikeresen (Accepted) - a wizard maga csak a fájl
kiválasztását és az érvényesítést/összegzést végzi. A tényleges
fájlmásolást (felülírást) a MainWindow.import_db()/export_db() végzi,
miután a wizard lezárult - így korábban semmilyen ponton nem íródik
felül semmi, és a Mégse/Vissza gombokkal bármikor kockázatmentesen ki
lehet lépni.

Oldalak (mindkét varázslóban):
0. oldal: WelcomePage   - üdvözlés + rövid leírás + illusztráció
1. oldal: FilePickPage  - fájl kiválasztása (import: megnyitás, export: mentés)
2. oldal: SummaryPage   - összegzés (X sorozat, Y film) + felülírási figyelmeztetés
"""

from __future__ import annotations

from enum import IntEnum
from pathlib import Path

from db import DatabaseManager, count_films_and_series
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QWizard,
    QWizardPage,
)

ASSETS_WIZARD_DIR = Path(__file__).resolve().parent.parent / "assets" / "wizard"
ILLUSTRATION_SIZE = 160


class WizardPageId(IntEnum):
    WELCOME = 0  # WelcomePage - üdvözlés + leírás + illusztráció
    FILE_PICK = 1  # FilePickPage - fájl kiválasztása
    SUMMARY = 2  # SummaryPage - összegzés


# -------- HELPER függvények ---------------


def _build_illustration_label(image_filename: str) -> QLabel:
    """Illusztráció az üdvözlő oldalakhoz (app/assets/wizard/ alól)."""
    pix = QPixmap(str(ASSETS_WIZARD_DIR / image_filename))
    lbl = QLabel()
    if not pix.isNull():
        lbl.setPixmap(
            pix.scaled(
                ILLUSTRATION_SIZE,
                ILLUSTRATION_SIZE,
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
        )
    lbl.setAlignment(Qt.AlignCenter)
    return lbl


def _build_welcome_body(image_filename: str, text: str) -> QHBoxLayout:
    """Üdvözlő oldalak törzse: illusztráció balra, magyarázó szöveg jobbra mellette."""
    text_label = QLabel(text)
    text_label.setWordWrap(True)

    row = QHBoxLayout()
    row.addWidget(_build_illustration_label(image_filename), 0, Qt.AlignVCenter)
    row.addWidget(text_label, 1, Qt.AlignVCenter)
    return row


def _set_hungarian_button_texts(wiz: QWizard) -> None:
    wiz.setButtonText(QWizard.NextButton, "Tovább")
    wiz.setButtonText(QWizard.BackButton, "Vissza")
    wiz.setButtonText(QWizard.CancelButton, "Mégse")
    wiz.setButtonText(QWizard.FinishButton, "Befejezés")


# ------------ HELPER függvények vége ------------------------


# ----------------------------- Importálás -----------------------------


class ImportWelcomePage(QWizardPage):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTitle("Üdvözli az Importálás Varázsló")
        self.setSubTitle(
            "Ez a varázsló egy korábban exportált SQLite adatbázis-fájl "
            "betöltésén vezet végig."
        )

        body = _build_welcome_body(
            "open.png",
            "A folyamat végén, a Befejezés gomb megnyomásával a "
            "kiválasztott fájl tartalma felülírja a jelenleg megnyitott "
            "adatbázist.",
        )

        layout = QVBoxLayout()
        layout.addStretch()
        layout.addLayout(body)
        layout.addStretch()
        self.setLayout(layout)


class ImportFilePickPage(QWizardPage):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTitle("Fájl kiválasztása")
        self.setSubTitle("Válaszd ki az importálni kívánt SQLite adatbázis-fájlt.")

        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        self.btn_browse = QPushButton("Tallózás…")
        self.btn_browse.clicked.connect(self._browse)

        self.lbl_error = QLabel("")
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setObjectName("wizardErrorLabel")

        row = QHBoxLayout()
        row.addWidget(self.path_edit)
        row.addWidget(self.btn_browse)

        layout = QVBoxLayout()
        layout.addLayout(row)
        layout.addWidget(self.lbl_error)
        layout.addStretch()
        self.setLayout(layout)

    def _browse(self) -> None:
        fname, _ = QFileDialog.getOpenFileName(self, "Importálás", "", "SQLite (*.db)")
        if not fname:
            return
        self.path_edit.setText(fname)
        self.lbl_error.setText("")

    def validatePage(self) -> bool:
        path = self.path_edit.text().strip()
        if not path:
            self.lbl_error.setText("Kérlek válassz egy fájlt a Tallózás gombbal!")
            return False

        if not Path(path).is_file():
            self.lbl_error.setText("A kiválasztott fájl nem található.")
            return False

        try:
            dbm = DatabaseManager(path)
            try:
                rows = dbm.fetch_all()
            finally:
                dbm.close()
        except Exception as e:
            self.lbl_error.setText(f"Nem sikerült érvényes adatbázisként beolvasni: {e}")
            return False

        film_count, sorozat_count = count_films_and_series(rows)
        self.wizard().setProperty("chosen_path", path)
        self.wizard().setProperty("film_count", film_count)
        self.wizard().setProperty("sorozat_count", sorozat_count)
        self.lbl_error.setText("")
        return True


class ImportSummaryPage(QWizardPage):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTitle("Összegzés")
        self.setSubTitle("Ellenőrizd az adatokat a Befejezés gomb megnyomása előtt.")

        self.lbl_counts = QLabel("")
        self.lbl_counts.setWordWrap(True)

        self.lbl_warning = QLabel(
            "Figyelem: a Befejezés gomb megnyomása felülírja a jelenleg "
            "megnyitott adatbázist! Eddig a pontig még megszakíthatod a "
            "Mégse vagy a Vissza gombbal - felülírás kizárólag "
            "Befejezéskor történik."
        )
        self.lbl_warning.setWordWrap(True)
        self.lbl_warning.setObjectName("wizardWarningLabel")

        layout = QVBoxLayout()
        layout.addWidget(self.lbl_counts)
        layout.addWidget(self.lbl_warning)
        layout.addStretch()
        self.setLayout(layout)

    def initializePage(self) -> None:
        w = self.wizard()
        film_count = int(w.property("film_count") or 0)
        sorozat_count = int(w.property("sorozat_count") or 0)
        self.lbl_counts.setText(f"{sorozat_count} sorozat, {film_count} film importálva lesz.")

    def isFinalPage(self) -> bool:
        return True


class ImportWizard(QWizard):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("importWizard")
        self.setWindowTitle("Importálás varázsló")
        _set_hungarian_button_texts(self)

        self.setPage(WizardPageId.WELCOME, ImportWelcomePage(self))
        self.setPage(WizardPageId.FILE_PICK, ImportFilePickPage(self))
        self.setPage(WizardPageId.SUMMARY, ImportSummaryPage(self))
        self.setStartId(WizardPageId.WELCOME)

    def chosen_path(self) -> str:
        return str(self.property("chosen_path") or "")


# ----------------------------- Exportálás -----------------------------


class ExportWelcomePage(QWizardPage):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTitle("Üdvözli az Exportálás Varázsló")
        self.setSubTitle(
            "Ez a varázsló a jelenlegi adatbázis egy fájlba történő "
            "mentésén vezet végig."
        )

        body = _build_welcome_body(
            "save.png",
            "A mentett fájlt később biztonsági mentésként vagy "
            "importáláshoz használhatod.",
        )

        layout = QVBoxLayout()
        layout.addStretch()
        layout.addLayout(body)
        layout.addStretch()
        self.setLayout(layout)


class ExportFilePickPage(QWizardPage):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTitle("Mentési hely kiválasztása")
        self.setSubTitle("Add meg, hova szeretnéd exportálni az adatbázist.")

        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        self.btn_browse = QPushButton("Tallózás…")
        self.btn_browse.clicked.connect(self._browse)

        self.lbl_error = QLabel("")
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setObjectName("wizardErrorLabel")

        row = QHBoxLayout()
        row.addWidget(self.path_edit)
        row.addWidget(self.btn_browse)

        layout = QVBoxLayout()
        layout.addLayout(row)
        layout.addWidget(self.lbl_error)
        layout.addStretch()
        self.setLayout(layout)

    def _browse(self) -> None:
        fname, _ = QFileDialog.getSaveFileName(
            self, "Exportálás", "movies_backup.db", "SQLite (*.db)"
        )
        if not fname:
            return
        self.path_edit.setText(fname)
        self.lbl_error.setText("")

    def validatePage(self) -> bool:
        path = self.path_edit.text().strip()
        if not path:
            self.lbl_error.setText("Kérlek válassz egy célfájlt a Tallózás gombbal!")
            return False

        self.wizard().setProperty("chosen_path", path)
        self.lbl_error.setText("")
        return True


class ExportSummaryPage(QWizardPage):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTitle("Összegzés")
        self.setSubTitle("Ellenőrizd az adatokat a Befejezés gomb megnyomása előtt.")

        self.lbl_counts = QLabel("")
        self.lbl_counts.setWordWrap(True)

        self.lbl_warning = QLabel(
            "Figyelem: a Befejezés gomb megnyomása felülírja a célfájlt, "
            "ha már létezik ilyen néven! Eddig a pontig még megszakíthatod "
            "a Mégse vagy a Vissza gombbal - mentés kizárólag "
            "Befejezéskor történik."
        )
        self.lbl_warning.setWordWrap(True)
        self.lbl_warning.setObjectName("wizardWarningLabel")

        layout = QVBoxLayout()
        layout.addWidget(self.lbl_counts)
        layout.addWidget(self.lbl_warning)
        layout.addStretch()
        self.setLayout(layout)

    def initializePage(self) -> None:
        dbm: DatabaseManager = self.wizard().dbm
        rows = dbm.fetch_all()
        film_count, sorozat_count = count_films_and_series(rows)
        self.lbl_counts.setText(f"{sorozat_count} sorozat, {film_count} film exportálva lesz.")

    def isFinalPage(self) -> bool:
        return True


class ExportWizard(QWizard):
    def __init__(self, dbm: DatabaseManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.dbm = dbm
        self.setObjectName("exportWizard")
        self.setWindowTitle("Exportálás varázsló")
        _set_hungarian_button_texts(self)

        self.setPage(WizardPageId.WELCOME, ExportWelcomePage(self))
        self.setPage(WizardPageId.FILE_PICK, ExportFilePickPage(self))
        self.setPage(WizardPageId.SUMMARY, ExportSummaryPage(self))
        self.setStartId(WizardPageId.WELCOME)

    def chosen_path(self) -> str:
        return str(self.property("chosen_path") or "")
