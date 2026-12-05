#!/usr/bin/env python3
"""Update a panel installed without Docker to the latest release (#57).

    python update.py            update, asking before changing anything
    python update.py --check    only say whether a newer release exists
    python update.py --yes      update without asking (for a scheduled task)

Run it with the Python that runs the panel - the venv's, if there is one - and
with the panel stopped. Then start the panel again.

Only a published release is ever installed, never the tip of ``main``: merging
is not shipping, and Docker installs follow the same rule. Two kinds of install:

- a ``git clone`` moves to the release's tag (``git checkout vX.Y.Z``);
- an install from the release zip is replaced file by file. Files a release has
  deleted are deleted too - an old module left behind would still be importable,
  giving a panel that matches no release. ``.update-manifest.json`` remembers
  what was installed, so only files that came from a release are ever removed.

Runtime state is never touched: data.json, panel.db, schedule.json, tmp/,
videos/ and any virtualenv. The database is copied to panel.db.pre-update first,
because a new release may migrate it and migrations only run forwards.

Standard library only: it has to work before the dependencies are installed,
and when they are the thing that is broken.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

REPOSITORY = "EdoardoFiore/StreamingCommunity-downloader"
API = f"https://api.github.com/repos/{REPOSITORY}"
ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / ".update-manifest.json"
TIMEOUT = 60

_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")

# Never written or removed, whatever an archive holds: what the panel writes at
# runtime, and the places a person keeps an environment or a checkout.
PROTECTED_DIRS = {".git", ".venv", "venv", "env", "tmp", "videos", "config", "__pycache__"}
PROTECTED_FILES = {
    "data.json", "data.json.lock", "schedule.json",
    "panel.db", "panel.db-wal", "panel.db-shm", "panel.db.pre-update",
    "debug.log", MANIFEST.name,
}


class UpdateError(Exception):
    """Something the person has to read; the update stops without changing more."""


# ── Versions ───────────────────────────────────────────────────────────────────

def parse_version(value) -> tuple[int, int, int] | None:
    match = _VERSION.fullmatch(value) if isinstance(value, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def installed_version(root: Path = ROOT) -> str | None:
    """Read off app/__init__.py rather than imported: importing ``app`` needs
    the dependencies, which may be what is about to change."""
    try:
        text = (root / "app" / "__init__.py").read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
    return match.group(1) if match else None


# ── GitHub ─────────────────────────────────────────────────────────────────────

def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "scpanel-update",
    })
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise UpdateError(f"GitHub ha risposto {exc.code} a {url}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise UpdateError(f"GitHub non raggiungibile: {exc}") from exc


def latest_release() -> dict:
    """The latest published release. GitHub's /latest already skips drafts and
    pre-releases; a tag that is not plain vX.Y.Z is refused on top of that.
    There is deliberately no fallback to a branch."""
    try:
        release = json.loads(_get(f"{API}/releases/latest"))
    except ValueError as exc:
        raise UpdateError("Risposta di GitHub non leggibile") from exc
    tag = release.get("tag_name") or ""
    if parse_version(tag) is None:
        raise UpdateError(f"L'ultima release ha un tag inatteso: {tag!r}")
    return {"tag": tag, "version": tag.lstrip("v"), "url": release.get("html_url") or ""}


def download_tag(tag: str) -> bytes:
    return _get(f"{API}/zipball/{tag}")


# ── The archive ────────────────────────────────────────────────────────────────

def _protected(rel: PurePosixPath) -> bool:
    if rel.parts and rel.parts[0] in PROTECTED_DIRS:
        return True
    return len(rel.parts) == 1 and rel.name in PROTECTED_FILES


def archive_files(data: bytes) -> dict[str, zipfile.ZipInfo]:
    """The archive's files by path relative to the project root.

    GitHub wraps everything in one ``Owner-Repo-sha/`` folder, which is dropped.
    Anything that would land outside the root, or on runtime state, is refused
    or skipped here, before a single byte is written.
    """
    files = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            parts = PurePosixPath(info.filename).parts[1:]
            if not parts or info.is_dir():
                continue
            rel = PurePosixPath(*parts)
            if rel.is_absolute() or ".." in rel.parts or ":" in rel.parts[0]:
                raise UpdateError(f"Percorso non sicuro nell'archivio: {info.filename}")
            if _protected(rel):
                continue
            files[rel.as_posix()] = info
    if "app/__init__.py" not in files or "main.py" not in files:
        raise UpdateError("L'archivio non sembra una release del pannello")
    return files


def read_manifest(root: Path = ROOT) -> set[str] | None:
    try:
        data = json.loads((root / MANIFEST.name).read_text(encoding="utf-8"))
        return set(data["files"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def install_archive(data: bytes, root: Path, version: str,
                    previous: set[str] | None) -> dict:
    """Write the release over ``root`` and remove what it no longer ships.

    ``previous`` is what the installed release shipped. Only those files are
    candidates for removal: anything a person added to the folder is theirs.
    Every file is written beside its target and moved into place, so an
    interrupted run leaves whole files, old or new, never half of one.
    """
    root = root.resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = archive_files(data)
        for rel, info in files.items():
            target = root / rel
            if root not in target.resolve().parents:
                raise UpdateError(f"Percorso non sicuro nell'archivio: {rel}")
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, staging = tempfile.mkstemp(dir=target.parent, prefix=".update-")
            try:
                with os.fdopen(fd, "wb") as out:
                    out.write(archive.read(info))
                mode = (info.external_attr >> 16) & 0o777
                if mode:
                    os.chmod(staging, mode)
                os.replace(staging, target)
            except BaseException:
                if os.path.exists(staging):
                    os.remove(staging)
                raise

    removed = []
    for rel in sorted((previous or set()) - set(files)):
        path = PurePosixPath(rel)
        if _protected(path) or ".." in path.parts:
            continue
        target = root / rel
        if root not in target.resolve().parents or not target.is_file():
            continue
        target.unlink()
        removed.append(rel)
        folder = target.parent
        while folder != root:
            try:
                folder.rmdir()  # only when empty, which is the point
            except OSError:
                break
            folder = folder.parent

    (root / MANIFEST.name).write_text(
        json.dumps({"version": version, "files": sorted(files)}, indent=1),
        encoding="utf-8",
    )
    return {"written": len(files), "removed": removed}


# ── Around the update ──────────────────────────────────────────────────────────

def panel_running() -> bool:
    """Whether something answers on the panel's port. A guess, and only a
    warning: the panel may listen elsewhere, or something else may be here."""
    port = int(os.getenv("PORT", "8000") or 8000)
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def backup_database(root: Path = ROOT) -> Path | None:
    db = Path(os.getenv("DB_FILE", "panel.db"))
    db = db if db.is_absolute() else root / db
    if not db.is_file():
        return None
    copy = db.with_name(db.name + ".pre-update")
    shutil.copy2(db, copy)
    return copy


def _git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        raise UpdateError(f"git {' '.join(args)}: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def update_git(tag: str) -> None:
    """Move a clone to the release's tag. Refused over local changes to tracked
    files: a checkout would carry them along or stop halfway."""
    if _git("status", "--porcelain", "--untracked-files=no").strip():
        raise UpdateError(
            "Ci sono modifiche locali ai file del pannello (git status). "
            "Salvale o annullale, poi riprova.")
    _git("fetch", "--tags", "--force")
    _git("checkout", "--quiet", tag)


def install_requirements() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")],
        cwd=ROOT,
    )
    if result.returncode != 0:
        raise UpdateError(
            "Il codice è aggiornato ma l'installazione delle dipendenze non è riuscita. "
            f"Rilancia: {sys.executable} -m pip install -r requirements.txt")


def _confirm(question: str) -> bool:
    try:
        return input(f"{question} [s/N] ").strip().lower() in ("s", "si", "sì", "y", "yes")
    except EOFError:
        return False


# ── Main ───────────────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggiorna il pannello all'ultima release.")
    parser.add_argument("--check", action="store_true", help="dice solo se c'è una versione nuova")
    parser.add_argument("--yes", action="store_true", help="non chiede conferma")
    args = parser.parse_args(argv)

    if Path("/.dockerenv").exists():
        print("Questo è un container: si aggiorna con 'docker compose pull' e "
              "'docker compose up -d', o con il servizio updater.")
        return 1

    current = installed_version()
    release = latest_release()
    print(f"Installata: v{current or '?'}  ·  ultima release: {release['tag']}")
    if parse_version(current) and parse_version(release["version"]) <= parse_version(current):
        print("Già aggiornato.")
        return 0
    if args.check:
        print(f"Disponibile: {release['url']}")
        return 0

    git = (ROOT / ".git").exists()
    if panel_running():
        print("Il pannello sembra in esecuzione. Fermalo prima di aggiornare: i download "
              "in corso andrebbero persi, e su Windows alcuni file risultano bloccati.")
        if not args.yes and not _confirm("Procedere comunque?"):
            return 1
    elif not args.yes and not _confirm(f"Aggiornare a {release['tag']}?"):
        return 1

    backup = backup_database()
    if backup:
        print(f"Copia del database: {backup}")

    if git:
        print(f"Installazione git: passo al tag {release['tag']}...")
        update_git(release["tag"])
    else:
        previous = read_manifest()
        if previous is None and current:
            # First update of a zip install: what the installed release shipped
            # comes from that release's own archive, so files it has since
            # dropped can still be found.
            print(f"Leggo i file di v{current}...")
            try:
                previous = set(archive_files(download_tag(f"v{current}")))
            except UpdateError as exc:
                print(f"Non riesco a leggere la versione installata ({exc}): "
                      "i file eliminati dalle release successive resteranno.")
        print(f"Scarico {release['tag']}...")
        result = install_archive(download_tag(release["tag"]), ROOT, release["version"], previous)
        print(f"{result['written']} file aggiornati, {len(result['removed'])} rimossi.")

    print("Installo le dipendenze...")
    install_requirements()
    print(f"Aggiornato a {release['tag']}. Riavvia il pannello.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except UpdateError as exc:
        print(f"Aggiornamento interrotto: {exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
