"""Az adatszinkron tesztjei (app/datasync): összefésülés és két „gép” egy helyi
(bare) git-tárolón keresztül – hálózat és GitHub nélkül.

Futtatás a projekt gyökeréből:
    python3 -m unittest tests.test_datasync -v
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
sys.path.insert(0, str(APP))

from datasync import engine, snapshot  # noqa: E402
from db.database_manager import DatabaseManager  # noqa: E402


def _table(rows, cols=("id", "title", "year", "notes")):
    return {"columns": list(cols), "rows": rows}


def _snap(movies):
    return {"format": 1, "tables": {"movies": _table(movies)}}


def _m(id_, title, year=2000, notes=None):
    return {"id": id_, "title": title, "year": year, "notes": notes}


class MergeTests(unittest.TestCase):
    def test_different_fields_of_same_movie_merge(self):
        base = _snap([_m(1, "Alien", 1979)])
        local = _snap([_m(1, "Alien", 1979, notes="jó")])
        remote = _snap([_m(1, "Alien – A nyolcadik utas", 1979)])
        res = snapshot.merge(base, local, remote)
        self.assertEqual(res.conflicts, [])
        row = res.data["tables"]["movies"]["rows"][0]
        self.assertEqual(row["title"], "Alien – A nyolcadik utas")
        self.assertEqual(row["notes"], "jó")

    def test_same_field_conflict_and_prefer(self):
        base = _snap([_m(1, "Alien", 1979)])
        local = _snap([_m(1, "Alien", 1980)])
        remote = _snap([_m(1, "Alien", 1981)])
        res = snapshot.merge(base, local, remote)
        self.assertEqual(len(res.conflicts), 1)
        self.assertEqual(res.conflicts[0].fields, ["year"])
        self.assertEqual(res.data["tables"]["movies"]["rows"][0]["year"], 1980)
        res = snapshot.merge(base, local, remote, prefer="remote")
        self.assertEqual(res.data["tables"]["movies"]["rows"][0]["year"], 1981)

    def test_both_added_same_id_renumbers(self):
        base = _snap([_m(1, "Alien")])
        local = _snap([_m(1, "Alien"), _m(2, "Batman")])
        remote = _snap([_m(1, "Alien"), _m(2, "Cobra")])
        res = snapshot.merge(base, local, remote)
        self.assertEqual(res.conflicts, [])
        titles = {r["id"]: r["title"] for r in res.data["tables"]["movies"]["rows"]}
        self.assertEqual(titles, {1: "Alien", 2: "Batman", 3: "Cobra"})

    def test_delete_unchanged_and_delete_vs_edit(self):
        base = _snap([_m(1, "Alien"), _m(2, "Batman")])
        local = _snap([_m(2, "Batman", notes="x")])  # 1 törölve, 2 módosítva
        remote = _snap([_m(1, "Alien")])  # 2 törölve
        res = snapshot.merge(base, local, remote)
        self.assertEqual(len(res.conflicts), 1)
        self.assertEqual(res.conflicts[0].key, 2)
        self.assertEqual(res.conflicts[0].deleted_side, "remote")
        ids = [r["id"] for r in res.data["tables"]["movies"]["rows"]]
        self.assertEqual(ids, [2])  # 1 törlése megmaradt, 2 ideiglenesen a helyi
        res = snapshot.merge(base, local, remote, prefer="remote")
        self.assertEqual(res.data["tables"]["movies"]["rows"], [])

    def test_no_base_identical_and_different(self):
        same = _snap([_m(1, "Alien")])
        self.assertEqual(snapshot.merge(None, same, same).conflicts, [])
        # Ugyanaz a film: az egyik oldalon üres mező nem ütközés
        res = snapshot.merge(
            None, _snap([_m(1, "Alien", notes="x")]), _snap([_m(1, "Alien", notes=None)])
        )
        self.assertEqual(res.conflicts, [])
        res = snapshot.merge(None, _snap([_m(1, "Alien", 1978)]), _snap([_m(1, "Alien", 1979)]))
        self.assertEqual(len(res.conflicts), 1)

    def test_no_base_same_title_many_rows(self):
        # Egy cím alatt sok sor (pl. epizódok) más id-val: nem lehet belőle duplikátum
        rows = [dict(_m(i, "Grimm mesék"), episode_title=f"Mese {i}") for i in range(1, 6)]
        local = {
            "format": 1,
            "tables": {"movies": _table(rows, ("id", "title", "year", "notes", "episode_title"))},
        }
        shifted = [dict(r, id=r["id"] + 10) for r in rows]
        remote = {
            "format": 1,
            "tables": {
                "movies": _table(shifted, ("id", "title", "year", "notes", "episode_title"))
            },
        }
        res = snapshot.merge(None, local, remote)
        self.assertEqual(res.conflicts, [])
        self.assertEqual(len(res.data["tables"]["movies"]["rows"]), 5)
        # Teljesen azonos adatbázis (pl. ugyanarról a gépről újrabekötés): változatlan
        res = snapshot.merge(None, local, local)
        self.assertEqual(res.data["tables"]["movies"]["rows"], rows)

    def test_no_base_pairs_by_title(self):
        # Első bekötés: ugyanaz a film más id-val egy film, más film ugyanazzal az id-val kettő
        local = _snap([_m(1, "Alien"), _m(2, "Batman")])
        remote = _snap([_m(1, "Cobra"), _m(5, "Alien", notes="x")])
        res = snapshot.merge(None, local, remote)
        self.assertEqual(res.conflicts, [])
        rows = {r["id"]: (r["title"], r["notes"]) for r in res.data["tables"]["movies"]["rows"]}
        self.assertEqual(rows, {1: ("Alien", "x"), 2: ("Batman", None), 3: ("Cobra", None)})

    def test_dumps_loads_roundtrip(self):
        data = _snap([_m(1, "Ékezetes „idézőjel”", notes="sor\ntörés")])
        back = snapshot.loads(snapshot.dumps(data))
        self.assertEqual(back["tables"]["movies"]["rows"], data["tables"]["movies"]["rows"])
        # Az oszlopsorrend nem számít (két gépen eltérhet): a szöveg rendezett
        self.assertEqual(
            back["tables"]["movies"]["columns"], sorted(data["tables"]["movies"]["columns"])
        )


def _git(*args, cwd=None):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class Machine:
    """Egy szimulált gép: saját adatbázis, saját borítómappa, saját szinkronmappa."""

    def __init__(self, root: Path, name: str, url: str, branch: str = "dev"):
        self.dir = root / name
        self.dir.mkdir()
        self.db = DatabaseManager(str(self.dir / "movies.db"))
        self.covers = self.dir / "cover"
        self.covers.mkdir()
        self.repo = self.dir / "sync"
        self.branch = branch
        ok, err = engine.setup(self.repo, url, branch)
        assert ok, err

    def resolve(self, ref: str) -> Path | None:
        p = Path(ref)
        if p.is_absolute():
            return p if p.exists() else (self.covers / p.name)
        return self.covers / p

    def sync(self, prefer=None):
        local = snapshot.export_db(self.db.conn)
        prep = engine.prepare(self.repo, self.branch, local, self.resolve)
        assert prep.ok, prep.message
        if not prep.needs_apply:
            return prep, None
        merge = prep.merge
        if merge.conflicts:
            if prefer is None:
                return prep, None
            merge = snapshot.merge(prep.base, prep.local, prep.remote, prefer=prefer)
        snapshot.apply_to_db(self.db.conn, merge.data)
        fin = engine.finish(
            self.repo, self.branch, merge.data, prep.remote_sha, self.covers, self.resolve
        )
        assert fin.ok, fin.message
        return prep, fin

    def titles(self):
        return sorted(r["title"] for r in self.db.fetch_all())


class ApplyTests(unittest.TestCase):
    def test_unknown_column_is_added_and_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = DatabaseManager(str(Path(tmp) / "m.db"))
            data = snapshot.export_db(db.conn)
            data["tables"]["movies"]["columns"].append("nfo_text")
            data["tables"]["movies"]["rows"] = [{"id": 1, "title": "Alien", "nfo_text": "nfo"}]
            snapshot.apply_to_db(db.conn, data)
            again = snapshot.export_db(db.conn)
            self.assertEqual(again["tables"]["movies"]["rows"][0]["nfo_text"], "nfo")
            db.close()


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.url = str(self.root / "remote.git")
        _git("init", "-q", "--bare", "-b", "dev", self.url)
        self.a = Machine(self.root, "A", self.url)
        self.b = Machine(self.root, "B", self.url)

    def tearDown(self):
        self.a.db.close()
        self.b.db.close()
        self.tmp.cleanup()

    def test_two_machines_roundtrip_with_covers(self):
        (self.a.covers / "alien.jpg").write_bytes(b"kep")
        self.a.db.insert({"title": "Alien", "year": 1979, "cover_path": "alien.jpg"})
        self.a.db.insert({"title": "Batman", "year": 1989})
        prep, _ = self.a.sync()
        self.assertTrue(prep.uploaded)

        # B üres: első letöltés
        prep, fin = self.b.sync()
        self.assertTrue(prep.needs_apply and prep.first_download)
        self.assertEqual(self.b.titles(), ["Alien", "Batman"])
        self.assertEqual((self.b.covers / "alien.jpg").read_bytes(), b"kep")
        self.assertEqual(fin.covers_installed, 1)

        # Párhuzamos munka: A új filmet vesz fel, B módosít egy meglévőt és felvesz egy másikat
        self.a.db.insert({"title": "Cobra", "year": 1986})
        batman = next(r for r in self.b.db.fetch_all() if r["title"] == "Batman")
        self.b.db.update(batman["id"], {"title": "Batman", "year": 1989, "notes": "Tim Burton"})
        self.b.db.insert({"title": "Dűne", "year": 2021})
        self.assertTrue(self.b.sync()[0].uploaded)

        prep, fin = self.a.sync()  # összefésülés: A és B új filmje ugyanazt az id-t kapta
        self.assertTrue(prep.needs_apply)
        self.assertEqual(prep.merge.conflicts, [])
        self.assertTrue(fin.uploaded)
        self.assertEqual(self.a.titles(), ["Alien", "Batman", "Cobra", "Dűne"])

        prep, fin = self.b.sync()  # B-nek ez már csak előrelépés
        self.assertEqual(self.b.titles(), ["Alien", "Batman", "Cobra", "Dűne"])
        self.assertTrue(
            snapshot.same_content(
                snapshot.export_db(self.a.db.conn), snapshot.export_db(self.b.db.conn)
            )
        )
        notes = {r["title"]: r.get("notes") for r in self.a.db.fetch_all()}
        self.assertEqual(notes["Batman"], "Tim Burton")

        # Semmi új: nincs teendő
        prep, fin = self.a.sync()
        self.assertFalse(prep.needs_apply or prep.uploaded)

    def test_conflict_keeps_choice(self):
        self.a.db.insert({"title": "Alien", "year": 1979})
        self.a.sync()
        self.b.sync()
        row_a = self.a.db.fetch_all()[0]
        self.a.db.update(row_a["id"], {"title": "Alien", "year": 1980})
        self.a.sync()
        row_b = self.b.db.fetch_all()[0]
        self.b.db.update(row_b["id"], {"title": "Alien", "year": 1981})

        prep, fin = self.b.sync()  # ütközés: nem dönt → semmi nem változik
        self.assertEqual(len(prep.merge.conflicts), 1)
        self.assertIsNone(fin)
        self.assertEqual(self.b.db.fetch_all()[0]["year"], 1981)

        prep, fin = self.b.sync(prefer="remote")
        self.assertEqual(self.b.db.fetch_all()[0]["year"], 1980)
        self.a.sync()
        self.assertEqual(self.a.db.fetch_all()[0]["year"], 1980)

    def test_offline_commit_then_true_merge(self):
        self.a.db.insert({"title": "Alien", "year": 1979})
        self.a.sync()
        self.b.sync()
        # A offline: a kilépéskori feltöltés nem megy fel, de helyben rögzül
        _git("remote", "set-url", "origin", str(self.root / "nincs.git"), cwd=self.a.repo)
        self.a.db.insert({"title": "Batman", "year": 1989})
        local = snapshot.export_db(self.a.db.conn)
        up = engine.upload_only(self.a.repo, "dev", local, self.a.resolve)
        self.assertFalse(up.ok)
        self.assertEqual(engine.unpushed_count(self.a.repo, "dev"), 1)
        # Közben B is felvesz valamit és feltölti
        self.b.db.insert({"title": "Cobra", "year": 1986})
        self.b.sync()
        # A újra online: valódi összefésülés (két szülős commit)
        _git("remote", "set-url", "origin", self.url, cwd=self.a.repo)
        prep, fin = self.a.sync()
        self.assertTrue(prep.needs_apply and fin.uploaded)
        self.assertEqual(self.a.titles(), ["Alien", "Batman", "Cobra"])
        parents = subprocess.run(
            ["git", "log", "-1", "--format=%P"], cwd=self.a.repo, capture_output=True, text=True
        ).stdout.split()
        self.assertEqual(len(parents), 2)
        self.b.sync()
        self.assertEqual(self.b.titles(), ["Alien", "Batman", "Cobra"])

    def test_wipe_remote_keeps_local_and_others_reupload(self):
        self.a.db.insert({"title": "Alien", "year": 1979})
        self.a.sync()
        self.b.sync()
        ok, err = engine.wipe_remote(self.a.repo, "dev")
        self.assertTrue(ok, err)
        remote = subprocess.run(
            ["git", "--git-dir", self.url, "show", "dev:filmek.json"],
            capture_output=True,
            text=True,
        ).stdout
        self.assertEqual(snapshot.movie_count(snapshot.loads(remote)), 0)
        self.assertEqual(self.a.titles(), ["Alien"])  # a helyi adat marad
        # Egy bekötve maradt gép (B) a saját adatait visszatölti, nem törli
        prep, _ = self.b.sync()
        self.assertEqual(self.b.titles(), ["Alien"])

    def test_first_sync_with_existing_data_on_both(self):
        self.a.db.insert({"title": "Alien", "year": 1979})
        self.a.sync()
        self.b.db.insert({"title": "Batman", "year": 1989})  # B saját adattal köt be
        prep, _ = self.b.sync()
        # Közös előzmény nincs, ugyanaz az id, más film: mindkettő megmarad
        self.assertEqual(prep.merge.conflicts, [])
        self.assertEqual(self.b.titles(), ["Alien", "Batman"])
        self.a.sync()
        self.assertEqual(self.a.titles(), ["Alien", "Batman"])


if __name__ == "__main__":
    unittest.main()
