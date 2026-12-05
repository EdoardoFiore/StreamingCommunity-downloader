"""The hours of the week downloads are allowed to start in (#54).

A grid of seven days by twenty-four hours, set in Settings › Download: an hour
ticked means a download waiting for a slot may start during it. Only *starting*
is gated. A download that is running when its window closes finishes - an
episode, a film - and the ones behind it wait for the next opening, so a series
stops between two episodes instead of in the middle of one.

Two kinds of job ignore the window: a scheduled one at its time, and one
someone started by hand from the downloads page ("Avvia ora"). Both are a
person naming a moment, which is more specific than a weekly rule. They are
the ``priority`` jobs in ``app.jobs.DownloadSlots`` and also jump the line.

The grid is in the timezone of whoever saved it, sent by the browser, and not
in the server's: a container usually runs in UTC, and "the nights" drawn by a
person in Rome would otherwise open at 02:00 their time in winter and 03:00 in
summer. An unknown or missing zone falls back to the server's local time.
"""

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.config import get_settings

logger = logging.getLogger(__name__)

DAYS = 7    # Monday first, as datetime.weekday() counts them
HOURS = 24

# How long a waiting job sleeps before looking at the clock again while the
# window is what holds it back. Nothing announces the top of an hour, so this
# is the worst-case delay between a window opening and the line moving.
RECHECK_SECONDS = 30

# The settings are read on every check, and a check runs under the slots' lock
# whenever a waiting job wakes. A short cache keeps file reads out of that;
# saving the settings drops it at once (invalidate()).
_CACHE_SECONDS = 5
_cache_lock = threading.Lock()
_cache: tuple[float, dict] | None = None


def default_grid() -> list[list[int]]:
    """Every night, midnight to seven: what the grid shows before anyone draws on it."""
    return [list(range(0, 7)) for _ in range(DAYS)]


def normalize_grid(grid) -> list[list[int]]:
    """Seven lists of hours, each deduplicated and sorted. ValueError otherwise."""
    if not isinstance(grid, list) or len(grid) != DAYS:
        raise ValueError("La finestra deve avere 7 giorni")
    days = []
    for hours in grid:
        if not isinstance(hours, list):
            raise ValueError("Ogni giorno deve essere un elenco di ore")
        clean = set()
        for hour in hours:
            if isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour < HOURS:
                raise ValueError(f"Ora non valida: {hour!r}")
            clean.add(hour)
        days.append(sorted(clean))
    return days


def validate_timezone(name: str) -> str:
    """The IANA name if this Python can load it, "" for none. ValueError otherwise."""
    name = (name or "").strip()
    if not name:
        return ""
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Fuso orario sconosciuto: {name}") from exc
    return name


def invalidate() -> None:
    global _cache
    with _cache_lock:
        _cache = None


def _config() -> dict:
    global _cache
    now = time.monotonic()
    with _cache_lock:
        if _cache is not None and now - _cache[0] < _CACHE_SECONDS:
            return _cache[1]
    settings = get_settings()
    try:
        grid = normalize_grid(settings.get("download_window") or default_grid())
    except ValueError:
        logger.warning("Stored download window is malformed; ignoring it")
        grid = None
    zone = None
    name = settings.get("download_window_timezone") or ""
    if name:
        try:
            zone = ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            logger.warning("Unknown download window timezone %r; using the server's", name)
    config = {
        # A grid nobody can read restricts nothing: a stuck queue is the worse
        # failure, and the settings page refuses to save one in the first place.
        "enabled": bool(settings.get("download_window_enabled")) and grid is not None,
        "hours": [set(day) for day in grid] if grid else [],
        "zone": zone,
    }
    with _cache_lock:
        _cache = (now, config)
    return config


def _local(moment: datetime, zone) -> datetime:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(zone) if zone is not None else moment.astimezone()


def _allows(config: dict, moment: datetime) -> bool:
    local = _local(moment, config["zone"])
    return local.hour in config["hours"][local.weekday()]


def enabled() -> bool:
    return _config()["enabled"]


def is_open(now: datetime | None = None) -> bool:
    """Whether a waiting download may start now. Always True when the window is off."""
    config = _config()
    if not config["enabled"]:
        return True
    return _allows(config, now or datetime.now(timezone.utc))


def next_opening(now: datetime | None = None) -> datetime | None:
    """When the window next opens, in UTC. None when it is open now, off, or never opens.

    Walked hour by hour in UTC and judged in the window's zone, so a daylight
    saving change - an hour that happens twice, or not at all - is handled by
    the conversion rather than by arithmetic on local times.
    """
    config = _config()
    now = now or datetime.now(timezone.utc)
    if not config["enabled"] or _allows(config, now):
        return None
    probe = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    for _ in range(DAYS * HOURS + 2):
        probe += timedelta(hours=1)
        if _allows(config, probe):
            return probe
    return None


def status(now: datetime | None = None) -> dict:
    """What the interface shows: whether downloads may start, and if not, when."""
    config = _config()
    opening = next_opening(now)
    return {
        "enabled": config["enabled"],
        "open": is_open(now),
        "next_opening": opening.isoformat() if opening else None,
    }
