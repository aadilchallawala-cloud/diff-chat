"""Local, atomic JSON storage and the plain transcript sent to each participant."""
import json
import os
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import chat_titles
from adapters import REGISTRY
from attachments import display_message, text_for_attachment
from runtime_paths import RESOURCE_ROOT, data_root

ROOT = RESOURCE_ROOT
CHAT_DIR = data_root(ROOT) / "chats"
SPEAKERS = {"me": "User", **{key: adapter.label for key, adapter in REGISTRY.items()}}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def clean_name(value):
    if not isinstance(value, str):
        return ""
    name = unicodedata.normalize("NFC", value.strip())
    if (not 1 <= len(name) <= 60 or not any(c.isalnum() for c in name)
            or not all(c.isalnum() or unicodedata.category(c).startswith("M") or c in " ._-'’" for c in name)):
        return ""
    return name


def display_name():
    import private_store
    stored = private_store.read("application", {}).get("display_name", SETTINGS["display_name"])
    name = clean_name(stored)
    return name if name and name.casefold() != "you" else "you"


def transcript(messages):
    name = display_name()
    lines = []
    for message in messages:
        role = SPEAKERS[message["speaker"]]
        if message["speaker"] == "me" and name != "you":
            role = f"User ({name})"
        body = message["text"]
        for item in message.get("attachments", []):
            body += "\n\n" + text_for_attachment(item)
        if message.get("mode") == "synthesis":
            body = f"[Synthesis by {role}]\n" + body
        elif message.get("mode") == "stress":
            phase = message.get("phase") or ("critique" if message["speaker"] == next(iter(REGISTRY)) else "evaluation")
            body = f"[Pressure test, {phase}]\n" + body
        for source in message.get("sources", []):
            url = source.get("url") if isinstance(source, dict) else None
            if isinstance(url, str) and url not in body:
                title = source.get("title")
                title = " ".join(title.split()) if isinstance(title, str) else ""
                body += f"\nSource: {title} — {url}" if title else "\n" + url
        if message.get("error"):
            body = (body + "\n" if body else "") + "[Reply incomplete.]"
        lines.append(f"{role}: {body}")
    return "\n\n".join(lines)


def turn_starts(messages):
    """Legacy chats lack action IDs. Recover groups from discussion IDs and speaker order."""
    starts = []
    previous = None
    seen = set()
    for index, item in enumerate(messages):
        speaker = item["speaker"]
        key = item.get("turn_id") or item.get("discussion_id")
        if (index == 0 or key != previous or (key is None and
                (speaker == "me" or speaker in seen or item.get("mode") == "synthesis"))):
            starts.append(index)
            seen.clear()
        seen.add(speaker)
        previous = key
    return starts


def load_settings():
    private = data_root(ROOT)
    settings = private / "settings.json"
    if not settings.is_file():
        settings = ROOT / "settings.json"
    values = json.loads(settings.read_text(encoding="utf-8"))
    for name in ("timeout_seconds", "summary_threshold"):
        if type(values.get(name)) is not int or values[name] < 1:
            raise ValueError(f"settings.json requires a positive integer for {name}")
    # A private, machine-local label can override the shareable default.
    name = values.get("display_name", "you")
    try:
        local = json.loads((private / "settings.local.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        local = {}
    if isinstance(local, dict):
        name = local.get("display_name", name)
    name = clean_name(name) or "you"
    rolling = values.get("rolling_threshold", 40_000)
    if type(rolling) is not int or rolling < 1:
        raise ValueError("settings.json requires a positive integer for rolling_threshold")
    return {"timeout_seconds": values["timeout_seconds"], "summary_threshold": values["summary_threshold"],
            "rolling_threshold": rolling,
            "display_name": name}


SETTINGS = load_settings()


def new_chat(title="New chat", messages=None):
    import app_preferences
    defaults = app_preferences.get()
    choices = {p: {k: defaults[p][k] for k in ("model", "effort")} for p in REGISTRY if defaults[p]["model"]}
    return {"id": uuid4().hex, "title": title, "updated_at": now(), "messages": messages or [],
            "preferences": choices, "web_search": defaults["web_search"], "sessions": {},
            "roles": {p: defaults[p]["role"] for p in REGISTRY},
            "stats": {"turns": 0, "chars_sent": 0, "legacy": False}}


def save(chat, *, preserve_timestamp=False):
    CHAT_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    timestamp = (chat.get("updated_at") or now()) if preserve_timestamp else now()
    chat["title"] = chat_titles.for_chat(chat)
    data = {**chat, "updated_at": timestamp}
    with tempfile.NamedTemporaryFile(mode="w", prefix=".saving-", dir=CHAT_DIR,
                                     encoding="utf-8", delete=False) as handle:
        path = Path(handle.name)
        try:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    try:
        os.replace(path, CHAT_DIR / (chat["id"] + ".json"))
    finally:
        path.unlink(missing_ok=True)
    chat["updated_at"] = data["updated_at"]


def read(chat_id):
    if len(chat_id) != 32 or any(char not in "0123456789abcdef" for char in chat_id):
        raise FileNotFoundError
    data = json.loads((CHAT_DIR / (chat_id + ".json")).read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("id") != chat_id or not isinstance(data.get("title"), str)
            or not isinstance(data.get("updated_at"), str) or not isinstance(data.get("messages"), list)):
        raise ValueError("Invalid chat record")
    for entry in data["messages"]:
        if (not isinstance(entry, dict) or entry.get("speaker") not in SPEAKERS
                or not isinstance(entry.get("text"), str)):
            raise ValueError("Invalid message record")
    data["title"] = chat_titles.for_chat(data)
    if not isinstance(data.get("sessions"), dict):
        data["sessions"] = {}
    if not isinstance(data.get("stats"), dict) or any(
        type(data["stats"].get(key)) is not int or data["stats"][key] < 0 for key in ("turns", "chars_sent")
    ):
        data["stats"] = {"turns": len(turn_starts(data["messages"])), "chars_sent": 0, "legacy": bool(data["messages"])}
    return data


def view(chat):
    public = {key: value for key, value in chat.items() if key != "sessions"}
    return {**public, "messages": [display_message(m) for m in chat["messages"]], "preferences": chat.get("preferences", {}), "web_search": chat.get("web_search", True),
            "discussions": chat.get("discussions", []), "chars": len(transcript(chat["messages"]))}


def list_chats():
    result = []
    for path in CHAT_DIR.glob("*.json"):
        try:
            chat = view(read(path.stem))
            result.append({**{key: chat[key] for key in ("id", "title", "updated_at", "chars")},
                           "pinned": bool(chat.get("pinned"))})
        except (OSError, ValueError, TypeError, KeyError):
            # Keep other chats accessible and leave the original file available for repair.
            result.append({"id": path.stem, "title": f"Unreadable chat ({path.stem[:8]})",
                           "updated_at": "", "chars": -1})
    return sorted(result, key=lambda item: item["updated_at"], reverse=True)
