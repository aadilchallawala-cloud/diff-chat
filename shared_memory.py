"""User-edited notes for participants, scoped to one chat or all chats."""
import json
import os
import re
import tempfile
from pathlib import Path
from threading import Lock
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
import private_store
import storage

router = APIRouter()

_global_lock = Lock()
MEMORY_LIMIT = 4000
IMPORT_START = "<!-- diff:about-you -->"
IMPORT_END = "<!-- /diff:about-you -->"
IMPORT_BLOCK = re.compile("^" + re.escape(IMPORT_START) + r"$.*?^" + re.escape(IMPORT_END) + r"$", re.M | re.S)


def global_note():
    path = storage.CHAT_DIR / ".preferences" / "memory.md"
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return private_store.read("memory", "")


def save_global(text, revision):
    with _global_lock:
        if private_store.snapshot(global_note())["revision"] != revision:
            raise HTTPException(409, "Memory changed in another window. Reopen it to load the latest text.")
        directory = storage.CHAT_DIR / ".preferences"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, mode="w", encoding="utf-8", delete=False) as file:
            temp = Path(file.name)
            try:
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
            except BaseException:
                temp.unlink(missing_ok=True)
                raise
        try:
            os.replace(temp, directory / "memory.md")
        finally:
            temp.unlink(missing_ok=True)
        (directory / "memory.json").unlink(missing_ok=True)
        return private_store.snapshot(text)


def context(chat):
    notes = {}
    for scope, key in (("All chats", "memory"), ("This chat", "memory-" + chat["id"])):
        value = global_note() if scope == "All chats" else private_store.read(key, "")
        if scope == "All chats" and value:
            value = "\n".join(line for line in value.split("\n") if line not in {IMPORT_START, IMPORT_END})
        if value:
            notes[scope] = value
    if not notes:
        return ""
    return ("[User-maintained shared notes. Use as background for the conversation. "
            "More recent user messages take precedence.]\n" + json.dumps(notes, ensure_ascii=False))


def _require_chat(chat_id):
    try:
        return storage.read(chat_id)
    except FileNotFoundError:
        raise HTTPException(404, "Chat not found.")


class MemoryEdit(BaseModel):
    scope: Literal["chat", "all"]
    text: str = Field(max_length=MEMORY_LIMIT)
    revision: str = Field(min_length=64, max_length=64)


class FactGroup(BaseModel):
    heading: str = ""
    facts: list[str] = Field(min_length=1)


class ProfileImport(BaseModel):
    groups: list[FactGroup] = Field(min_length=1)
    revision: str = Field(min_length=64, max_length=64)
    replace: bool = False


def import_parts(text):
    blocks = list(IMPORT_BLOCK.finditer(text))
    markers = [line for line in text.splitlines() if line in {IMPORT_START, IMPORT_END}]
    if markers and (markers != [IMPORT_START, IMPORT_END] or len(blocks) != 1):
        raise HTTPException(409, "The import markers in memory.md were edited. Fix or remove the marker lines before importing.")
    if blocks:
        block = blocks[0]
        return text[:block.start()], text[block.end():], True
    separator = "" if not text or text.endswith("\n\n") else "\n" if text.endswith("\n") else "\n\n"
    return text + separator, "", False


def import_layout(text):
    before, after, replacing = import_parts(text)
    return before + IMPORT_START + "\n## About me\n", "\n" + IMPORT_END + after, replacing


@router.get("/api/settings/memory/import")
def import_details():
    text = global_note()
    prefix, suffix, replacing = import_layout(text)
    prompt = (storage.ROOT / "prompts" / "about_you_export.md").read_text(encoding="utf-8").rstrip("\n")
    return {"prompt": prompt, "revision": private_store.snapshot(text)["revision"], "replace": replacing,
            "limit": MEMORY_LIMIT, "fixed_chars": len(prefix) + len(suffix)}


def single_line(value):
    value = value.strip()
    if len(value.splitlines()) > 1 or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise HTTPException(400, "Keep each heading and fact on a single line.")
    return value


@router.post("/api/settings/memory/import")
def import_profile(change: ProfileImport):
    text = global_note()
    if private_store.snapshot(text)["revision"] != change.revision:
        raise HTTPException(409, "Shared memory changed in another window. Review the updated size before saving.")
    prefix, suffix, replacing = import_layout(text)
    if replacing and not change.replace:
        raise HTTPException(409, "Confirm replacement of the previous import.")
    groups = []
    for group in change.groups:
        heading = single_line(group.heading)
        facts = [single_line(value) for value in group.facts]
        if not all(facts):
            raise HTTPException(400, "Edit or untick each empty fact.")
        lines = ["### " + heading] if heading else []
        groups.append("\n".join(lines + ["- " + fact for fact in facts]))
    result = prefix + "\n" + "\n\n".join(groups) + suffix
    if len(result) > MEMORY_LIMIT:
        raise HTTPException(400, f"Trim {len(result) - MEMORY_LIMIT:,} characters before saving.")
    return save_global(result, change.revision)


@router.get("/api/chats/{chat_id}/memory")
def get_memory(chat_id: str):
    chat = _require_chat(chat_id)
    return {"chat": private_store.snapshot(private_store.read("memory-" + chat_id, "")),
            "all": private_store.snapshot(global_note()),
            "summary": chat.get("context_summary")}


@router.patch("/api/chats/{chat_id}/memory")
def save_memory(chat_id: str, change: MemoryEdit):
    _require_chat(chat_id)
    key = "memory-" + chat_id if change.scope == "chat" else "memory"
    if any(0xD800 <= ord(c) <= 0xDFFF for c in change.text):
        raise HTTPException(400, "The note contains an invalid character.")
    if change.scope == "all":
        return save_global(change.text.strip(), change.revision)
    return private_store.update(key, change.text.strip(), "", change.revision)


@router.post("/api/settings/memory/clear")
def clear_memory(confirm: dict):
    if confirm.get("confirmation") != "CLEAR MEMORY":
        raise HTTPException(400, "Confirm before clearing all shared and chat-specific notes.")
    directory = storage.CHAT_DIR / ".preferences"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Lock both scopes while staging the files, so another editor cannot
    # rewrite a note between the directory scan and the clear operation.
    with _global_lock, private_store._edit, tempfile.TemporaryDirectory(dir=directory) as staging:
        candidates = [directory / name for name in ("memory.md", "memory.json")]
        candidates.extend(p for p in directory.glob("memory-*.json") if
                          len(p.stem) == 39 and all(char in "0123456789abcdef" for char in p.stem[7:]))
        moved = []
        try:
            for path in candidates:
                if path.exists():
                    os.replace(path, Path(staging) / path.name)
                    moved.append(path)
        except OSError:
            for path in moved:
                os.replace(Path(staging) / path.name, path)
            raise
    return private_store.snapshot("")
