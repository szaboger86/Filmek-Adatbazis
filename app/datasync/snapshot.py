"""Az adatbázis szöveges pillanatképe és a háromutas, filmenkénti összefésülés.

A szinkron nem a bináris movies.db-t viszi fel a GitHubra, hanem egy szöveges
pillanatképet (filmek.json): táblánként a sorok, soronként egy JSON-sor. Így
- a git-történet kicsi marad (csak a megváltozott sorok kerülnek bele),
- látszik, mi változott,
- és két gép változásai filmenként összefésülhetők.

Összefésülés (merge): három változatból dolgozik:
  base   – a legutóbbi közös állapot (amit mindkét gép látott),
  local  – ezen a gépen most,
  remote – a másik gépről (GitHubról) jött.
Soronként (az `id` alapján): ha csak az egyik oldal változtatott, az a változás
marad. Ha mindkettő ugyanazt a filmet módosította, mezőnként fésül: ütközés csak
akkor van, ha ugyanazt a mezőt mindkét gépen MÁSRA írták át (vagy az egyik
oldalon törölték, a másikon módosították). Ha mindkét gép új filmet vett fel
ugyanazzal az azonosítóval, mindkettő megmarad: a másik gépé új azonosítót kap.

Ez a modul nem használ Qt-t és gitet – önállóan tesztelhető.
"""

from __future__ import annotations

import base64
import json
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any

FORMAT_VERSION = 1
DATA_FILE = "filmek.json"

# Csak ezeket a táblákat visszük át: amiket a program ténylegesen használ. (Régi
# adatbázisokban maradhattak régi, már nem használt táblák – pl. locations,
# movie_storage –, ezek helyben maradnak, nem utaznak.) Új tábla esetén ide kell felvenni.
SYNC_TABLES = ("movies", "storages")

# Ezekben a táblákban az új sorok azonosítója átszámozható, ha két gép ugyanazzal
# az id-val vett fel mást (nincs rájuk mutató idegen kulcs).
RENUMBER_TABLES = {"movies", "storages"}

KEY = "id"


class SnapshotError(Exception):
    """A pillanatkép nem olvasható vagy nem illik ehhez a programverzióhoz."""


# ------------------------------------------------------------------ export / import


def _encode(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"__b64__": base64.b64encode(value).decode("ascii")}
    return value


def _decode(value: Any) -> Any:
    if isinstance(value, dict) and "__b64__" in value:
        return base64.b64decode(value["__b64__"])
    return value


def _user_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    return [r[0] for r in rows if r[0] in SYNC_TABLES]


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]


def export_db(conn: sqlite3.Connection) -> dict:
    """Az adatbázis tartalma pillanatkép-szótárként (a kapcsolatot nem módosítja)."""
    tables: dict[str, dict] = {}
    for table in _user_tables(conn):
        cols = _columns(conn, table)
        order = f'ORDER BY "{KEY}"' if KEY in cols else "ORDER BY rowid"
        cur = conn.execute(f'SELECT * FROM "{table}" {order}')
        names = [d[0] for d in cur.description]
        rows = [{n: _encode(v) for n, v in zip(names, row)} for row in cur.fetchall()]
        tables[table] = {"columns": cols, "rows": rows}
    return {"format": FORMAT_VERSION, "tables": tables}


def dumps(data: dict) -> str:
    """Pillanatkép szövegként: soronként egy adatsor, hogy a git-diff kicsi és olvasható legyen."""
    out = ["{", f'  "format": {int(data.get("format", FORMAT_VERSION))},', '  "tables": {']
    tables = data.get("tables", {})
    for t_index, (name, table) in enumerate(sorted(tables.items())):
        out.append(f"    {json.dumps(name, ensure_ascii=False)}: {{")
        out.append(f'      "columns": {json.dumps(sorted(table["columns"]), ensure_ascii=False)},')
        rows = table["rows"]
        if not rows:
            out.append('      "rows": []')
        else:
            out.append('      "rows": [')
            for r_index, row in enumerate(rows):
                comma = "," if r_index < len(rows) - 1 else ""
                out.append("        " + json.dumps(row, ensure_ascii=False, sort_keys=True) + comma)
            out.append("      ]")
        out.append("    }" + ("," if t_index < len(tables) - 1 else ""))
    out.append("  }")
    out.append("}")
    return "\n".join(out) + "\n"


def loads(text: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise SnapshotError(f"A pillanatkép sérült (nem érvényes JSON): {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("tables"), dict):
        raise SnapshotError("A pillanatkép szerkezete ismeretlen.")
    if int(data.get("format", 0)) > FORMAT_VERSION:
        raise SnapshotError(
            "A pillanatképet egy újabb programverzió készítette. "
            "Frissítsd a Filmek Adatbázist ezen a gépen is."
        )
    return data


_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def check_compatible(conn: sqlite3.Connection, data: dict) -> list[tuple[str, str]]:
    """Hiba, ha a pillanatképben itt ismeretlen tábla van. Az ismeretlen MEZŐK (egy másik
    programverzió új oszlopai) nem hibák: ezeket az apply_to_db felveszi, hogy az értékük
    megmaradjon, és a következő feltöltéskor a másik gépről se tűnjön el.
    Vissza: a felveendő (tábla, oszlop) párok."""
    local = set(_user_tables(conn))
    to_add: list[tuple[str, str]] = []
    for name, table in data.get("tables", {}).items():
        if name not in local:
            raise SnapshotError(
                f"A másik gép adataiban van egy itt ismeretlen tábla ({name}). "
                "Frissítsd a Filmek Adatbázist ezen a gépen is."
            )
        have = set(_columns(conn, name))
        for col in table.get("columns", []):
            if col in have:
                continue
            if not _IDENT_RE.match(str(col)):
                raise SnapshotError(f"Érvénytelen mezőnév a másik gép adataiban: {col!r}")
            to_add.append((name, col))
    return to_add


def apply_to_db(conn: sqlite3.Connection, data: dict) -> None:
    """A pillanatkép beírása az adatbázisba (a benne szereplő táblák teljes cseréje), egy
    tranzakcióban. Ha bármi hibás, semmi nem változik."""
    to_add = check_compatible(conn, data)
    conn.commit()  # ne maradjon félkész tranzakció a kapcsolaton
    try:
        conn.execute("BEGIN")
        conn.execute("PRAGMA defer_foreign_keys = ON")
        for name, col in to_add:
            conn.execute(f'ALTER TABLE "{name}" ADD COLUMN "{col}"')
        for name, table in data.get("tables", {}).items():
            cols = [c for c in _columns(conn, name)]
            conn.execute(f'DELETE FROM "{name}"')
            for row in table.get("rows", []):
                use = [c for c in cols if c in row]
                if not use:
                    continue
                col_sql = ", ".join(f'"{c}"' for c in use)
                marks = ", ".join("?" for _ in use)
                conn.execute(
                    f'INSERT INTO "{name}" ({col_sql}) VALUES ({marks})',
                    [_decode(row[c]) for c in use],
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def movie_count(data: dict | None) -> int:
    if not data:
        return 0
    return len(data.get("tables", {}).get("movies", {}).get("rows", []))


def cover_refs(data: dict | None) -> list[str]:
    """A filmekhez tartozó borítóképek útvonalai (ahogy az adatbázisban állnak)."""
    if not data:
        return []
    rows = data.get("tables", {}).get("movies", {}).get("rows", [])
    seen: list[str] = []
    for row in rows:
        path = row.get("cover_path")
        if isinstance(path, str) and path.strip() and path not in seen:
            seen.append(path.strip())
    return seen


# ------------------------------------------------------------------ összefésülés


@dataclass
class Conflict:
    """Egy ütköző sor (film / tároló): mindkét gépen másképp módosították."""

    table: str
    key: Any
    label: str  # emberi nyelven (pl. a film címe)
    fields: list[str]  # ütköző mezők; üres: az egyik oldalon törölték
    local: dict | None
    remote: dict | None

    @property
    def deleted_side(self) -> str | None:
        if self.local is None:
            return "local"
        if self.remote is None:
            return "remote"
        return None


@dataclass
class MergeResult:
    data: dict
    conflicts: list[Conflict] = field(default_factory=list)
    renumbered: list[str] = field(default_factory=list)  # új azonosítót kapott sorok (leírás)
    changed_from_remote: int = 0  # hány sor jött / változott a másik gép miatt


def row_label(table: str, row: dict | None) -> str:
    if not row:
        return "?"
    if table == "movies":
        title = str(row.get("title") or "(cím nélkül)")
        extra = []
        if row.get("part"):
            extra.append(f"{row['part']}. rész/évad")
        if row.get("year"):
            extra.append(str(row["year"]))
        return title + (f" ({', '.join(extra)})" if extra else "")
    if table == "storages":
        return f"Tároló: {row.get('name') or '?'}"
    return f"{table} #{row.get(KEY, '?')}"


def _index(table: dict | None) -> dict:
    if not table:
        return {}
    return {row.get(KEY): row for row in table.get("rows", [])}


def _norm(value: Any) -> str:
    return " ".join(str(value if value is not None else "").casefold().split())


def _natural_key(table: str, row: dict) -> tuple:
    """Mi azonosít egy tételt az id nélkül. Filmeknél a cím és a rész mellett az epizódcím és
    az év is számít: egy cím alatt több sor is lehet (pl. „Grimm mesék” epizódjai)."""
    if table == "movies":
        return tuple(_norm(row.get(c)) for c in ("type", "title", "part", "episode_title", "year"))
    return (_norm(row.get("name")),)


def _content_key(row: dict) -> str:
    return json.dumps(
        {k: v for k, v in row.items() if k != KEY}, ensure_ascii=False, sort_keys=True
    )


def _pair_by_natural_key(table: str, local: dict, remote: dict) -> tuple[dict, list[dict]]:
    """Első bekötés (nincs közös előzmény): a másik gép sorai a helyi azonosítókra igazítva.
    Sorrendben: 1. ugyanaz az id és ugyanaz a tétel, 2. tartalmilag azonos sor,
    3. ugyanaz a tétel (természetes kulcs) – ezeknél a mezők összefésülődnek.
    A párosíthatatlan sor megtartja az id-ját, ha az itt szabad, különben átszámozódik."""
    paired: dict = {}
    free_local = dict(local)  # még párosítatlan helyi sorok
    pending: list[dict] = []

    for key, row in remote.items():
        mine = free_local.get(key)
        # Ugyanaz az id és ugyanaz a cím (típus, rész): ugyanaz a tétel, akkor is, ha
        # közben pl. az évét javították – a mezők összefésülődnek
        if mine is not None and _natural_key(table, mine)[:3] == _natural_key(table, row)[:3]:
            paired[key] = row
            del free_local[key]
        else:
            pending.append(row)

    def match(rows: list[dict], keyfn) -> list[dict]:
        index: dict = {}
        for k, r in free_local.items():
            index.setdefault(keyfn(r), []).append(k)
        rest = []
        for row in rows:
            candidates = index.get(keyfn(row))
            if candidates:
                k = candidates.pop(0)
                del free_local[k]
                paired[k] = dict(row, **{KEY: k})
            else:
                rest.append(row)
        return rest

    pending = match(pending, _content_key)
    pending = match(pending, lambda r: _natural_key(table, r))

    renumber: list[dict] = []
    for row in pending:
        key = row.get(KEY)
        if key in local or key in paired:
            renumber.append(row)
        else:
            paired[key] = row
    return paired, renumber


def _merge_fields(
    base: dict | None, local: dict, remote: dict, cols: list[str], prefer: str | None
) -> tuple[dict, list[str]]:
    """Mezőnkénti összefésülés. base=None: nincs közös előzmény – ilyenkor az egyik
    oldalon üres mező nem ütközés, a kitöltött érték marad."""
    merged: dict = {}
    conflicts: list[str] = []
    for col in cols:
        lv, rv = local.get(col), remote.get(col)
        if base is None:
            if lv == rv or rv in (None, ""):
                value = lv
            elif lv in (None, ""):
                value = rv
            else:
                conflicts.append(col)
                value = rv if prefer == "remote" else lv
            if col in local or col in remote:
                merged[col] = value
            continue
        b = base.get(col)
        if lv == rv:
            value = lv
        elif lv == b:
            value = rv
        elif rv == b:
            value = lv
        else:
            conflicts.append(col)
            value = rv if prefer == "remote" else lv
        if col in local or col in remote:
            merged[col] = value
    return merged, conflicts


def _merge_keyed(
    name: str,
    b_t: dict | None,
    l_t: dict,
    r_t: dict,
    has_base: bool,
    prefer: str | None,
    result: MergeResult,
) -> dict:
    cols = list(l_t.get("columns", []))
    cols += [c for c in r_t.get("columns", []) if c not in cols]
    base, local, remote = _index(b_t), _index(l_t), _index(r_t)

    rows: dict = {}
    to_renumber: list[dict] = []
    if not has_base and name in RENUMBER_TABLES:
        # Első bekötés, mindkét gépen van adat, közös előzmény nélkül: az azonosítók
        # véletlenül egyezhetnek. A sorokat ezért a természetes kulcsuk (cím / név)
        # párosítja: ugyanaz a film más id-val is ugyanaz, más film ugyanazzal az
        # id-val pedig új azonosítót kap – így egyik gép filmje sem vész el.
        remote, to_renumber = _pair_by_natural_key(name, local, remote)

    keys = (
        list(local)
        + [k for k in remote if k not in local]
        + [k for k in base if k not in local and k not in remote]
    )
    for key in keys:
        b, lv, rv = base.get(key), local.get(key), remote.get(key)
        if lv == rv:
            value = lv
        elif b is None and has_base and lv is not None and rv is not None:
            # Mindkét gép új sort vett fel ugyanazzal az azonosítóval
            if name in RENUMBER_TABLES:
                value = lv
                to_renumber.append(rv)
            else:
                value, fields = _merge_fields({}, lv, rv, cols, prefer)
                if fields:
                    result.conflicts.append(
                        Conflict(name, key, row_label(name, lv), fields, lv, rv)
                    )
        elif b is not None and lv == b:
            value = rv
            result.changed_from_remote += 1
        elif b is not None and rv == b:
            value = lv
        elif lv is None or rv is None:
            if b is None:
                # Csak az egyik oldalon létezik, és nincs közös előzmény: új sor
                value = lv if lv is not None else rv
                if lv is None:
                    result.changed_from_remote += 1
            else:
                # Az egyik gépen törölték, a másikon módosították
                result.conflicts.append(Conflict(name, key, row_label(name, lv or rv), [], lv, rv))
                value = rv if prefer == "remote" else lv
        else:
            value, fields = _merge_fields(b if has_base else None, lv, rv, cols, prefer)
            if fields:
                result.conflicts.append(Conflict(name, key, row_label(name, lv), fields, lv, rv))
            if value != lv:
                result.changed_from_remote += 1
        if value is not None:
            rows[key] = value

    if to_renumber:
        used = [k for k in list(rows) + list(base) + list(remote) if isinstance(k, int)]
        next_id = max(used, default=0) + 1
        for row in to_renumber:
            new_row = dict(row)
            new_row[KEY] = next_id
            rows[next_id] = new_row
            result.renumbered.append(row_label(name, row))
            result.changed_from_remote += 1
            next_id += 1

    def sort_key(k):
        return (0, k) if isinstance(k, int) else (1, str(k))

    return {"columns": cols, "rows": [rows[k] for k in sorted(rows, key=sort_key)]}


def _row_id(row: dict) -> str:
    return json.dumps(row, ensure_ascii=False, sort_keys=True)


def _merge_set(b_t: dict | None, l_t: dict, r_t: dict) -> dict:
    """Azonosító nélküli tábla: sorhalmazként fésül (ütközés nem lehet)."""
    base = {_row_id(r) for r in (b_t or {}).get("rows", [])}
    local = {_row_id(r): r for r in l_t.get("rows", [])}
    remote = {_row_id(r): r for r in r_t.get("rows", [])}
    keep = [k for k in local if k in remote or k not in base]
    keep += [k for k in remote if k not in local and k not in base]
    cols = list(l_t.get("columns", []))
    cols += [c for c in r_t.get("columns", []) if c not in cols]
    return {"columns": cols, "rows": [local.get(k) or remote[k] for k in keep]}


def merge(base: dict | None, local: dict, remote: dict, prefer: str | None = None) -> MergeResult:
    """Háromutas összefésülés. prefer: ütközésnél "local" / "remote" változata marad
    (None: ideiglenesen a helyi, és a conflicts lista mondja meg, hol kell dönteni)."""
    result = MergeResult(data={"format": FORMAT_VERSION, "tables": {}})
    has_base = base is not None
    b_tables = (base or {}).get("tables", {})
    l_tables = local.get("tables", {})
    r_tables = remote.get("tables", {})
    for name in sorted((set(l_tables) | set(r_tables)) & set(SYNC_TABLES)):
        l_t, r_t = l_tables.get(name), r_tables.get(name)
        if l_t is None or r_t is None:
            # Az egyik gép programverziójában nincs meg ez a tábla: a meglévőt nem bántjuk
            result.data["tables"][name] = l_t if l_t is not None else r_t
            continue
        b_t = b_tables.get(name)
        keyed = KEY in l_t.get("columns", []) and KEY in r_t.get("columns", [])
        if keyed:
            result.data["tables"][name] = _merge_keyed(
                name, b_t, l_t, r_t, has_base, prefer, result
            )
        else:
            result.data["tables"][name] = _merge_set(b_t, l_t, r_t)
    return result


def same_content(a: dict | None, b: dict | None) -> bool:
    if a is None or b is None:
        return a is b
    return dumps(a) == dumps(b)
