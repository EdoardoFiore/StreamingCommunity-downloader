"""Destination paths for downloaded media.

Extracted from film.py, tv.py and animeunity.py, which each built the same
layout inline. The request system has to know where a download *would* land in
order to check whether it is already in the library, and a second copy of that
logic would silently drift from the downloader's.

The names themselves come from templates now (see app/core/naming.py), but the
three signatures here are unchanged: they are the shared contract with
``resolver.destination_path()``, and that agreement is the whole reason this
module exists. ``templates=`` is the one addition, and it is what lets the
library check ask "where would this have landed under the *old* layout?" without
a second implementation of any of it.
"""

import os
import re

from app.core import naming
from app.core.container import extension as _container_extension
from app.core.headers import sanitize_filename

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")

# Named rather than inlined so the tests can point them at a temp file: the
# only other way to exercise the detection is to run the suite in a container.
_DOCKERENV_FILE = "/.dockerenv"
_CGROUP_FILE = "/proc/1/cgroup"
_CONTAINER_MARKS = ("docker", "containerd", "kubepods", "libpod")

# Where the shipped compose mounts the media volume, and what VIDEOS_DIR is set
# to there. Named in the advice because "a path inside the container" is not
# something anyone can guess: the answer is one specific directory, and telling
# people to work it out from the compose file is how the reported deployment
# ended up with the host path in the first place.
CONTAINER_VIDEOS_DIR = "/app/videos"


def _host_is_windows() -> bool:
    """Whether this machine genuinely uses Windows paths.

    A function rather than ``os.name == "nt"`` inline, so the tests have a seam:
    they must be able to describe a Linux deployment while themselves running
    on Windows, and patching ``os.name`` globally makes ``pathlib`` hand out
    PosixPath objects the platform cannot instantiate.
    """
    return os.name == "nt"


def _in_container() -> bool:
    """Whether this looks like a container, so the advice can name the volume.

    Only consulted once the path is already known to be wrong, so the cost of
    reading two files does not land on any download that is fine. ``/.dockerenv``
    is what Docker itself drops in; the cgroup scan catches Podman, containerd
    and Kubernetes, where that file does not exist.
    """
    if os.path.exists(_DOCKERENV_FILE):
        return True
    try:
        with open(_CGROUP_FILE, encoding="utf-8", errors="replace") as handle:
            # Read once into a name. Calling handle.read() inside the genexp
            # would leave the file at EOF after the first mark, so every mark
            # but "docker" would be tested against an empty string.
            cgroups = handle.read()
    except OSError:
        # No /proc at all, which is every non-Linux host.
        return False
    return any(mark in cgroups for mark in _CONTAINER_MARKS)


def looks_like_windows_path(path: str) -> bool:
    r"""A drive letter or a UNC share: ``N:\Jellyfin`` or ``\\nas\media``."""
    text = (path or "").strip()
    return bool(_WINDOWS_DRIVE_RE.match(text)) or text.startswith("\\\\")


def windows_path_problem(path: str) -> str | None:
    r"""Why *path* cannot work on this host, or None when it can.

    A Windows path configured on a POSIX host is the one library
    misconfiguration that fails late and reports the wrong thing.
    ``os.makedirs`` accepts it, because a backslash is an ordinary character in
    a Linux filename, and quietly creates a single directory literally called
    ``N:\Jellyfin\Anime`` next to the app. Nothing complains until FFmpeg is
    handed the name at the very end of the download and answers "Protocol not
    found" — after every segment has already been fetched.

    Nothing is said about a Windows path on a Windows host: a manual install
    there is the case this must not get in the way of, and ``N:\Jellyfin\Anime``
    is simply correct.

    The advice differs by deployment, because the fix does. In a container the
    host path belongs on the left of the volume mapping and the panel needs the
    right-hand side; on bare-metal Linux there is no mapping to point at and the
    answer is just a local absolute path.
    """
    text = (path or "").strip()
    if _host_is_windows() or not looks_like_windows_path(text):
        return None
    if _in_container():
        return (
            f"«{text}» è un percorso Windows, ma il pannello gira in un container Linux. "
            f"Indica il percorso interno al container: «{CONTAINER_VIDEOS_DIR}/<cartella "
            f"nel volume>», per esempio «{CONTAINER_VIDEOS_DIR}/Anime». Il percorso "
            "dell'host va nel docker-compose, non qui: è la parte a sinistra dei due punti "
            f"nel volume montato su «{CONTAINER_VIDEOS_DIR}»."
        )
    return (
        f"«{text}» è un percorso Windows, ma il pannello gira su Linux. "
        "Indica un percorso assoluto del filesystem locale, per esempio "
        "«/srv/media/anime»."
    )


def validate_library_path(path: str) -> str:
    """Return the trimmed path, or raise ValueError explaining what is wrong."""
    text = (path or "").strip()
    if not text:
        raise ValueError("Il percorso della libreria non può essere vuoto.")
    problem = windows_path_problem(text)
    if problem:
        raise ValueError(problem)
    return text


def fmt_ep(n) -> str:
    """Format an episode number with a zero-padded integer part ('7' → '07')."""
    s = str(n)
    parts = s.split(".", 1)
    return parts[0].zfill(2) if len(parts) == 1 else parts[0].zfill(2) + "." + parts[1]


def clean_title(name: str) -> str:
    return sanitize_filename(str(name).replace("+", " ").replace(",", ""))


def _templates(overrides: dict | None) -> dict:
    return overrides if overrides is not None else naming.templates()


def _extension(override: str | None) -> str:
    """The container suffix, defaulting to the configured one.

    Same shape as ``_templates`` above and for the same reason: the library
    check has to be able to ask "where would this have landed under the *other*
    container?" without a second copy of the layout.

    The function is imported rather than the module, so the ``container=``
    parameter the three builders take cannot shadow it.
    """
    return _container_extension(override)


def season_or_first(season) -> int:
    """A season number, 1 when there is none.

    Never ``season or 1``: season 0 is where the source keeps specials and
    extras, Jellyfin's ``Season 00`` (#49), and ``or`` filed it as season 1.
    """
    return 1 if season is None or season == "" else int(season)


def _values(title: str, year=None, season=None, episode=None) -> dict:
    values = {"title": title, "year": "" if year in (None, "", 0) else str(year)}
    if season is not None:
        values["season"] = str(season)
        values["season2"] = f"{int(season):02d}"
    if episode is not None:
        values["episode"] = str(episode)
        values["episode2"] = fmt_ep(episode)
    return values


def film_path(output_dir: str, title: str, year=None, templates: dict | None = None,
              container: str | None = None) -> str:
    """videos/Title (YYYY)/Title (YYYY).mkv, or whatever the settings say."""
    tpl = _templates(templates)
    values = _values(clean_title(title), year)
    folder = naming.render("film_folder", tpl.get("film_folder"), values)
    stem = naming.render("film_file", tpl.get("film_file"), values)
    return os.path.join(output_dir, folder, stem + _extension(container))


def series_folder(tv_name: str, year=None, templates: dict | None = None) -> str:
    """The series' own folder name, the first component of ``episode_path``.

    Separate so the library check can ask "what would this series' folder be
    called under year X?" and compare it with a directory listing, without
    building a whole episode path to take it apart again.
    """
    tpl = _templates(templates)
    values = _values(sanitize_filename(tv_name), year)
    return naming.render("series_folder", tpl.get("series_folder"), values)


def episode_path(output_dir: str, tv_name: str, season: int, episode_number,
                 year=None, templates: dict | None = None,
                 container: str | None = None) -> str:
    """videos/Series (YYYY)/Season 01/Series S01E01.mkv, or whatever the settings say.

    The title is sanitised rather than cleaned, unlike films and anime: a series
    called "Law, Order" keeps its comma here and would lose it there. That
    asymmetry predates the templates and is preserved deliberately — changing it
    would rename every series folder already on disk.
    """
    tpl = _templates(templates)
    values = _values(sanitize_filename(tv_name), year, season, episode_number)
    folder = series_folder(tv_name, year, tpl)
    season_folder = naming.render("season_folder", tpl.get("season_folder"), values)
    stem = naming.render("episode_file", tpl.get("episode_file"), values)
    return os.path.join(output_dir, folder, season_folder, stem + _extension(container))


def anime_folder(anime_name: str, year=None, templates: dict | None = None) -> str:
    """The anime's own folder name, the first component of ``anime_path``."""
    tpl = _templates(templates)
    values = _values(clean_title(anime_name), year)
    return naming.render("anime_folder", tpl.get("anime_folder"), values)


# "film" is not a word AnimeUnity uses; it is here for API and MCP callers.
# isAnimeFilm() in app/static/core.js holds the same list.
_ANIME_FILM_KINDS = frozenset({"movie", "film"})


def is_anime_series(anime_type: str) -> bool:
    """Everything but a film is a series.

    ``anime_type`` is AnimeUnity's own ``media_type`` (Movie/TV/OVA/ONA/Special,
    and a long tail like "TV Short"), so the film is what has to be named: listing
    the series kinds instead sent every ONA down the single-file path, and each
    episode overwrote the last under one episode-less name.
    """
    return (anime_type or "tv").strip().lower() not in _ANIME_FILM_KINDS


def anime_path(output_dir: str, anime_name: str, episode_number,
               anime_type: str = "tv", year=None, templates: dict | None = None,
               container: str | None = None) -> str:
    """Series: .../Name (YYYY)/Season 01/Name S01E01.mkv — movies: .../Name (YYYY)/Name.mkv"""
    tpl = _templates(templates)
    # AnimeUnity has no season number: everything is season 1, which is what the
    # default templates hardcode and why {season} is still offered here.
    values = _values(clean_title(anime_name), year, 1, episode_number)
    folder = anime_folder(anime_name, year, tpl)

    if is_anime_series(anime_type):
        season_folder = naming.render(
            "anime_season_folder", tpl.get("anime_season_folder"), values
        )
        stem = naming.render("anime_episode_file", tpl.get("anime_episode_file"), values)
        return os.path.join(output_dir, folder, season_folder, stem + _extension(container))

    stem = naming.render("anime_movie_file", tpl.get("anime_movie_file"), values)
    return os.path.join(output_dir, folder, stem + _extension(container))


# ── Inside a folder chosen by hand ────────────────────────────────────────────
#
# A folder associated with a title by a person (app/library.py) decides where
# that title's files go, and it may be shared: an anime split into parts at the
# source, gathered into one series. The folder is given rather than rendered,
# and the title the files are named after is the folder's own, so every part
# of a shared series is named alike. Everything below the folder still comes
# from the templates. These are the only builders for that layout: the library
# check and the download both go through them, so the two cannot disagree
# about where an episode is.

_TRAILING_YEAR_RE = re.compile(r"\s*\(\d{4}\)\s*$")


def folder_title(folder: str) -> str:
    """``L'attacco dei giganti (2013)`` → ``L'attacco dei giganti``."""
    return _TRAILING_YEAR_RE.sub("", folder).strip() or folder


def placed_episode_path(folder_path: str, season: int, episode_number,
                        anime: bool = False, templates: dict | None = None,
                        container: str | None = None) -> str:
    """``folder/Season 03/Title S03E13.mkv``, numbers already shifted.

    An anime keeps its own templates while it is season 1, which is all they
    were written for — ``anime_season_folder`` defaults to a literal "Season
    01". Placed in any other season it takes the series templates, which is
    the only way its season number reaches the folder name.
    """
    tpl = _templates(templates)
    title = folder_title(os.path.basename(os.path.normpath(folder_path)))
    values = _values(title, None, season, episode_number)
    if anime and int(season) == 1:
        season_slot, file_slot = "anime_season_folder", "anime_episode_file"
    else:
        season_slot, file_slot = "season_folder", "episode_file"
    season_folder = naming.render(season_slot, tpl.get(season_slot), values)
    stem = naming.render(file_slot, tpl.get(file_slot), values)
    return os.path.join(folder_path, season_folder, stem + _extension(container))


def placed_single_path(folder_path: str, year=None, anime: bool = False,
                       templates: dict | None = None, container: str | None = None) -> str:
    """``folder/Title (YYYY).mkv`` for a film, ``folder/Title.mkv`` for an anime film."""
    tpl = _templates(templates)
    title = folder_title(os.path.basename(os.path.normpath(folder_path)))
    slot = "anime_movie_file" if anime else "film_file"
    stem = naming.render(slot, tpl.get(slot), _values(title, year))
    return os.path.join(folder_path, stem + _extension(container))
