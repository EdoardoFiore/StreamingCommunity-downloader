"""Followed series: the follow endpoints, the diff and the auto-download rule."""

import pytest

from app.auth.permissions import ALL_PERMISSIONS, Permission
from app.requests import models as request_models, service
from app.watches import models as watch_models, poller
from tests.conftest import do_setup, make_user, session_for


TV_BODY = {
    "source": "streamingcommunity",
    "media_type": "tv",
    "external_id": "77",
    "slug": "test-series",
    "title": "Test Series",
    "year": "2019",
    "audio_languages": ["ita"],
    "subtitle_languages": [],
}

ANIME_BODY = {
    "source": "animeunity",
    "media_type": "anime",
    "external_id": "55",
    "title": "Test Anime",
    "anime_type": "tv",
    "audio_languages": ["ita"],
    "subtitle_languages": [],
}


@pytest.fixture
def panel(client, admin_credentials, source, stub_jobs, monkeypatch):
    """Configured panel whose source publishes 3 episodes / 1 season."""
    do_setup(client, admin_credentials)
    from app.core import tv

    monkeypatch.setattr(tv, "get_season_numbers", lambda *a, **k: [1])
    return source


def _user(username, permissions):
    from app.auth import models as auth_models

    existing = auth_models.get_user_by_jellyfin_id(f"jf-{username}-id")
    return existing or make_user(username, f"jf-{username}-id", int(permissions))


def _login(client, user):
    client.cookies.clear()
    return session_for(client, user.id)


def _follow(client, csrf, body=TV_BODY):
    return client.post("/api/watches", json=body, headers={"X-CSRF-Token": csrf})


# ── Following ──────────────────────────────────────────────────────────────────

def test_following_a_series_seeds_the_existing_episodes(client, panel):
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)

    response = _follow(client, csrf)

    assert response.status_code == 201, response.text
    watch_id = response.json()["id"]
    # Everything already published counts as handled, so nothing is queued.
    assert watch_models.seen_keys(watch_id) == {"S01E1", "S01E2", "S01E3"}
    assert request_models.list_all() == []


def test_a_film_cannot_be_followed(client, panel):
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)

    response = _follow(client, csrf, {**TV_BODY, "media_type": "film"})

    assert response.status_code == 400


def test_a_second_follower_joins_the_same_watch(client, panel):
    bob = _user("bob", Permission.REQUEST)
    first = _follow(client, _login(client, bob), ).json()

    ann = _user("ann", Permission.REQUEST)
    second = _follow(client, _login(client, ann)).json()

    assert second["id"] == first["id"]
    assert sorted(watch_models.follower_names(first["id"])) == ["ann", "bob"]
    # Who else follows it is not ann's to see.
    assert second["followers"] == []


def test_the_owner_can_change_the_languages(client, panel):
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)
    watch_id = _follow(client, csrf).json()["id"]

    response = client.put(f"/api/watches/{watch_id}/languages",
                          json={"audio_languages": ["ita", "eng"], "subtitle_languages": ["ita"]},
                          headers={"X-CSRF-Token": csrf})

    assert response.status_code == 200, response.text
    assert watch_models.get(watch_id).audio_languages == ["eng", "ita"]


def test_a_second_follower_cannot_change_the_languages(client, panel):
    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    ann = _user("ann", Permission.REQUEST)
    csrf = _login(client, ann)
    _follow(client, csrf)

    response = client.put(f"/api/watches/{watch_id}/languages",
                          json={"audio_languages": ["eng"], "subtitle_languages": []},
                          headers={"X-CSRF-Token": csrf})

    # One watch serves both: ann changing it would change it for bob.
    assert response.status_code == 403
    assert watch_models.get(watch_id).audio_languages == ["ita"]


def test_unfollowing_the_last_follower_stops_the_watch(client, panel):
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)
    watch_id = _follow(client, csrf).json()["id"]

    response = client.delete(f"/api/watches/{watch_id}", headers={"X-CSRF-Token": csrf})

    assert response.status_code == 200
    assert response.json()["stopped"] is True
    assert watch_models.get(watch_id).enabled is False
    assert client.get("/api/watches/mine").json()["watches"] == []


def test_a_source_that_cannot_be_read_leaves_no_watch_behind(client, panel):
    panel.dead = True
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)

    response = _follow(client, csrf)

    # Arming a watch with no baseline would queue the whole back catalogue on
    # the next cycle, so the follow is rolled back instead.
    assert response.status_code == 502
    assert watch_models.list_all() == []


def test_status_reports_whether_the_caller_follows_it(client, panel):
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)
    params = {"source": "streamingcommunity", "media_type": "tv", "external_id": "77"}

    assert client.get("/api/watches/status", params=params).json()["following"] is False

    _follow(client, csrf)
    body = client.get("/api/watches/status", params=params).json()
    assert body["following"] is True and body["followed_by_me"] is True


# ── The poll ───────────────────────────────────────────────────────────────────

def test_a_new_episode_becomes_a_pending_request(client, panel):
    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob))
    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})

    result = poller.run_poll_cycle()

    assert result["new"] == 1
    created = request_models.list_all()
    assert len(created) == 1
    assert created[0].status == request_models.PENDING
    assert created[0].episode_number == "4"
    assert created[0].watch_id is not None


def test_a_ledger_seeded_from_phantom_seasons_is_rebaselined_not_queued(client, panel, monkeypatch):
    """#40: seasons were counted 1..seasons_count and a missing one answered
    with season 1, so a watch on a series numbered 1, 3 holds a fake S02 and no
    S03. Reading the real numbers must not queue S03 as if it had just aired."""
    from app.core import tv

    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    watch_models.seed_seen(watch_id, ["S02E1", "S02E2", "S02E3"])
    monkeypatch.setattr(tv, "get_season_numbers", lambda *a, **k: [1, 3])

    result = poller.run_poll_cycle()

    assert result["new"] == 0
    assert request_models.list_all() == []
    assert watch_models.seen_keys(watch_id) == {
        "S01E1", "S01E2", "S01E3", "S03E1", "S03E2", "S03E3",
    }


def test_a_genuinely_new_season_is_still_queued(client, panel, monkeypatch):
    from app.core import tv

    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob))
    monkeypatch.setattr(tv, "get_season_numbers", lambda *a, **k: [1, 2])

    result = poller.run_poll_cycle()

    assert result["new"] == 3
    assert len(request_models.list_all()) == 3


def test_specials_published_before_season_zero_was_read_are_not_queued(client, panel, monkeypatch):
    """#49: season 0 was dropped everywhere, so a watch older than migration v12
    has never seen an S00 key. Its specials must become baseline, once, while a
    genuinely new episode of another season in the same cycle is still queued."""
    from app import db
    from app.core import tv

    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    db.execute("INSERT INTO jf_watch_specials_pending(watch_id) VALUES(?)", (watch_id,))
    monkeypatch.setattr(tv, "get_season_numbers", lambda *a, **k: [0, 1, 2])

    result = poller.run_poll_cycle()

    assert result["new"] == 3                     # S02 only
    assert {r.season for r in request_models.list_all()} == {2}
    assert {"S00E1", "S00E2", "S00E3"} <= watch_models.seen_keys(watch_id)
    assert not watch_models.specials_pending(watch_id)


def test_a_special_published_on_a_current_watch_is_queued(client, panel, monkeypatch):
    """A watch with no pending baseline - followed after v12 - treats a new
    special like any other new episode."""
    from app.core import tv

    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob))
    monkeypatch.setattr(tv, "get_season_numbers", lambda *a, **k: [0, 1])

    result = poller.run_poll_cycle()

    assert result["new"] == 3
    assert {r.season for r in request_models.list_all()} == {0}


def test_a_stale_year_is_corrected_before_a_new_episode_lands(client, panel):
    """A follow from before #21 stored the latest season's year; every new
    episode would otherwise keep landing in that folder (#24)."""
    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    panel.props = {"type": "tv", "release_date": "2004-03-01", "last_air_date": "2019-05-01"}
    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})

    poller.run_poll_cycle()

    assert watch_models.get(watch_id).year == "2004"
    assert request_models.list_all()[0].year == "2004"


def test_a_year_that_cannot_be_read_is_kept(client, panel):
    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})

    poller.run_poll_cycle()

    assert watch_models.get(watch_id).year == "2019"
    assert request_models.list_all()[0].year == "2019"


def test_a_quiet_cycle_does_not_look_the_year_up(client, panel, monkeypatch):
    from app.core import metadata

    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob))
    looked = []
    monkeypatch.setattr(metadata, "title_metadata", lambda *a, **k: looked.append(a) or {})

    poller.run_poll_cycle()

    assert looked == []


def test_an_owner_with_download_permission_skips_the_queue(client, panel, stub_jobs):
    ann = _user("ann", Permission.REQUEST | Permission.DOWNLOAD)
    _follow(client, _login(client, ann))
    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})

    poller.run_poll_cycle()

    created = request_models.list_all()[0]
    assert created.status == request_models.DOWNLOADING
    assert stub_jobs, "the download must actually have been submitted"


def test_approving_once_makes_the_rest_of_the_series_automatic(client, panel, stub_jobs):
    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob))
    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})
    poller.run_poll_cycle()
    pending = request_models.list_all()[0]

    boss = _user("boss", ALL_PERMISSIONS)
    csrf = _login(client, boss)
    response = client.post(
        "/api/requests/approve-batch",
        json={"ids": [pending.id], "auto_approve_watch_ids": [pending.id]},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 202, response.text
    assert watch_models.get(pending.watch_id).auto_approve is True

    panel.episodes.append({"id": 905, "n": "5", "name": "Episodio 5"})
    poller.run_poll_cycle()

    latest = [r for r in request_models.list_all() if r.episode_number == "5"][0]
    assert latest.status == request_models.DOWNLOADING


def test_an_episode_already_in_the_library_is_not_requested(client, panel):
    ann = _user("ann", Permission.REQUEST | Permission.DOWNLOAD)
    _follow(client, _login(client, ann))
    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})
    season = panel.library / "Test Series (2019)" / "Season 01"
    season.mkdir(parents=True)
    # .mkv, the form a multi-audio download is remuxed into.
    (season / "Test Series S01E04.mkv").write_text("x")

    result = poller.run_poll_cycle()

    assert result["new"] == 1
    assert request_models.list_all() == []


def test_revoking_download_sends_the_series_back_to_the_queue(client, panel):
    from app.auth import models as auth_models

    ann = _user("ann", Permission.REQUEST | Permission.DOWNLOAD)
    _follow(client, _login(client, ann))
    auth_models.set_permissions(ann.id, int(Permission.REQUEST))
    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})

    poller.run_poll_cycle()

    assert request_models.list_all()[0].status == request_models.PENDING


def test_an_unchanged_series_creates_nothing(client, panel):
    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob))

    assert poller.run_poll_cycle() == {"watches": 1, "new": 0}
    assert request_models.list_all() == []


@pytest.mark.parametrize("anime_type", ["Movie", "film"])
def test_an_anime_film_cannot_be_followed(client, panel, anime_type):
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)

    response = _follow(client, csrf, {**ANIME_BODY, "anime_type": anime_type})

    assert response.status_code == 400
    assert watch_models.list_all() == []


def test_an_anime_film_watch_from_before_the_guard_is_not_polled(client, panel, monkeypatch):
    """Following a film is refused now; one followed earlier must stay inert."""
    watch, _ = watch_models.create(
        source="animeunity", media_type="anime", external_id="56", title="Test Film",
        anime_type="Movie", audio_languages=["ita"], subtitle_languages=[], created_by=None,
    )

    def never(watch):
        raise AssertionError("an anime film was enumerated")

    monkeypatch.setattr(poller, "current_episodes", never)

    assert poller.poll_watch(watch) == {"checked": 0, "new": 0, "outcomes": {}}
    assert request_models.list_all() == []


def test_an_overlong_anime_type_is_refused(client, panel):
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)

    response = _follow(client, csrf, {**ANIME_BODY, "anime_type": "x" * 33})

    assert response.status_code == 422
    assert watch_models.list_all() == []


def test_anime_are_followed_the_same_way(client, panel, stub_jobs):
    ann = _user("ann", Permission.REQUEST | Permission.DOWNLOAD)
    csrf = _login(client, ann)
    watch_id = _follow(client, csrf, ANIME_BODY).json()["id"]
    assert watch_models.seen_keys(watch_id) == {"E1", "E2", "E3"}

    panel.add_anime_episode(4)
    poller.run_poll_cycle()

    created = request_models.list_all()[0]
    assert created.media_type == "anime"
    assert created.episode_number == "4"
    assert created.status == request_models.DOWNLOADING


def test_one_broken_series_does_not_stop_the_others(client, panel, monkeypatch):
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)
    _follow(client, csrf)
    _follow(client, csrf, ANIME_BODY)
    panel.add_anime_episode(4)

    real = poller.current_episodes

    def explode_on_tv(watch):
        if watch.media_type == "tv":
            raise RuntimeError("fonte irraggiungibile")
        return real(watch)

    monkeypatch.setattr(poller, "current_episodes", explode_on_tv)
    result = poller.run_poll_cycle()

    assert result["watches"] == 2
    assert [r.media_type for r in request_models.list_all()] == ["anime"]


# ── Checking a watch by hand ───────────────────────────────────────────────────

def test_the_approvers_bell_gets_a_followed_episode(client, panel):
    """The half that was in doubt. A follower without DOWNLOAD produces a
    pending request, and an approver has to be told it is there — otherwise it
    sits in a queue nobody knows to look at."""
    boss = _user("boss", ALL_PERMISSIONS)
    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob))
    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})

    poller.run_poll_cycle()

    from app.requests import notify

    assert boss.id in notify.approver_ids()
    messages = [n["message"] for n in notify.list_for_user(boss.id)]
    assert any("Test Series S01E4" in m for m in messages), messages


def test_a_follower_can_check_their_own_watch(client, panel):
    """Following seeds every episode already published, so nothing happens until
    the source releases the next one — which can be weeks. Without this, a user
    who can only make requests had no way to see their watch do anything."""
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)
    watch_id = _follow(client, csrf).json()["id"]
    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})

    response = client.post(f"/api/watches/{watch_id}/check",
                           headers={"X-CSRF-Token": csrf})

    assert response.status_code == 200, response.text
    assert response.json()["new"] == 1
    created = request_models.list_all()
    assert [r.status for r in created] == [request_models.PENDING]


def test_checking_someone_elses_watch_still_needs_the_permission(client, panel):
    ann = _user("ann", Permission.REQUEST)
    watch_id = _follow(client, _login(client, ann)).json()["id"]

    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)
    response = client.post(f"/api/watches/{watch_id}/check",
                           headers={"X-CSRF-Token": csrf})

    assert response.status_code == 403


def test_an_approver_can_check_a_watch_they_do_not_follow(client, panel):
    ann = _user("ann", Permission.REQUEST)
    watch_id = _follow(client, _login(client, ann)).json()["id"]

    boss = _user("boss", ALL_PERMISSIONS)
    csrf = _login(client, boss)
    response = client.post(f"/api/watches/{watch_id}/check",
                           headers={"X-CSRF-Token": csrf})

    assert response.status_code == 200, response.text


# ── Arming a series before an episode exists ───────────────────────────────────

def _bell(user):
    from app.requests import notify

    return [n["message"] for n in notify.list_for_user(user.id)]


def test_following_asks_the_approvers_straight_away(client, panel):
    """The question used to be asked only when the source published, which for a
    series between seasons is weeks later and invisible until then."""
    boss = _user("boss", ALL_PERMISSIONS)
    bob = _user("bob", Permission.REQUEST)

    _follow(client, _login(client, bob))

    assert any("bob segue «Test Series»" in m for m in _bell(boss)), _bell(boss)


def test_a_follower_who_can_download_asks_nobody(client, panel):
    """Their episodes download by themselves, so there is no decision to ask
    for and no reason to put one on an approver's bell."""
    boss = _user("boss", ALL_PERMISSIONS)
    ann = _user("ann", Permission.REQUEST | Permission.DOWNLOAD)

    _follow(client, _login(client, ann))

    assert not any("segue" in m for m in _bell(boss)), _bell(boss)


def test_a_second_follower_does_not_ask_again(client, panel):
    """One series, one decision."""
    boss = _user("boss", ALL_PERMISSIONS)
    bob = _user("bob", Permission.REQUEST)
    carol = _user("carol", Permission.REQUEST)

    _follow(client, _login(client, bob))
    _follow(client, _login(client, carol))

    assert len([m for m in _bell(boss) if "segue «Test Series»" in m]) == 1


def test_an_approver_can_arm_a_series_before_any_episode_exists(client, panel, stub_jobs):
    """The whole point: arm it now, and the first episode the source publishes
    downloads on its own instead of waiting in the queue."""
    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]

    boss = _user("boss", ALL_PERMISSIONS)
    csrf = _login(client, boss)
    response = client.post(f"/api/watches/{watch_id}/auto-approve",
                           json={"enabled": True}, headers={"X-CSRF-Token": csrf})

    assert response.status_code == 200, response.text
    assert response.json()["auto_approve"] is True
    assert watch_models.get(watch_id).auto_approve is True

    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})
    poller.run_poll_cycle()

    created = request_models.list_all()[0]
    assert created.status == request_models.DOWNLOADING
    assert stub_jobs, "the download must actually have been submitted"


def test_arming_tells_the_followers(client, panel):
    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]

    boss = _user("boss", ALL_PERMISSIONS)
    csrf = _login(client, boss)
    client.post(f"/api/watches/{watch_id}/auto-approve",
                json={"enabled": True}, headers={"X-CSRF-Token": csrf})

    assert any("verranno scaricati automaticamente" in m for m in _bell(bob)), _bell(bob)


def test_disarming_sends_the_series_back_to_the_queue(client, panel, stub_jobs):
    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    boss = _user("boss", ALL_PERMISSIONS)
    csrf = _login(client, boss)
    headers = {"X-CSRF-Token": csrf}

    client.post(f"/api/watches/{watch_id}/auto-approve", json={"enabled": True}, headers=headers)
    client.post(f"/api/watches/{watch_id}/auto-approve", json={"enabled": False}, headers=headers)

    assert watch_models.get(watch_id).auto_approve is False
    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})
    poller.run_poll_cycle()
    assert request_models.list_all()[0].status == request_models.PENDING


def test_arming_needs_the_permission(client, panel):
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)
    watch_id = _follow(client, csrf).json()["id"]

    response = client.post(f"/api/watches/{watch_id}/auto-approve",
                           json={"enabled": True}, headers={"X-CSRF-Token": csrf})

    assert response.status_code == 403
    assert watch_models.get(watch_id).auto_approve is False


# ── Who hears about the episodes ───────────────────────────────────────────────

def test_every_follower_hears_about_the_episode(client, panel, stub_jobs):
    """Following is the asking. A second follower used to watch their series
    download in silence: the request's notification list held its requester, and
    the poller names the watch's owner as that, so nobody else was on it."""
    bob = _user("bob", Permission.REQUEST)
    carol = _user("carol", Permission.REQUEST)
    _follow(client, _login(client, bob))
    _follow(client, _login(client, carol))
    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})

    poller.run_poll_cycle()

    request = request_models.list_all()[0]
    assert sorted(request_models.subscribers(request.id)) == sorted([bob.id, carol.id])


def test_a_second_follower_is_told_when_the_episode_downloads(client, panel, stub_jobs):
    bob = _user("bob", Permission.REQUEST)
    carol = _user("carol", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    _follow(client, _login(client, carol))

    boss = _user("boss", ALL_PERMISSIONS)
    csrf = _login(client, boss)
    client.post(f"/api/watches/{watch_id}/auto-approve",
                json={"enabled": True}, headers={"X-CSRF-Token": csrf})

    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})
    poller.run_poll_cycle()

    assert any("Test Series S01E4" in m for m in _bell(carol)), _bell(carol)


def test_someone_who_stopped_following_is_not_told(client, panel, stub_jobs):
    """The list is read when the episode appears, not frozen at follow time."""
    bob = _user("bob", Permission.REQUEST)
    carol = _user("carol", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    _follow(client, _login(client, carol))

    csrf = _login(client, carol)
    client.delete(f"/api/watches/{watch_id}", headers={"X-CSRF-Token": csrf})

    panel.episodes.append({"id": 904, "n": "4", "name": "Episodio 4"})
    poller.run_poll_cycle()

    request = request_models.list_all()[0]
    assert request_models.subscribers(request.id) == [bob.id]


# ── One of several followers leaving ──────────────────────────────────────────

def test_one_follower_leaving_keeps_the_series_for_the_other(client, panel):
    bob = _user("bob", Permission.REQUEST)
    carol = _user("carol", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    _follow(client, _login(client, carol))

    csrf = _login(client, bob)
    response = client.delete(f"/api/watches/{watch_id}", headers={"X-CSRF-Token": csrf})

    assert response.json() == {"ok": True, "stopped": False}
    assert watch_models.get(watch_id).enabled is True
    assert watch_models.followers(watch_id) == [carol.id]
    assert [w.title for w in watch_models.list_for_user(carol.id)] == ["Test Series"]
    assert watch_models.list_for_user(bob.id) == []


def test_the_owner_leaving_hands_the_series_to_who_is_left(client, panel):
    """Auto-download keys off the owner's permissions, so an owner who is no
    longer involved would decide it for people still following."""
    bob = _user("bob", Permission.REQUEST)
    ann = _user("ann", Permission.REQUEST | Permission.DOWNLOAD)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    _follow(client, _login(client, ann))
    assert watch_models.get(watch_id).created_by == bob.id

    csrf = _login(client, bob)
    client.delete(f"/api/watches/{watch_id}", headers={"X-CSRF-Token": csrf})

    assert watch_models.get(watch_id).created_by == ann.id
    # And the decision follows the new owner, who can download.
    assert poller.may_auto_download(watch_models.get(watch_id)) is True


def test_the_last_follower_leaving_stops_the_series(client, panel):
    bob = _user("bob", Permission.REQUEST)
    carol = _user("carol", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    _follow(client, _login(client, carol))

    for user in (bob, carol):
        csrf = _login(client, user)
        response = client.delete(f"/api/watches/{watch_id}", headers={"X-CSRF-Token": csrf})

    assert response.json()["stopped"] is True
    assert watch_models.get(watch_id).enabled is False


# ── Followers asking for different languages ──────────────────────────────────

def test_joining_with_extra_languages_tells_the_approvers(client, panel):
    boss = _user("boss", ALL_PERMISSIONS)
    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob))
    ann = _user("ann", Permission.REQUEST)

    body = _follow(client, _login(client, ann), {
        **TV_BODY, "audio_languages": ["ita", "eng"], "subtitle_languages": ["eng"],
    }).json()

    assert any("ann segue «Test Series» chiedendo anche audio ENG e sottotitoli ENG" in m
               for m in _bell(boss)), _bell(boss)
    # ann is told it is about her; the names stay with the approvers.
    assert body["languages_differ"] is True
    assert body["missing_languages"] == {"audio": ["eng"], "subtitles": ["eng"], "by": []}
    # Nothing is changed on ann's behalf: that is the approver's call.
    assert watch_models.get(body["id"]).audio_languages == ["ita"]


def test_joining_with_fewer_languages_is_not_a_conflict(client, panel):
    boss = _user("boss", ALL_PERMISSIONS)
    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob), {**TV_BODY, "audio_languages": ["ita", "eng"]})
    before = len(_bell(boss))
    ann = _user("ann", Permission.REQUEST)

    body = _follow(client, _login(client, ann)).json()

    assert body["missing_languages"]["by"] == []
    assert not any("chiedendo anche" in m for m in _bell(boss)[before:])


def test_merging_downloads_every_language_asked_for(client, panel):
    boss = _user("boss", ALL_PERMISSIONS)
    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    ann = _user("ann", Permission.REQUEST)
    _follow(client, _login(client, ann), {**TV_BODY, "subtitle_languages": ["ita"]})
    tom = _user("tom", Permission.REQUEST)
    _follow(client, _login(client, tom), {**TV_BODY, "audio_languages": ["eng"]})

    csrf = _login(client, boss)
    response = client.post(f"/api/watches/{watch_id}/merge-languages",
                           headers={"X-CSRF-Token": csrf})

    assert response.status_code == 200, response.text
    watch = watch_models.get(watch_id)
    assert watch.audio_languages == ["eng", "ita"]
    assert watch.subtitle_languages == ["ita"]
    assert response.json()["missing_languages"]["by"] == []


def test_a_follower_cannot_merge(client, panel):
    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    ann = _user("ann", Permission.REQUEST)
    csrf = _login(client, ann)
    _follow(client, csrf, {**TV_BODY, "audio_languages": ["eng"]})

    response = client.post(f"/api/watches/{watch_id}/merge-languages",
                           headers={"X-CSRF-Token": csrf})

    assert response.status_code == 403


def test_the_owner_sees_the_gap_but_not_who_asked(client, panel):
    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob))
    ann = _user("ann", Permission.REQUEST)
    _follow(client, _login(client, ann), {**TV_BODY, "audio_languages": ["eng"]})

    _login(client, bob)
    listed = client.get("/api/watches/mine").json()["watches"][0]

    assert listed["missing_languages"] == {"audio": ["eng"], "subtitles": [], "by": []}
    assert listed["followers"] == []


def test_an_approver_sees_who_follows_and_who_asked(client, panel):
    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob))
    ann = _user("ann", Permission.REQUEST)
    _follow(client, _login(client, ann), {**TV_BODY, "audio_languages": ["eng"]})

    _login(client, _user("boss", ALL_PERMISSIONS))
    listed = client.get("/api/watches").json()["watches"][0]

    assert sorted(listed["followers"]) == ["ann", "bob"]
    assert listed["missing_languages"]["by"] == ["ann"]


def test_download_alone_does_not_list_everyones_watches(client, panel):
    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob))

    _login(client, _user("dan", Permission.DOWNLOAD))

    assert client.get("/api/watches").status_code == 403
    assert client.get("/api/watches/mine").json()["watches"] == []


def test_the_tracks_offered_are_the_latest_episode_s(client, panel, monkeypatch):
    from app.core import tv

    asked = []

    def languages(tv_id, ep_id, *a, **k):
        asked.append(ep_id)
        return {"audio": ["ita", "ita", "jpn"], "subtitles": ["forced-ita", "eng"]}

    monkeypatch.setattr(tv, "get_episode_languages", languages)
    bob = _user("bob", Permission.REQUEST)
    csrf = _login(client, bob)
    watch_id = _follow(client, csrf).json()["id"]

    response = client.get(f"/api/watches/{watch_id}/tracks")

    assert response.status_code == 200, response.text
    assert response.json() == {"audio": ["ita", "jpn"], "subtitles": ["forced-ita", "eng"]}
    assert asked == [903]   # episode 3, the latest published
    # A forced-subtitle code the source offers can be chosen.
    saved = client.put(f"/api/watches/{watch_id}/languages",
                       json={"audio_languages": ["jpn"], "subtitle_languages": ["forced-ita"]},
                       headers={"X-CSRF-Token": csrf})
    assert saved.status_code == 200, saved.text


def test_a_follower_cannot_read_the_tracks_dialog(client, panel):
    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    ann = _user("ann", Permission.REQUEST)
    _follow(client, _login(client, ann))

    assert client.get(f"/api/watches/{watch_id}/tracks").status_code == 403


def test_an_unreadable_source_is_reported_not_guessed(client, panel):
    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    panel.dead = True

    assert client.get(f"/api/watches/{watch_id}/tracks").status_code == 502


# ── Whether a series downloads by itself ──────────────────────────────────────

def test_a_series_is_automatic_when_its_owner_can_download(client, panel):
    ann = _user("ann", Permission.REQUEST | Permission.DOWNLOAD)
    _follow(client, _login(client, ann))
    bob = _user("bob", Permission.REQUEST)
    _follow(client, _login(client, bob), {**TV_BODY, "external_id": "78"})

    # Seen by an approver, who holds neither series: the browser could not
    # have worked this out from its own permissions.
    _login(client, _user("boss", Permission.MANAGE_REQUESTS))
    listed = {w["external_id"]: w for w in client.get("/api/watches").json()["watches"]}

    assert listed["77"]["automatic"] is True
    assert listed["78"]["automatic"] is False


def test_arming_makes_a_series_automatic(client, panel):
    bob = _user("bob", Permission.REQUEST)
    watch_id = _follow(client, _login(client, bob)).json()["id"]
    csrf = _login(client, _user("boss", ALL_PERMISSIONS))

    armed = client.post(f"/api/watches/{watch_id}/auto-approve", json={"enabled": True},
                        headers={"X-CSRF-Token": csrf}).json()

    assert armed["automatic"] is True
