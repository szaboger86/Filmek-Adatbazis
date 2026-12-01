#!/usr/bin/env python3

"""
Új tároló felvétele varázsló.

1. oldal: név + fájlrendszer megadása
2. oldal: összegzés - a program kiírja, hogy a tároló lejátszható-e TV-n
          (a fájlrendszer alapján, lásd TV_PLAYABLE_FILESYSTEMS)

A varázsló nem ír az adatbázisba; Accepted után a hívó (StoragesPage)
menti el az eredményt a chosen_*() getterekkel.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
    QWizard,
    QWizardPage,
)

from wizard.import_export_wizard import _set_hungarian_button_texts

from config import APP_NAME, APP_ORG
from PySide6.QtCore import QSettings

# Gyakori fájlrendszerek a legördülő listához (a TV által ismertek mellé).
COMMON_FILESYSTEMS = ["FAT32", "exFAT", "NTFS", "ext4", "Btrfs", "XFS"]

# Alapértelmezett "TV által ismert" lista - a Beállítások / Tárolók oldalon
# szerkeszthető, QSettings-ben tárolódik.
DEFAULT_TV_FILESYSTEMS = ["FAT32", "exFAT", "NTFS"]
TV_FS_SETTINGS_KEY = "storage/tv_filesystems"


def load_tv_filesystems() -> list[str]:
    s = QSettings(APP_ORG, APP_NAME)
    value = s.value(TV_FS_SETTINGS_KEY, None)
    if value is None:
        return list(DEFAULT_TV_FILESYSTEMS)
    if isinstance(value, str):
        value = [value]
    return [str(v).strip() for v in value if str(v).strip()]


def is_tv_playable(filesystem: str) -> bool:
    fs = filesystem.strip().lower()
    return fs in {x.lower() for x in load_tv_filesystems()}


def selectable_filesystems() -> list[str]:
    """TV által ismert fájlrendszerek + a gyakoriak (duplikáció nélkül)."""
    result = load_tv_filesystems()
    seen = {x.lower() for x in result}
    for fs in COMMON_FILESYSTEMS:
        if fs.lower() not in seen:
            result.append(fs)
    return result


class StorageInputPage(QWizardPage):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTitle("Tároló adatai")
        self.setSubTitle("Add meg a tároló nevét és fájlrendszerét.")

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("pl. Külső SSD 1")
        self.fs_combo = QComboBox()
        self.fs_combo.setEditable(True)  # a listán kívüli fájlrendszer is beírható
        self.fs_combo.addItems(selectable_filesystems())

        self.registerField("storage_name", self.name_edit)
        self.registerField("storage_fs", self.fs_combo, "currentText")

        # A Tovább gomb akkor aktív, ha a név és a fájlrendszer is ki van töltve.
        self.name_edit.textChanged.connect(self.completeChanged)
        self.fs_combo.currentTextChanged.connect(self.completeChanged)

        form = QFormLayout()
        form.addRow("Tároló neve:", self.name_edit)
        form.addRow("Fájlrendszer:", self.fs_combo)
        self.setLayout(form)


    def isComplete(self) -> bool:
        return bool(self.name_edit.text().strip()) and bool(self.fs_combo.currentText().strip())


class StorageSummaryPage(QWizardPage):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTitle("Összegzés")
        self.setSubTitle("Ellenőrizd az adatokat, majd nyomd meg a Befejezés gombot.")

        self.lbl = QLabel()
        self.lbl.setWordWrap(True)
        layout = QVBoxLayout()
        layout.addWidget(self.lbl)
        self.setLayout(layout)

    def initializePage(self) -> None:
        name = str(self.field("storage_name")).strip()
        fs = str(self.field("storage_fs"))
        tv = "Igen" if is_tv_playable(fs) else "Nem"
        self.lbl.setText(
            f"Tároló neve: {name}\n"
            f"Fájlrendszer: {fs}\n"
            f"Lejátszható TV-n: {tv}"
        )


class StorageWizard(QWizard):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("storageWizard")
        self.setWindowTitle("Új tároló felvétele")
        _set_hungarian_button_texts(self)
        self.addPage(StorageInputPage(self))
        self.addPage(StorageSummaryPage(self))

    def chosen_name(self) -> str:
        return str(self.field("storage_name")).strip()

    def chosen_filesystem(self) -> str:
        return str(self.field("storage_fs"))

    def chosen_tv_playable(self) -> bool:
        return is_tv_playable(self.chosen_filesystem())
