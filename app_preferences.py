"""Local application preferences. Provider secrets live exclusively in the system keychain."""
import asyncio
from pathlib import Path
import re
import sys
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, create_model, field_validator

from adapters import REGISTRY
import private_store
import storage
from runtime_paths import cli_override

router = APIRouter()
def known_provider(value):
    if value not in REGISTRY:
        raise ValueError("Unknown participant.")
    return value


Provider = Annotated[str, AfterValidator(known_provider)]
VERSION = "0.1.1"


class Role(BaseModel):
    mode: Literal["none", "for", "against", "custom"] = "none"
    text: str = Field(default="", max_length=1200)


class ProviderSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cli_path: str = Field(default="", max_length=2048)
    model: str = Field(default="", max_length=128)
    effort: str = Field(default="", max_length=32)
    timeout: int = Field(default=120, ge=1, le=3600)
    api_fallback: bool = False
    api_model: str = Field(default="", max_length=128, pattern=r"^[a-zA-Z0-9._-]*$")
    role: Role = Field(default_factory=Role)


class LocalSettings(ProviderSettings):
    context_length: int = Field(default=4096, ge=512, le=131072)


class GeneralSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str = Field(default="you", max_length=60)
    theme: Literal["system", "light", "dark", "codex"] = "system"
    font: Literal["theme", "system", "mono", "serif", "plex"] = "theme"
    accent: Literal["neutral", "blue", "teal", "violet", "amber"] = "neutral"
    characters: bool = True
    send_shortcut: Literal["enter", "mod-enter"] = "enter"
    open_at_login: bool = False
    notify_background: bool = False
    agreement_rounds: int = Field(default=4, ge=2, le=6)
    max_replies: int = Field(default=8, ge=2, le=6 * len(REGISTRY))
    default_combiner: Provider = next(iter(REGISTRY))
    summary_threshold: int = Field(default=40000, ge=1, le=2000000)
    web_search: bool = True
    usage_warning: int = Field(default=20, ge=0, le=100)
    usage_refresh: int = Field(default=120, ge=30, le=3600)
    repository: str = Field(default="aadilchallawala-cloud/diff-chat", max_length=150,
                            pattern=r"^$|^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$")
    @field_validator("display_name")
    @classmethod
    def checked_name(cls, value):
        name = storage.clean_name(value)
        if not name:
            raise ValueError("Enter a single-line name.")
        return name


# Preserve the settings file/API layout used by earlier versions. Adding an
# adapter registers a corresponding section without another schema change.
def settings_fields():
    fields = {}
    for provider in REGISTRY:
        schema = LocalSettings if provider == "local" else ProviderSettings
        fields[provider] = (schema, Field(default_factory=schema))
    return fields


Settings = create_model("Settings", __base__=GeneralSettings, **settings_fields())


def get():
    saved = private_store.read("application", {})
    values = {"summary_threshold": storage.SETTINGS["rolling_threshold"], "display_name": storage.display_name()}
    values.update({key: value for key, value in saved.items() if key in Settings.model_fields})
    for provider in REGISTRY:
        override = saved.get(provider, {})
        values[provider] = {"timeout": storage.SETTINGS["timeout_seconds"]}
        if isinstance(override, dict):
            values[provider].update(override)
    try:
        return Settings.model_validate(values).model_dump()
    except ValidationError:
        return Settings().model_dump()


def role_instruction(chat, provider):
    try:
        role = Role.model_validate(chat.get("roles", {}).get(provider, {}))
    except (ValidationError, AttributeError):
        return ""
    if role.mode == "custom":
        return role.text.strip()
    return {"for": "Present the strongest evidence-backed case for the user's proposal.",
            "against": "Present the strongest evidence-backed objections to the user's proposal."}.get(role.mode, "")


@router.get("/api/settings")
def current():
    try:
        folder_label = "~/" + str(storage.CHAT_DIR.relative_to(Path.home()))
    except ValueError:
        folder_label = str(storage.CHAT_DIR)
    return {"value": get(), "customized": list(private_store.read("application", {})),
            "folder_label": folder_label, "folder": str(storage.CHAT_DIR), "version": VERSION, "platform": sys.platform}


@router.patch("/api/settings")
async def save(changes: dict):
    previous = private_store.read("application", {})
    values = get()
    for key, change in changes.items():
        if key in REGISTRY and isinstance(change, dict):
            values[key] = {**values[key], **change}
        else:
            values[key] = change
    try:
        validated = Settings.model_validate(values).model_dump()
    except ValidationError:
        raise HTTPException(400, "Choose a valid value for this setting.")
    for p in REGISTRY:
        if p not in changes:
            continue
        override = validated[p]["cli_path"]
        if override and not cli_override(REGISTRY[p].cli_name, override):
            raise HTTPException(400, "Enter the full path to an executable, or leave it empty to auto-detect.")
        if any(k in changes[p] for k in ("model", "effort")) and validated[p]["model"]:
            from model_options import get_model_options
            from utility_models import supported
            if not supported(await get_model_options(), p, validated[p]["model"], validated[p]["effort"]):
                raise HTTPException(400, "Choose a model and reasoning level from the current CLI catalog.")
        if validated[p]["api_fallback"]:
            from api_fallback import credential, require_fallback
            require_fallback(p)
            if not previous.get(p, {}).get("api_fallback") and not await asyncio.to_thread(credential, p):
                raise HTTPException(400, "Save an API key in the system keychain first.")
    updated = {**previous, **{key: validated[key] for key in changes}}
    private_store.update("application", updated, {}, private_store.snapshot(previous)["revision"])
    return current()


@router.get("/api/settings/update")
async def check_update():
    import httpx
    slug = get()["repository"]
    if not slug:
        raise HTTPException(400, "Enter the project’s GitHub repository first.")
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(f"https://api.github.com/repos/{slug}/releases/latest",
                                        headers={"Accept": "application/vnd.github+json", "User-Agent": "diff/" + VERSION})
            if response.status_code == 404:
                return {"message": "No public release found for this repository."}
            response.raise_for_status()
            release = response.json()
        tag = release["tag_name"]
        match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", tag)
        if not match:
            return {"message": f"Latest release: {str(tag)[:80]}.", "url": f"https://github.com/{slug}/releases/latest"}
        newer = tuple(map(int, match.groups())) > tuple(map(int, VERSION.split(".")))
        return {"message": f"Version {tag} is available." if newer else "You’re up to date.",
                "url": f"https://github.com/{slug}/releases/latest" if newer else None}
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        raise HTTPException(502, "GitHub could not check for an update. Try again later.")


@router.post("/api/settings/test/{provider}")
async def test_connection(provider: Provider):
    import setup_status
    return await setup_status.check(provider)


class NoteEdit(BaseModel):
    text: str = Field(max_length=4000)
    revision: str = Field(min_length=64, max_length=64)


@router.get("/api/settings/memory")
def memory():
    import shared_memory
    return private_store.snapshot(shared_memory.global_note())


@router.patch("/api/settings/memory")
def change_memory(change: NoteEdit):
    import shared_memory
    if any(0xD800 <= ord(c) <= 0xDFFF for c in change.text):
        raise HTTPException(400, "Memory contains an invalid character.")
    return shared_memory.save_global(change.text, change.revision)
