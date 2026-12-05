<p align="center">
  <img src="docs/banner.png" alt="StreamingCommunity Downloader" width="720"/>
</p>

<p align="center">
  A self-hosted web panel to download films, TV series and anime into a Jellyfin library.<br/>
  Request queue, followed series, notifications to Discord and Telegram, and an integrated
  file manager.
</p>

---

## Contents

1. [Features](#features)
2. [Screenshots](#screenshots)
3. [Installation and updates](#installation-and-updates) — [Docker](#docker-recommended) · [Git](#git) · [Zip](#zip)
4. [Using the panel](#using-the-panel) — [users and requests](#users-permissions-and-requests) · [downloads](#downloads) · [followed series](#following-a-series) · [notifications](#notifications) · [after a download](#after-a-download)
5. [Library layout](#library-layout) — [files and folders](#files-and-folders) · [naming](#naming)
6. [Configuration](#configuration) — [environment](#environment-variables) · [FFmpeg](#ffmpeg-and-ffprobe) · [Jellyfin tab](#embedding-as-a-jellyfin-custom-tab) · [the source](#the-source)
7. [MCP server for AI agents](#mcp-server-for-ai-agents)
8. [License](#license) · [Disclaimer](#disclaimer)

---

## Features

**Finding and downloading**
- Films, TV series and anime, from StreamingCommunity and AnimeUnity
- Download a film, a whole series or every episode of an anime straight from its search card
- Plot, genres, rating, artwork and trailer on every title — no API key
- Best quality picked automatically (1080p → 720p → 480p → 360p), audio and subtitle tracks of your choice
- Default audio and subtitle languages, preselected on every title
- Scheduled downloads, and **download hours**: a weekly grid of when downloads may start
- Live progress per phase (video → audio → merge)
- A film already in the library is not fetched again; one missing a track is, keeping the tracks it had

**People**
- Optional login with Jellyfin credentials — no second account, no local password store
- Independent permissions: download, request, approve, manage users, manage settings
- Request queue with approval, keeping the tracks the requester chose
- **Follow a series or anime** and get new episodes as they are published

**Library and integrations**
- Jellyfin-ready folders, configurable names, MKV or MP4
- Integrated file manager with streaming and free space on the media volume
- Jellyfin library refresh and webhooks when a download lands
- Notifications to Discord, Telegram, ntfy and anything else [Apprise](https://github.com/caronc/apprise/wiki) speaks
- Finds the source's new domain when it rotates, and proposes it
- MCP server for AI agents (Claude Code, Cursor, …)
- Docker, git or zip install, each with a one-command update

---

## Screenshots

<p align="center">
  <img src="docs/home.png" alt="Start page" width="90%"/>
</p>
<p align="center">
  <sub><b>The start page</b> — the source's own shelves, browsable before you have searched for
  anything.</sub>
</p>

### Finding something

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/search.png" alt="Search results"/><br/>
      <sub><b>Search</b> — films, series and anime across both sources, with the state of each
      title readable on the card.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/film-detail.png" alt="Film page"/><br/>
      <sub><b>Film page</b> — plot, genres, rating, artwork and trailer, taken from the title page
      itself. No API key involved.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/serie-detail.png" alt="Series page"/><br/>
      <sub><b>Series page</b> — seasons and episodes, with the audio and subtitle tracks each one
      actually offers.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/downloads.png" alt="Downloads"/><br/>
      <sub><b>Downloads</b> — live progress per phase (video → audio → merge), as one list rather
      than a wall of cards.</sub>
    </td>
  </tr>
</table>

### Asking, approving, following

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/request.png" alt="My requests"/><br/>
      <sub><b>My requests</b> — what you asked for and how far it got. A request can be withdrawn
      until it is resolved.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/request-approval.png" alt="Request queue"/><br/>
      <sub><b>Request queue</b> — approving re-resolves the title and verifies the tracks first: a
      request that cannot find the audio asked for is parked, never substituted.</sub>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center" valign="top">
      <img src="docs/series-follow.png" alt="Followed series" width="60%"/><br/>
      <sub><b>Followed series</b> — new episodes are looked for on their own. A followed series
      never downloads by itself: it opens a request, which goes through the queue or is approved
      on the spot, according to the permissions of whoever follows it.</sub>
    </td>
  </tr>
</table>

### Running it

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/settings.png" alt="Settings"/><br/>
      <sub><b>Settings</b> — libraries, performance, naming templates, notification channels and
      download hooks.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/jellyfin-users.png" alt="Users"/><br/>
      <sub><b>Users</b> — imported from Jellyfin, with independent permissions. There is no ADMIN
      super-permission: an administrator who never sees the request queue is a valid setup.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/file-manager.png" alt="File manager"/><br/>
      <sub><b>File manager</b> — drag-and-drop, video streaming in place, and the free space left
      on the media volume.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/login.png" alt="Login"/><br/>
      <sub><b>Login</b> — Jellyfin credentials, so no second account and no local password store.
      Authentication is opt-in; the panel also runs open.</sub>
    </td>
  </tr>
</table>

---

## Installation and updates

| | Install | Update |
|---|---|---|
| **[Docker](#docker-recommended)** (recommended) | the compose file | `docker compose pull` + `up -d`, or **Aggiorna ora** in the panel |
| **[Git](#git)** | `git clone` | `python update.py` |
| **[Zip](#zip)** | the release zip | `python update.py` |

The panel is then at `http://localhost:8000`. Set the source domain in **Impostazioni** on first
use: it is not shipped, because it rotates. Every method installs published releases only, never
unreleased commits.

When a new release is out, a badge appears beside the version number in the sidebar with its notes
and the commands for your install. **Impostazioni → Aggiornamenti** checks on demand or turns the
check off; it is a plain call to GitHub's public API, with no token.

### Docker (recommended)

```bash
curl -O https://raw.githubusercontent.com/EdoardoFiore/StreamingCommunity-downloader/main/docker-compose.template.yml
# Edit the volume paths — create the config one — then:
docker compose -f docker-compose.template.yml up -d
```

Image: `ghcr.io/edoardofiore/streamingcommunity-downloader`, tagged `latest` and with each version
(`2.10.0`), published by release tags only.

**Update**, from the folder holding the compose file: `docker compose pull`, then
`docker compose up -d`.

**Run as your own user.** The container runs as root by default, so downloaded files belong to
root. Uncomment `user: "1000:1000"` in the compose file with your `id -u` and `id -g`, and make sure
that user can write the library and the config folder (`sudo chown -R 1000:1000 …` once, if root
wrote there before). If it cannot write its config or temp folder the panel does not start, and the
log names the uid and the paths.

<details>
<summary><b>Update from the panel</b> — the optional <code>updater</code> service</summary>

For an **Aggiorna ora** button, add the three commented blocks of
[`docker-compose.template.yml`](docker-compose.template.yml) and run `docker compose up -d` once
**from the folder holding the file**:

```yaml
services:
  web:
    volumes:
      - updater_socket:/run/scpanel-updater:ro
  updater:
    image: ghcr.io/edoardofiore/streamingcommunity-downloader-updater:latest
    network_mode: none
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - ${PWD}:${PWD}:ro
      - updater_socket:/run/scpanel-updater
    restart: unless-stopped
volumes:
  updater_socket:
```

> **This service mounts the Docker socket, which is root on the host.** It has no network and does
> one thing: pull the image your file names for `web` and recreate that service. The panel never
> touches the socket. On a panel running without login every visitor can press the button, though
> only when a release is out and no download is running.

- It refuses while a download is running, queued or paused. Scheduled downloads survive.
- The database is copied to `panel.db.pre-update` first: migrations only go forward.
- No automatic rollback: if the new version does not start, `docker compose logs web` says why.
- A pinned tag (`:2.6.0`) stays pinned, and for a few minutes after a release its image may not be
  built yet.
- It updates the panel, not itself.
- Stacks with no folder on the host (Portainer, for one) cannot use it.

</details>

<details>
<summary><b>Trying a branch before it is released</b></summary>

Pushes to branches other than `main` publish to a separate package, so a release deployment can
never pull one:

```
ghcr.io/edoardofiore/streamingcommunity-downloader-dev:dev          # the latest branch build
ghcr.io/edoardofiore/streamingcommunity-downloader-dev:my-branch    # that branch only
ghcr.io/edoardofiore/streamingcommunity-downloader-dev:sha-abc1234  # one exact commit
```

[`docker-compose.dev.template.yml`](docker-compose.dev.template.yml) runs one on port 8001. Give it
a **new** config directory: migrations only run forwards, and a dev image would upgrade the real
database with no way back.

</details>

### Git

Needs Python ≥ 3.11 and FFmpeg (`ffprobe` too, recommended).

```bash
git clone https://github.com/EdoardoFiore/StreamingCommunity-downloader.git
cd StreamingCommunity-downloader
python -m venv .venv
.venv/bin/pip install -r requirements.txt      # Windows: .venv\Scripts\pip
.venv/bin/python main.py                       # Windows: .venv\Scripts\python main.py
```

`main` can hold changes no release has announced yet; `git checkout v2.10.0` runs exactly a release.

**Update:** stop the panel, run `.venv/bin/python update.py`, start it again. It checks out the
latest release's tag, and refuses if you have changed tracked files. By hand: `git fetch --tags`,
`git checkout vX.Y.Z`, `pip install -r requirements.txt`.

**Tests:** `.venv/bin/pip install -r requirements-dev.txt`, then `.venv/bin/python -m pytest -q`.

### Zip

For a machine without git. Needs Python ≥ 3.11 and FFmpeg (`ffprobe` too, recommended).

Download **Source code (zip)** from the
[latest release](https://github.com/EdoardoFiore/StreamingCommunity-downloader/releases/latest),
extract it, and from that folder run the same `venv`, `pip install` and `main.py` lines as for git.

**Update:** stop the panel, run `.venv/bin/python update.py`, start it again. It replaces the
panel's files with the latest release's and **deletes the files that release dropped**, so nothing
from an older version is left behind; only files that came from a release are ever removed
(`.update-manifest.json` lists them).

An install older than 2.10.0 has no `update.py` yet: download
[`update.py`](https://raw.githubusercontent.com/EdoardoFiore/StreamingCommunity-downloader/main/update.py)
into the panel's folder and run it once.

**On git and zip alike**, `update.py`:
- never touches `data.json`, `panel.db`, `schedule.json`, `tmp/`, `videos/` or the virtualenv;
- copies the database to `panel.db.pre-update` first;
- reinstalls `requirements.txt` with the Python that ran it;
- with `--check`, only says whether a newer release exists.

There is no panel button for it: on a panel running without login, every visitor could press it.

---

## Using the panel

### Users, permissions and requests

On first run the setup screen asks once whether to use Jellyfin.

- **Collega a Jellyfin**: a Jellyfin administrator signs in and becomes the panel's administrator.
  Other Jellyfin accounts get no access until they are imported from **Utenti** and given
  permissions (or until "everyone" is switched on there, off by default).
- **Continua senza Jellyfin**: no login at all, and every visitor can download, change settings and
  use the file manager. Jellyfin can be connected later from **Impostazioni → Accesso e utenti**,
  without a restart; going back is not offered.

Permissions are independent flags — there is no "admin" that implies the rest:

| Permission | Grants |
|---|---|
| `DOWNLOAD` | start and schedule downloads directly |
| `REQUEST` | search and create requests |
| `MANAGE_REQUESTS` | see the queue, approve, deny, fix |
| `MANAGE_USERS` | import users, assign permissions, disable accounts |
| `MANAGE_SETTINGS` | source domain, libraries, performance |
| `MANAGE_FILES` | move, rename and delete in the file manager |
| `VIEW_LIBRARY` | browse and stream the library |

Without `DOWNLOAD` the download button says **Richiedi** and creates a request. Approving it
re-resolves the title first: a dead link or a missing audio track parks the request for a person,
never downloads the wrong thing. Two people asking for different tracks of one title get one file
carrying both. A request whose tracks are already in the file is satisfied without downloading.

### Downloads

- **Tracks**: every title opens with the default languages from **Impostazioni → Download**
  preselected. The first audio language is the file's main track, and an anime's version. A forced
  subtitle default falls back to the full track of the same language.
- **Download hours**: a weekly grid in the same tab, painted by dragging. Outside it, waiting
  downloads hold; one already running finishes, so a series stops between two episodes. A scheduled
  download starts at its time anyway, ahead of the line, and ▶ on the downloads page starts a
  waiting one now. Off unless you turn it on.
- **Already in the library**: a film already there with every track you picked asks before being
  downloaded again; one missing a track is downloaded keeping the tracks it had. Season and series
  batches skip episodes already on disk.
- **One process**: download state lives in memory, so run a single instance — no `--workers`, no
  scaling the service.

### Following a series

Any series or anime can be **followed** from its page. The panel checks the source periodically
(interval in **Impostazioni → Download**) and picks up new episodes; everything already published
counts as seen, so the back catalogue is not queued.

A followed series never downloads by itself: a new episode becomes an ordinary request. If its
follower can download, it goes straight through; if they can only request, an approver accepts it —
or approves the series once, and its next episodes go through on their own. **Serie seguite** lists
what is followed, by whom, and offers **Controlla ora**.

### Notifications

- **In the panel**: the bell holds request and download events for the signed-in user (for the
  panel itself, without Jellyfin).
- **Outside**: add any number of [Apprise](https://github.com/caronc/apprise/wiki) URLs in
  **Impostazioni → Notifiche** — Discord, Telegram, ntfy, Gotify, Slack, email… Each channel picks
  its events (none selected means all). Channels are global, not per user.

A season, series or anime sends **one summary** at the end, listing failed episodes and why.

### After a download

**Impostazioni → Hook** can tell something else that a file has landed:

- **Jellyfin**: one switch, so the library updates at once instead of on Jellyfin's schedule.
- **Webhook**: URL, method and optional body with `{title}`, `{path}`, `{status}`, `{type}`,
  `{season}`, `{episode}`, `{year}`, `{error}`; with no body, a JSON object carrying all of them.

There is no "run a command" hook on purpose: on a panel without login it would hand every visitor a
shell.

---

## Library layout

### Files and folders

```
videos/
├── Movie (2020)/
│   ├── Movie (2020).mkv
│   └── Movie (2020).en.vtt
└── Series (2019)/
    └── Season 01/
        ├── Series S01E01.mkv
        └── Series S01E02.mkv
```

**Impostazioni → Download → Formato di uscita** picks the container — `.mkv` (default) or `.mp4`
for devices that cannot play Matroska — and whether subtitles are inside the file or beside it as
`{name}.{lang}.vtt`. Nothing is re-encoded, so neither choice costs download time; subtitles inside
an MP4 lose colours and positioning. Files already downloaded are left as they are and still count
as present.

### Naming

**Impostazioni → Nomi** sets file and folder names per type. The defaults follow
[Jellyfin's recommended layout](https://jellyfin.org/docs/general/server/media/movies/), which it
recognises with no configuration; a blank field means the default.

Placeholders: `{title}`, `{year}`, `{season}`, `{season2}`, `{episode}`, `{episode2}` (`2` =
zero-padded). Text in square brackets appears only when its placeholders have a value, so
`[ ({year})]` vanishes for a title with no year. Changing a rule renames nothing already there, and
existing files keep being recognised.

---

## Configuration

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `HOST` / `PORT` | `127.0.0.1` / `8000` | bind address |
| `VIDEOS_DIR` | `videos` | download destination |
| `DB_FILE` | `panel.db` | users, sessions, requests — **put this on a persistent volume** |
| `DATA_FILE` | `data.json` | source domain, libraries, settings |
| `SCHEDULE_FILE` | `schedule.json` | scheduled downloads |
| `TMP_DIR` | `tmp` | segments while a job runs |
| `FFMPEG_PATH` / `FFPROBE_PATH` | — | full paths, when not on `PATH` |
| `DOMAIN_SOURCE_URL` | a public page | where replacement domains are read from |
| `DOMAIN_NAME_PATTERN` | `streaming(community\|unity)…` | which names may be proposed |
| `COOKIE_SECURE` | `0` | `1` when serving over HTTPS |
| `COOKIE_SAMESITE` | `lax` | `none` (with `COOKIE_SECURE=1`) only to embed the panel cross-site |
| `TRUST_PROXY_HEADERS` | `0` | `1` only behind a reverse proxy you control |

Everything else — source domain, libraries, performance, download hours — is in **Impostazioni**.
`panel.db` holds the Jellyfin API key: keep it off web-served and world-readable storage.

### FFmpeg and ffprobe

`ffmpeg` is required; the Docker image has it, and without one on `PATH` the panel uses the binary
bundled with `imageio-ffmpeg` (that is what makes Windows work). `ffprobe` is recommended: it lets
the panel read which tracks a file in the library already carries. Without it, an existing file
counts as complete.

### Embedding as a Jellyfin custom tab

Point an iframe at the panel and sign in once inside it; the session lasts 30 days and renews on
every visit.

- **Same site** (e.g. `jf.example.com` and `request.example.com`, both HTTPS): works as is.
- **Different domains or schemes**: set `COOKIE_SAMESITE=none` and `COOKIE_SECURE=1`, or proxy the
  panel under Jellyfin's site — otherwise login loops inside the frame.
- Chromium blocks a public page framing a private address (and the reverse): both must be on the
  same side.

`POST /api/auth/jellyfin-token` trades a Jellyfin access token for a panel session, for a script on
the Jellyfin page that wants to skip even that login. Do not put the script in the tab HTML: scripts
injected that way never run.

### The source

- **Domain changes**: when searches start failing, the panel reads the current address from a
  public page, checks it really serves the source, and shows a banner to switch. It **proposes**,
  you apply — **Impostazioni → Sorgente** can adopt it automatically, off by default — and only
  second-level domains with the expected name are ever considered.
- **Metadata** comes from the source's own title page: nothing to configure, no account, no extra
  request. Artwork is proxied, so the browser talks to nobody else.
- **When the stream will not resolve** (the embed page sits behind Cloudflare), the title page says
  so instead of offering a download that would fail minutes later.

---

## MCP server for AI agents

The panel can act as an [MCP](https://modelcontextprotocol.io) server at `/mcp`, so an agent
(Claude Code, Cursor, any Streamable HTTP client) can search, download, follow series and work the
request queue. Same port, proxy and TLS as the interface.

Enable it in **Impostazioni → MCP** and generate a token, shown once. **The agent acts as the user
who generated it, with that user's current permissions**, and stops working if they are disabled.

```json
{
  "mcpServers": {
    "streamingcommunity": {
      "type": "http",
      "url": "https://panel.example.com/mcp",
      "headers": { "Authorization": "Bearer <TOKEN>" }
    }
  }
}
```

Claude Code: `claude mcp add --transport http streamingcommunity https://panel.example.com/mcp --header "Authorization: Bearer <TOKEN>"`.

<details>
<summary>Tools</summary>

`search_content`, `get_content_details`, `get_series_episodes`, `get_anime_episodes`,
`get_home_shelves`, `download_film`, `download_episode`, `download_season`,
`download_anime_episode`, `list_downloads`, `get_download_progress`, `cancel_download`,
`retry_download`, `follow_series`, `list_followed_series`, `unfollow_series`, `check_series_now`,
`submit_request`, `list_requests`, `approve_request`, `get_system_status`, `list_libraries`.

</details>

---

## License

MIT

---

## Disclaimer

This project is published for **informational and educational purposes only**. It exists to
demonstrate how HLS streams are parsed, how AES-CBC segment decryption works, how a download queue
and a permission model are built, and how the result is organised into a Jellyfin library.

It **hosts, stores and distributes nothing**. It contains no content, no catalogue and no index. It
is a client: it talks to third-party websites that it neither operates nor controls, and it has no
affiliation, sponsorship or endorsement from any of them — StreamingCommunity, AnimeUnity and
Jellyfin included. Every trademark belongs to its owner. Whether those sites are lawful to use, and
whether they remain reachable at all, is entirely outside this project's control.

Using it is your decision and your responsibility. You are the one who has to comply with the
copyright law of your country and with the terms of service of any site you point it at, and you
should only download content you hold the rights to or are otherwise entitled to access. Neither
the authors nor the contributors take any responsibility for how the software is used, nor for any
damage or legal consequence that follows from using it.

The software is provided "as is", without warranty of any kind, as set out in the
[LICENSE](LICENSE).

If you represent a rights holder and believe something here is a problem, please open an issue and
it will be addressed.
