"""Chat filing, portable library archives, and local data controls."""
import asyncio
import io
import json
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Literal
from uuid import uuid4
import zipfile

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from archive_schema import ArchiveChat
from app_preferences import Provider, Role
import private_store
import shared_memory
import storage

router = APIRouter()
_UNDO = {}
CHAT_ID = re.compile(r"^[a-f0-9]{32}$")


def existing(chat_id, request=None):
    if request and chat_id in request.app.state.active:
        raise HTTPException(409, "Wait for this chat’s current run to finish.")
    try:
        return storage.read(chat_id)
    except FileNotFoundError:
        raise HTTPException(404, "Chat not found.")


class ChatChange(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    pinned: bool | None = None
    roles: dict[Provider, Role] | None = None


@router.patch("/api/chats/{chat_id}/details")
async def change_chat(chat_id: str, change: ChatChange, request: Request):
    chat = existing(chat_id, request)
    if change.title is not None:
        title = " ".join(change.title.split())
        if not title:
            raise HTTPException(400, "Enter a chat title.")
        chat.update(title=title, renamed=True)
    if change.pinned is not None:
        chat["pinned"] = change.pinned
    if change.roles is not None:
        chat["roles"] = {**chat.get("roles", {}), **{p: role.model_dump() for p, role in change.roles.items()}}
    storage.save(chat)
    return storage.view(chat)


def remove_ancillary(root, chat_id):
    if not CHAT_ID.fullmatch(chat_id):
        return
    for subdir in (".sessions", ".attachments"):
        directory = root / subdir / chat_id
        if directory.is_dir() and not directory.is_symlink():
            shutil.rmtree(directory, ignore_errors=True)
    (root / ".preferences" / ("memory-" + chat_id + ".json")).unlink(missing_ok=True)


def expire(root, chat_id, token):
    item = _UNDO.get((root, chat_id))
    if not item or item[0] != token:
        return
    item[1].unlink(missing_ok=True)
    remove_ancillary(root, chat_id)
    _UNDO.pop((root, chat_id), None)


def clean_trash(root):
    for path in (root / ".trash").glob("*.json"):
        if CHAT_ID.fullmatch(path.stem) and (root, path.stem) not in _UNDO:
            path.unlink(missing_ok=True)
            if not (root / (path.stem + ".json")).exists():
                remove_ancillary(root, path.stem)


@router.post("/api/chats/{chat_id}/delete")
async def delete_chat(chat_id: str, request: Request):
    existing(chat_id, request)
    root = storage.CHAT_DIR
    clean_trash(root)
    directory = root / ".trash"
    directory.mkdir(mode=0o700, exist_ok=True)
    target = directory / (chat_id + ".json")
    (root / (chat_id + ".json")).replace(target)
    token = uuid4().hex
    _UNDO[(root, chat_id)] = (token, target, time.monotonic() + 5)
    asyncio.get_running_loop().call_later(5, expire, root, chat_id, token)
    return {"token": token}


class Restore(BaseModel):
    token: str


@router.post("/api/chats/{chat_id}/restore")
async def restore(chat_id: str, change: Restore):
    root = storage.CHAT_DIR
    previous = _UNDO.get((root, chat_id))
    if not previous or previous[0] != change.token or previous[2] < time.monotonic():
        raise HTTPException(410, "The undo period has ended.")
    previous[1].replace(root / (chat_id + ".json"))
    _UNDO.pop((root, chat_id))
    return storage.view(storage.read(chat_id))


def export_one(chat):
    public = storage.view(chat)
    public["messages"] = chat["messages"]
    public.pop("chars", None)
    public["memory"] = private_store.read("memory-" + chat["id"], "")
    return public


@router.get("/api/data/export")
async def export_library(format: Literal["json", "markdown"] = "json"):
    chats = []
    for path in sorted(storage.CHAT_DIR.glob("*.json")):
        try:
            chats.append(export_one(storage.read(path.stem)))
        except (ValueError, OSError, KeyError):
            raise HTTPException(409, "An unreadable chat needs repair before exporting this library.")
    if format == "json":
        payload = json.dumps({"format": "diff.library", "version": 1, "chats": chats}, ensure_ascii=False).encode()
        return Response(payload, media_type="application/json", headers={"Content-Disposition": 'attachment; filename="diff-chats.json"'})
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for chat in chats:
            safe = re.sub(r"[^\w .()-]", "", chat["title"], flags=re.UNICODE).strip()[:80] or "Chat"
            prefix = safe + "-" + chat["id"][:8]
            lines = ["# " + chat["title"]]
            for item in chat["messages"]:
                lines.extend(["## " + storage.SPEAKERS[item["speaker"]], storage.transcript([item]).split(": ", 1)[-1]])
                for attachment in item.get("attachments", []):
                    import base64
                    from urllib.parse import quote
                    leaf = Path(attachment["name"]).name
                    member = prefix + "-files/" + uuid4().hex[:8] + "-" + leaf
                    archive.writestr(member, base64.b64decode(attachment["data"], validate=True))
                    lines.append(f"[Attachment]({quote(member)})")
            for item in chat.get("discussions", []):
                if item.get("agreement"):
                    lines.extend(["## Agreement", str(item["agreement"])])
            if chat["memory"]:
                lines.extend(["## Chat memory", chat["memory"]])
            archive.writestr(prefix + ".md", "\n\n".join(lines) + "\n")
    return Response(stream.getvalue(), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="diff-markdown.zip"'})


def imported_chat(raw):
    validated = ArchiveChat.model_validate(raw)
    data = validated.model_dump(exclude_unset=True, exclude_none=True)
    title = data.pop("title").strip()[:160] or "Imported chat"
    # An archive never restores CLI sessions, the source chat ID, or executable paths.
    chat = storage.new_chat(title)
    memory = data.pop("memory", "")
    chat.update(data)
    if not validated.stats:
        chat["stats"].update(turns=len(storage.turn_starts(chat["messages"])), legacy=bool(chat["messages"]))
    return chat, memory

@router.post("/api/data/import")
async def import_library(archive: dict):
    if archive.get("format") == "diff.library" and archive.get("version") == 1:
        records = archive.get("chats")
    elif "messages" in archive and "title" in archive:
        records = [archive]
    else:
        raise HTTPException(400, "Choose a diff JSON export or an individual chat JSON file.")
    if not isinstance(records, list) or len(records) > 10000:
        raise HTTPException(400, "The library archive has an invalid chat list.")
    try:
        incoming = [imported_chat(record) for record in records]
    except (ValueError, TypeError, KeyError):
        raise HTTPException(400, "The archive contains an invalid chat or attachment.")
    created = []
    try:
        for chat, memory in incoming:
            storage.save(chat, preserve_timestamp=True)
            created.append(chat["id"])
            if memory:
                private_store.update("memory-" + chat["id"], memory, "", private_store.snapshot("")["revision"])
    except Exception:
        for chat_id in created:
            (storage.CHAT_DIR / (chat_id + ".json")).unlink(missing_ok=True)
            remove_ancillary(storage.CHAT_DIR, chat_id)
        raise
    return {"count": len(created), "first": created[0] if created else None}


@router.post("/api/data/reveal")
async def reveal():
    storage.CHAT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        if sys.platform == "win32":
            await asyncio.to_thread(os.startfile, str(storage.CHAT_DIR))
        else:
            opener = "/usr/bin/open" if sys.platform == "darwin" else "xdg-open"
            proc = await asyncio.create_subprocess_exec(opener, str(storage.CHAT_DIR),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if await proc.wait():
                raise OSError("File manager unavailable")
    except OSError as error:
        raise HTTPException(400, "The system file manager could not open the chats folder.") from error
    return {"ok": True}


class Confirmation(BaseModel):
    confirmation: str


@router.post("/api/data/delete-all")
async def delete_all(change: Confirmation, request: Request):
    if change.confirmation != "DELETE ALL CHATS":
        raise HTTPException(400, "Type DELETE ALL CHATS to confirm.")
    if request.app.state.active:
        raise HTTPException(409, "Wait for all runs to finish before deleting the library.")
    root = storage.CHAT_DIR
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Stage removal on the same filesystem. A failed move restores the preceding files.
    with tempfile.TemporaryDirectory(dir=root, prefix=".removing-") as temporary:
        staged = Path(temporary)
        sources = [p for p in root.glob("*.json") if CHAT_ID.fullmatch(p.stem)]
        sources += [root / n for n in (".sessions", ".attachments", ".trash") if (root / n).exists()]
        sources += list((root / ".preferences").glob("memory-*.json"))
        moved = []
        try:
            for source in sources:
                os.rename(source, staged / source.name)
                moved.append(source)
        except OSError:
            for source in reversed(moved):
                os.rename(staged / source.name, source)
            raise
        for token in list(_UNDO):
            if token[0] == root:
                _UNDO.pop(token)
    return {"ok": True}
