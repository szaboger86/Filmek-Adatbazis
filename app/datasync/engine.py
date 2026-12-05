"""A szinkron git-oldala: a pillanatkép (filmek.json) és a borítók egy privát GitHub-tárolóban.

A szinkronmappa (az adatmappában: sync/) egy önálló git-repó, a program kódjától független,
PRIVÁT távoli tárolóval (pl. git@github.com:felhasznalo/filmekadatbazis-adat.git).
Benne:
  filmek.json   – az adatbázis szöveges pillanatképe (snapshot.py)
  covers/       – a filmekhez tartozó borítóképek

Alapszabály: a helyi ág csúcsa (HEAD) mindig olyan állapot, ami az adatbázisba is be van
írva (vagy onnan jött). Ezért egy szinkron két lépésből áll:

  prepare()  – a háttérben: letöltés (fetch), és ha a másik gépről jött valami, összefésülés
               a memóriában. Ha nem jött semmi, a helyi változás rögtön commit + push.
  finish()   – miután a felület az összefésült adatot beírta az adatbázisba: a git-commit
               (a két ág összefésüléseként) és a feltöltés (push).

Így ha a beírás elmarad (pl. közben szerkesztettél), a git sem lép előre, és a következő
szinkron újra elvégzi az összefésülést – semmi nem vész el, és semmi nem íródik felül.

Jelszót nem kér (a háttérben nem tudna válaszolni): SSH-kulccsal megy.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import snapshot

REMOTE = "origin"
COVERS = "covers"
GITIGNORE = "*.tmp\n"


@dataclass
class Prepared:
    """A prepare() eredménye."""

    ok: bool
    message: str = ""
    uploaded: bool = False  # ment fel valami (nem jött le semmi, kész is)
    needs_apply: bool = False  # jött adat: a felületnek be kell írnia (merge.data), utána finish()
    merge: snapshot.MergeResult | None = None
    base: dict | None = None
    local: dict | None = None
    remote: dict | None = None
    remote_sha: str = ""
    remote_host: str = ""  # melyik gépről jött (a commit szerzőjéből)
    remote_when: str = ""
    first_download: bool = False  # ezen a gépen még nem volt szinkron


@dataclass
class Finished:
    ok: bool
    message: str = ""
    uploaded: bool = False
    covers_installed: int = 0
    notes: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ git alapok


def _git(
    repo: Path, *args: str, timeout: int = 120, input_text: str | None = None
) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_SSH_COMMAND"] = (
        "ssh -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new"
    )
    # A fejlesztői adatmappa (_appdata/dev/sync) a kódtároló mappáján belül van: a git
    # ne lépjen feljebb, különben bekötés előtt a KÓD tárolóját látná.
    env["GIT_CEILING_DIRECTORIES"] = str(Path(repo).resolve().parent)
    # A commitok szerzője a gép neve legyen (ebből látszik, honnan jött a változás),
    # és ne kelljen hozzá globális git-beállítás.
    host = socket.gethostname()
    env.setdefault("GIT_AUTHOR_NAME", host)
    env.setdefault("GIT_AUTHOR_EMAIL", f"filmek@{host}")
    env["GIT_COMMITTER_NAME"] = env.get("GIT_COMMITTER_NAME", host)
    env["GIT_COMMITTER_EMAIL"] = env.get("GIT_COMMITTER_EMAIL", f"filmek@{host}")
    return subprocess.run(
        ["git", "-c", "core.quotePath=false", "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
        input=input_text,
    )


def _out(proc: subprocess.CompletedProcess) -> str:
    return (proc.stderr or proc.stdout or "").strip()


def explain(error: str) -> str:
    """A git hibaüzenetéből érthető magyar tanács (ha felismerhető)."""
    text = error.lower()
    if (
        "permission denied (publickey)" in text
        or "could not read username" in text
        or "authentication failed" in text
    ):
        return (
            "A GitHub nem engedte be a gépet. SSH-kulcs kell, és a cím legyen "
            "git@github.com:felhasznalo/tarolo.git formájú.\n\n" + error
        )
    if "repository not found" in text or "does not appear to be a git repository" in text:
        return (
            "A GitHubon nincs ilyen tároló (vagy ez a kulcs nem fér hozzá). Előbb hozd létre "
            "PRIVÁT tárolóként a github.com/new oldalon, README nélkül.\n\n" + error
        )
    if is_network_error(text):
        return "Nincs kapcsolat a GitHubbal (hálózat?).\n\n" + error
    return error


def is_network_error(message: str) -> bool:
    text = message.lower()
    return any(
        k in text
        for k in (
            "could not resolve host",
            "timed out",
            "network is unreachable",
            "connection refused",
            "nincs kapcsolat",
            "temporary failure",
            "connection closed",
            "no route to host",
        )
    )


def is_initialized(repo: Path) -> bool:
    return (repo / ".git").exists()


def remote_url(repo: Path) -> str:
    if not is_initialized(repo):
        return ""
    proc = _git(repo, "remote", "get-url", REMOTE, timeout=10)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _rev(repo: Path, ref: str) -> str:
    proc = _git(repo, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}", timeout=20)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _remote_ref(branch: str) -> str:
    return f"refs/remotes/{REMOTE}/{branch}"


def _is_ancestor(repo: Path, older: str, newer: str) -> bool:
    return _git(repo, "merge-base", "--is-ancestor", older, newer, timeout=20).returncode == 0


def _show(repo: Path, ref: str, path: str) -> str | None:
    proc = _git(repo, "show", f"{ref}:{path}", timeout=60)
    return proc.stdout if proc.returncode == 0 else None


def _snapshot_at(repo: Path, ref: str) -> dict | None:
    text = _show(repo, ref, snapshot.DATA_FILE)
    return snapshot.loads(text) if text is not None else None


def _commit_info(repo: Path, ref: str) -> tuple[str, str]:
    proc = _git(
        repo,
        "log",
        "-1",
        "--format=%an%x1f%ad",
        "--date=format-local:%Y-%m-%d %H:%M",
        ref,
        timeout=20,
    )
    if proc.returncode != 0 or "\x1f" not in proc.stdout:
        return "", ""
    host, when = proc.stdout.strip().split("\x1f", 1)
    return host, when


# ------------------------------------------------------------------ beállítás


def _repo_key(url: str) -> str:
    import re

    found = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url.strip())
    return f"{found.group(1)}/{found.group(2)}".lower() if found else url.strip().lower()


def is_code_repo(url: str) -> bool:
    """A cím a program SAJÁT kódtárolójára mutat-e (oda adatot tenni hiba lenne)."""
    return _repo_key(url).endswith("/filmek-adatbazis")


def setup(repo: Path, url: str, branch: str) -> tuple[bool, str]:
    """A szinkronmappa git-repóvá alakítása (ha még nem az) és a távoli cím beállítása."""
    if is_code_repo(url):
        return False, (
            "Ez a Filmek Adatbázis KÓDJÁNAK a tárolója – oda nem kerülhetnek az adatok. "
            "Egy külön, PRIVÁT adat-tároló címe kell (pl. "
            "git@github.com:felhasznalo/filmekadatbazis-adat.git)."
        )
    try:
        repo.mkdir(parents=True, exist_ok=True)
        if not is_initialized(repo):
            proc = _git(repo, "init", "-b", branch)
            if proc.returncode != 0:
                return False, _out(proc)
        ignore = repo / ".gitignore"
        if not ignore.exists():
            ignore.write_text(GITIGNORE, encoding="utf-8")
        if remote_url(repo):
            proc = _git(repo, "remote", "set-url", REMOTE, url)
        else:
            proc = _git(repo, "remote", "add", REMOTE, url)
        if proc.returncode != 0:
            return False, _out(proc)
    except FileNotFoundError:
        return False, "A git nincs telepítve (sudo apt install git)."
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    return True, ""


def check_url(url: str) -> tuple[bool, str]:
    """Elérhető-e a megadott tároló (a „Kapcsolat ellenőrzése” gomb)."""
    try:
        proc = _git(Path.home(), "ls-remote", "--heads", url, timeout=25)
    except FileNotFoundError:
        return False, "A git nincs telepítve (sudo apt install git)."
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, explain(_out(proc))
    return True, ""


def suggested_url() -> str:
    """Javasolt cím: git@github.com:<felhasználó>/filmekadatbazis-adat.git – a felhasználónév
    a GitHub SSH-üdvözléséből („Hi <név>!”); ha nincs kulcs: üres."""
    import re

    try:
        proc = subprocess.run(
            [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=10",
                "-o",
                "StrictHostKeyChecking=accept-new",
                "-T",
                "git@github.com",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    found = re.search(r"Hi ([A-Za-z0-9-]+)!", proc.stdout + proc.stderr)
    return f"git@github.com:{found.group(1)}/filmekadatbazis-adat.git" if found else ""


# ------------------------------------------------------------------ borítók


def _cover_name(ref: str) -> str:
    """A borító neve a szinkronmappában: relatív útvonalnál maga az útvonal, abszolútnál
    a fájlnév (a másik gépen nincs meg ugyanaz a mappa)."""
    p = Path(ref)
    return p.name if p.is_absolute() else p.as_posix()


def _safe_rel(name: str) -> Path | None:
    rel = Path(name)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        return None
    return rel


def export_covers(repo: Path, data: dict, resolve: Callable[[str], Path | None]) -> int:
    """A filmekhez tartozó borítók bemásolása a szinkronmappába (ami még nincs ott)."""
    copied = 0
    for ref in snapshot.cover_refs(data):
        rel = _safe_rel(_cover_name(ref))
        if rel is None:
            continue
        target = repo / COVERS / rel
        if target.exists():
            continue
        source = resolve(ref)
        if source is None or not source.is_file():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            copied += 1
        except OSError:
            continue
    return copied


def install_covers(
    repo: Path, data: dict | None, user_cover_dir: Path, resolve: Callable[[str], Path | None]
) -> int:
    """A másik gépről jött borítók a helyi borítómappába – csak ami itt nem található."""
    installed = 0
    for ref in snapshot.cover_refs(data):
        found = resolve(ref)
        if found is not None and found.is_file():
            continue
        rel = _safe_rel(_cover_name(ref))
        if rel is None:
            continue
        source = repo / COVERS / rel
        target = user_cover_dir / rel
        if not source.is_file() or target.exists():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            installed += 1
        except OSError:
            continue
    return installed


def _take_remote_covers(repo: Path, remote_sha: str) -> None:
    """A másik gép borítói közül azok, amik itt még nincsenek a szinkronmappában."""
    proc = _git(repo, "ls-tree", "-r", "--name-only", remote_sha, "--", f"{COVERS}/")
    names = [n for n in proc.stdout.splitlines() if n and not (repo / n).exists()]
    if names:
        _git(repo, "checkout", remote_sha, "--", *names)


# ------------------------------------------------------------------ szinkron


def _write_snapshot(repo: Path, data: dict) -> None:
    tmp = repo / (snapshot.DATA_FILE + ".tmp")
    tmp.write_text(snapshot.dumps(data), encoding="utf-8")
    os.replace(tmp, repo / snapshot.DATA_FILE)


def _commit_all(repo: Path, message: str) -> tuple[bool, str]:
    proc = _git(repo, "add", "-A")
    if proc.returncode != 0:
        return False, _out(proc)
    merging = (repo / ".git" / "MERGE_HEAD").exists()
    if not merging and not _git(repo, "status", "--porcelain").stdout.strip():
        return True, ""
    proc = _git(repo, "commit", "-q", "-F", "-", input_text=message)
    if proc.returncode != 0:
        return False, _out(proc)
    return True, ""


def _stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _local_message(data: dict) -> str:
    return (
        f"Adatok mentése – {socket.gethostname()} – {_stamp()}\n\n"
        f"{snapshot.movie_count(data)} film/sorozat-tétel"
    )


def _push(repo: Path, branch: str, timeout: int = 120) -> tuple[bool, str]:
    proc = _git(repo, "push", "-q", "-u", REMOTE, f"HEAD:refs/heads/{branch}", timeout=timeout)
    if proc.returncode != 0:
        return False, explain(_out(proc))
    return True, ""


def _cleanup_merge(repo: Path) -> None:
    if (repo / ".git" / "MERGE_HEAD").exists():
        _git(repo, "merge", "--abort")


def prepare(
    repo: Path, branch: str, local: dict, resolve: Callable[[str], Path | None]
) -> Prepared:
    """Letöltés; ha nem jött semmi, a helyi változás feltöltése. Ha jött, összefésülés a
    memóriában (Prepared.needs_apply) – a git ilyenkor még nem lép előre."""
    try:
        _cleanup_merge(repo)
        fetch = _git(repo, "fetch", "-q", "--prune", REMOTE)
        if fetch.returncode != 0:
            return Prepared(False, explain(_out(fetch)))

        head = _rev(repo, "HEAD")
        remote = _rev(repo, _remote_ref(branch))

        if not remote or (head and _is_ancestor(repo, remote, head)):
            # Nincs új a GitHubon: a helyi változás mentése és feltöltése
            _write_snapshot(repo, local)
            export_covers(repo, local, resolve)
            ok, err = _commit_all(repo, _local_message(local))
            if not ok:
                return Prepared(False, err)
            head = _rev(repo, "HEAD")
            if head and head != remote:
                ok, err = _push(repo, branch)
                if not ok:
                    return Prepared(False, err)
                return Prepared(True, uploaded=True)
            return Prepared(True)

        # A GitHubon újabb van: összefésülés
        remote_data = _snapshot_at(repo, remote)
        if remote_data is None:
            return Prepared(
                False,
                f"A GitHubos tárolóban nincs {snapshot.DATA_FILE} – "
                "biztosan a Filmek Adatbázis adat-tárolója?",
            )
        base_data = None
        if head:
            mb = _git(repo, "merge-base", head, remote, timeout=20).stdout.strip()
            if mb:
                base_data = _snapshot_at(repo, mb)
        result = snapshot.merge(base_data, local, remote_data)
        host, when = _commit_info(repo, remote)
        return Prepared(
            True,
            needs_apply=True,
            merge=result,
            base=base_data,
            local=local,
            remote=remote_data,
            remote_sha=remote,
            remote_host=host,
            remote_when=when,
            first_download=not head,
        )
    except FileNotFoundError:
        return Prepared(False, "A git nincs telepítve (sudo apt install git).")
    except snapshot.SnapshotError as exc:
        return Prepared(False, str(exc))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Prepared(False, str(exc))


def finish(
    repo: Path,
    branch: str,
    merged: dict,
    remote_sha: str,
    user_cover_dir: Path,
    resolve: Callable[[str], Path | None],
    note: str = "",
) -> Finished:
    """Az adatbázisba már beírt összefésült állapot rögzítése a gitben (a két ág
    összefésüléseként) és feltöltése; a másik gép borítóinak telepítése."""
    try:
        _cleanup_merge(repo)
        head = _rev(repo, "HEAD")
        host = socket.gethostname()
        if not head:
            # Első szinkron ezen a gépen: a GitHubos történetre építünk
            proc = _git(repo, "checkout", "-q", "-f", "-B", branch, remote_sha)
            if proc.returncode != 0:
                return Finished(False, _out(proc))
            message = f"Első szinkron – {host} – {_stamp()}"
        elif _is_ancestor(repo, head, remote_sha):
            proc = _git(repo, "merge", "-q", "--ff-only", remote_sha)
            if proc.returncode != 0:
                return Finished(False, _out(proc))
            message = f"Adatok mentése – {host} – {_stamp()}"
        else:
            proc = _git(
                repo,
                "merge",
                "-q",
                "-s",
                "ours",
                "--no-commit",
                "--no-ff",
                "--allow-unrelated-histories",
                remote_sha,
            )
            if proc.returncode != 0 and not (repo / ".git" / "MERGE_HEAD").exists():
                return Finished(False, _out(proc))
            _take_remote_covers(repo, remote_sha)
            message = f"Összefésülés a másik gép adataival – {host} – {_stamp()}"
        if note:
            message += "\n\n" + note
        _write_snapshot(repo, merged)
        export_covers(repo, merged, resolve)
        ok, err = _commit_all(repo, message)
        if not ok:
            _cleanup_merge(repo)
            return Finished(False, err)
        installed = install_covers(repo, merged, user_cover_dir, resolve)
        uploaded = False
        if _rev(repo, "HEAD") != remote_sha:
            ok, err = _push(repo, branch)
            if not ok:
                # A helyi rögzítés megvan; a feltöltést a következő szinkron pótolja
                return Finished(False, err, covers_installed=installed)
            uploaded = True
        return Finished(True, uploaded=uploaded, covers_installed=installed)
    except FileNotFoundError:
        return Finished(False, "A git nincs telepítve (sudo apt install git).")
    except (OSError, subprocess.TimeoutExpired) as exc:
        _cleanup_merge(repo)
        return Finished(False, str(exc))


def upload_only(
    repo: Path, branch: str, local: dict, resolve: Callable[[str], Path | None], timeout: int = 25
) -> Prepared:
    """Kilépéskor: csak helyi rögzítés és feltöltés, összefésülés nélkül. Ha a GitHubon
    közben újabb lett, a helyi rögzítés megmarad, és a következő indításkor fésül össze."""
    try:
        _cleanup_merge(repo)
        _write_snapshot(repo, local)
        export_covers(repo, local, resolve)
        ok, err = _commit_all(repo, _local_message(local))
        if not ok:
            return Prepared(False, err)
        head = _rev(repo, "HEAD")
        if not head or head == _rev(repo, _remote_ref(branch)):
            return Prepared(True)
        ok, err = _push(repo, branch, timeout=timeout)
        return Prepared(ok, err, uploaded=ok)
    except FileNotFoundError:
        return Prepared(False, "A git nincs telepítve (sudo apt install git).")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Prepared(False, str(exc))


def wipe_remote(repo: Path, branch: str) -> tuple[bool, str]:
    """A GitHubon lévő adatok törlése ezen az ágon: az ág egy üres pillanatképre cserélődik,
    előzmény nélkül (force push). Ágat nem töröl, mert a GitHub a tároló alapértelmezett
    ágát nem engedi törölni. A régi adatok így a történetből is eltűnnek."""
    try:
        empty = snapshot.dumps({"format": snapshot.FORMAT_VERSION, "tables": {}})
        blob = _git(repo, "hash-object", "-w", "--stdin", input_text=empty)
        if blob.returncode != 0:
            return False, _out(blob)
        tree = _git(
            repo, "mktree", input_text=f"100644 blob {blob.stdout.strip()}\t{snapshot.DATA_FILE}\n"
        )
        if tree.returncode != 0:
            return False, _out(tree)
        commit = _git(
            repo,
            "commit-tree",
            tree.stdout.strip(),
            "-m",
            f"GitHubos adatok törölve – {socket.gethostname()} – {_stamp()}",
        )
        if commit.returncode != 0:
            return False, _out(commit)
        proc = _git(
            repo,
            "push",
            "-q",
            "--force",
            REMOTE,
            f"{commit.stdout.strip()}:refs/heads/{branch}",
            timeout=60,
        )
        if proc.returncode != 0:
            return False, explain(_out(proc))
    except FileNotFoundError:
        return False, "A git nincs telepítve (sudo apt install git)."
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    return True, ""


def last_sync_info(repo: Path, branch: str) -> tuple[str, str]:
    """(gép, időpont) – a GitHubon lévő legutóbbi állapot szerzője, a legutóbbi letöltés szerint."""
    if not is_initialized(repo):
        return "", ""
    ref = _remote_ref(branch)
    if not _rev(repo, ref):
        return "", ""
    return _commit_info(repo, ref)


def unpushed_count(repo: Path, branch: str) -> int:
    if not is_initialized(repo) or not _rev(repo, "HEAD"):
        return 0
    ref = _remote_ref(branch)
    rng = f"{ref}..HEAD" if _rev(repo, ref) else "HEAD"
    out = _git(repo, "rev-list", "--count", rng, timeout=20).stdout.strip()
    return int(out or 0)
