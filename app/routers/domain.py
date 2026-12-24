import asyncio
import json
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator

import re

from app import config, download_window
from app.auth.deps import require
from app.auth.permissions import Permission
from app.config import get_settings, save_settings
from app.core import domain_recovery, home, hosts, metadata, naming
from app.core.paths import validate_library_path
from app.core.page import get_domain_version

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/domain", tags=["domain"])

CAN_MANAGE = [Depends(require(Permission.MANAGE_SETTINGS))]

# Reading the current domain is not a settings operation: every signed-in user
# needs it to build poster URLs. Anyone who can search can already see it.
CAN_READ_DOMAIN = [
    Depends(require(Permission.REQUEST, Permission.DOWNLOAD, Permission.MANAGE_SETTINGS, mode="or"))
]


def _read_data() -> dict:
    # config.DATA_FILE is resolved at call time, not bound at import: the tests
    # point it at a temp file, and a stale binding here would have this module
    # reading one file while app.config.save_settings wrote another.
    try:
        with open(config.DATA_FILE, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"domain": ""}


_update_data = config.update_data

# A source's language code, optionally "forced-": what the title page's chips carry.
_LANGUAGE_CODE = re.compile(r"(forced-)?[a-z]{2,3}")


class DomainUpdate(BaseModel):
    domain: str


@router.get("", dependencies=CAN_READ_DOMAIN)
async def get_domain():
    data = _read_data()
    domain = data.get("domain", "")
    version = None
    valid = False
    if domain:
        try:
            version = await asyncio.to_thread(get_domain_version, domain)
            valid = True
        except Exception:
            valid = False

    if not valid and get_settings().get("domain_auto_check_enabled", True):
        # The domain is dead, so start looking for its replacement now rather
        # than waiting up to six hours for the periodic check. This fires on
        # every page load of every user while the panel is broken, which is
        # exactly what the throttle inside run_check() is there to absorb.
        asyncio.create_task(asyncio.to_thread(domain_recovery.run_check))

    return {"domain": domain, "valid": valid, "version": version}


@router.get("/candidate", dependencies=CAN_READ_DOMAIN)
def get_domain_candidate():
    """The replacement domain waiting to be confirmed, if there is one.

    Readable by anyone who can read the domain: a hostname is not a secret, and
    a requester staring at a broken search benefits from being told the source
    has moved even though they cannot be the one to apply it.

    ``last_check`` tells a null candidate apart from a check that never ran.
    """
    return {
        "candidate": domain_recovery.pending(),
        "last_check": domain_recovery.last_check(),
    }


@router.post("/check", dependencies=CAN_MANAGE)
async def check_domain_now():
    return await asyncio.to_thread(domain_recovery.run_check, True)


@router.post("/candidate/apply", dependencies=CAN_MANAGE)
async def apply_domain_candidate(body: DomainUpdate):
    """Adopt the pending candidate.

    The domain in the body is a confirmation token, not an instruction: it must
    match what the server already found, and the value written is the server's
    own. Taking the host from the request would be exactly the "the source
    domain never comes from the client" rule this endpoint looks like it breaks.
    """
    candidate = domain_recovery.pending()
    if not candidate:
        raise HTTPException(status_code=409, detail="Nessun dominio proposto")
    if body.domain.strip() != candidate["host"]:
        raise HTTPException(
            status_code=409,
            detail="Il dominio proposto è cambiato: ricarica la pagina",
        )

    try:
        version = await asyncio.to_thread(domain_recovery.apply_candidate, candidate["host"])
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"domain": candidate["host"], "version": version, "valid": True}


@router.post("/candidate/dismiss", dependencies=CAN_MANAGE)
def dismiss_domain_candidate():
    domain_recovery.clear_pending()
    return {"ok": True}


class HostsUpdate(BaseModel):
    """Either field may be omitted; an empty string resets it to automatic."""

    animeunity: str | None = None
    video_host: str | None = None


def _hosts_state() -> dict:
    data = _read_data()
    return {
        "animeunity": config.configured_animeunity_host(),
        "animeunity_saved": (data.get("animeunity_domain") or "").strip(),
        "animeunity_default": config.ANIMEUNITY_DEFAULT_HOST,
        "video_host": config.configured_video_host(),
    }


@router.get("/hosts", dependencies=CAN_MANAGE)
def get_hosts():
    return _hosts_state()


@router.put("/hosts", dependencies=CAN_MANAGE)
async def set_hosts(body: HostsUpdate):
    """Save the AnimeUnity host and the video host override.

    Each value is normalised to a bare hostname and verified against the
    service it claims to be before it is stored: a host saved here decides
    where the panel sends requests, so a typo should fail now, in front of the
    person who typed it, not as a broken download hours later.
    """
    changes = {}
    for field, key, verify in (
        ("animeunity", "animeunity_domain", hosts.verify_animeunity),
        ("video_host", "video_host", hosts.verify_video_host),
    ):
        value = getattr(body, field)
        if value is None:
            continue
        if not value.strip():
            changes[key] = ""
            continue
        try:
            host = hosts.normalize_host(value)
            await asyncio.to_thread(verify, host)
        except (ValueError, RuntimeError) as e:
            raise HTTPException(status_code=400, detail=str(e))
        changes[key] = host

    if changes:
        _update_data(changes)
    if "animeunity_domain" in changes:
        home.clear_cache("animeunity")
    return _hosts_state()


class LibraryItem(BaseModel):
    type: Literal["film", "tv", "anime"]
    path: str


class LibrariesUpdate(BaseModel):
    libraries: list[LibraryItem]
    excluded_folders: list[str]


@router.get("/libraries", dependencies=CAN_MANAGE)
def get_libraries():
    data = _read_data()
    return {
        "libraries": data.get("libraries", []),
        "excluded_folders": data.get("excluded_folders", []),
    }


@router.put("/libraries", dependencies=CAN_MANAGE)
def set_libraries(body: LibrariesUpdate):
    # Deduplicate: last entry per type wins
    seen: dict[str, dict] = {}
    for lib in body.libraries:
        # Rejected here rather than at download time. A host path saved on a
        # Linux deployment is accepted by every layer below — a backslash is a
        # legal filename character there — and only surfaces once FFmpeg is
        # handed the name at the end of a finished download.
        try:
            path = validate_library_path(lib.path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        seen[lib.type] = {"type": lib.type, "path": path}
    _update_data({
        "libraries": list(seen.values()),
        "excluded_folders": body.excluded_folders,
    })
    return {"ok": True}


class SettingsUpdate(BaseModel):
    """Every field optional: each settings section sends only what it owns.

    The merge in set_app_settings fills in the rest from what is stored, so the
    performance section and the recovery section can save independently without
    either one having to re-send the other's values and risk overwriting a
    change made seconds earlier in the same modal.
    """

    max_concurrent_downloads: int | None = None
    max_segment_workers: int | None = None
    series_watch_interval_minutes: int | None = None
    naming_templates: dict[str, str] | None = None
    domain_auto_check_enabled: bool | None = None
    domain_auto_apply: bool | None = None
    domain_check_interval_minutes: int | None = None
    update_check_enabled: bool | None = None
    # Literal rather than str + a validator: pydantic answers 422 for anything
    # off the list on its own. tests/test_output_container.py pins these two
    # against app.core.container, so the table and the API cannot drift.
    output_container: Literal["mkv", "mp4"] | None = None
    subtitle_mode: Literal["embed", "external"] | None = None
    # Declared late. It was in SETTINGS_DEFAULTS, read by downloads_hooks and
    # PUT by the settings page, but missing here — and pydantic ignores unknown
    # fields, so the switch reported "Salvato." and saved nothing.
    jellyfin_refresh_on_download: bool | None = None
    mcp_enabled: bool | None = None
    download_window_enabled: bool | None = None
    download_window: list[list[int]] | None = None
    download_window_timezone: str | None = None
    default_audio_languages: list[str] | None = None
    default_subtitle_languages: list[str] | None = None

    @field_validator("download_window")
    @classmethod
    def _check_window(cls, value):
        return None if value is None else download_window.normalize_grid(value)

    @field_validator("download_window_timezone")
    @classmethod
    def _check_timezone(cls, value):
        return None if value is None else download_window.validate_timezone(value)

    @field_validator("default_audio_languages", "default_subtitle_languages")
    @classmethod
    def _check_languages(cls, value):
        if value is None:
            return None
        if len(value) > 12:
            raise ValueError("Troppe lingue")
        clean = []
        for code in value:
            code = str(code).strip().lower()
            if not _LANGUAGE_CODE.fullmatch(code):
                raise ValueError(f"Codice lingua non valido: {code!r}")
            clean.append(code)
        return list(dict.fromkeys(clean))

    @field_validator("naming_templates")
    @classmethod
    def _check_templates(cls, value):
        """Refuse at save time what render() cannot afford to complain about.

        render() runs inside a download, after the bytes are already fetched, so
        it silently defaults rather than raising. Everything it would paper over
        has to be caught here, while there is still a person looking at it.
        """
        if value is None:
            return None
        return {slot: naming.validate(slot, template) for slot, template in value.items()}


class NamingPreviewRequest(BaseModel):
    templates: dict[str, str]


@router.post("/settings/naming-preview", dependencies=CAN_MANAGE)
def preview_naming(body: NamingPreviewRequest):
    """What each template would produce, rendered by the real engine.

    Server-side rather than reimplemented in JavaScript: two renderers drift,
    and this way an invalid template shows its actual validation error while it
    is being typed instead of at save time.
    """
    result = {}
    for slot, template in body.templates.items():
        if slot not in naming.SLOT_TOKENS:
            continue
        try:
            naming.validate(slot, template)
            result[slot] = {"preview": naming.preview(slot, template), "error": None}
        except ValueError as exc:
            result[slot] = {"preview": None, "error": str(exc)}
    return {"slots": result, "tokens": {s: list(t) for s, t in naming.SLOT_TOKENS.items()}}


@router.get("/settings/naming-defaults", dependencies=CAN_MANAGE)
def naming_defaults():
    return {"templates": dict(naming.DEFAULT_TEMPLATES),
            "tokens": {s: list(t) for s, t in naming.SLOT_TOKENS.items()}}


@router.get("/settings", dependencies=CAN_MANAGE)
def get_app_settings():
    # naming_templates is always returned complete, defaults filled in: the UI
    # renders nine fields and a partially stored dict would leave some blank,
    # which reads as "no rule" rather than "the default rule".
    return {**get_settings(), "naming_templates": naming.templates()}


# Range checks, as (field, low, high). A settings key with no sensible bounds
# is simply absent here.
_SETTING_RANGES = (
    ("max_concurrent_downloads", 1, 32),
    ("max_segment_workers", 1, 128),
    ("series_watch_interval_minutes", 15, 1440),
    # Floored well above the throttle in domain_recovery: a check any more often
    # than this is hammering somebody else's page for a domain that rotates
    # every few weeks.
    ("domain_check_interval_minutes", 30, 1440),
)


@router.put("/settings", dependencies=CAN_MANAGE)
def set_app_settings(body: SettingsUpdate):
    # save_settings() replaces the whole `settings` dict rather than merging, so
    # every key the caller did not send has to be carried over here or it is
    # lost. Merging over get_settings() makes that structural: a key added to
    # SETTINGS_DEFAULTS later survives a PUT from an older client without
    # anyone having to remember to re-emit it.
    provided = {k: v for k, v in body.model_dump().items() if v is not None}

    for field, low, high in _SETTING_RANGES:
        value = provided.get(field)
        if value is not None and not low <= value <= high:
            raise HTTPException(
                status_code=400, detail=f"{field} must be between {low} and {high}"
            )

    new_settings = {**get_settings(), **provided}
    # Judged on the merged result: the switch and the grid save separately,
    # and either half can be the one that makes the window never open.
    if new_settings.get("download_window_enabled") and not any(
            download_window.normalize_grid(new_settings["download_window"])):
        raise HTTPException(
            status_code=400,
            detail="La finestra dei download non ha nessuna ora: i download non partirebbero mai",
        )
    save_settings(new_settings)
    download_window.invalidate()
    from app.jobs import job_manager
    job_manager.update_max_concurrent(new_settings["max_concurrent_downloads"])
    return new_settings


@router.put("", dependencies=CAN_MANAGE)
async def set_domain(body: DomainUpdate):
    domain = body.domain.strip()
    if not domain:
        raise HTTPException(status_code=400, detail="Domain cannot be empty")
    try:
        version = await asyncio.to_thread(get_domain_version, domain)
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))

    _update_data({"domain": domain})
    home.clear_cache("streamingcommunity")
    metadata.clear_cache()
    return {"domain": domain, "version": version, "valid": True}
