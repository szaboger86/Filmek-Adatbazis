# /app/views/storages_page.py
# ---------------------------
"""Tárolók oldal: a felvett tárolók táblázata + Új felvétele gomb (QWizard)."""

from __future__ import annotations

from db import DatabaseManager
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from wizard.storage_wizard import StorageWizard


class StoragesPage(QWidget):
    def __init__(self, dbm: DatabaseManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.dbm = dbm

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        top = QHBoxLayout()
        self.btn_new = QPushButton("Új felvétele")
        self.btn_new.clicked.connect(self.add_new)
        top.addWidget(self.btn_new)
        top.addStretch()
        layout.addLayout(top)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Tároló neve", "Fájlrendszer", "Lejátszható TV-n"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.table)

    def reload(self) -> None:
        rows = self.dbm.list_storages()
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            values = [r["name"], r["filesystem"], "Igen" if r["tv_playable"] else "Nem"]
            for c, v in enumerate(values):
                item = QTableWidgetItem(v)
                if c > 0:
                    item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, c, item)

    def add_new(self) -> None:
        wiz = StorageWizard(parent=self)
        if wiz.exec() == QDialog.DialogCode.Accepted:
            self.dbm.add_storage(
                wiz.chosen_name(), wiz.chosen_filesystem(), wiz.chosen_tv_playable()
            )
            self.reload()
