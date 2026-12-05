# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A self-hosted FastAPI web panel that searches and downloads films, TV series and anime from
StreamingCommunity and AnimeUnity into a Jellyfin library. It handles M3U8 parsing, AES-CBC segment
decryption, parallel downloading and FFmpeg merging.

Access can be authenticated against a Jellyfin server; there is no local password store.
Authentication is **opt-in, and the choice is made once in the setup wizard**, not by an
environment variable: "Collega a Jellyfin" or "Continua senza Jellyfin", stored as the `auth_mode`
setting in `panel.db`. Until it is answered the panel serves nothing but the wizard.

## Running the Project

```bash
pip install -r requirements.txt
python main.py            # http://127.0.0.1:8000, open mode

pip install -r requirements-dev.txt   # tests only; kept out of the runtime image
pytest -q
```

**Prerequisites:** FFmpeg on PATH (the Docker image installs it). All ffmpeg invocations resolve
their binary through `app.core.ffmpeg_path.get_ffmpeg_exe()` — never call `ffmpeg`/`ffmpeg-python`
directly. Order: `FFMPEG_PATH` env override, then system PATH, then the static binary bundled by
`imageio-ffmpeg`. The fallback exists because Windows has no `apt install ffmpeg` equivalent — users
without it on PATH used to get an opaque `WinError 2` deep inside the Join step.

**Single process only.** Download job state lives in memory in `JobManager`, so running uvicorn with
`--workers > 1` or scaling the container would leave each worker blind to the others' downloads.

## Architecture

### Entry flow

`main.py` → `app.main:app`. The lifespan runs database migrations, registers the request→job
listener and starts the schedule loop. `AuthMiddleware` resolves the session cookie for every
request before any route runs.

### Layout

**`app/core/`** — source interaction and the download engine
- `page.py` — domain check, and the StreamingCommunity search. `_data_page()` /
  `fetch_page_props()` read the Inertia payload out of the server-rendered page's
  `data-page` attribute — no XHR headers, no session — and `normalize_title()` is the
  one place a raw title becomes a result. `home.py` uses all three.
  Pages of the source go through `get_localized()` / `site_url()`, never a literal
  `/it`: some hosts serve no locale segment (#34), and the form each host answers
  to is learned from a 404 and remembered per host.
- `home.py` — the shelves each source publishes on its own front page, behind a TTL
  cache keyed on `(source, host)`, so a rotation cannot reach the old domain's entry
- `domain_recovery.py` — finds the source domain again when it rotates: scrapes a
  third-party page, guards the candidate, verifies it, and *proposes* it
- `metadata.py` — plot/genres/rating/artwork/trailer, all from the title page's own props,
  behind an in-process TTL cache
- `naming.py` — the file/folder naming templates and their validation
- `film.py` — movie resolve + download; also owns `_collect_audio_tracks` / `_collect_subtitle_tracks`, which `tv.py` and `animeunity.py` import
- `tv.py` — seasons, episodes, per-episode languages, episode download
- `hosts.py` — validation and verification of the AnimeUnity host and the video host override
- `animeunity.py` — AnimeUnity, an Inertia site since its rebuild (#50): search
  (`/archive`, 30 a page, the source's own `type` and `language=ita` filters), title
  record and related titles (`/anime/{id}-{slug}`), episodes (`/api/anime/{id}/episodes`,
  JSON, 120 a page by sequence number), player page (`props.embedUrl`), download
- `m3u8.py` — `M3U8_Parser`, `M3U8_Segments`, `M3U8_Downloader`, `Decryption`, `download_m3u8()`
- `paths.py` — destination paths (`film_path`, `episode_path`, `anime_path`). The request system's library check goes through these, so a change here changes both. Names come from `naming.py`; the optional `templates=` argument is what lets the library check ask for the *legacy* layout.
- `headers.py` — user-agent rotation, `sanitize_filename`
- `_shared.py` — embed parsing, M3U8 URL/key, `MissingAudioTrackError`, `with_retry`,
  and stream resolution (`resolve_stream`, `fetch_key_from_playlist`,
  `_FALLBACK_PROVIDERS`)

**`app/auth/`** — Jellyfin SSO, permissions, users
- `jellyfin.py` — HTTP client (MediaBrowser header, stable DeviceId, X-Forwarded-For with retry)
- `session.py` — server-side sessions (opaque token, SHA-256 stored)
- `permissions.py` — independent `IntFlag` permissions
- `deps.py` — `AuthMiddleware`, public allowlist, `require(...)`
- `router.py` / `users_router.py` — setup, login, user import and management

**`app/requests/`** — the request queue
- `models.py` — records, content key, allowed transitions
- `resolver.py` — re-resolution at approval, track verification, library check
- `service.py` — lifecycle and job wiring
- `notify.py` — dispatch; `CHANNELS` is the list every delivery fans out to
- `apprise_channel.py` — external channels (Discord, Telegram, ntfy, …) as Apprise URLs
- `router.py` — endpoints

**`app/watches/`** — followed series and anime
- `models.py` — watch records, followers, the seen-episode ledger
- `poller.py` — periodic enumeration, diff against what is seen, auto-download decision
- `router.py` — follow, unfollow, status, manual check

**`app/mcp/`** — MCP server for AI agents, at `/mcp` on the panel itself
- `server.py` — the `/mcp` ASGI endpoint (switch, bearer token, Streamable HTTP transport) and
  the session manager the lifespan runs
- `auth.py` — the single token: stored hashed, owned by whoever generated it
- `tools.py` — the tools, each a thin call into an existing route handler

**`app/`** — `jobs.py` (thread pool, `DownloadSlots`, SSE broadcast), `download_window.py` (the
weekly hours downloads may start in, #54), `downloads_notify.py` (notifications
for downloads that skipped the queue, one summary per season/series), `downloads_hooks.py`
(post-download webhooks and the Jellyfin library refresh), `library.py` (the registry of which
folder holds which title; endpoints in `routers/library.py`, UI in `static/library.js`), `schedule.py`, `db.py`,
`config.py`, `progress.py`, `writable.py` (the boot check that temp, config and libraries can be
written), `updates.py` (the new-version check against GitHub releases, and the only renderer of
their notes: everything is escaped there, so `notes_html` is the one server-made HTML the frontend
inserts as is; badge in `static/panel.js`), `updater_client.py` (the panel's side of `updater/`, the
optional service that replaces the panel's container), `routers/`, `templates/`, `static/`

### Persistence

- `panel.db` (SQLite, stdlib `sqlite3`) — users, sessions, requests, notifications, notification
  channels, download hooks, followed series, the library folder registry, and the `auth_mode` answer. Migrations are the ordered
  `MIGRATIONS` list in `app/db.py`, applied against `PRAGMA user_version`. Never edit an applied
  migration; append a new one. An entry is a list of SQL statements, or a `(conn, fresh)` callable
  when the decision depends on whether the database already existed — `fresh` is the only way to
  tell an upgrade from a first run, since a brand-new file reaches the last migration in the same
  pass as the first.
- `data.json` — source domain, AnimeUnity/video host overrides, library paths, performance settings, domain-recovery switches,
  naming templates, output container. Anything carrying a secret goes in `panel.db` instead. Written only through
  `config.update_data()`, which holds the file lock: a background thread writes `domain`. Runtime state, not committed:
  a baked-in source domain ships stale, since the domain rotates. Tests get one from the
  `_configured_domain` autouse fixture in `tests/conftest.py`.
- `schedule.json` — scheduled downloads

Point `DB_FILE`, `DATA_FILE` and `SCHEDULE_FILE` at a persistent volume in Docker; see
`docker-compose.template.yml`.

**The image runs as root by default and must also run under any `user:` (#28).** Everything the
panel writes inside the image itself (`/app/tmp`, `/app/config`) is created `1777` in the
Dockerfile; anything new it writes in-image needs the same, or a non-root container fails only once
a download starts. `writable.check()` runs first in the lifespan, before migrations: temp and config
not writable is fatal and names the uid and every path, a library is only a warning (it may be a
mount that comes up later). A `PermissionError` is not auto-retried on POSIX; on Windows it can be
a sharing violation, which is.

`docs/` holds README screenshots only. It is **not** served by the app and is excluded from the
image — the favicon lives in `app/static/`. Design notes go in `design/`, likewise never served:
anything under a mounted static directory is readable by unauthenticated visitors.

### Rules that are easy to break

- **The source domain never comes from the client.** Use `app.config.configured_domain()`. Same for
  the requester's identity, which comes from the session, never from a request body.
- **Open mode has exactly one source of truth: `models.runtime_open_mode()`**, reading the
  `auth_mode` setting. It replaced an `AUTH_ENABLED` env var that was read as an import-time
  constant in three modules — so every test needed three patches, and the two switches could
  disagree: `AUTH_ENABLED=0` did not merely default to open, it made the wizard answer 404, leaving
  Settings offering a "Collega a Jellyfin" button that could not work. Do not reintroduce a
  deploy-time override. Databases predating the removal are carried over by migration v8 in
  `app/db.py`, the only place that still reads the variable.
- **Every `/api` route needs a decision**: public allowlist, `SESSION_ONLY_PATHS`, or a
  `require(...)` dependency. `tests/test_permissions.py` fails otherwise.
- **No ADMIN super-permission.** Flags are independent, so an administrator can exist who never sees
  the request queue.
- **Two caches are keyed on the source host, and both are also cleared explicitly.**
  `home` and `metadata` put the domain in the cache key, and `clear_cache()` is called
  at the only two places the domain is written — `domain_recovery.apply_candidate()`
  and `PUT /api/domain`. The key is the half that stays correct when a third write
  site is added and forgets the call; without it the panel served the old domain's
  artwork, and its now-dead image URLs, for six hours after a rotation. Not inside
  `config.update_data()`: that would make `app.config` import `app.core`.
- **StreamingCommunity's kind filter is applied per page, and the panel is built
  around that.** The source has no filter of its own and groups results by kind —
  measured, "the" answers sixty series and not one film on page 1, with the films
  further in. So a filtered page coming back empty means "none of that kind here",
  never "no more results", and the frontend keeps offering the next page while a
  filter is on. AnimeUnity filters at the source, where the offset walks the filtered
  catalogue, so there an empty page really is the end.
- **`type` is not `media_type`.** Every AnimeUnity record has `type == "anime"` and the
  whole anime flow keys off that, from the detail modal to the episodes endpoint to
  the job kind. The source's own word (movie/tv/ova/ona/special/tv_short — lower case
  since #50, capitalised in rows stored before it) rides beside it in `media_type`. Folding one into the other is what made
  every anime, films included, render as a TV series. The reverse holds for the
  layout: `paths.is_anime_series()` names the film (`_ANIME_FILM_KINDS`: `movie`,
  `film`) and treats every other value as a series — listing the series kinds instead sent an ONA down the
  single-file path, every episode overwriting one episode-less file.
- **Seasons are the numbers the title page lists, never `1..seasons_count`.** Numbering has
  holes — Bake Off Italia is 1-4 and 10-14, `seasons_count` 9 (#40) — and the site answers a
  season it lacks with **season 1**, status 200. Counting showed five copies of S01 and filed them
  as S05-S09. `tv.get_season_numbers()` is the enumeration everywhere, and `get_info_season()`
  refuses a page whose `loadedSeason.number` is not the one asked. Watch ledgers seeded before
  the fix hold those phantom seasons; `poller._rebaseline_phantom_seasons()` drops them and
  re-seeds instead of queueing the real seasons as new. **Season 0 is a season** — the specials,
  Jellyfin's `Season 00` (#49) — so never `season or 1`: `paths.season_or_first()` defaults only
  `None`. Ledgers from before it was enumerated get their S00 baseline once, through the
  `jf_watch_specials_pending` rows migration v12 wrote.
- **A page payload is unescaped exactly once.** BeautifulSoup decodes HTML entities in
  attribute values itself — the `data-page` on both sources — so there is no
  `html.unescape()` on top, and adding one
  would turn a plot's `&amp;amp;` into `&`.
- **Never substitute an audio track.** `strict_audio=True` on the request path turns a missing
  language into an error and parks the request for a human.
- **An anime's language is a video, not a track (#50).** AnimeUnity used to keep an Italian
  dub as a title of its own; now one title has a `videos` entry per language on every
  episode, each a separate stream with its soundtrack muxed in and no renditions in the
  playlist. So `animeunity.pick_video()` *is* the audio choice — one per file, Italian
  first, `MissingAudioTrackError` under `strict` — and nothing widens an anime request to
  other requesters' languages: a union could only hand someone the other version. Episodes
  are published per language on separate schedules (the dub trails by months), so a watch
  counts an episode only once it exists in the watch's languages (`poller.current_episodes`),
  a batch queues only those, and changing an anime watch's languages re-seeds
  (`poller.reseed_after_language_change`) or the gap would arrive as new episodes.
  Watches from before #50 always carried `["ita"]` whatever they followed; migration v11
  rewrites them from the slug (`-ita` was the dub, anything else the original, `jpn`).
  Old dub ids either survived or answer 301 to the title they were folded into;
  `animeunity.resolve_id()` follows that, since the episodes API only 404s.
- **`max_segment_workers` is a process-wide ceiling, not a per-download target.**
  `m3u8.segment_budget()` returns one `AdaptiveLimiter` for the whole panel, held around each
  segment request. Sizing a pool per download instead multiplies it by `max_concurrent_downloads`
  and reproduces the 503 storms and container DNS exhaustion it exists to prevent. The limiter
  halves its allowance on pushback (`penalise()` on a retriable status or a connection error, once
  per `PENALTY_INTERVAL`) and climbs back one slot per allowance served (`reward()` on a 200) —
  a non-retriable status teaches it nothing, because a verdict is not congestion. `Retry-After`
  wins over the computed backoff. Segments go through the download's pooled `requests.Session`,
  never a bare `requests.get` — one DNS lookup per download instead of one per segment.
- **A library path is validated before it is stored.** A Windows path on a Linux host is accepted by
  every layer below (a backslash is a legal filename character there) and only surfaces as FFmpeg's
  "Protocol not found" after a download has finished. `paths.windows_path_problem()` guards both
  `PUT /api/domain/libraries` and the top of `_download_m3u8`; FFmpeg filenames built from a library
  root go through `ffmpeg_file_arg()`.
- **A watch never downloads anything itself.** `app/watches/poller.py` turns a new episode into an
  ordinary request and lets `service.create_request` / `service.approve` do the rest, so dedup, the
  library check and notifications keep working. Whether it is approved on the spot comes from the
  owner's live `DOWNLOAD` permission or the per-series `auto_approve` flag — never from the client.
- **Following a series seeds every episode already published.** Without that baseline the next
  cycle treats the whole back catalogue as new; an empty enumeration is treated as a read failure
  and the follow is rolled back.
- **Anything user-owned is unavailable in open mode.** The implicit user has no `jf_user` row, so a
  foreign key would fail. Check the user the middleware resolved (`is OPEN_MODE_USER`) rather than
  asking the `auth_mode` setting again: the sentinel cannot disagree with the middleware, and it
  costs no query.
- **A batch's expected total is fixed before its first job is submitted**, and every job created
  must reach a terminal listener exactly once — otherwise the batch never closes and its summary
  never fires. That is why `jobs.py` notifies listeners on *every* path out of `_run_download`,
  including the job cancelled before it started, and why `cancel()` notifies for a job still
  `scheduled` that the executor never saw.
- **Download slots are granted in arrival order, and the limit changes in place.**
  `jobs.DownloadSlots` replaced a `BoundedSemaphore`, which promised no wake-up order — so the
  downloads page could not say what starts next — and which `update_max_concurrent()` *replaced*,
  leaving jobs already waiting under the old limit beside new ones under the new (3 → 5 could run
  8). A waiting job carries a `queue_seq` ticket, broadcast as `job_queued`; the page numbers the
  "In attesa" list by it, so a new way into a slot that skips the line breaks a promise on screen.
- **The download window gates starting, never running (#54).** `download_window.is_open()` is
  `DownloadSlots`' gate: while it says no, only `priority` jobs take a slot — a schedule at its time
  (`_fire_job`) and "Avvia ora" on a waiting job (`fire_now`) — and they also go ahead of the line,
  which is ordered by `(not priority, queue_seq)`. A download running when the window closes
  finishes; the next episode waits. Nothing announces an opening, so a waiter re-checks every
  `RECHECK_SECONDS`. The grid is judged in the timezone the browser saved with it, never the
  container's (usually UTC); `tzdata` is a requirement because Windows has no zone database. A
  window that cannot be read restricts nothing, and one with no hours cannot be switched on.
- **A direct film download asks the library first (#56).** `resolver.film_on_disk()` is the
  request path's own check (file *and* tracks): a complete file answers 409 `in_library` unless
  `force`, which only a person's confirmation sets; a file missing a chosen track is re-downloaded
  with the chosen tracks *plus* the ones it already holds, since the new file replaces it.
  Episodes keep their own presence-only "solo mancanti" (#30).
- **Pausing is per batch and never touches a running download (#43).** A job mid-download holds a
  vixcloud token issued when it started; a job still waiting asks for its own when it starts, so
  only those are held back. A paused job leaves the line *and its executor thread* — `parked`
  keeps the call and `resume_batch()` resubmits it, behind whatever queued since. Parked
  jobs notify nobody (they are not over); `cancel()` notifies for one, as it does for a
  `scheduled` job, or its batch never closes. Parking on the thread instead would let a paused
  series hold all 64 workers and starve every other download.
- **Cancelling a batch can take its files with it, and that part is a file deletion.**
  `cancel_batch()` cancels the waiting jobs before the running one (or a sibling takes the slot it
  frees), each through `cancel()` so every job still reaches its listeners once. With
  `delete_files` — which also takes `MANAGE_FILES`, as the file manager's delete does — the
  episodes already finished leave the library via `remove_download_output()`: video, its `.vtt`
  siblings, then folders left empty, never outside a configured library and never its root. Their
  listeners already heard "done" and are not told again; the batch summary is `silence()`d
  instead, since it would count as downloaded what is gone. A job finishing in the instant after
  the cancel carries `purge` and removes what it just wrote.
- **An automatic retry is not a way out of a job.** `_run_download` loops on `_attempt()` up to
  `AUTO_RETRIES` times, `AUTO_RETRY_DELAY` apart, outside the semaphore; the job keeps its id and
  stays `queued` meanwhile, so listeners still fire once, with the final outcome. A manual retry
  (`JobManager.retry()`) is the opposite: a *new* job, out of its batch, because the batch already
  counted the old one. Tests run with `AUTO_RETRIES = 0` (autouse fixture in `tests/conftest.py`).
- **A watch has one set of languages; followers each keep what they asked for.** The per-follower
  columns on `jf_series_watch_subscriber` exist only to report the gap
  (`models.missing_languages()`) and to merge it on an approver's decision — never to change the
  watch on a follower's behalf, since every added track grows every future episode for everyone.
- **External channels have no in-app recipient to wait for.** `AppriseChannel` fires with an empty
  user list on purpose: a direct download in open mode has no account, but the webhook is still the
  point. `InAppChannel` keeps the guard — with no recipients there is nothing to insert.
- **Never `confirm()`, `alert()` or `prompt()` in the frontend.** Confirmations go through
  `scConfirm()` and text entry through `scPrompt()` in `app/static/app.js`, which resolve a Promise
  from a Tabler modal. A browser dialog ignores the panel's theme, cannot be styled, and on mobile
  reads as a page-level warning rather than as part of the interface.
- **An empty `events` array on a notification channel means *every* event**, not none. Any UI
  offering a selection has to express "all" as its own state, or unchecking the last box silently
  subscribes to everything.
- **A download with a missing segment must fail, never join.** TS concatenated with gaps produces a
  file that opens, plays, and is wrong — and lands in the library looking like a good one. Failing
  is recoverable because the download can be run again; a silently truncated film is not, because
  nobody knows to. `_require_every_segment()` reads the *filesystem*, not `_failed_segments`: a run
  cut short by the watchdog never attempts the rest, so the bookkeeping is emptiest exactly when
  most of the download is absent.
- **The progress bar counts segments obtained, not attempts made.** It is also the input to the
  stall watchdog (`timer()`), so counting failures as progress does not just misreport — it stops a
  source failing every single request from ever tripping the timeout.
- **A domain found automatically is proposed, never adopted.** The page it comes from is edited by
  people we do not control, and the domain decides where every search, image fetch and download
  referer goes. `domain_recovery.is_plausible()` is the guard, and its load-bearing rule is that a
  candidate must be a **second-level domain**: checking only the first label would accept
  `streamingcommunity.attacker.tld`, where the part that decides where the traffic lands is the
  attacker's. The name pattern is a module constant with an env override and **must not become a
  settings field** — a text box that relaxes an SSRF guard is a loaded gun. `verify()` is
  deliberately stricter than `PUT /api/domain`, which accepts an empty version string: an admin
  typing a host in is making a decision, a web page is not. `domain_auto_apply` opts out of all of
  this and is off by default.
- **Title metadata has one provider and needs no credential.** It comes from the title page's own
  props — the payload already fetched to find `tmdb_id` — so it costs no request of its own. Two
  other providers were tried and removed after being measured, and the measurements are the reason:
  the site's `/api/titles/preview` endpoint answers 419 (Laravel CSRF) to every request the panel
  can make and never once worked, while TMDB turned out not to be an upgrade at all — the site
  copies its synopses from TMDB, so the text was usually identical, and the round trip *lost* a
  trailer on one title, a logo on another and 1100 characters of plot on a third. Do not re-add a
  provider without measuring it against the props on real titles first.
- **`metadata.cached_tmdb_id()` never does I/O.** A stream fallback would read it at download time,
  and a download that is about to succeed must not pay a round trip to discover a fallback it will
  not use.
- **When stream resolution has nothing to fall back to, the primary error must survive.**
  `_FALLBACK_PROVIDERS` is empty: a second road through vixsrc was built and removed, because that
  site is now a client-rendered app whose HTML carries no playlist, token or `.m3u8` at all — the
  data would have to come from reverse-engineered internal calls that break silently on any of
  their deploys. `resolve_stream()` is the seam a replacement plugs into, and the resolution
  context (`tmdb_id`, media type, season, episode) is already threaded from every caller.
  A user told "no alternative source" when the real failure was Cloudflare has been sent to debug
  the wrong thing, so the original exception is re-raised unchanged. AnimeUnity is excluded from
  all of it on purpose: no TMDB id, different embed host. `fetch_key_from_playlist()` exists so a
  new provider does not have to solve the key again — it is read from the playlist with an
  allowlisted host, never assumed.
- **Download hooks are HTTP-only, and blind.** There is no shell hook and there must not be one:
  open mode grants `MANAGE_SETTINGS` to every anonymous visitor, so a command would be RCE for
  anyone who can reach the panel. A webhook pointing at a private address is the *point* (that is
  where Jellyfin is), so the mitigation is that the response body never reaches the caller and is
  never logged — only the status code. Failure logs name the hook, never its URL.
- **Changing a naming template must not hide files already in the library.**
  `resolver.existing_file()` probes the current template *and* `naming.LEGACY_TEMPLATES`, each with
  its `.mkv` sibling; with the defaults the two render identically and it collapses back to two
  stats. In the UI a blank field means the default — its placeholder shows what that is, synced
  from `/api/domain/settings/naming-defaults` so the markup's copy cannot drift — and the frontend
  substitutes it before saving, because the server rejects an empty template outright. `naming.render()` never raises — it runs inside a download, after the bytes are fetched —
  so everything it would paper over is refused by `naming.validate()` at save time. Never
  `str.format` a user template: `{title.__class__}` leaks attributes and a stray `{` raises
  mid-download.
- **The library check asks the name first and the registry second; neither ever moves a file.**
  By name: the canonical path, plus — for series and anime series — the same title's folders
  under other years. Before #21 the folder year was the latest season's, so libraries hold
  `I Simpson/`, `I Simpson (2025)/`, `I Simpson (2026)/` for one show (#24).
  `resolver.series_years()` finds them by rendering the folder template with each year the library
  root mentions — no parsing of names back — and refuses any year *earlier* than the canonical
  one: a wrong year was always a later season's, an earlier one is a remake's original. By
  registry: `app/library.py` keeps `library_folder` rows keyed on `(source, media_type,
  external_id)`, the folder stored as a name under the library root so a remounted volume does not
  orphan it. `origin` says who decided, and **the panel never overrides a person**: `download` and
  `matched` are filed automatically (matched only when a download lands, never on an episode list
  being opened, never for a film or anime film); `manual` and `rejected` come from Settings ›
  Associazioni or the title page. Correcting an id or a folder *rejects* the old pair instead of
  deleting it — otherwise the next download matches the same folder by name and files it again —
  and `series_years(exclude=)` skips rejected folders for the same reason. Only a `manual` row
  decides where new files go (`library.destination()`, called by `resolver.destination_path()` and
  by all three downloaders), with `season_offset`/`episode_offset` placing a title inside a shared
  folder: that is how an anime split into parts at the source becomes one series. Check and
  download build that path with the same `paths.placed_*` functions; keep it that way. Without a
  `manual` row an episode joins the series' folder already on disk, not the canonical one
  (`resolver.series_home()`, through `series_episode_path()` for the request path and both episode
  downloaders): the one holding the most of that season, then the most episodes, canonical on a
  tie, and never an empty folder. Writing to the canonical year instead gave Ted Lasso a new
  `(2020)/` beside the `(2026)/` holding the whole series — two series in Jellyfin. The counting is
  what stops one stray episode from capturing the series, the reason only `manual` used to decide;
  the registry's `download`/`matched` rows still do not. An
  associated folder is otherwise searched by the `SxxEyy` in file names, because the title is the
  part that may have changed. `library.reconcile()` (every poll cycle, and a button) follows a
  folder renamed outside the panel by the byte size of a file known to be in it — no inode, which
  Windows lacks — accepting exactly one candidate, and forgets a folder missing for 30 days only
  while the library root was readable and not empty. A followed series' stored year is corrected
  from the title props by `poller.refresh_year()`, only in a cycle that found something new.
- **The container is one setting read in one place, and nothing is ever re-encoded.**
  `container.configured()` is the only source; `paths.*_path()` take `container=` the way they take
  `templates=`, and everything downstream infers the container from the extension of the file it is
  handed rather than from a second lookup — which is what makes the temp audio tracks (genuinely
  `.mp4`) mux correctly while the destination is Matroska. Three consequences worth knowing.
  `movflags` is mov/mp4-private: handed to the matroska muxer FFmpeg refuses the whole command, at
  the end of the download, after every byte is fetched. The remux now reads and writes the *same*
  extension, so it stages a dot-prefixed sibling in the library folder and `os.replace()`s it —
  dot-prefixed because a Jellyfin scan running meanwhile would otherwise index the half-written
  file as a second copy, and a sibling rather than something under `tmp/` because `os.replace`
  cannot cross a filesystem. And `resolver.candidate_paths()` probes one extension per known
  container, configured first: two axes, one stat each, which is what
  `tests/test_naming_library_check.py` pins at exactly two. A finished download deletes the same
  stem in the *other* container, because Jellyfin reads `Film.mkv` and `Film.mp4` in one folder as
  two versions of one film — the exact sibling only, and only once the new file is complete. Video and audio are always stream-copied
  — the source is H.264 + AAC, native to both — so the only conversion is WebVTT to `mov_text`, and
  only when subtitles are embedded into MP4. A transcoding option does not belong here: it would
  turn a four-minute download into an hours-long CPU job under a stall watchdog built for neither.
- **An MCP tool that changes anything calls the route handler, never the layer beneath it.** The agent acts as the
  token's owner, with their live permissions (`auth.token_owner()`), passed to the handler as
  `request.state.user` exactly as `AuthMiddleware` would set it; the tool checks the permission
  the route's dependency declares, since dependencies do not run on a direct call. The first
  version reimplemented follow, season batches and requests beside the routers and lost, in
  turn: the seed-or-roll-back (an unreadable source left a watch armed with no baseline, so the
  next cycle queued the back catalogue), `downloads_notify.abandon()` (a season that failed
  mid-submit never closed its batch), and the requester (it filed requests as the first Jellyfin
  admin). The token itself fails closed — no stored hash means no access — travels only in the
  `Authorization` header (a query string lands in proxy logs), and is not a second server:
  `/mcp` is a route of the panel, in `PUBLIC_PATHS` only because it authenticates itself.
- **Only a `v*` tag publishes the release image.** `latest` used to move on every push to `main`,
  so the update button could install commits no release announced. `main` now runs the tests and
  builds nothing; other branches publish to the `-dev` packages. Merging is not shipping: tag it.
  `.gitlab-ci.yml` is a separate pipeline and still also builds its default branch.
- **An install without Docker updates through `update.py`, run by a person (#57).** Stdlib only,
  since it runs when the dependencies are what is changing. Only `releases/latest` with a plain
  `vX.Y.Z` tag, never a branch; a clone checks out that tag, a zip install is replaced file by file
  and loses what the release dropped, tracked in `.update-manifest.json` so only files that came
  from a release are ever deleted. Runtime state (`PROTECTED_*`) is never written. No panel button
  runs it, for the reason the Docker updater is a separate service.
- **The panel never holds the Docker socket, and the updater takes no parameters.** `updater/`
  is a separate, optional image: stdlib only, `network_mode: none`, reached over a Unix socket in a
  shared volume, with one verb (`docker compose pull` and `up -d --no-deps` on the panel's service,
  found from compose labels). Mounting the socket in the panel would be root on the host for
  anything that compromises it, and open mode gives `MANAGE_SETTINGS` to every visitor, so
  `POST /api/updates/install` refuses with no new release or with a job that a restart would lose.
  The service owns the state because the panel is what gets replaced. It does not recreate itself:
  that would kill the process running the command. Its Compose and the host's can disagree on the
  `com.docker.compose.image` label (measured: v5.6.1 against v2.39), so the other one recreates
  `web` once on the same image; that is why it compares image ids and skips `up` when they match.
- Blocking work goes through `asyncio.to_thread` (routers) or the job pool. Notification channels
  are the exception by design: every caller of `notify()` is already off the loop.

### Output layout

```
<library>/
├── Movie (2020)/Movie (2020).mkv
└── Series (2019)/Season 01/Series S01E01.mkv
```

The extension is the `output_container` setting (`mkv` or `mp4`), not a property of the download.
Subtitles are muxed in, or land beside the video as `{stem}.{lang}.vtt` (Jellyfin convention),
according to `subtitle_mode`. Temp segments go to `tmp/<job_id>/` and are cleaned up afterwards.

### Quality and languages

Highest available resolution is chosen automatically (1080p → 720p → 480p → 360p). Audio and
subtitle languages are chosen per download or per request; the title page starts from the defaults
in Settings › Download (`default_audio_languages` / `default_subtitle_languages`, served to every
form by `GET /api/download/preferences`, #55). A `forced-xxx` default falls back to the full `xxx`
track where a title has no forced one.

### vixcloud quirks

The video host is never hardcoded. It moved from `vixcloud.co` to `vixcloud.cc` and every download
broke, so `_shared.embed_host()` reads it off the embed URL the source itself hands over (SC iframe,
AnimeUnity's player page `props.embedUrl`), `_parse_content()` stores it as `json_win_video["host"]`, and playlist,
`enc.key` and referers are built from that. The playlist key allowlist (`_KEY_HOSTS`) matches the
second-level label only, any TLD.

Both moving hosts have a manual escape hatch in Settings › Sorgente › "Altri host"
(`GET/PUT /api/domain/hosts`, stored in `data.json` as `animeunity_domain` and `video_host`).
AnimeUnity resolves saved → `ANIMEUNITY_HOST` env → `config.ANIMEUNITY_DEFAULT_HOST`, read per call
through `animeunity.host()`. `video_host` is empty normally; when set, `_shared.apply_video_host()`
moves the embed URL onto it *before* anything is fetched, so embed page, playlist, key and referers
all follow. Every value goes through `hosts.normalize_host()` (bare hostname, no IP/port/path) and is
verified against the service it claims to be — AnimeUnity's page with an Inertia payload, a 16-byte `/storage/enc.key` —
before it is stored.

TV episode M3U8 URLs sometimes return 403; appending `?b=1` (or `&b=1`) resolves it. Handled in
`_fetch_text_with_b1_fallback` and `_collect_audio_tracks`.
