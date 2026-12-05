#!/usr/bin/env python3

"""
details_dialog.py – Movies 7.0 (letisztított modern részletek ablak)

Tartalom:
- InfoRow: kulcs–érték megjelenítő sor
- Modern tabok: Áttekintés, Videó, Hang/Felirat, Megjegyzés, Technikai
- ModernDetailDialog: egyetlen modern, tabos részletek dialógus
- open_details_dialog: egységes belépési pont
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any

from pathlib import Path

from config import DEV_MODE, resolve_cover_path
from utils.utils import format_duration, parse_dub_voices, parse_duration_minutes
from PySide6.QtCore import QDateTime, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QScrollArea,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from utils.utils import read_nfo_text, strip_nfo_art
LOGGER = logging.getLogger(__name__)


# ---------------------------------------------------------------------
# Segédek
# ---------------------------------------------------------------------


def _load_cover_pixmap(movie: Mapping[str, Any]) -> QPixmap | None:
    """
    cover_path/cover_file/cover → QPixmap (ha nincs/hibás, akkor None).
    Támogatja a régi abszolút és az új relatív borítóútvonalakat is.
    """
    cover_path = (
        (movie.get("cover_path") or "")
        or (movie.get("cover_file") or "")
        or (movie.get("cover") or "")
    )

    resolved_cover_path = resolve_cover_path(cover_path)

    if not resolved_cover_path or not resolved_cover_path.is_file():
        return None

    pm = QPixmap(str(resolved_cover_path))

    if pm.isNull():
        return None

    return pm


def _build_seasonal_label(movie: Mapping[str, Any]) -> str:
    """
    Időszakos badge felirat – ha van explicit seasonal_label, azt használjuk,
    különben az is_seasonal + cím/műfaj alapján próbálunk.
    """
    label = (movie.get("seasonal_label") or "").strip()
    if label:
        return label

    if not bool(movie.get("is_seasonal")):
        return ""

    title = (movie.get("title") or "").lower()
    genre = (movie.get("genre") or movie.get("genre_general") or "").lower()

    if "karácsony" in title or "karácsony" in genre:
        return "Időszakos: karácsonyi"
    if "szilveszter" in title or "szilveszter" in genre:
        return "Időszakos: szilveszteri"

    return "Időszakos tartalom"


def _human_type(movie: Mapping[str, Any]) -> str:
    raw = (movie.get("type") or "").strip().lower()
    if raw in ("movie", "film"):
        return "Film"
    if raw in ("series", "sorozat"):
        return "Sorozat"
    return raw.capitalize() if raw else "Ismeretlen"


_SIZE_RE = re.compile(r"^\s*([\d.,]+)\s*(tb|gb|mb)\s*$", re.IGNORECASE)


def _parse_size_text_to_gb(size_text: str | None) -> float | None:
    if not size_text:
        return None
    s = size_text.strip().lower().replace(",", ".")
    m = _SIZE_RE.match(s)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit == "mb":
        return val / 1024.0
    if unit == "gb":
        return val
    if unit == "tb":
        return val * 1024.0
    return None


def _find_db_conn_from_widget(w: Any):
    """
    Visszaad egy sqlite3.Connection-t, ha talál a widget szülőláncban olyan objektumot,
    aminek van .db.conn attribútuma.
    """

    # 0) top-level ablakon (legbiztosabb)
    try:
        win = w.window() if hasattr(w, "window") else None
        if win is not None:
            db = getattr(win, "db", None)
            conn = getattr(db, "conn", None)
            if conn is not None:
                return conn
    except Exception:
        pass

    # 1) közvetlenül w-n
    try:
        db = getattr(w, "db", None)
        conn = getattr(db, "conn", None)
        if conn is not None:
            return conn
    except Exception:
        pass

    # 2) widget szülőlánc bejárása
    try:
        cur = w
        for _ in range(12):  # elég mély
            if cur is None:
                break
            db = getattr(cur, "db", None)
            conn = getattr(db, "conn", None)
            if conn is not None:
                return conn
            # Qt: parentWidget() vagy parent()
            nxt = None
            if hasattr(cur, "parentWidget"):
                nxt = cur.parentWidget()
            if nxt is None and hasattr(cur, "parent"):
                nxt = cur.parent()
            cur = nxt
    except Exception:
        pass

    return None


def _enrich_movie_with_parts(parent: Any, movie: dict[str, Any]) -> None:
    """
    Többrészes FILM régi modellhez:
    - Ha ugyanarra a címre több sor van (>=2), akkor a Details-ben listázzuk részenként.
    - Ha a 'part' mező hiányos (NULL/0), szintetikus 1..N sorszámot adunk csak megjelenítéshez.
    A movie dict-be betesszük:
      movie["_parts_rows"]
      movie["_parts_total_gb"]
      movie["_parts_count_found"]
    """
    try:
        row_type = (movie.get("type") or "").strip().lower()
        if row_type not in ("film", "sorozat"):
            return

        title = (movie.get("title") or "").strip()
        if not title:
            return

        conn = _find_db_conn_from_widget(parent)
        if conn is None:
            return

        cur = conn.cursor()
        try:
            # Ne szűrjünk part-ra itt – a part lehet NULL/0 régi adatoknál
            cur.execute(
                """
                SELECT id, part, year, size, storage_location, parts_count, episodes_count, duration
                FROM movies
                WHERE type=?
                  AND TRIM(title) = TRIM(?) COLLATE NOCASE
                ORDER BY id
                """,
                (row_type, title),
            )
            rows = cur.fetchall()
        finally:
            cur.close()

        # Ha nincs legalább 2 rekord, nem tekintjük többrészesnek
        if len(rows) < 2:
            return

        # Döntsük el: tényleg többrészes-e?
        # (vagy van part valahol, vagy parts_count jelez)
        def _to_int(v) -> int:
            try:
                return int(v)
            except Exception:
                return 0

        movie_parts_count = _to_int(movie.get("parts_count") or 1)
        any_row_parts_count = any(_to_int(r[5]) > 1 for r in rows)
        any_has_part = any(_to_int(r[1]) > 0 for r in rows)

        if row_type == "film" and not (any_has_part or movie_parts_count > 1 or any_row_parts_count):
            # ugyanaz a cím többször, de nincs part/parts_count jelzés → ne csoportosítsunk
            return

        # Rendezés: ha van explicit part, akkor part szerint, különben id szerint
        if any_has_part:
            rows_sorted = sorted(
                rows,
                key=lambda r: (
                    _to_int(r[1]) if _to_int(r[1]) > 0 else 999999,
                    _to_int(r[0]),
                ),
            )
        else:
            rows_sorted = sorted(rows, key=lambda r: _to_int(r[0]))

        total = 0.0
        parts_rows: list[dict[str, Any]] = []

        # Szintetikus sorszám, ha nincs part
        synth = 1

        for rid, part, year, size, loc, pcount, ecount, duration in rows_sorted:
            part_i = _to_int(part)
            if part_i <= 0:
                part_i = synth
                synth += 1

            parts_rows.append(
                {
                    "id": rid,
                    "part": part_i,
                    "year": year,
                    "size": size,
                    "storage_location": loc,
                    "episodes_count": ecount,
                    "duration": duration,
                }
            )

            gb = _parse_size_text_to_gb(size)
            if gb is not None:
                total += gb

        movie["_parts_rows"] = parts_rows
        movie["_parts_total_gb"] = round(total, 2)
        movie["_parts_count_found"] = len(parts_rows)

        # megjelenítéshez igazítsuk a parts_count-ot is
        if _to_int(movie.get("parts_count") or 1) < len(parts_rows):
            movie["parts_count"] = len(parts_rows)

    except Exception:
        return


def _format_gb(gb: float | None) -> str:
    if gb is None:
        return ""
    # 2 tized, de kulturáltan (23.00 -> 23)
    s = f"{gb:.2f}".rstrip("0").rstrip(".")
    return f"{s} GB"


def _build_parts_lines(movie: Mapping[str, Any]) -> list[str]:
    rows = movie.get("_parts_rows")
    if not isinstance(rows, list) or not rows:
        return []
    lines: list[str] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        part = r.get("part")
        size = (r.get("size") or "").strip()
        loc = (r.get("storage_location") or "").strip()
        part_txt = f"{part}. rész" if part not in (None, "", 0) else "Rész"
        size_txt = size if size else "—"
        loc_txt = loc if loc else "—"
        lines.append(f"{part_txt} — {size_txt} — {loc_txt}")
    return lines


# ------ Segédek vége ------------


# ---------------------------------------------------------------------
# InfoRow
# ---------------------------------------------------------------------


class InfoRow(QWidget):
    """
    Újrafelhasználható egy soros „címke + érték” widget.
    """

    def __init__(
        self,
        label_text: str,
        value_text: str | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("detailsInfoRow")

        self._label = QLabel(label_text)
        self._label.setObjectName("detailsLabel")
        self._label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._label.setFixedWidth(150)

        self._value = QLabel(value_text or "")
        self._value.setObjectName("detailsValue")
        self._value.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self._value.setWordWrap(True)

        self.setAttribute(Qt.WA_StyledBackground, True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 5, 0, 5)
        layout.setSpacing(16)
        layout.addWidget(self._label, 0)
        layout.addWidget(self._value, 1)

    def set_value(self, text: str | None) -> None:
        self._value.setText(text or "")

    def value(self) -> str:
        return self._value.text()


# ---------------------------------------------------------------------
# Tabok
# ---------------------------------------------------------------------


class ModernVideoTab(QWidget):
    def __init__(self, movie: Mapping[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(12)

        layout.addWidget(QLabel("Videóinfók"))

        format_type = movie.get("format_type")
        if format_type:
            layout.addWidget(InfoRow("Felbontás:", str(format_type)))

        container = movie.get("format")
        if container:
            layout.addWidget(InfoRow("Konténer:", str(container)))

        aspect_ratio = movie.get("aspect_ratio")
        if aspect_ratio:
            layout.addWidget(InfoRow("Képarány:", str(aspect_ratio)))

        video_codec = movie.get("video_codec")
        if video_codec:
            layout.addWidget(InfoRow("Videó kodek:", str(video_codec)))

        video_bitrate = movie.get("video_bitrate")
        if video_bitrate:
            layout.addWidget(InfoRow("Bitráta:", str(video_bitrate)))

        frame_rate = movie.get("frame_rate")
        if frame_rate:
            layout.addWidget(InfoRow("Képfrissítés:", str(frame_rate)))

        layout.addStretch(1)


class ModernAudioTab(QWidget):
    def __init__(self, movie: Mapping[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(12)

        layout.addWidget(QLabel("Hang és feliratok"))

        audio_tracks = movie.get("audio_tracks")
        if audio_tracks:
            layout.addWidget(InfoRow("Hang sávok:", str(audio_tracks)))

        subtitle_tracks = movie.get("subtitle_tracks")
        if subtitle_tracks:
            layout.addWidget(InfoRow("Feliratok:", str(subtitle_tracks)))

        layout.addStretch(1)


class ModernDubTab(QWidget):
    """Szinkronhangok fül: főszereplők – színész – magyar hang."""

    def __init__(self, movie: Mapping[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(12)

        title_lbl = QLabel("Szinkronhangok (főszereplők)")
        title_lbl.setObjectName("detailsSectionTitle")
        layout.addWidget(title_lbl)

        rows = parse_dub_voices(movie.get("dub_voices"))
        if not rows:
            hint = QLabel(
                "Nincs megadva szinkronhang.\n"
                "A Szerkesztés… gombbal vihetők fel a főszereplők és magyar hangjuk."
            )
            hint.setObjectName("detailsPartsCell")
            hint.setWordWrap(True)
            layout.addWidget(hint)
            layout.addStretch(1)
            return

        grid = QGridLayout()
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(8)
        for c, h in enumerate(("Szereplő", "Színész", "Magyar hang")):
            hl = QLabel(h)
            hl.setObjectName("detailsPartsHeader")
            grid.addWidget(hl, 0, c)
        for i, r in enumerate(rows, start=1):
            for c, key in enumerate(("character", "actor", "voice")):
                lbl = QLabel(r.get(key) or "—")
                lbl.setObjectName("detailsPartsCell")
                lbl.setTextInteractionFlags(
                    Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
                )
                grid.addWidget(lbl, i, c)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid)
        layout.addStretch(1)


class ModernNotesTab(QWidget):
    """
    Megjegyzések tab:
      - Szerkeszthető QTextEdit
      - Placeholder csak vizuális segítség (nem kerül be tartalomként)
      - get_notes_text() helper a mentéshez
    """

    def __init__(self, movie: Mapping[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._movie = movie

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(12)

        layout.addWidget(QLabel("Megjegyzések"))

        notes_raw = movie.get("notes") or movie.get("comment") or movie.get("remarks") or ""

        self.txt_notes = QTextEdit(self)
        self.txt_notes.setObjectName("detailsNotesEdit")
        self.txt_notes.setReadOnly(False)  # <- ez volt a blokkoló pont
        self.txt_notes.setPlaceholderText("Ide írhatsz megjegyzést ehhez a filmhez/sorozathoz…")
        self.txt_notes.setText(str(notes_raw).strip())
        layout.addWidget(self.txt_notes)

        layout.addStretch(1)

    def get_notes_text(self) -> str:
        """Mentéshez: tisztított notes szöveg (üresen is visszaadhat)."""
        return self.txt_notes.toPlainText().strip()



class ModernNfoTab(QWidget):
    """
    NFO tab:
      - Read-only szövegmező: az importált (és megtisztított) NFO szöveg
      - "Fájl importálása…" gomb: fájlválasztó (.nfo/.txt), beolvasás,
        art-keret eltávolítás, majd azonnali mentés-jelzés (nfo_imported szignál)
    """

    nfo_imported = Signal(str)

    def __init__(self, movie: Mapping[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._movie = movie

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(12)

        layout.addWidget(QLabel("NFO"))

        self.txt_nfo = QTextEdit(self)
        self.txt_nfo.setObjectName("detailsNfoView")
        self.txt_nfo.setReadOnly(True)
        self.txt_nfo.setPlaceholderText("Még nincs importált NFO ehhez a tételhez.")
        self.txt_nfo.setText((movie.get("nfo_text") or "").strip())
        layout.addWidget(self.txt_nfo, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_import_nfo = QPushButton("Fájl importálása…", self)
        self.btn_import_nfo.setObjectName("detailsImportNfoButton")
        self.btn_import_nfo.clicked.connect(self._on_import_clicked)
        btn_row.addWidget(self.btn_import_nfo)
        layout.addLayout(btn_row)

    def _on_import_clicked(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "NFO/leírás fájl kiválasztása",
            "",
            "NFO / szöveges fájlok (*.nfo *.txt);;Minden fájl (*)",
        )
        if not path_str:
            return

        try:
            raw_text = read_nfo_text(Path(path_str))
        except OSError as exc:
            QMessageBox.warning(
                self,
                "Sikertelen import",
                f"A fájl beolvasása nem sikerült:\n{exc}",
            )
            return

        cleaned_text = strip_nfo_art(raw_text)
        self.txt_nfo.setText(cleaned_text)
        self.nfo_imported.emit(cleaned_text)













class ModernTechnicalTab(QWidget):
    TECH_FIELDS = [
        "id",
        "type",
        "part",
        "episode_title",
        "year",
        "end_year",
        "is_completed",
        "is_seasonal",
        "seasonal_label",
        "genre",
        "genre_general",
        "genre_official",
        "storage_location",
        "provider",
        "format_type",
        "format",
        "video_codec",
        "video_bitrate",
        "frame_rate",
        "aspect_ratio",
        "audio_tracks",
        "subtitle_tracks",
    ]

    def __init__(self, movie: Mapping[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(12)

        layout.addWidget(QLabel("Technikai adatok"))

        for key in self.TECH_FIELDS:
            val = movie.get(key)
            if val in (None, "", [], {}):
                continue
            layout.addWidget(InfoRow(f"{key}:", str(val)))

        layout.addStretch(1)


# ---------------------------------------------------------------------
# ModernDetailDialog – egyetlen modern dialógus
# ---------------------------------------------------------------------


class ModernDetailDialog(QDialog):
    edit_requested = Signal(int)
    notes_save_requested = Signal(int, str)
    nfo_import_requested = Signal(int, str)

    def __init__(self, movie: Mapping[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._movie: Mapping[str, Any] = movie
        self._notes_original = ""

        self.setModal(True)
        self.setObjectName("ModernDetailDialog")
        # Az ablak kisebbre is vehető (a tartalom görgethető), kezdőméretét pedig
        # a kijelzőhöz igazítjuk, hogy laptopon is kiférjen.
        self.setMinimumSize(520, 400)
        screen = self.screen().availableGeometry() if self.screen() else None
        w, h = 900, 700
        if screen is not None:
            w = min(w, int(screen.width() * 0.9))
            h = min(h, int(screen.height() * 0.85))
        self.resize(w, h)

        self._init_ui()
        self._populate()

    #   self.setObjectName("infoRow")

    # --- UI váz
    def _init_ui(self) -> None:
        main = QVBoxLayout(self)
        main.setContentsMargins(16, 16, 16, 16)
        main.setSpacing(12)

        # A fejléc (borító, cím, évszám) rögzített; a görgetés fülenként van
        # (lásd _scrolled), így a sáv csak akkor jelenik meg, ha az adott fül
        # tartalma tényleg nem fér ki.
        body = main

        # Top: cover + header
        top = QWidget(self)
        top_lay = QHBoxLayout(top)
        top_lay.setContentsMargins(0, 0, 0, 0)
        top_lay.setSpacing(16)

        # Cover
        self.lbl_cover = QLabel(top)
        self.lbl_cover.setObjectName("detailsCoverLabel")
        self.lbl_cover.setAlignment(Qt.AlignCenter)
        self.lbl_cover.setMinimumSize(150, 220)
        self.lbl_cover.setMaximumSize(175, 255)
        self.lbl_cover.setScaledContents(False)
        self.lbl_cover.setFrameShape(QFrame.NoFrame)
        self.lbl_cover.setStyleSheet("border: none; background: transparent;")

        # Header right
        header = QWidget(top)
        header.setObjectName("detailsHeader")
        header_lay = QVBoxLayout(header)
        header_lay.setContentsMargins(0, 0, 0, 0)
        header_lay.setSpacing(6)

        self.lbl_title = QLabel()
        self.lbl_title.setObjectName("detailsTitle")
        self.lbl_title.setWordWrap(True)
        self.lbl_title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.lbl_title.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        meta = QHBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(8)

        self.lbl_type = QLabel()
        self.lbl_type.setObjectName("detailsTypeLabel")

        self.lbl_year = QLabel()
        self.lbl_year.setObjectName("detailsYearLabel")

        self.lbl_seasonal = QLabel()
        self.lbl_seasonal.setObjectName("detailsSeasonalBadge")
        self.lbl_seasonal.setVisible(False)

        meta.addWidget(self.lbl_type)
        meta.addWidget(self.lbl_year)
        meta.addWidget(self.lbl_seasonal)
        meta.addStretch(1)

        header_lay.addWidget(self.lbl_title)
        header_lay.addLayout(meta)
        header_lay.addStretch(1)

        top_lay.addWidget(self.lbl_cover, 0)
        top_lay.addWidget(header, 1)
        body.addWidget(top)

        # Separator
        line = QFrame(self)
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        line.setObjectName("detailsHeaderLine")
        body.addWidget(line)

        # Tabs
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("detailsTabs")
        body.addWidget(self.tabs, 1)

        # Bottom buttons
        bottom = QWidget(self)
        bottom_lay = QHBoxLayout(bottom)
        bottom_lay.setContentsMargins(0, 12, 0, 0)
        bottom_lay.setSpacing(8)
        bottom_lay.addStretch(1)

        self.btn_edit = QPushButton("Szerkesztés…", bottom)
        self.btn_edit.setObjectName("detailsEditButton")
        self.btn_edit.clicked.connect(self._on_edit_clicked)

        self.btn_save_notes = QPushButton("Mentés", bottom)
        self.btn_save_notes.setObjectName("detailsSaveButton")
        self.btn_save_notes.clicked.connect(self._on_save_notes_clicked)

        self.btn_close = QPushButton("Bezárás", bottom)
        self.btn_close.setObjectName("detailsCloseButton")
        self.btn_close.clicked.connect(self._on_close_clicked)

        bottom_lay.addWidget(self.btn_save_notes)
        bottom_lay.addWidget(self.btn_edit)
        bottom_lay.addWidget(self.btn_close)
        main.addWidget(bottom)

        # --- Frissülést jelző státusz-üzenet (szerkesztés utáni populate alatt) ---
        self.lbl_refresh_status = QLabel("Kis türelmet, az oldal frissül…", self)
        self.lbl_refresh_status.setObjectName("refreshStatusBanner")
        self.lbl_refresh_status.setAlignment(Qt.AlignCenter)
        self.lbl_refresh_status.setVisible(False)
        main.addWidget(self.lbl_refresh_status)

    @staticmethod
    def _scrolled(page: QWidget) -> QScrollArea:
        """Egy fül tartalma görgethető területben; a sáv csak szükség esetén látszik."""
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(page)
        return area

    # --- Tartalom feltöltés

    def _populate(self) -> None:
        m = self._movie

        title = (m.get("title") or "Ismeretlen cím").strip()
        episode_title = (m.get("episode_title") or "").strip()
        display_title = f"{title} – {episode_title}" if episode_title else title
        self.lbl_title.setText(display_title)

        self.lbl_type.setText(_human_type(m))

        year = m.get("year")
        end_year = m.get("end_year")
        if year and end_year and end_year != year:
            self.lbl_year.setText(f"{year} – {end_year}")
        elif year:
            self.lbl_year.setText(str(year))
        else:
            self.lbl_year.setText("Nincs megadva")

        seasonal = _build_seasonal_label(m)
        if seasonal:
            self.lbl_seasonal.setText(seasonal)
            self.lbl_seasonal.setVisible(True)
        else:
            self.lbl_seasonal.setVisible(False)

        # Cover
        pm = _load_cover_pixmap(m)
        self.lbl_cover.setPixmap(QPixmap())

        if pm is None:
            self.lbl_cover.setText("Nincs borítókép")
        else:
            self.lbl_cover.setText("")
            scaled = pm.scaled(
                self.lbl_cover.size(),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
            self.lbl_cover.setPixmap(scaled)

        # Tabs – mindig újraépítjük tisztán
        self.tabs.clear()

        self.tab_overview = self._build_overview_tab(m)
        self.tab_video = ModernVideoTab(m, parent=self.tabs)
        self.tab_audio = ModernAudioTab(m, parent=self.tabs)
        self.tab_dub = ModernDubTab(m, parent=self.tabs)
        self.tab_notes = ModernNotesTab(m, parent=self.tabs)

        self.tabs.addTab(self._scrolled(self.tab_overview), "Áttekintés")
        self.tabs.addTab(self._scrolled(self.tab_video), "Videó")
        self.tabs.addTab(self._scrolled(self.tab_audio), "Hang / felirat")
        self.tabs.addTab(self._scrolled(self.tab_dub), "Szinkronhangok")
        self.tabs.addTab(self._scrolled(self.tab_notes), "Megjegyzés")
        self.tab_nfo = ModernNfoTab(m, parent=self.tabs)
        self.tabs.addTab(self.tab_nfo, "NFO")
        self.tab_nfo.nfo_imported.connect(self._on_nfo_imported)

        if DEV_MODE:
            self.tab_tech = ModernTechnicalTab(m, parent=self.tabs)
            self.tabs.addTab(self._scrolled(self.tab_tech), "Technikai adatok")

        self._notes_original = self.tab_notes.get_notes_text()

        # Title bar
        self.setWindowTitle(f"Részletek – {title}")

    def _build_overview_tab(self, movie: Mapping[str, Any]) -> QWidget:
        tab = QWidget(self.tabs)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(0)

        # Csak a ténylegesen hasznos összefoglaló mezők
        def add(label: str, key: str) -> None:
            val = movie.get(key)
            if val in (None, "", [], {}):
                return
            layout.addWidget(InfoRow(label, str(val)))

        add("Eredeti cím:", "orig_title")
        add("Műfaj (általános):", "genre_general")
        add("Műfaj (részletes):", "genre_official")
        if not (movie.get("genre_general") or movie.get("genre_official")):
            add("Műfaj:", "genre")

        # Időtartam: többrészesnél a részek összege (részenként a táblázatban),
        # egyébként a sor saját időtartama.
        part_durations = [
            str(r.get("duration") or "").strip()
            for r in (movie.get("_parts_rows") or [])
            if isinstance(r, dict)
        ]
        has_part_durations = any(part_durations)
        if (movie.get("type") or "").strip().lower() == "sorozat":
            pass  # sorozatnál nincs időtartam, csak évadok (méret, tároló)
        elif has_part_durations:
            mins = [m for m in (parse_duration_minutes(d) for d in part_durations) if m]
            if mins:
                layout.addWidget(InfoRow("Össz. időtartam:", format_duration(sum(mins))))
        else:
            duration_txt = format_duration(movie.get("duration"))
            if duration_txt:
                layout.addWidget(InfoRow("Időtartam:", duration_txt))

        # Összméret: ha többrészes (régi modell: több sor, part-tal), akkor az összeget mutassuk
        parts_total = movie.get("_parts_total_gb")
        total_size_gb = movie.get("total_size_gb")

        def _format_gb(gb) -> str:
            try:
                v = float(gb)
            except Exception:
                return ""
            s = f"{v:.2f}".rstrip("0").rstrip(".")
            return f"{s} GB"

        if parts_total not in (None, "", 0):
            layout.addWidget(InfoRow("Összméret:", _format_gb(parts_total)))
        elif total_size_gb not in (None, "", 0):
            layout.addWidget(InfoRow("Összméret:", _format_gb(total_size_gb)))
        else:
            add("Összméret:", "size")

        # Részek listázása (ha van)
        parts_rows = movie.get("_parts_rows")
        if isinstance(parts_rows, list) and parts_rows:
            box = QFrame(tab)
            box.setObjectName("detailsPartsBox")
            box_lay = QVBoxLayout(box)
            box_lay.setContentsMargins(0, 8, 0, 8)
            box_lay.setSpacing(8)

            is_series = (movie.get("type") or "").strip().lower() == "sorozat"
            unit = "Évad" if is_series else "Rész"

            title_lbl = QLabel("Évadok" if is_series else "Részek")
            title_lbl.setObjectName("detailsSectionTitle")
            box_lay.addWidget(title_lbl)

            grid = QGridLayout()
            grid.setHorizontalSpacing(28)
            grid.setVerticalSpacing(8)

            # Időtartam oszlop csak filmnél van; sorozatnál évadonként
            # csak a méret és a tároló számít.
            show_duration = not is_series
            headers = [
                unit,
                *(["Részek"] if is_series else []),
                *(["Időtartam"] if show_duration else []),
                "Méret",
                "Tároló",
                "TV",
            ]
            for c, h in enumerate(headers):
                hl = QLabel(h)
                hl.setObjectName("detailsPartsHeader")
                grid.addWidget(hl, 0, c)

            def cell(text: str, name: str = "detailsPartsCell") -> QLabel:
                lbl = QLabel(text)
                lbl.setObjectName(name)
                lbl.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
                return lbl

            row_i = 1
            for r in parts_rows:
                if not isinstance(r, dict):
                    continue
                part = r.get("part")
                size = (r.get("size") or "").strip()
                loc = (r.get("storage_location") or "").strip()
                tv = r.get("_tv_playable")
                ep = r.get("episodes_count")

                col = 0
                grid.addWidget(cell(f"{part}." if part not in (None, "", 0) else "—"), row_i, col)
                col += 1
                if is_series:
                    grid.addWidget(cell(str(ep) if ep not in (None, "", 0) else "—"), row_i, col)
                    col += 1
                if show_duration:
                    grid.addWidget(cell(format_duration(r.get("duration")) or "—"), row_i, col)
                    col += 1
                grid.addWidget(cell(size or "—"), row_i, col)
                col += 1
                grid.addWidget(cell(loc or "—"), row_i, col)
                col += 1
                tv_txt = "—" if tv is None else ("Igen" if tv else "Nem")
                tv_name = "detailsTvYes" if tv else "detailsPartsCell"
                grid.addWidget(cell(tv_txt, tv_name), row_i, col)
                row_i += 1

            grid.setColumnStretch(len(headers), 1)
            box_lay.addLayout(grid)
            layout.addWidget(box)

        # Csoportnál (részek/évadok) a tárolás és a TV-s jelzés a táblázatban van.
        has_parts_table = isinstance(parts_rows, list) and bool(parts_rows)
        if not has_parts_table:
            add("Tárolás / hely:", "storage_location")

        tv_playable = movie.get("_tv_playable")
        if tv_playable is not None and not has_parts_table:
            layout.addWidget(InfoRow("Lejátszható TV-n:", "Igen" if tv_playable else "Nem"))

        add("Szolgáltató:", "provider")
        add("Rendező:", "director")
        add("Szereplők:", "actors")
        add("IMDB:", "imdb")

        if movie.get("watched"):
            layout.addWidget(InfoRow("Megnézve:", "Igen"))
        else:
            layout.addWidget(InfoRow("Megnézve:", "Nem"))

        rating = movie.get("rating")
        if rating not in (None, "", 0):
            layout.addWidget(InfoRow("Értékelés:", f"{rating} / 10"))

        # Csak sorozatnál van értelme. (Filmnél a szerkesztő mentése 0-t ír az
        # is_completed mezőbe, ezért a típusra is szűrni kell.)
        is_completed = movie.get("is_completed")
        is_series_row = (movie.get("type") or "").strip().lower() == "sorozat"
        if is_series_row and is_completed is not None and is_completed != "":
            layout.addWidget(
                InfoRow(
                    "Befejezett sorozat:",
                    "Igen" if bool(is_completed) else "Nem",
                )
            )

        layout.addStretch(1)
        return tab

    def show_refresh_status(self) -> None:
        """Azonnal megjeleníti a 'Kis türelmet, az oldal frissül…' üzenetet,
        és rákényszeríti a kirajzolást, mielőtt a hívó folytatná a (blokkoló)
        adatfrissítést (_populate() / kártyák újraépítése)."""
        self.lbl_refresh_status.setVisible(True)
        self.lbl_refresh_status.repaint()
        self._refresh_status_started_at = QDateTime.currentMSecsSinceEpoch()
        QApplication.processEvents()

    def hide_refresh_status(self, minimum_visible_ms: int = 5000) -> None:
        """Elrejti a frissülést jelző üzenetet.

        Ha a show_refresh_status() óta még nem telt el minimum_visible_ms
        (alapból 5 mp), addig kivárunk, hogy az üzenet ne tűnjön el
        villanásszerűen egy gyors frissítésnél – a felhasználó mindig
        biztosan lássa, amíg az adat/kép ténylegesen frissül."""
        started_at = getattr(self, "_refresh_status_started_at", None)
        if started_at is not None:
            elapsed = QDateTime.currentMSecsSinceEpoch() - started_at
            remaining = minimum_visible_ms - elapsed
            if remaining > 0:
                QTimer.singleShot(remaining, lambda: self.lbl_refresh_status.setVisible(False))
                return

        self.lbl_refresh_status.setVisible(False)

    # --- Edit signal

    def _on_edit_clicked(self) -> None:
        movie_id = self._movie.get("id")
        if movie_id is None:
            return
        try:
            self.edit_requested.emit(int(movie_id))
        except (TypeError, ValueError):
            return

    def _current_notes_text(self) -> str:
        if not hasattr(self, "tab_notes") or self.tab_notes is None:
            return ""
        return self.tab_notes.get_notes_text()

    def _has_unsaved_changes(self) -> bool:
        return self._current_notes_text() != self._notes_original

    def _on_close_clicked(self) -> None:
        self.reject()

    def _on_save_notes_clicked(self) -> None:
        movie_id = self._movie.get("id")
        if movie_id is None:
            return
        try:
            mid = int(movie_id)
        except (TypeError, ValueError):
            return

        # Notes tab biztosan létezik a _populate() után, de legyen védett
        if not hasattr(self, "tab_notes") or self.tab_notes is None:
            return

        notes = self.tab_notes.get_notes_text()

        # Külső mentést kérünk (MainWindow / DB réteg)
        self.notes_save_requested.emit(mid, notes)

        self._notes_original = notes
        self.accept()


    def _on_nfo_imported(self, text: str) -> None:
        movie_id = self._movie.get("id")
        if movie_id is None:
            return
        try:
            mid = int(movie_id)
        except (TypeError, ValueError):
            return
        self.nfo_import_requested.emit(mid, text)

    def reject(self) -> None:
        if self._has_unsaved_changes():
            reply = QMessageBox.warning(
                self,
                "Nem mentett módosítások",
                (
                    "Vannak nem mentett módosítások a megjegyzésben.\n\n"
                    "Biztosan bezárod mentés nélkül?"
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )

            if reply != QMessageBox.StandardButton.Yes:
                return

        super().reject()


# ---------------------------------------------------------------------
# Egységes belépési pont
# ---------------------------------------------------------------------


def open_details_dialog(parent: QWidget, movie: dict, *, style: str = "modern") -> None:
    real_parent = parent.window() if hasattr(parent, "window") else parent

    movie_copy = dict(movie)
    _enrich_movie_with_parts(real_parent, movie_copy)

    if "_parts_rows" in movie_copy:
        print(
            "[DETAILS enrich]",
            movie_copy.get("title"),
            "rows=",
            len(movie_copy.get("_parts_rows", [])),
            "total=",
            movie_copy.get("_parts_total_gb"),
        )
    else:
        print(
            "[DETAILS enrich] skipped",
            movie_copy.get("title"),
            "type=",
            (movie_copy.get("type") or "").strip(),
        )

    dbm_for_tv = getattr(real_parent, "dbm", None)
    if dbm_for_tv is not None:
        try:
            movie_copy["_tv_playable"] = dbm_for_tv.tv_playable_for(
                movie_copy.get("storage_location") or ""
            )
            for pr in movie_copy.get("_parts_rows") or []:
                if isinstance(pr, dict):
                    pr["_tv_playable"] = dbm_for_tv.tv_playable_for(
                        pr.get("storage_location") or ""
                    )
        except Exception:
            movie_copy["_tv_playable"] = None

    dlg = ModernDetailDialog(movie_copy, parent=real_parent)

    # Referencia eltárolása, hogy a main_window (on_edit_item_from_list)
    # a hosszú reload_data() köré tudja tenni a show/hide_refresh_status()
    # hívásokat – ott tudjuk pontosan, mikor kezdődik/ér véget az újraépítés.
    real_parent._active_details_dialog = dlg

    edit_cb = getattr(real_parent, "on_edit_item_from_list", None)
    if callable(edit_cb):

        def handle_edit_requested(movie_id: int) -> None:
            changed = edit_cb(movie_id)

            if not changed:
                return

            dbm = getattr(real_parent, "dbm", None)
            if dbm is None:
                return

            updated_movie = dbm.get_by_id(movie_id)
            if not updated_movie:
                return

            updated_movie_copy = dict(updated_movie)
            _enrich_movie_with_parts(real_parent, updated_movie_copy)

            dlg._movie = updated_movie_copy
            dlg._populate()

        dlg.edit_requested.connect(handle_edit_requested)

    notes_cb = getattr(real_parent, "on_save_notes_from_details", None)
    if callable(notes_cb):
        dlg.notes_save_requested.connect(notes_cb)

    nfo_cb = getattr(real_parent, "on_save_nfo_from_details", None)
    if callable(nfo_cb):
        dlg.nfo_import_requested.connect(nfo_cb)

    try:
        dlg.exec()
    finally:
        if getattr(real_parent, "_active_details_dialog", None) is dlg:
            real_parent._active_details_dialog = None
