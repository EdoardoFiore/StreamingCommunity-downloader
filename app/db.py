"""SQLite store for panel users, sessions, requests and notifications.

Deliberately stdlib-only: the panel is self-hosted by non-experts, so adding an
ORM or a separate database service would be a maintenance cost with no payoff at
this scale. What SQLite does buy us over the existing JSON files is transactions,
UNIQUE constraints (request deduplication) and atomic compare-and-set (state
transitions, work claiming).

Schema versioning uses ``PRAGMA user_version`` and the ordered ``MIGRATIONS``
list below — every migration runs exactly once, in order, inside a transaction.
An entry is normally a list of SQL statements; it may also be a callable, for
the rare migration whose decision cannot be expressed in SQL because it depends
on whether the database already existed.
"""

import json
import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from app.config import DB_FILE

logger = logging.getLogger(__name__)

_local = threading.local()
_path: Path = DB_FILE
_path_lock = threading.Lock()


# ── Connection handling ────────────────────────────────────────────────────────

def configure(path: Path):
    """Point the store at a different file. Used by tests; call before any query."""
    global _path
    with _path_lock:
        _path = Path(path)
    close_all()


def current_path() -> Path:
    return _path


def _new_connection() -> sqlite3.Connection:
    _path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def get_conn() -> sqlite3.Connection:
    """Return this thread's connection, opening it on first use.

    Downloads run in a 64-thread pool, so connections are per-thread rather than
    global; SQLite connections are not safe to share across threads.
    """
    conn = getattr(_local, "conn", None)
    key = getattr(_local, "path", None)
    if conn is None or key != str(_path):
        if conn is not None:
            conn.close()
        conn = _new_connection()
        _local.conn = conn
        _local.path = str(_path)
    return conn


def close_all():
    """Close this thread's connection. Other threads reopen lazily on next use."""
    conn = getattr(_local, "conn", None)
    if conn is not None:
        conn.close()
        _local.conn = None
        _local.path = None


@contextmanager
def tx():
    """Run a block inside a single write transaction.

    ``BEGIN IMMEDIATE`` takes the write lock up front so that read-then-write
    sequences (bootstrap counting users before inserting one, deduplicating a
    request before creating it) cannot interleave with another writer.
    """
    conn = get_conn()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def query(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    return get_conn().execute(sql, params).fetchall()


def query_one(sql: str, params: tuple = ()) -> sqlite3.Row | None:
    return get_conn().execute(sql, params).fetchone()


def execute(sql: str, params: tuple = ()) -> sqlite3.Cursor:
    return get_conn().execute(sql, params)


# ── Migrations ─────────────────────────────────────────────────────────────────

# Each migration is a list of statements. They are run one by one rather than
# through executescript(), which commits any open transaction implicitly and
# would take the user_version bump out of the migration's transaction.
_V1_AUTH = [
    """
    CREATE TABLE jf_setting (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    # jellyfin_user_id is the identity key, not the username: Jellyfin usernames
    # can be renamed, ids cannot.
    """
    CREATE TABLE jf_user (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        jellyfin_user_id  TEXT    NOT NULL UNIQUE,
        username          TEXT    NOT NULL,
        is_jellyfin_admin INTEGER NOT NULL DEFAULT 0,
        permissions       INTEGER NOT NULL DEFAULT 0,
        enabled           INTEGER NOT NULL DEFAULT 1,
        device_id         TEXT    NOT NULL,
        created_at        TEXT    NOT NULL,
        last_login_at     TEXT
    )
    """,
    # Only the SHA-256 of the session token is stored, so a database leak does
    # not hand out usable sessions. Rows are deleted on logout and when a user is
    # disabled, which is what makes revocation immediate.
    """
    CREATE TABLE jf_session (
        token_hash   TEXT PRIMARY KEY,
        user_id      INTEGER NOT NULL REFERENCES jf_user(id) ON DELETE CASCADE,
        csrf_token   TEXT    NOT NULL,
        created_at   TEXT    NOT NULL,
        expires_at   TEXT    NOT NULL,
        last_seen_at TEXT    NOT NULL
    )
    """,
    "CREATE INDEX jf_session_user ON jf_session(user_id)",
]


_V2_REQUESTS = [
    """
    CREATE TABLE jf_request (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        content_key        TEXT    NOT NULL,
        source             TEXT    NOT NULL,   -- streamingcommunity | animeunity
        media_type         TEXT    NOT NULL,   -- film | episode | anime
        external_id        TEXT    NOT NULL,
        slug               TEXT,
        title              TEXT    NOT NULL,
        year               TEXT,
        poster             TEXT,
        season             INTEGER,
        episode_number     TEXT,
        anime_type         TEXT,
        audio_languages    TEXT    NOT NULL,   -- JSON array, sorted
        subtitle_languages TEXT    NOT NULL,   -- JSON array, sorted
        available_snapshot TEXT,               -- tracks on offer when it was asked for
        status             TEXT    NOT NULL,
        problem            TEXT,               -- why it needs attention
        denial_reason      TEXT,
        requested_by       INTEGER NOT NULL REFERENCES jf_user(id),
        decided_by         INTEGER REFERENCES jf_user(id),
        decided_at         TEXT,
        job_id             TEXT,
        output_path        TEXT,
        created_at         TEXT    NOT NULL,
        updated_at         TEXT    NOT NULL
    )
    """,
    # One download per distinct piece of content, where "distinct" includes the
    # chosen tracks: the same film in Italian and in English are two requests.
    # Partial index, so a closed request never blocks asking for it again.
    """
    CREATE UNIQUE INDEX jf_request_open_key ON jf_request(content_key)
        WHERE status IN ('pending', 'approved', 'downloading', 'needs_attention')
    """,
    "CREATE INDEX jf_request_status ON jf_request(status)",
    "CREATE INDEX jf_request_job ON jf_request(job_id)",
    # Everyone who asked for this content, so a deduplicated request still
    # notifies each of them.
    """
    CREATE TABLE jf_request_subscriber (
        request_id INTEGER NOT NULL REFERENCES jf_request(id) ON DELETE CASCADE,
        user_id    INTEGER NOT NULL REFERENCES jf_user(id) ON DELETE CASCADE,
        created_at TEXT    NOT NULL,
        PRIMARY KEY (request_id, user_id)
    )
    """,
    """
    CREATE TABLE jf_notification (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id    INTEGER NOT NULL REFERENCES jf_user(id) ON DELETE CASCADE,
        request_id INTEGER REFERENCES jf_request(id) ON DELETE CASCADE,
        event      TEXT    NOT NULL,
        message    TEXT    NOT NULL,
        read_at    TEXT,
        created_at TEXT    NOT NULL
    )
    """,
    "CREATE INDEX jf_notification_user ON jf_notification(user_id, read_at)",
]


_V3_NOTIFICATION_CHANNELS = [
    # One row per Apprise target. The URL carries the secret (bot token, webhook
    # id), so it lives here rather than in data.json alongside the source domain.
    """
    CREATE TABLE jf_notification_channel (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        name        TEXT    NOT NULL,
        apprise_url TEXT    NOT NULL,
        events      TEXT    NOT NULL DEFAULT '[]',  -- JSON array; [] means every event
        enabled     INTEGER NOT NULL DEFAULT 1,
        created_at  TEXT    NOT NULL,
        updated_at  TEXT    NOT NULL
    )
    """,
    "CREATE INDEX jf_notification_channel_enabled ON jf_notification_channel(enabled)",
]


_V4_SERIES_WATCH = [
    # A followed series. Films are excluded by construction: there is no "next
    # episode" to wait for.
    """
    CREATE TABLE jf_series_watch (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        source             TEXT    NOT NULL,   -- streamingcommunity | animeunity
        media_type         TEXT    NOT NULL,   -- tv | anime
        external_id        TEXT    NOT NULL,
        slug               TEXT,
        title              TEXT    NOT NULL,
        year               TEXT,
        poster             TEXT,
        anime_type         TEXT,
        audio_languages    TEXT    NOT NULL,   -- JSON array, sorted
        subtitle_languages TEXT    NOT NULL,   -- JSON array, sorted
        -- Whose DOWNLOAD permission decides whether new episodes skip the queue.
        created_by         INTEGER NOT NULL REFERENCES jf_user(id),
        auto_approve       INTEGER NOT NULL DEFAULT 0,
        enabled            INTEGER NOT NULL DEFAULT 1,
        last_checked_at    TEXT,
        created_at         TEXT    NOT NULL,
        updated_at         TEXT    NOT NULL
    )
    """,
    # One active watch per series whoever asked for it: a second interested user
    # subscribes instead. Partial, so an unfollowed series can be followed again.
    """
    CREATE UNIQUE INDEX jf_series_watch_open ON jf_series_watch(source, media_type, external_id)
        WHERE enabled = 1
    """,
    "CREATE INDEX jf_series_watch_enabled ON jf_series_watch(enabled)",
    """
    CREATE TABLE jf_series_watch_subscriber (
        watch_id   INTEGER NOT NULL REFERENCES jf_series_watch(id) ON DELETE CASCADE,
        user_id    INTEGER NOT NULL REFERENCES jf_user(id) ON DELETE CASCADE,
        created_at TEXT    NOT NULL,
        PRIMARY KEY (watch_id, user_id)
    )
    """,
    # One row per episode already accounted for. A "highest episode seen" counter
    # would be wrong here: both sources publish out of order (specials, OVAs
    # numbered 0, dubs landing after later subs), and anything below the
    # watermark would be lost for good.
    """
    CREATE TABLE jf_watch_seen_episode (
        watch_id    INTEGER NOT NULL REFERENCES jf_series_watch(id) ON DELETE CASCADE,
        episode_key TEXT    NOT NULL,   -- S01E03 (tv) | E12 (anime)
        created_at  TEXT    NOT NULL,
        PRIMARY KEY (watch_id, episode_key)
    )
    """,
    # Links a request back to the watch that spawned it: drives the "approve once,
    # automatic from then on" flow and tells the queue where the request came from.
    "ALTER TABLE jf_request ADD COLUMN watch_id INTEGER REFERENCES jf_series_watch(id) ON DELETE SET NULL",
]


# A watch used to require an account to own it, which made the whole feature
# unavailable in open mode. It is now ownerless there: `created_by` is nullable
# and NULL means "the panel itself".
#
# SQLite cannot relax NOT NULL in place, so the table is rebuilt — and the two
# child tables with it, in this order. Dropping the old parent while children
# still pointed at it would cascade their rows away; by the time it is dropped,
# the copies already reference the new one and the originals are gone.
_V5_WATCHES_WITHOUT_ACCOUNTS = [
    """
    CREATE TABLE jf_series_watch_v5 (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        source             TEXT    NOT NULL,
        media_type         TEXT    NOT NULL,
        external_id        TEXT    NOT NULL,
        slug               TEXT,
        title              TEXT    NOT NULL,
        year               TEXT,
        poster             TEXT,
        anime_type         TEXT,
        audio_languages    TEXT    NOT NULL,
        subtitle_languages TEXT    NOT NULL,
        -- NULL when the panel runs without accounts. Otherwise the owner, whose
        -- DOWNLOAD permission decides if new episodes skip the queue.
        created_by         INTEGER REFERENCES jf_user(id),
        auto_approve       INTEGER NOT NULL DEFAULT 0,
        enabled            INTEGER NOT NULL DEFAULT 1,
        last_checked_at    TEXT,
        created_at         TEXT    NOT NULL,
        updated_at         TEXT    NOT NULL
    )
    """,
    """
    INSERT INTO jf_series_watch_v5
        SELECT id, source, media_type, external_id, slug, title, year, poster, anime_type,
               audio_languages, subtitle_languages, created_by, auto_approve, enabled,
               last_checked_at, created_at, updated_at
        FROM jf_series_watch
    """,
    """
    CREATE TABLE jf_series_watch_subscriber_v5 (
        watch_id   INTEGER NOT NULL REFERENCES jf_series_watch_v5(id) ON DELETE CASCADE,
        user_id    INTEGER NOT NULL REFERENCES jf_user(id) ON DELETE CASCADE,
        created_at TEXT    NOT NULL,
        PRIMARY KEY (watch_id, user_id)
    )
    """,
    "INSERT INTO jf_series_watch_subscriber_v5 SELECT * FROM jf_series_watch_subscriber",
    """
    CREATE TABLE jf_watch_seen_episode_v5 (
        watch_id    INTEGER NOT NULL REFERENCES jf_series_watch_v5(id) ON DELETE CASCADE,
        episode_key TEXT    NOT NULL,
        created_at  TEXT    NOT NULL,
        PRIMARY KEY (watch_id, episode_key)
    )
    """,
    "INSERT INTO jf_watch_seen_episode_v5 SELECT * FROM jf_watch_seen_episode",
    "DROP TABLE jf_series_watch_subscriber",
    "DROP TABLE jf_watch_seen_episode",
    "DROP TABLE jf_series_watch",
    "ALTER TABLE jf_series_watch_v5 RENAME TO jf_series_watch",
    "ALTER TABLE jf_series_watch_subscriber_v5 RENAME TO jf_series_watch_subscriber",
    "ALTER TABLE jf_watch_seen_episode_v5 RENAME TO jf_watch_seen_episode",
    """
    CREATE UNIQUE INDEX jf_series_watch_open ON jf_series_watch(source, media_type, external_id)
        WHERE enabled = 1
    """,
    "CREATE INDEX jf_series_watch_enabled ON jf_series_watch(enabled)",
]


# The bell was per-user only, so a panel with no accounts had no bell at all —
# and a download nobody requested had nowhere to be reported. A NULL user_id
# means the notification belongs to the panel, and is what the implicit user
# sees when there are no accounts.
#
# Rebuilt rather than altered: SQLite cannot relax NOT NULL in place. Nothing
# references jf_notification, so no child tables are involved this time.
_V6_PANEL_NOTIFICATIONS = [
    """
    CREATE TABLE jf_notification_v6 (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id    INTEGER REFERENCES jf_user(id) ON DELETE CASCADE,
        request_id INTEGER REFERENCES jf_request(id) ON DELETE CASCADE,
        event      TEXT    NOT NULL,
        message    TEXT    NOT NULL,
        read_at    TEXT,
        created_at TEXT    NOT NULL
    )
    """,
    "INSERT INTO jf_notification_v6 SELECT * FROM jf_notification",
    "DROP TABLE jf_notification",
    "ALTER TABLE jf_notification_v6 RENAME TO jf_notification",
    "CREATE INDEX jf_notification_user ON jf_notification(user_id, read_at)",
]


_V7_DOWNLOAD_HOOK = [
    # One row per outbound webhook fired when a download reaches a terminal
    # state. The URL routinely carries a token or an API key — a Jellyfin
    # refresh URL does, a Home Assistant one does — which is the same reason
    # jf_notification_channel lives here and not in data.json.
    #
    # Deliberately a URL and nothing else. There is no command column and there
    # will not be one: open mode grants MANAGE_SETTINGS to every anonymous
    # visitor (app/auth/deps.py), so a shell hook would be remote code execution
    # for anyone who can reach the panel.
    """
    CREATE TABLE jf_download_hook (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        name          TEXT    NOT NULL,
        url           TEXT    NOT NULL,
        method        TEXT    NOT NULL DEFAULT 'POST',
        headers       TEXT    NOT NULL DEFAULT '{}',  -- JSON object
        body_template TEXT    NOT NULL DEFAULT '',
        events        TEXT    NOT NULL DEFAULT '[]',  -- JSON array; [] means every event
        enabled       INTEGER NOT NULL DEFAULT 1,
        created_at    TEXT    NOT NULL,
        updated_at    TEXT    NOT NULL
    )
    """,
    "CREATE INDEX jf_download_hook_enabled ON jf_download_hook(enabled)",
]


def _v8_carry_over_open_mode(conn: sqlite3.Connection, fresh: bool):
    """Give an existing deployment the auth mode it was already running in.

    Which mode the panel runs in used to be decided at deploy time by the
    ``AUTH_ENABLED`` environment variable, and is now decided once, by a human,
    in the setup wizard, and stored in the ``auth_mode`` setting. A database
    that predates this migration holds no such answer, so an installation that
    was running open — no variable in its compose file — would come back after
    an upgrade asking a question nobody asked for, on a panel that until that
    moment needed no login.

    So the variable is read one final time, here and nowhere else, and only for
    a database that already existed: a fresh install always goes to the wizard,
    whatever the environment says. This is the last release in which the
    variable means anything; it is documented as removed.

    The backfill is skipped whenever the panel shows any sign of having been
    set up (a user, a Jellyfin URL, an explicit mode) — those installations
    already have their answer and ``setup_done()`` finds it.
    """
    if fresh:
        return
    if conn.execute("SELECT COUNT(*) AS n FROM jf_user").fetchone()["n"]:
        return
    configured = conn.execute(
        "SELECT 1 FROM jf_setting WHERE key IN ('auth_mode', 'jellyfin_url') LIMIT 1"
    ).fetchone()
    if configured is not None:
        return
    if os.getenv("AUTH_ENABLED", "0") == "1":
        # Deployed asking for Jellyfin but never configured: the wizard is
        # still the answer, and turning it open here would be a downgrade
        # nobody chose.
        return
    conn.execute("INSERT INTO jf_setting(key, value) VALUES('auth_mode', 'open')")
    logger.info("Carried an existing AUTH_ENABLED=0 deployment over to auth_mode=open")


_V9_FOLLOWER_LANGUAGES = [
    # What each follower asked for when they followed. The watch keeps one set
    # of languages for everyone — one file per episode — so a second follower
    # asking for a track the watch does not download used to be dropped without
    # a word. Kept per follower so an approver can see who wants what and merge
    # it in. NULL on rows from before this migration: nobody said.
    "ALTER TABLE jf_series_watch_subscriber ADD COLUMN audio_languages TEXT",
    "ALTER TABLE jf_series_watch_subscriber ADD COLUMN subtitle_languages TEXT",
]


_V10_LIBRARY_FOLDERS = [
    # Which folder in a library holds which title, filed under the title's id
    # at its source. The library check used to find a title only by rebuilding
    # its folder name from title and year, so anything that changed either —
    # a year corrected (#21), a title renamed at the source, a template edited
    # twice — made a folder full of episodes invisible and queued them again.
    #
    # `folder` is the folder's name under the library root, not a path: moving
    # the library, or remounting its volume somewhere else, must not orphan the
    # whole registry. `origin` says who decided (see app/library.py):
    # "download" and "matched" are the panel's, "manual" and "rejected" are a
    # person's, and the panel never overrides a person. The offsets place a
    # title's episodes inside a folder it shares — an anime split into parts
    # at the source, gathered into one series. `anchor_size` is the size of a
    # file known to be in the folder, which is how a folder renamed outside
    # the panel is found again; `missing_since` is how long it has not been.
    """
    CREATE TABLE library_folder (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT NOT NULL,
        media_type TEXT NOT NULL,
        external_id TEXT NOT NULL,
        title TEXT,
        folder TEXT NOT NULL,
        origin TEXT NOT NULL,
        season_offset INTEGER NOT NULL DEFAULT 0,
        episode_offset INTEGER NOT NULL DEFAULT 0,
        anchor_size INTEGER,
        missing_since TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(source, media_type, external_id, folder)
    )
    """,
    "CREATE INDEX idx_library_folder_title ON library_folder(source, media_type, external_id)",
]


def _v11_anime_versions(conn: sqlite3.Connection, fresh: bool):
    """Say which version of an anime each existing watch has been following.

    Until AnimeUnity's rebuild (#50) an Italian dub was a title of its own,
    "-ita" at the end of its slug, so the version followed was decided by the
    id and the watch's audio languages meant nothing: the title page had no
    track picker for anime and always sent ``["ita"]``. Now one title carries
    every language and the audio language *is* the choice of version — so
    left alone, every watch on an original would silently turn into a watch on
    the dub, and see nothing new until the dub caught up.

    The slug is the only record of which one was meant, and it is enough: a
    dub's ended in "-ita", anything else was the original, which on this
    source is Japanese for all but a handful of titles. Followers' own wishes
    get the same rewrite, or every one would show up as a language gap.
    """
    if fresh:
        return
    rows = conn.execute(
        "SELECT id, external_id, slug FROM jf_series_watch WHERE media_type = 'anime'"
    ).fetchall()
    for row in rows:
        dub = any(str(v or "").lower().endswith("-ita") for v in (row["external_id"], row["slug"]))
        wanted = json.dumps(["ita" if dub else "jpn"])
        conn.execute("UPDATE jf_series_watch SET audio_languages = ? WHERE id = ?",
                     (wanted, row["id"]))
        conn.execute("UPDATE jf_series_watch_subscriber SET audio_languages = ? "
                     "WHERE watch_id = ? AND audio_languages IS NOT NULL", (wanted, row["id"]))
    if rows:
        logger.info("Set the followed version on %d anime watch(es)", len(rows))


# Season 0 (specials, extras) used to be dropped from every enumeration (#49),
# so no ledger seeded before this holds a single S00 key: left alone, every
# special already published would arrive as new on the next cycle. The rows say
# which watches still need that baseline; the poller seeds S00 and deletes the
# row. A table rather than a column because only watches existing today need
# it - one followed from now on is seeded with S00 at follow time.
_V12_SPECIALS_BASELINE = [
    """
    CREATE TABLE jf_watch_specials_pending (
        watch_id INTEGER PRIMARY KEY REFERENCES jf_series_watch(id) ON DELETE CASCADE
    )
    """,
    "INSERT INTO jf_watch_specials_pending(watch_id) SELECT id FROM jf_series_watch WHERE media_type = 'tv'",
]


Migration = list[str] | Callable[[sqlite3.Connection, bool], None]

MIGRATIONS: list[Migration] = [
    _V1_AUTH,
    _V2_REQUESTS,
    _V3_NOTIFICATION_CHANNELS,
    _V4_SERIES_WATCH,
    _V5_WATCHES_WITHOUT_ACCOUNTS,
    _V6_PANEL_NOTIFICATIONS,
    _V7_DOWNLOAD_HOOK,
    _v8_carry_over_open_mode,
    _V9_FOLLOWER_LANGUAGES,
    _V10_LIBRARY_FOLDERS,
    _v11_anime_versions,
    _V12_SPECIALS_BASELINE,
]


def run_migrations():
    conn = get_conn()
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= len(MIGRATIONS):
        return
    # Told to the migrations that need it: at this point nothing has been
    # applied yet, so version 0 means the file is being created right now.
    fresh = version == 0
    for index in range(version, len(MIGRATIONS)):
        migration = MIGRATIONS[index]
        logger.info("Applying database migration %d", index + 1)
        conn.execute("BEGIN IMMEDIATE")
        try:
            if callable(migration):
                migration(conn, fresh)
            else:
                for statement in migration:
                    conn.execute(statement)
            # PRAGMA cannot be parameterised.
            conn.execute(f"PRAGMA user_version = {index + 1}")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    logger.info("Database ready at %s (schema v%d)", _path, len(MIGRATIONS))
