"""The hours of the week downloads may start in (#54).

Three promises. The window gates *starting*: a running download is never
stopped, and the ones behind it wait for the next opening. A job whose moment a
person chose - a schedule at its time, "Avvia ora" - ignores the window and
goes ahead of the ordinary line. And the grid is read in the zone of whoever
drew it, because a container in UTC would otherwise move "the nights" by an
hour or two.
"""

import threading
import time
from datetime import datetime, timezone

import pytest

from app import config, download_window
from app.jobs import JobManager
from tests.conftest import enable_open_mode


def _wait_for(predicate, timeout=3):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def window(monkeypatch):
    """Store window settings the way the settings page would."""
    stored = {}

    def set_window(enabled=True, grid=None, zone="Europe/Rome"):
        stored.update({
            "download_window_enabled": enabled,
            "download_window": grid if grid is not None else download_window.default_grid(),
            "download_window_timezone": zone,
        })
        download_window.invalidate()

    monkeypatch.setattr(download_window, "get_settings",
                        lambda: {**config.SETTINGS_DEFAULTS, **stored})
    download_window.invalidate()
    yield set_window
    download_window.invalidate()


# ── The clock ──────────────────────────────────────────────────────────────────

def _utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def test_off_means_always_open(window):
    window(enabled=False, grid=[[] for _ in range(7)])
    assert download_window.is_open(_utc(2026, 12, 7, 12))
    assert download_window.next_opening(_utc(2026, 12, 7, 12)) is None


def test_the_grid_is_read_in_its_own_timezone(window):
    # Monday 7 December 2026: 23:30 UTC is 00:30 on Tuesday in Rome (CET).
    grid = [[] for _ in range(7)]
    grid[1] = [0]
    window(grid=grid)

    assert download_window.is_open(_utc(2026, 12, 7, 23, 30))
    assert not download_window.is_open(_utc(2026, 12, 8, 0, 30))  # 01:30 in Rome


def test_daylight_saving_moves_utc_not_the_window(window):
    """Midnight to one in Rome is 23:00 UTC in winter and 22:00 UTC in summer."""
    grid = [[0] for _ in range(7)]
    window(grid=grid)

    assert download_window.is_open(_utc(2026, 12, 7, 23, 10))
    assert download_window.is_open(_utc(2026, 7, 6, 22, 10))
    assert not download_window.is_open(_utc(2026, 7, 6, 23, 10))


def test_next_opening_is_the_first_allowed_hour(window):
    grid = [[] for _ in range(7)]
    grid[2] = [3]  # Wednesday 03:00 Rome
    window(grid=grid)

    opening = download_window.next_opening(_utc(2026, 12, 7, 12))  # Monday
    assert opening == _utc(2026, 12, 9, 2)  # 03:00 CET


def test_an_unknown_zone_falls_back_to_the_server(window):
    window(zone="Not/AZone")
    download_window.is_open(_utc(2026, 12, 7, 3))  # must not raise


def test_a_malformed_grid_restricts_nothing(window):
    window(grid=[[1, 2]])  # five days missing
    assert download_window.is_open(_utc(2026, 12, 7, 12))


@pytest.mark.parametrize("grid", [
    [[0]] * 6, [[24]] + [[]] * 6, [["1"]] + [[]] * 6, [[True]] + [[]] * 6, "nope",
])
def test_bad_grids_are_refused(grid):
    with pytest.raises(ValueError):
        download_window.normalize_grid(grid)


def test_grids_are_deduplicated_and_sorted():
    assert download_window.normalize_grid([[3, 1, 3]] + [[]] * 6)[0] == [1, 3]


# ── The line ───────────────────────────────────────────────────────────────────

class _Gate:
    def __init__(self, open_=True):
        self.open = open_

    def __call__(self):
        return self.open


@pytest.fixture
def manager(monkeypatch):
    gate = _Gate()
    monkeypatch.setattr(download_window, "RECHECK_SECONDS", 0.05)
    jm = JobManager()
    jm._slots._gate = gate
    jm.update_max_concurrent(1)
    yield jm, gate
    # A job the closed window still holds would keep its executor thread, and
    # the interpreter, alive for ever.
    for job in list(jm._jobs.values()):
        jm.cancel(job.job_id)
    jm._executor.shutdown(wait=False)


def test_a_closed_window_holds_ordinary_jobs(manager):
    jm, gate = manager
    gate.open = False
    job = jm._make_job("a", "film")
    jm._submit_job(job, lambda **k: "ok")

    assert _wait_for(lambda: job.queue_seq is not None)
    time.sleep(0.2)
    assert job.status == "queued"

    gate.open = True  # nobody notifies: the waiter looks at the clock itself
    assert _wait_for(lambda: job.status == "done")


def test_closing_the_window_lets_the_running_one_finish(manager):
    """An episode in progress is finished; the next one waits."""
    jm, gate = manager
    release = threading.Event()

    def slow(**kwargs):
        release.wait(timeout=2)
        return "ok"

    first, second = jm._make_job("e1", "episode"), jm._make_job("e2", "episode")
    jm._submit_job(first, slow)
    assert _wait_for(lambda: first.status == "running")
    jm._submit_job(second, lambda **k: "ok")
    assert _wait_for(lambda: second.queue_seq is not None)

    gate.open = False
    release.set()
    assert _wait_for(lambda: first.status == "done")
    time.sleep(0.2)
    assert second.status == "queued"


def test_a_priority_job_ignores_the_window(manager):
    jm, gate = manager
    gate.open = False
    held, urgent = jm._make_job("held", "film"), jm._make_job("urgent", "film")
    urgent.priority = True
    jm._submit_job(held, lambda **k: "ok")
    jm._submit_job(urgent, lambda **k: "ok")

    assert _wait_for(lambda: urgent.status == "done")
    assert held.status == "queued"


def test_a_priority_job_jumps_the_line(manager):
    jm, gate = manager
    release, started = threading.Event(), []

    def run(name, **kwargs):
        started.append(name)
        release.wait(timeout=2)
        return "ok"

    first = jm._make_job("first", "film")
    jm._submit_job(first, run, "first")
    assert _wait_for(lambda: first.status == "running")
    waiting = [jm._make_job(f"w{i}", "film") for i in range(3)]
    for i, job in enumerate(waiting):
        jm._submit_job(job, run, f"w{i}")
        assert _wait_for(lambda: job.queue_seq is not None)
    urgent = jm._make_job("urgent", "film")
    urgent.priority = True
    jm._submit_job(urgent, run, "urgent")
    assert _wait_for(lambda: urgent.queue_seq is not None)

    release.set()
    assert _wait_for(lambda: all(j.status == "done" for j in [first, urgent, *waiting]))
    assert started == ["first", "urgent", "w0", "w1", "w2"]


def test_start_now_lifts_a_waiting_job_over_the_window(manager):
    jm, gate = manager
    gate.open = False
    job = jm._make_job("a", "film")
    jm._submit_job(job, lambda **k: "ok")
    assert _wait_for(lambda: job.queue_seq is not None)

    assert jm.fire_now(job.job_id) is True
    assert _wait_for(lambda: job.status == "done")
    assert job.priority is True


def test_a_broken_window_does_not_stop_downloads(manager):
    jm, _ = manager

    def broken():
        raise RuntimeError("unreadable")

    jm._slots._gate = broken
    job = jm._make_job("a", "film")
    jm._submit_job(job, lambda **k: "ok")
    assert _wait_for(lambda: job.status == "done")


def test_a_fired_schedule_has_priority(manager, tmp_path):
    from app.schedule import ScheduleStore

    jm, gate = manager
    gate.open = False
    jm.set_schedule_store(ScheduleStore(tmp_path / "schedule.json"))
    ran = []
    jm._build_call = lambda type_, params, job: (lambda **k: ran.append(1) or "ok", (), {})
    job_id = jm.schedule_film(1, "Film", "example.test", datetime(2099, 1, 1, tzinfo=timezone.utc))

    assert jm.fire_now(job_id)
    job = jm.get(job_id)
    assert job.priority is True
    assert _wait_for(lambda: job.status == "done")


# ── Settings ───────────────────────────────────────────────────────────────────

def test_the_settings_round_trip(client):
    enable_open_mode()
    grid = [[22, 23, 0, 1]] + [[]] * 6
    response = client.put("/api/domain/settings", json={
        "download_window_enabled": True, "download_window": grid,
        "download_window_timezone": "Europe/Rome",
    })
    assert response.status_code == 200, response.text
    stored = client.get("/api/domain/settings").json()
    assert stored["download_window"][0] == [0, 1, 22, 23]
    assert stored["download_window_enabled"] is True


def test_an_empty_window_cannot_be_switched_on(client):
    enable_open_mode()
    response = client.put("/api/domain/settings", json={
        "download_window_enabled": True, "download_window": [[]] * 7,
    })
    assert response.status_code == 400


def test_an_unknown_timezone_is_refused(client):
    enable_open_mode()
    response = client.put("/api/domain/settings", json={"download_window_timezone": "Mars/Base"})
    assert response.status_code == 422


def test_preferences_report_the_window(client, monkeypatch):
    enable_open_mode()
    client.put("/api/domain/settings", json={
        "download_window_enabled": True, "download_window": [[]] * 6 + [[3]],
    })
    download_window.invalidate()
    body = client.get("/api/download/preferences").json()
    assert body["window"]["enabled"] is True
    assert body["audio_languages"] == ["ita"]
