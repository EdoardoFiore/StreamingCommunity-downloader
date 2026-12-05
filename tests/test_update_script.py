"""update.py: the updater for installs without Docker (#57).

What it must never do is the point of these tests: install anything but a
release, write outside the project, touch the panel's data, or leave behind a
file a release deleted - an old module still importable beside the new code is
a panel that matches no release at all. GitHub is faked throughout.
"""

import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "update_script", Path(__file__).resolve().parent.parent / "update.py")
update = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(update)


def _zip(files: dict[str, str], top="EdoardoFiore-StreamingCommunity-downloader-abc123") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{top}/", "")
        for name, content in files.items():
            archive.writestr(f"{top}/{name}" if top else name, content)
    return buffer.getvalue()


def _release(version, **extra):
    files = {
        "main.py": "main",
        "app/__init__.py": f'__version__ = "{version}"\n',
        "requirements.txt": "fastapi\n",
    }
    files.update(extra)
    return _zip(files)


def test_a_release_is_written_over_the_project(tmp_path):
    result = update.install_archive(_release("2.10.0", **{"app/new.py": "x"}),
                                    tmp_path, "2.10.0", previous=None)

    assert (tmp_path / "app" / "new.py").read_text() == "x"
    assert update.installed_version(tmp_path) == "2.10.0"
    assert result["written"] == 4
    manifest = json.loads((tmp_path / ".update-manifest.json").read_text())
    assert manifest["version"] == "2.10.0"
    assert "app/new.py" in manifest["files"]


def test_files_a_release_dropped_are_removed(tmp_path):
    update.install_archive(_release("2.9.0", **{"app/old/gone.py": "x", "app/kept.py": "k"}),
                           tmp_path, "2.9.0", previous=None)

    result = update.install_archive(_release("2.10.0", **{"app/kept.py": "k2"}),
                                    tmp_path, "2.10.0", previous=update.read_manifest(tmp_path))

    assert result["removed"] == ["app/old/gone.py"]
    assert not (tmp_path / "app" / "old").exists()  # its folder went with it
    assert (tmp_path / "app" / "kept.py").read_text() == "k2"


def test_a_file_the_person_added_is_never_removed(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "mine.py").write_text("mine")

    update.install_archive(_release("2.10.0"), tmp_path, "2.10.0", previous={"main.py"})

    assert (tmp_path / "app" / "mine.py").read_text() == "mine"


def test_the_panels_data_is_never_written(tmp_path):
    (tmp_path / "data.json").write_text('{"domain": "mine"}')
    (tmp_path / "panel.db").write_text("db")
    (tmp_path / "videos").mkdir()
    (tmp_path / "videos" / "film.mkv").write_text("film")
    archive = _release("2.10.0", **{"data.json": "{}", "panel.db": "", "videos/film.mkv": "",
                                    ".venv/bin/python": "", "tmp/x": ""})

    update.install_archive(archive, tmp_path, "2.10.0",
                           previous={"data.json", "panel.db", "videos/film.mkv"})

    assert (tmp_path / "data.json").read_text() == '{"domain": "mine"}'
    assert (tmp_path / "panel.db").read_text() == "db"
    assert (tmp_path / "videos" / "film.mkv").read_text() == "film"
    assert not (tmp_path / ".venv").exists()
    assert not (tmp_path / "tmp").exists()


@pytest.mark.parametrize("name", ["../escape.py", "app/../../escape.py"])
def test_a_path_out_of_the_project_is_refused_before_writing(tmp_path, name):
    archive = _release("2.10.0", **{name: "x"})

    with pytest.raises(update.UpdateError):
        update.install_archive(archive, tmp_path / "root", "2.10.0", previous=None)
    assert not (tmp_path / "escape.py").exists()
    assert not (tmp_path / "root" / "main.py").exists()


def test_an_archive_that_is_not_the_panel_is_refused(tmp_path):
    with pytest.raises(update.UpdateError):
        update.install_archive(_zip({"README.md": "hi"}), tmp_path, "1.0.0", previous=None)


def test_a_previous_entry_cannot_reach_outside(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    root = tmp_path / "root"

    update.install_archive(_release("2.10.0"), root, "2.10.0", previous={"../outside.txt"})

    assert outside.read_text() == "keep"


# ── Which release ─────────────────────────────────────────────────────────────

def test_only_a_plain_version_tag_is_offered(monkeypatch):
    monkeypatch.setattr(update, "_get", lambda url: json.dumps({"tag_name": "main"}).encode())
    with pytest.raises(update.UpdateError):
        update.latest_release()

    monkeypatch.setattr(update, "_get", lambda url: json.dumps(
        {"tag_name": "v2.10.0", "html_url": "https://example.test/r"}).encode())
    assert update.latest_release() == {"tag": "v2.10.0", "version": "2.10.0",
                                       "url": "https://example.test/r"}


def test_check_only_reports(monkeypatch, capsys):
    monkeypatch.setattr(update, "latest_release",
                        lambda: {"tag": "v99.0.0", "version": "99.0.0", "url": "u"})
    monkeypatch.setattr(update, "install_archive",
                        lambda *a, **k: pytest.fail("--check must not install"))
    monkeypatch.setattr(update, "update_git", lambda *a: pytest.fail("--check must not install"))

    assert update.main(["--check"]) == 0
    assert "v99.0.0" in capsys.readouterr().out


def test_an_up_to_date_install_does_nothing(monkeypatch, capsys):
    current = update.installed_version()
    monkeypatch.setattr(update, "latest_release",
                        lambda: {"tag": f"v{current}", "version": current, "url": "u"})
    monkeypatch.setattr(update, "backup_database", lambda: pytest.fail("nothing to do"))

    assert update.main(["--yes"]) == 0
    assert "Già aggiornato" in capsys.readouterr().out


def test_the_database_is_copied_before_updating(tmp_path, monkeypatch):
    (tmp_path / "panel.db").write_text("db")
    monkeypatch.delenv("DB_FILE", raising=False)

    copy = update.backup_database(tmp_path)

    assert copy == tmp_path / "panel.db.pre-update"
    assert copy.read_text() == "db"


def test_it_reads_the_version_the_panel_reports():
    from app import __version__

    assert update.installed_version() == __version__
