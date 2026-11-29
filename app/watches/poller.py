"""Periodic check for new episodes of followed series.

Nothing here downloads anything directly: a new episode becomes an ordinary
request, and the existing request pipeline does deduplication, the library
check, resolution and the download. The only decision this module adds is
whether that request is approved on the spot or waits for a human.
"""

import asyncio
import logging
import re
from dataclasses import replace

from app.auth.permissions import Permission
from app.config import get_settings
from app.core import paths
from app.requests import models as request_models, resolver, service
from app.watches import models

logger = logging.getLogger(__name__)

# New episodes are not latency-sensitive: nobody needs to know within seconds
# that an episode dropped, and every cycle is real network traffic per series.
POLL_INTERVAL_DEFAULT_MINUTES = 240
POLL_INTERVAL_MIN_MINUTES = 15


def _interval_seconds() -> int:
    try:
        minutes = int(get_settings().get(
            "series_watch_interval_minutes", POLL_INTERVAL_DEFAULT_MINUTES
        ))
    except (TypeError, ValueError):
        minutes = POLL_INTERVAL_DEFAULT_MINUTES
    return max(minutes, POLL_INTERVAL_MIN_MINUTES) * 60


# ── Enumeration ────────────────────────────────────────────────────────────────

def episode_key(media_type: str, season, episode_number) -> str:
    if media_type == models.TV:
        return f"S{paths.season_or_first(season):02d}E{episode_number}"
    return f"E{episode_number}"


def current_episodes(watch: models.Watch) -> list[tuple[str, dict]]:
    """Everything the source is publishing right now, as ``(key, episode)``.

    The full season list is re-fetched each cycle instead of remembering how many
    seasons there were, so a brand-new season is picked up with no special case.
    """
    if watch.media_type == models.ANIME:
        from app.core import animeunity

        # An anime episode is published once per language, each on its own
        # schedule — the dub often months after the original. For a watch it
        # exists when it exists in the version being followed, which is what
        # the separate dub record used to give for free before #50: counting
        # the original's episodes would see each one "new" weeks before there
        # was anything in Italian to download.
        listed = animeunity.get_episodes(watch.external_id)
        found = [
            (episode_key(models.ANIME, None, ep["number"]), {"number": ep["number"], **ep})
            for ep in listed
            if not watch.audio_languages or animeunity.offers(ep, watch.audio_languages)
        ]
        if listed and not found:
            # Not an error — a dub may simply not have started — but a watch
            # carried over from before #50 guessed "jpn" for the original, and
            # a Chinese or Korean title would wait here forever unexplained.
            logger.warning(
                "Watch %s (%s): no episode in %s yet (published in: %s)",
                watch.id, watch.title, ", ".join(watch.audio_languages),
                ", ".join(sorted({l for ep in listed for l in ep.get("languages") or []})))
        return found

    from app.core.page import get_domain_version
    from app.core.tv import get_info_season, get_season_numbers, get_token

    domain = resolver.current_domain()
    version = get_domain_version(domain) or ""
    token = get_token(int(watch.external_id), domain)
    seasons = get_season_numbers(int(watch.external_id), watch.slug or "", version, domain)

    found: list[tuple[str, dict]] = []
    for season in seasons:
        episodes = get_info_season(
            int(watch.external_id), watch.slug or "", domain, version, token, season
        )
        for episode in episodes or []:
            found.append((episode_key(models.TV, season, episode["n"]), {**episode, "season": season}))
    return found


def reseed_after_language_change(watch: models.Watch) -> None:
    """Mark what is published in the watch's new languages as already handled.

    Changing languages applies from the next episode. For an anime that needs
    saying out loud, because which episodes count as published depends on the
    languages (current_episodes): adding the original to a watch following the
    dub would otherwise make every episode the dub has not reached yet look
    new on the next cycle, and queue the lot.
    """
    if watch.media_type != models.ANIME:
        return
    models.seed_seen(watch.id, [key for key, _ in current_episodes(watch)])


def available_tracks(watch: models.Watch) -> dict:
    """Audio and subtitle languages on the latest published episode.

    The latest rather than the first, which is what the title page samples:
    a watch is about the episodes still to come, and tracks change over a
    series' life — a dub arriving from season 3 on, subtitles dropped later.
    """
    if watch.media_type == models.ANIME:
        from app.core import animeunity

        episodes = animeunity.get_episodes(watch.external_id)
        if not episodes:
            raise RuntimeError("nessun episodio letto dalla fonte")
        # Every language any episode has, not the latest one's: there the
        # newest episode is the one whose dub has not landed yet.
        langs = {"audio": [lang for ep in episodes for lang in ep.get("languages") or []],
                 "subtitles": []}
    else:
        from app.core.page import get_domain_version
        from app.core.tv import get_episode_languages, get_info_season, get_season_numbers, get_token

        tv_id = int(watch.external_id)
        domain = resolver.current_domain()
        version = get_domain_version(domain) or ""
        token = get_token(tv_id, domain)
        seasons = get_season_numbers(tv_id, watch.slug or "", version, domain)
        episodes = get_info_season(tv_id, watch.slug or "", domain, version, token, seasons[-1]) \
            if seasons else []
        if not episodes:
            raise RuntimeError("nessun episodio letto dalla fonte")
        langs = get_episode_languages(tv_id, episodes[-1]["id"], domain, token)
    # The playlist lists a language once per rendition; the choice is per language.
    return {
        "audio": list(dict.fromkeys(langs.get("audio") or [])),
        "subtitles": list(dict.fromkeys(langs.get("subtitles") or [])),
    }


# ── Decision ───────────────────────────────────────────────────────────────────

def _draft_request(watch: models.Watch, season, episode_number) -> request_models.Request:
    """A throwaway record shaped like a request, only to ask the resolver where
    the file would land. It is never stored."""
    return request_models.Request(
        id=0,
        content_key="",
        source=watch.source,
        media_type=resolver.ANIME if watch.media_type == models.ANIME else resolver.EPISODE,
        external_id=watch.external_id,
        slug=watch.slug,
        title=watch.title,
        year=watch.year,
        poster=watch.poster,
        season=season,
        episode_number=str(episode_number),
        anime_type=watch.anime_type,
        audio_languages=watch.audio_languages,
        subtitle_languages=watch.subtitle_languages,
        available_snapshot=None,
        status=request_models.PENDING,
        problem=None,
        denial_reason=None,
        requested_by=watch.created_by,
        decided_by=None,
        decided_at=None,
        job_id=None,
        output_path=None,
        created_at="",
        updated_at="",
    )


def may_auto_download(watch: models.Watch) -> bool:
    """Whether new episodes of this series skip the approval queue.

    Either the owner can start downloads on their own anyway, or an approver has
    already said yes once for this series specifically.
    """
    if watch.auto_approve:
        return True
    permissions = models.owner_permissions(watch.id)
    if permissions is None:
        # Owner disabled or deleted: fall back to the queue.
        return False
    return bool(permissions & int(Permission.DOWNLOAD))


def _submit_direct(watch: models.Watch, season, number) -> str:
    """Download a new episode straight away, with no request behind it.

    The path taken when the panel runs without accounts: there is no queue to
    put anything in and nobody to approve it, which is the same reason open mode
    downloads directly everywhere else. The source is re-read here rather than
    reusing what the poll enumerated, for the reason the approval path re-reads
    it too — tokens are short-lived and links die.

    ``strict_audio`` stays on: a missing language must fail loudly, never be
    quietly swapped for another.
    """
    from app.jobs import job_manager

    common = dict(
        year=watch.year,
        audio_languages=watch.audio_languages,
        subtitle_languages=watch.subtitle_languages,
        strict_audio=True,
        user_id=None,
    )

    if watch.media_type == models.ANIME:
        from app.core import animeunity

        try:
            episode = animeunity.find_episode(watch.external_id, number)
        except LookupError as e:
            raise RuntimeError(str(e))
        return job_manager.submit_anime_episode(
            watch.external_id, episode, watch.title,
            anime_type=watch.anime_type or "tv", **common,
        )

    from app.core.page import get_domain_version
    from app.core.tv import get_info_season, get_token

    tv_id = int(watch.external_id)
    domain = resolver.current_domain()
    version = get_domain_version(domain) or ""
    token = get_token(tv_id, domain)
    episodes = get_info_season(tv_id, watch.slug or "", domain, version, token, paths.season_or_first(season))
    for index, episode in enumerate(episodes or []):
        if str(episode["n"]) == str(number):
            return job_manager.submit_episode(
                tv_id, episodes, index, domain, token, watch.title, paths.season_or_first(season), **common,
            )
    raise RuntimeError(f"episodio S{season}E{number} non più presente sulla fonte")


def process_episode(watch: models.Watch, key: str, episode: dict) -> str:
    """Handle one not-yet-seen episode. Returns what was done, for the log."""
    season = episode.get("season") if watch.media_type == models.TV else None
    number = episode.get("n") if watch.media_type == models.TV else episode.get("number")

    draft = _draft_request(watch, season, number)
    try:
        if resolver.is_in_library(draft):
            models.mark_seen(watch.id, key)
            return "already_in_library"
    except Exception:
        logger.exception("Library check failed for watch %s episode %s", watch.id, key)

    if watch.created_by is None:
        # No accounts: no queue to put this in and nobody to approve it, so it
        # downloads the way everything else does in open mode.
        try:
            _submit_direct(watch, season, number)
            outcome = "downloading"
        except Exception:
            logger.exception("Direct download failed for watch %s episode %s", watch.id, key)
            outcome = "submit_failed"
        models.mark_seen(watch.id, key)
        return outcome

    request, created = service.create_request(
        requested_by=watch.created_by,
        source=watch.source,
        media_type=draft.media_type,
        external_id=watch.external_id,
        title=watch.title,
        slug=watch.slug,
        year=watch.year,
        poster=watch.poster,
        season=season,
        episode_number=str(number),
        anime_type=watch.anime_type,
        audio_languages=watch.audio_languages,
        subtitle_languages=watch.subtitle_languages,
        watch_id=watch.id,
    )

    # Everyone following the series is told about the episode, not just whoever
    # started the watch. The two lists live in separate tables and nothing joined
    # them, so a second follower saw their series download in silence: the
    # request is subscribed to by its requester, and the poller names the owner
    # as that. Done before approval, so the notifications from there on reach
    # them.
    request_models.add_subscribers(
        request.id, [uid for uid in models.followers(watch.id) if uid != watch.created_by]
    )

    outcome = "queued"
    if created and request.status == request_models.PENDING and may_auto_download(watch):
        try:
            service.approve(request.id, decided_by=watch.created_by)
            outcome = "auto_approved"
        except Exception:
            # It stays pending and an approver can still act on it.
            logger.exception("Auto-approval failed for request %s", request.id)
            outcome = "auto_approval_failed"

    models.mark_seen(watch.id, key)
    return outcome


def refresh_year(watch: models.Watch) -> models.Watch:
    """The watch with its series' premiere year, corrected if it was stored wrong.

    The year is taken from the client when a series is followed, and before
    issue #21 the client sent the latest season's year: a follow from then keeps
    naming every new episode's folder after a year that is simply wrong, and a
    different wrong year from any download started by hand (#24). The title
    page's props carry the premiere, so the stored value is brought in line.

    Only for StreamingCommunity series — AnimeUnity's year never had the
    problem — and only a year that was actually read replaces the stored one:
    a failed lookup must not erase it. Best effort: the metadata is cached, and
    a miss leaves the watch exactly as it was.
    """
    if watch.media_type != models.TV:
        return watch
    try:
        from app.core import metadata

        year = metadata.title_metadata("tv", watch.external_id, watch.slug or "", "").get("year")
    except Exception:
        logger.info("Cannot read the year of watch %s; keeping %s", watch.id, watch.year)
        return watch
    if not year or str(year) == str(watch.year or ""):
        return watch
    logger.info("Watch %s (%s): year %s -> %s", watch.id, watch.title, watch.year, year)
    models.set_year(watch.id, str(year))
    return replace(watch, year=str(year))


_KEY_SEASON = re.compile(r"^S(\d+)E")


def _rebaseline_phantom_seasons(watch: models.Watch, episodes, seen: set[str],
                                fresh: list) -> bool:
    """Repair a ledger seeded from seasons the source never had (#40).

    Seasons used to be counted ``1..seasons_count``, and the site answers a
    season it lacks with season 1. A series numbered 1-4 and 10-14 was seeded
    with copies of season 1 as S05-S09 and nothing from S10 on - so once the
    real numbers are read, S10-S14 all look new and the back catalogue would
    be queued. The signature is exact: seen keys in a season inside the
    source's numbering that the source does not list. Those keys go (a real
    S05 published later must not already be "seen") and what is fresh now
    becomes the baseline, as a follow would have made it.
    """
    if watch.media_type != models.TV or not fresh:
        return False
    listed = {int(ep["season"]) for _, ep in episodes}
    if not listed:
        return False
    phantom = [key for key in seen
               if (m := _KEY_SEASON.match(key))
               and int(m.group(1)) not in listed and int(m.group(1)) < max(listed)]
    if not phantom:
        return False
    models.forget_seen(watch.id, phantom)
    models.seed_seen(watch.id, [key for key, _ in fresh])
    logger.warning(
        "Watch %s (%s): ledger held %d episode(s) of seasons the source does not list; "
        "re-seeded %d published episode(s) as seen instead of queueing them",
        watch.id, watch.title, len(phantom), len(fresh),
    )
    return True


def _baseline_specials(watch: models.Watch, fresh: list) -> list:
    """Seed season 0 for a watch made before it was enumerated (#49).

    Until then specials were dropped everywhere, so this watch's ledger has
    never held an S00 key and every special already published would look new.
    They are marked seen once, as following the series today would have done;
    a special published after this cycle is new as usual. Anything outside
    season 0 in ``fresh`` is left alone - it is genuinely new.
    """
    if watch.media_type != models.TV or not models.specials_pending(watch.id):
        return fresh
    specials = [key for key, _ in fresh if (m := _KEY_SEASON.match(key)) and int(m.group(1)) == 0]
    models.seed_seen(watch.id, specials)
    models.clear_specials_pending(watch.id)
    if specials:
        logger.info("Watch %s (%s): %d special(s) already published marked as seen",
                    watch.id, watch.title, len(specials))
    return [(key, ep) for key, ep in fresh if key not in specials]


def poll_watch(watch: models.Watch) -> dict:
    """Check one series. Returns a small summary, mostly for tests and logs.

    An anime film is skipped. Following one is refused now, but a watch made
    before that still exists, and every request it made would land on the same
    single file.
    """
    if watch.media_type == models.ANIME and not paths.is_anime_series(watch.anime_type):
        logger.debug("Watch %s (%s) is an anime film, skipped", watch.id, watch.title)
        return {"checked": 0, "new": 0, "outcomes": {}}
    episodes = current_episodes(watch)
    seen = models.seen_keys(watch.id)
    fresh = [(key, ep) for key, ep in episodes if key not in seen]
    if _rebaseline_phantom_seasons(watch, episodes, seen, fresh):
        fresh = []
    fresh = _baseline_specials(watch, fresh)
    # Only when something new is about to land: the year decides where it
    # goes, and a quiet cycle has no use for the lookup.
    if fresh:
        watch = refresh_year(watch)

    outcomes: dict[str, int] = {}
    for key, episode in fresh:
        try:
            outcome = process_episode(watch, key, episode)
        except Exception:
            logger.exception("Failed handling %s of watch %s", key, watch.id)
            outcome = "error"
        outcomes[outcome] = outcomes.get(outcome, 0) + 1

    if fresh:
        logger.info(
            "Watch %s (%s): %d new episode(s) %s", watch.id, watch.title, len(fresh), outcomes
        )
    return {"checked": len(episodes), "new": len(fresh), "outcomes": outcomes}


def run_poll_cycle() -> dict:
    """One pass over every active watch. Never raises: one bad series must not
    stop the others, and the loop above must keep running."""
    summary = {"watches": 0, "new": 0}
    # First, so a folder renamed outside the panel is followed before this
    # cycle asks whether a new episode is already there. Riding on this loop
    # because it is the panel's one periodic pass over the library.
    try:
        from app import library

        library.reconcile()
    except Exception:
        logger.exception("Library reconciliation failed")
    for watch in models.list_all():
        summary["watches"] += 1
        try:
            result = poll_watch(watch)
            summary["new"] += result["new"]
        except Exception:
            logger.exception("Poll failed for watch %s (%s)", watch.id, watch.title)
        finally:
            models.touch_checked(watch.id)
    return summary


async def watch_poller_loop():
    """Background task started from the app lifespan."""
    while True:
        await asyncio.sleep(_interval_seconds())
        try:
            await asyncio.to_thread(run_poll_cycle)
        except Exception:
            logger.exception("Watch poll cycle failed")
