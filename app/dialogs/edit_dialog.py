#!/usr/bin/env python3


# Szerkesztő / új bejegyzés párbeszédablak (egyszerű, egyoldalas form).


from __future__ import annotations

import re
from typing import Any

from config import COVER_DIR, ensure_cover_in_dir, resolve_cover_path
from db import DatabaseManager
from utils.utils import dump_dub_voices, format_duration, parse_dub_voices, parse_size_to_gb
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

#  ----- Segédfüggvények:


def parse_first_int(text: str) -> int | None:
    """
    Szövegből kinyeri az első előforduló egész számot.
    Üres / nem számos input esetén None-t ad vissza.
    """
    text = (text or "").strip()
    if not text:
        return None

    m = re.search(r"\d+", text)
    if not m:
        return None
    try:
        return int(m.group(0))
    except ValueError:
        return None


class EditDialog(QDialog):
    def __init__(
        self,
        db: DatabaseManager,
        row: dict[str, Any] | None = None,
        preset: dict[str, Any] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.db = db
        self.row = row
        self.preset = preset or {}
        self.setWindowTitle("Szerkesztés" if row else "Új hozzáadása")

        # Csoportos mód: többrészes film / sorozat (évadok). Ilyenkor az általános
        # adatok az összes részre érvényesek, a rész-specifikus adatok táblázatban
        # szerkeszthetők (egy sor = egy rész / évad).
        self._group_rows: list[dict[str, Any]] = []
        self._group_mode = False
        if row and row.get("id"):
            rtype = (row.get("type") or "").strip().lower()
            rows = db.fetch_group_rows(row.get("title") or "", rtype)
            multi_film = rtype == "film" and (
                len(rows) > 1 or int(row.get("parts_count") or 1) > 1
            )
            if rows and (rtype == "sorozat" or multi_film):
                self._group_rows = rows
                self._group_mode = True

        # --- ÚJ: borító elérési út (ha a row-ban már van ilyen mező) ---
        self._cover_path: str | None = None
        if self.row is not None:
            self._cover_path = self.row.get("cover_path") or None

        # --- méret: normál, a többi gördül ---
        self.setMinimumSize(480, 420)
        self.resize(800, 600)

        self.init_ui()

    def init_ui(self) -> None:
        main_layout = QVBoxLayout(self)

        # --- FORM tartalom külön widget + görgethető ---
        form_container = QWidget(self)
        form = QFormLayout(form_container)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        self.type_cb = QComboBox()
        self.type_cb.addItems(["film", "sorozat"])
        self.type_cb.setCurrentText(
            (self.row.get("type") if self.row else self.preset.get("type")) or "film"
        )

        self.title_edit = QLineEdit(
            (self.row.get("title") if self.row else self.preset.get("title")) or ""
        )
        if self.preset.get("title"):
            # „Új rész ehhez” esetén ne lehessen átírni a főcímet
            self.title_edit.setReadOnly(True)

        r = self.row or {}

        def txt(key: str) -> str:
            v = r.get(key)
            return "" if v is None else str(v)

        self.part_edit = QLineEdit(txt("part"))
        self.year_edit = QLineEdit(txt("year"))
        self.episode_title_edit = QLineEdit(txt("episode_title"))
        self.orig_title_edit = QLineEdit(txt("orig_title"))
        self.genre_edit = QLineEdit(txt("genre"))
        self.duration_edit = QLineEdit(format_duration(txt("duration")))
        self.duration_edit.setPlaceholderText("percben, pl. 105")
        self.duration_edit.setToolTip(
            "Percben megadva (pl. 105) automatikusan átváltja: 1 óra 45 perc (105 perc)"
        )
        self.duration_edit.editingFinished.connect(
            lambda: self.duration_edit.setText(format_duration(self.duration_edit.text()))
        )
        self.size_edit = QLineEdit(txt("size"))
        self.storage_edit = QLineEdit(txt("storage_location"))
        self.fmt_type_edit = QLineEdit(txt("format_type"))
        self.fmt_edit = QLineEdit(txt("format"))
        self.ed_audio = QLineEdit(txt("audio_tracks"))
        self.ed_subs = QLineEdit(txt("subtitle_tracks"))
        self.ed_provider = QLineEdit(txt("provider"))
        self.director_edit = QLineEdit(txt("director"))
        self.actors_edit = QLineEdit(txt("actors"))
        self.imdb_edit = QLineEdit(txt("imdb"))
        self.chk_watched = QCheckBox("Már megnézve")
        self.chk_watched.setChecked(bool(r.get("watched")))
        self.rating_spin = QSpinBox()
        self.rating_spin.setRange(0, 10)
        self.rating_spin.setSpecialValueText("Nincs megadva")
        self.rating_spin.setValue(int(r.get("rating") or 0))
        self.notes_edit = QTextEdit()
        self.notes_edit.setPlainText(txt("notes"))
        self.notes_edit.setMinimumHeight(70)

        # Sorozat: kezdő év + befejezés éve
        self.chk_finished = QCheckBox("Befejezett sorozat")
        self.chk_finished.setChecked(bool(r.get("is_completed")))
        self.end_year_edit = QLineEdit(txt("end_year"))
        self.chk_finished.toggled.connect(self.end_year_edit.setEnabled)
        self.end_year_edit.setEnabled(self.chk_finished.isChecked())

        # Sorozatban nincs Időtartam / Méret a sorozat szintjén, de évadonként
        # (egy sor = egy évad) szerkeszthető marad.
        # A sorokat rögzítjük, hogy a típus váltásakor ki/be lehessen kapcsolni.
        self._film_rows: list[QWidget] = []
        self._series_rows: list[QWidget] = []

        def add(label: str, widget, kind: str = "common") -> None:
            form.addRow(label, widget)
            if kind == "film":
                self._film_rows.append(widget)
            elif kind == "series":
                self._series_rows.append(widget)

        self._form = form

        add("Típus:", self.type_cb)
        add("Cím:", self.title_edit)
        add("Eredeti cím:", self.orig_title_edit)

        # --- film ág ---
        add("Rész (szám):", self.part_edit, "film")
        add("Rész címe (opcionális):", self.episode_title_edit, "film")
        add("Év:", self.year_edit, "film")

        # --- sorozat ág ---
        self.season_edit = QLineEdit(txt("part"))
        self.season_title_edit = QLineEdit(txt("episode_title"))
        self.start_year_edit = QLineEdit(txt("year"))
        add("Évad (szám):", self.season_edit, "series")
        add("Évad címe (opcionális):", self.season_title_edit, "series")
        add("Kezdő év:", self.start_year_edit, "series")
        add("Befejezés:", self.chk_finished, "series")
        add("Befejezés éve:", self.end_year_edit, "series")
        self.seasons_spin = QSpinBox()
        self.seasons_spin.setRange(1, 99)
        self.seasons_spin.setValue(max(1, len(self._group_rows)))
        self.seasons_spin.valueChanged.connect(self._on_seasons_count_changed)
        add("Évadok száma:", self.seasons_spin, "series")

        add("Műfaj:", self.genre_edit)
        add("Időtartam:", self.duration_edit)
        add("Méret:", self.size_edit)
        add("Tárolás:", self.storage_edit)
        add("Szolgáltató (online):", self.ed_provider)
        add("Felbontás:", self.fmt_type_edit)
        add("Formátum:", self.fmt_edit)
        add("Hangsáv(ok):", self.ed_audio)
        add("Felirat(ok):", self.ed_subs)
        add("Rendező:", self.director_edit)
        add("Szereplők:", self.actors_edit)
        self._build_dub_table(form)
        add("IMDB:", self.imdb_edit)
        add("", self.chk_watched)
        add("Értékelés (0–10):", self.rating_spin)
        add("Megjegyzés:", self.notes_edit)

        self._part_specific_rows: list[QWidget] = [
            self.part_edit, self.episode_title_edit, self.season_edit, self.season_title_edit,
            self.duration_edit, self.size_edit, self.storage_edit, self.ed_audio, self.ed_subs,
        ]
        if self._group_mode:
            self._build_parts_table(form)

        self.type_cb.currentTextChanged.connect(self._apply_type_visibility)
        self._apply_type_visibility()

        # --- ÚJ: borítókép blokk a form végén ---
        self._build_cover_section(form)

        # --- Vízszintes elválasztó az időszakos jelölők előtt ---
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        form.addRow(line)

        # --- Szezonális jelölők: Karácsonyi / Szilveszteri ---
        self.chk_christmas = QCheckBox("Karácsony")
        self.chk_newyear = QCheckBox("Szilveszter")

        seasonal_layout = QHBoxLayout()
        seasonal_layout.addWidget(self.chk_christmas)
        seasonal_layout.addWidget(self.chk_newyear)
        seasonal_layout.addStretch()

        form.addRow("Időszakos:", seasonal_layout)

        # Meglévő rekord esetén beolvassuk a DB-ből a seasonal_type mezőt
        seasonal_type = (self.row.get("seasonal_type") or "none").lower() if self.row else "none"
        self._set_seasonal_type_to_ui(seasonal_type)

        # --- ScrollArea a komplett form-ra ---
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(form_container)
        main_layout.addWidget(scroll)

        # --- Gombok alul, scroll alatt ---
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.save)
        btns.rejected.connect(self.reject)

        # Feliratok magyarosítása
        ok_btn = btns.button(QDialogButtonBox.Ok)
        if ok_btn is not None:
            ok_btn.setText("OK")  # vagy "Mentés", ha azt jobban szeretnéd

        cancel_btn = btns.button(QDialogButtonBox.Cancel)
        if cancel_btn is not None:
            cancel_btn.setText("Mégse")

        main_layout.addWidget(btns)

    def _is_series(self) -> bool:
        return self.type_cb.currentText().strip().lower() == "sorozat"

    def _apply_type_visibility(self) -> None:
        """Film / sorozat ág: a nem releváns sorok elrejtése."""
        series = self._is_series()
        for w in self._film_rows:
            self._form.setRowVisible(w, not series)
        for w in self._series_rows:
            self._form.setRowVisible(w, series)
        # Időtartam csak filmnél van (sorozatnál évadonként méret + tároló).
        self._form.setRowVisible(self.duration_edit, not series)
        if self._group_mode:
            # Rész-specifikus mezők a táblázatban vannak, nem külön sorokban.
            for w in self._part_specific_rows:
                self._form.setRowVisible(w, False)
            unit = "Évadok" if series else "Részek"
            self.parts_group.setTitle(f"{unit} (rész-specifikus adatok)")
            self.parts_table.horizontalHeaderItem(0).setText("Évad" if series else "Rész")
            self.parts_table.setColumnHidden(1, not series)  # Részek száma: csak sorozatnál
            self.parts_table.setColumnHidden(3, series)  # Időtartam: csak filmnél
            self.parts_assign_box.setVisible(True)
            self._form.setRowVisible(self.seasons_spin, series)

    # === SZINKRONHANGOK (főszereplők) ===

    DUB_COLS = ["Szereplő (karakter)", "Színész", "Magyar hang"]

    def _build_dub_table(self, form: QFormLayout) -> None:
        self.dub_group = QGroupBox("Szinkronhangok (főszereplők)")
        lay = QVBoxLayout(self.dub_group)

        self.dub_table = QTableWidget(0, len(self.DUB_COLS))
        self.dub_table.setHorizontalHeaderLabels(self.DUB_COLS)
        self.dub_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.dub_table.setMinimumHeight(140)
        lay.addWidget(self.dub_table)

        btns = QHBoxLayout()
        btn_add = QPushButton("Új szereplő")
        btn_del = QPushButton("Kijelölt sor törlése")
        btn_add.clicked.connect(lambda: self._append_dub_row(None, edit=True))
        btn_del.clicked.connect(self._remove_dub_row)
        btns.addWidget(btn_add)
        btns.addWidget(btn_del)
        btns.addStretch()
        lay.addLayout(btns)

        for r in parse_dub_voices((self.row or {}).get("dub_voices")):
            self._append_dub_row(r)
        form.addRow(self.dub_group)

    def _append_dub_row(self, r: dict[str, str] | None, edit: bool = False) -> None:
        r = r or {}
        t = self.dub_table
        i = t.rowCount()
        t.insertRow(i)
        for c, key in enumerate(("character", "actor", "voice")):
            t.setItem(i, c, QTableWidgetItem(r.get(key, "")))
        if edit:
            t.setCurrentCell(i, 0)
            t.editItem(t.item(i, 0))

    def _remove_dub_row(self) -> None:
        row = self.dub_table.currentRow()
        if row >= 0:
            self.dub_table.removeRow(row)

    def _collect_dub_rows(self) -> list[dict[str, str]]:
        t = self.dub_table
        # a még szerkesztés alatt álló cella értékét is rögzítsük
        t.setCurrentCell(-1, -1)
        out: list[dict[str, str]] = []
        for i in range(t.rowCount()):
            vals = [(t.item(i, c).text().strip() if t.item(i, c) else "") for c in range(3)]
            out.append({"character": vals[0], "actor": vals[1], "voice": vals[2]})
        return out

    # === RÉSZEK / ÉVADOK TÁBLÁZAT (csoportos mód) ===

    PART_COLS = [
        "Rész", "Részek száma", "Cím", "Időtartam", "Méret (GB)", "Tárolás",
        "Hangsáv(ok)", "Felirat(ok)",
    ]

    def _build_parts_table(self, form: QFormLayout) -> None:
        self.parts_group = QGroupBox("Részek")
        lay = QVBoxLayout(self.parts_group)

        self.parts_table = QTableWidget(0, len(self.PART_COLS))
        self.parts_table.setHorizontalHeaderLabels(self.PART_COLS)
        self.parts_table.horizontalHeader().setStretchLastSection(True)
        self.parts_table.setMinimumHeight(180)
        lay.addWidget(self.parts_table)

        btns = QHBoxLayout()
        self.btn_part_add = QPushButton("Új sor")
        self.btn_part_del = QPushButton("Kijelölt sor törlése")
        self.btn_part_add.clicked.connect(self._add_part_row)
        self.btn_part_del.clicked.connect(self._remove_part_row)
        btns.addWidget(self.btn_part_add)
        btns.addWidget(self.btn_part_del)
        btns.addStretch()
        lay.addLayout(btns)

        # Tárolás tömeges beállítása sorszám-tartományra (pl. 1-5 → 4_1 TB)
        self.parts_assign_box = QWidget()
        ab = QHBoxLayout(self.parts_assign_box)
        ab.setContentsMargins(0, 0, 0, 0)
        ab.addWidget(QLabel("Tárolás beállítása:"))
        self.assign_range_edit = QLineEdit()
        self.assign_range_edit.setPlaceholderText("pl. 1-5 vagy 1-3, 6")
        self.assign_storage_cb = QComboBox()
        self.assign_storage_cb.setEditable(True)
        try:
            self.assign_storage_cb.addItems([r["name"] for r in self.db.list_storages()])
        except Exception:
            pass
        self.assign_storage_cb.setCurrentText("")
        self.btn_assign = QPushButton("Beállít")
        self.btn_assign.clicked.connect(self._assign_storage_to_range)
        ab.addWidget(self.assign_range_edit, 1)
        ab.addWidget(self.assign_storage_cb, 1)
        ab.addWidget(self.btn_assign)
        lay.addWidget(self.parts_assign_box)

        self._deleted_ids: list[int] = []
        for r in self._group_rows:
            self._append_part_row(r)
        # Időtartam oszlop: beírt perc automatikus átváltása óra, perc alakra
        self.parts_table.itemChanged.connect(self._on_part_item_changed)
        form.addRow(self.parts_group)

    def _on_part_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 3:
            return
        formatted = format_duration(item.text())
        if formatted != item.text():
            item.setText(formatted)

    @staticmethod
    def _size_cell_text(size: Any) -> str:
        gb = parse_size_to_gb(size)
        if gb is None:
            return str(size or "").strip()
        return f"{gb:.2f}".rstrip("0").rstrip(".")

    def _append_part_row(self, r: dict[str, Any] | None = None) -> None:
        r = r or {}
        t = self.parts_table
        i = t.rowCount()
        t.insertRow(i)
        part = r.get("part")
        if part in (None, "") and not r:
            part = max(
                [parse_first_int(t.item(k, 0).text()) or 0 for k in range(i)] or [0]
            ) + 1
        vals = [
            "" if part in (None, "") else str(part),
            "" if r.get("episodes_count") in (None, "") else str(r.get("episodes_count")),
            r.get("episode_title") or "",
            format_duration(r.get("duration")),
            self._size_cell_text(r.get("size")),
            r.get("storage_location") or "",
            r.get("audio_tracks") or "",
            r.get("subtitle_tracks") or "",
        ]
        for c, v in enumerate(vals):
            item = QTableWidgetItem(str(v))
            if c == 0:
                item.setData(Qt.UserRole, r.get("id"))  # meglévő sor azonosítója
            t.setItem(i, c, item)

    def _add_part_row(self) -> None:
        self._append_part_row(None)
        self._sync_spin_to_rows()

    def _sync_spin_to_rows(self) -> None:
        self.seasons_spin.blockSignals(True)
        self.seasons_spin.setValue(max(1, self.parts_table.rowCount()))
        self.seasons_spin.blockSignals(False)

    def _on_seasons_count_changed(self, n: int) -> None:
        """Évadok számának módosítása: a táblázat sorainak száma követi."""
        t = self.parts_table
        while t.rowCount() < n:
            self._append_part_row(None)
        while t.rowCount() > n:
            last = t.rowCount() - 1
            rid = t.item(last, 0).data(Qt.UserRole)
            if rid:
                self._deleted_ids.append(int(rid))
            t.removeRow(last)

    @staticmethod
    def _parse_range_list(text: str) -> set[int]:
        out: set[int] = set()
        for chunk in re.split(r"[,;\s]+", text or ""):
            if not chunk:
                continue
            m = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", chunk)
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                out.update(range(min(a, b), max(a, b) + 1))
            elif chunk.isdigit():
                out.add(int(chunk))
        return out

    def _assign_storage_to_range(self) -> None:
        nums = self._parse_range_list(self.assign_range_edit.text())
        if not nums:
            QMessageBox.information(self, "Tárolás", "Adj meg sorszámokat, pl. 1-5.")
            return
        storage = self.assign_storage_cb.currentText().strip()
        t = self.parts_table
        for i in range(t.rowCount()):
            if parse_first_int(t.item(i, 0).text()) in nums:
                t.item(i, 5).setText(storage)

    def _remove_part_row(self) -> None:
        row = self.parts_table.currentRow()
        if row < 0:
            return
        rid = self.parts_table.item(row, 0).data(Qt.UserRole)
        if rid:
            self._deleted_ids.append(int(rid))
        self.parts_table.removeRow(row)
        self._sync_spin_to_rows()

    def _collect_part_rows(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        t = self.parts_table
        for i in range(t.rowCount()):
            def cell(c: int, i: int = i) -> str:
                it = t.item(i, c)
                return it.text().strip() if it else ""

            size_txt = cell(4)
            try:
                size = f"{float(size_txt.replace(',', '.')):g} GB" if size_txt else ""
            except ValueError:
                size = size_txt  # szabad szöveg (pl. "1.2 TB") változatlanul marad

            out.append(
                {
                    "id": t.item(i, 0).data(Qt.UserRole) if t.item(i, 0) else None,
                    "part": parse_first_int(cell(0)),
                    "episodes_count": parse_first_int(cell(1)),
                    "episode_title": cell(2),
                    "duration": format_duration(cell(3)),
                    "size": size,
                    "storage_location": cell(5),
                    "audio_tracks": cell(6),
                    "subtitle_tracks": cell(7),
                }
            )
        return out

    def _save_group(self, general: dict[str, Any]) -> bool:
        parts = self._collect_part_rows()
        # hiányzó sorszámok pótlása sorrend szerint
        used = {p["part"] for p in parts if p["part"]}
        nxt = 1
        for p in parts:
            if not p["part"]:
                while nxt in used:
                    nxt += 1
                p["part"] = nxt
                used.add(nxt)
        parts.sort(key=lambda p: p["part"])

        if self._deleted_ids:
            ans = QMessageBox.question(
                self,
                "Sorok törlése",
                f"{len(self._deleted_ids)} rész/évad véglegesen törlődik. Folytatod?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return False

        is_film = general["type"] == "film"
        total = sum(
            g for g in (parse_size_to_gb(p["size"]) for p in parts) if g is not None
        )
        breakdown = [
            {
                "part": p["part"],
                "loc": p["storage_location"],
                **({"size_gb": parse_size_to_gb(p["size"])} if parse_size_to_gb(p["size"]) is not None else {}),
                **({"subtitle": p["episode_title"]} if p["episode_title"] else {}),
            }
            for p in parts
        ]

        for p in parts:
            row = dict(general)
            row.update({k: v for k, v in p.items() if k != "id"})
            if is_film:
                row["parts_count"] = len(parts)
                row["storage_breakdown"] = breakdown
            else:
                row["total_size_gb"] = round(total, 2) if total else None
            if p["id"]:
                self.db.update(int(p["id"]), row)
            else:
                self.db.insert(row)

        for rid in self._deleted_ids:
            self.db.delete_by_id(rid)
        return True

    # === BORÍTÓKÉP RÉSZ ===

    def _build_cover_section(self, form: QFormLayout) -> None:
        """
        Borítókép előnézet + tallózás + eltávolítás.
        """
        cover_group = QGroupBox("Borítókép")
        cover_layout = QHBoxLayout(cover_group)

        # Előnézet
        self.lbl_cover_preview = QLabel()
        self.lbl_cover_preview.setFixedSize(140, 200)
        self.lbl_cover_preview.setScaledContents(True)
        cover_layout.addWidget(self.lbl_cover_preview)

        # Gombok
        btn_layout = QVBoxLayout()
        self.btn_cover_browse = QPushButton("Tallózás…")
        self.btn_cover_clear = QPushButton("Eltávolítás")

        self.btn_cover_browse.clicked.connect(self._on_browse_cover)
        self.btn_cover_clear.clicked.connect(self._on_clear_cover)

        btn_layout.addWidget(self.btn_cover_browse)
        btn_layout.addWidget(self.btn_cover_clear)
        btn_layout.addStretch()
        cover_layout.addLayout(btn_layout)

        form.addRow(cover_group)

        self._update_cover_preview()

    def _on_browse_cover(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Borítókép kiválasztása",
            "",
            "Képfájlok (*.jpg *.jpeg *.png *.webp *.bmp);;Minden fájl (*)",
        )
        if not path:
            return

        self._cover_path = path
        self._update_cover_preview()

    def _on_clear_cover(self) -> None:
        current_path = self._cover_path

        if current_path:
            resolved = resolve_cover_path(current_path)
            if resolved and resolved.is_file():
                in_cover_dir = resolved.resolve().is_relative_to(COVER_DIR.resolve())

                if in_cover_dir:
                    answer = QMessageBox.question(
                        self,
                        "Borítókép törlése",
                        f"A képet a lemezről is törli?\n\n{resolved.name}",
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )
                    if answer == QMessageBox.Yes:
                        try:
                            resolved.unlink()
                        except OSError:
                            QMessageBox.warning(
                                self,
                                "Hiba",
                                f"A fájl törlése nem sikerült:\n{resolved}",
                            )

        self._cover_path = None
        self._update_cover_preview()

    def _update_cover_preview(self) -> None:
        if self._cover_path:
            resolved_cover_path = resolve_cover_path(self._cover_path)

            if resolved_cover_path and resolved_cover_path.is_file():
                pix = QPixmap(str(resolved_cover_path))
            else:
                pix = QPixmap()

            if not pix.isNull():
                self.lbl_cover_preview.setPixmap(pix)
                self.lbl_cover_preview.setText("")
            else:
                self.lbl_cover_preview.setPixmap(QPixmap())
                self.lbl_cover_preview.setText("Nem sikerült betölteni a képet.")
        else:
            self.lbl_cover_preview.setPixmap(QPixmap())
            self.lbl_cover_preview.setText("Nincs borító")

    # === IDŐSZAKOS FLAG-KEK ===

    def _set_seasonal_type_to_ui(self, seasonal_type: str) -> None:
        st = (seasonal_type or "none").strip().lower()

        self.chk_christmas.setChecked(False)
        self.chk_newyear.setChecked(False)

        if st in ("karácsonyi", "christmas"):
            self.chk_christmas.setChecked(True)
        elif st in ("szilveszteri", "newyear"):
            self.chk_newyear.setChecked(True)
        elif st in ("mindkettő", "both"):
            self.chk_christmas.setChecked(True)
            self.chk_newyear.setChecked(True)

    def _get_seasonal_type_from_ui(self) -> str:
        christmas = self.chk_christmas.isChecked()
        newyear = self.chk_newyear.isChecked()

        if christmas and newyear:
            return "mindkettő"
        if christmas:
            return "karácsonyi"
        if newyear:
            return "szilveszteri"
        return "none"

    def save(self) -> None:
        seasonal_type = self._get_seasonal_type_from_ui()
        is_seasonal = 1 if seasonal_type != "none" else 0

        series = self._is_series()
        if series:
            part_text = self.season_edit.text()
            episode_title = self.season_title_edit.text().strip()
            year_text = self.start_year_edit.text()
        else:
            part_text = self.part_edit.text()
            episode_title = self.episode_title_edit.text().strip()
            year_text = self.year_edit.text()

        rating = self.rating_spin.value()
        general = {
            "type": self.type_cb.currentText().strip(),
            "title": self.title_edit.text().strip(),
            "orig_title": self.orig_title_edit.text().strip(),
            "year": parse_first_int(year_text),
            "is_seasonal": is_seasonal,
            "seasonal_type": seasonal_type,
            "genre": self.genre_edit.text().strip(),
            "format_type": self.fmt_type_edit.text().strip(),
            "format": self.fmt_edit.text().strip(),
            "provider": self.ed_provider.text().strip(),
            "director": self.director_edit.text().strip(),
            "actors": self.actors_edit.text().strip(),
            "dub_voices": dump_dub_voices(self._collect_dub_rows()),
            "imdb": self.imdb_edit.text().strip(),
            "watched": 1 if self.chk_watched.isChecked() else 0,
            "rating": rating if rating > 0 else None,
            "notes": self.notes_edit.toPlainText().strip(),
            # Filmnél nincs befejezési év / "befejezett" jelölés.
            "end_year": (
                parse_first_int(self.end_year_edit.text()) if series and self.chk_finished.isChecked() else None
            ),
            "is_completed": 1 if series and self.chk_finished.isChecked() else 0,
        }

        if not general["title"]:
            QMessageBox.warning(self, "Hiányzó mező", "A Cím mező kötelező.")
            return

        if self._group_mode:
            general["cover_path"] = ensure_cover_in_dir(self._cover_path)
            if not self._save_group(general):
                return
            self.accept()
            return

        row = dict(general)
        row.update(
            {
                "part": parse_first_int(part_text),
                "duration": format_duration(self.duration_edit.text()),
                "size": self.size_edit.text().strip(),
                "storage_location": self.storage_edit.text().strip(),
                "episode_title": episode_title,
                "audio_tracks": self.ed_audio.text().strip(),
                "subtitle_tracks": self.ed_subs.text().strip(),
            }
        )

        # --- Opcionális: borítókép mentése, ha a régi row-ban már volt ilyen mező ---
        if self.row is not None and "cover_path" in self.row:
            row["cover_path"] = ensure_cover_in_dir(self._cover_path)
        if self.row and self.row.get("id"):
            self.db.update(self.row["id"], row)
        else:
            self.db.insert(row)

        self.accept()
