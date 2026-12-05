"""A film downloaded directly asks the library first (#56).

The direct path used to download blind: a film already in the library was
fetched again and overwritten with only the tracks picked that time, so a track
an earlier request had added could quietly disappear. It now gets the request
path's answer — the same ``existing_file`` and the same reading of the file's
tracks — and three outcomes:

- nothing on disk: the download goes ahead as chosen;
- a file lacking some chosen track: it goes ahead, keeping every track the
  file already holds, because the download replaces the file;
- a file holding everything: 409, unless ``force`` says a person confirmed it.

ffprobe is faked: these are tests of the decision, not of the machine.
"""

import json
import subprocess

import pytest

from app.core import paths, probe
from app.requests import resolver
from tests.conftest import enable_open_mode


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path / "films"
    root.mkdir()
    data = tmp_path / "resolver-data.json"
    data.write_text(json.dumps({"libraries": [{"type": "film", "path": str(root)}]}))
    monkeypatch.setattr(resolver, "DATA_FILE", data)
    return root


@pytest.fixture
def ffprobe(monkeypatch):
    state = {"audio": [], "subtitles": [], "fail": False}

    def fake_run(cmd, *args, **kwargs):
        if state["fail"]:
            return subprocess.CompletedProcess(cmd, 1, b"", b"boom")
        streams = [{"index": 0, "codec_type": "video"}]
        streams += [{"codec_type": "audio", "tags": {"language": l}} for l in state["audio"]]
        streams += [{"codec_type": "subtitle", "tags": {"language": l}} for l in state["subtitles"]]
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"streams": streams}).encode(), b"")

    monkeypatch.setattr(probe, "get_ffprobe_exe", lambda: "/usr/bin/ffprobe")
    monkeypatch.setattr(probe.subprocess, "run", fake_run)
    return state


def _put_film(root, title="Movie", year="2020"):
    path = paths.film_path(str(root), title, year)
    import os
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("x")
    return path


def _post(client, **body):
    enable_open_mode()
    payload = {"id": 7, "title": "Movie", "year": "2020",
               "audio_languages": ["ita"], "subtitle_languages": ["ita"], **body}
    return client.post("/api/download/film", json=payload)


def test_a_film_not_in_the_library_downloads_as_chosen(client, stub_jobs, library, ffprobe):
    response = _post(client)

    assert response.status_code == 202
    assert response.json()["library"] is None
    _, _, kwargs = stub_jobs[0]
    assert kwargs["audio_languages"] == ["ita"]
    assert kwargs["subtitle_languages"] == ["ita"]


def test_a_film_already_complete_is_refused(client, stub_jobs, library, ffprobe):
    _put_film(library)
    ffprobe["audio"], ffprobe["subtitles"] = ["ita"], ["ita"]

    response = _post(client)

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "in_library"
    assert detail["present"] == {"audio": ["ita"], "subtitles": ["ita"]}
    assert stub_jobs == []


def test_force_downloads_it_again_with_exactly_the_choice(client, stub_jobs, library, ffprobe):
    _put_film(library)
    ffprobe["audio"], ffprobe["subtitles"] = ["ita", "eng"], ["ita"]

    response = _post(client, force=True)

    assert response.status_code == 202
    assert response.json()["library"]["replaced"] is True
    _, _, kwargs = stub_jobs[0]
    assert kwargs["audio_languages"] == ["ita"]


def test_a_missing_track_downloads_it_keeping_what_is_there(client, stub_jobs, library, ffprobe):
    """Adding English subtitles must not take away the English audio a request
    put there earlier: the new file replaces the old one."""
    _put_film(library)
    ffprobe["audio"], ffprobe["subtitles"] = ["ita", "eng"], ["ita"]

    response = _post(client, subtitle_languages=["eng"])

    assert response.status_code == 202
    library_info = response.json()["library"]
    assert library_info["added"] == {"audio": [], "subtitles": ["eng"]}
    _, _, kwargs = stub_jobs[0]
    assert kwargs["audio_languages"] == ["ita", "eng"]
    assert kwargs["subtitle_languages"] == ["eng", "ita"]


def test_an_untagged_track_is_not_asked_of_the_source(client, stub_jobs, library, ffprobe):
    _put_film(library)
    ffprobe["audio"], ffprobe["subtitles"] = ["und", "eng"], []

    _post(client, audio_languages=["ita"], subtitle_languages=["eng"])

    _, _, kwargs = stub_jobs[0]
    assert "und" not in kwargs["audio_languages"]


def test_a_file_that_cannot_be_read_counts_as_complete(client, stub_jobs, library, ffprobe):
    """The request path's assumption: without it every film would look
    incomplete on a panel with no ffprobe, and be fetched again each time."""
    _put_film(library)
    ffprobe["fail"] = True

    assert _post(client).status_code == 409


def test_the_other_container_counts_too(client, stub_jobs, library, ffprobe):
    path = _put_film(library)
    import os
    os.rename(path, os.path.splitext(path)[0] + (".mp4" if path.endswith(".mkv") else ".mkv"))
    ffprobe["audio"], ffprobe["subtitles"] = ["ita"], ["ita"]

    assert _post(client).status_code == 409


def test_scheduling_asks_the_same_question(client, stub_jobs, library, ffprobe, monkeypatch):
    from app.jobs import job_manager

    scheduled = []
    monkeypatch.setattr(job_manager, "schedule_film",
                        lambda *a, **k: scheduled.append((a, k)) or "job-s")
    _put_film(library)
    ffprobe["audio"], ffprobe["subtitles"] = ["ita"], ["ita"]
    enable_open_mode()
    body = {"id": 7, "title": "Movie", "year": "2020", "audio_languages": ["ita"],
            "subtitle_languages": ["ita"], "scheduled_at": "2099-01-01T03:00:00Z"}

    assert client.post("/api/download/schedule/film", json=body).status_code == 409
    assert scheduled == []
    body["force"] = True
    assert client.post("/api/download/schedule/film", json=body).status_code == 202


def test_a_broken_check_does_not_stop_the_download(client, stub_jobs, library, monkeypatch):
    def boom(_request):
        raise RuntimeError("registry unreadable")

    monkeypatch.setattr(resolver, "existing_file", boom)

    assert _post(client).status_code == 202
