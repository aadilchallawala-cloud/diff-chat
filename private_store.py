"""Small local preferences, written atomically with optimistic edit checks."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from threading import Lock

from fastapi import HTTPException
import storage

_edit = Lock()


def disconnect_marker(provider):
    # Callers supply an ID from the participant registry. Each provider has its
    # own marker so independent windows cannot overwrite another provider's choice.
    return storage.CHAT_DIR / ".preferences" / ("disconnected-" + provider)


def is_disconnected(provider):
    return disconnect_marker(provider).is_file()


def set_disconnected(provider, disconnected):
    path = disconnect_marker(provider)
    if disconnected:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.touch(mode=0o600, exist_ok=True)
    else:
        path.unlink(missing_ok=True)


def read(key, default):
    path = storage.CHAT_DIR / ".preferences" / (key + ".json")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, type(default)) else default
    except (OSError, ValueError, RecursionError):
        return default


def snapshot(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=True).encode()
    return {"value": value, "revision": hashlib.sha256(data).hexdigest()}


def update(key, value, default, expected):
    with _edit:
        current = snapshot(read(key, default))
        if current["revision"] != expected:
            raise HTTPException(409, "This setting changed in another window. Reopen it to see the latest version.")
        if current["value"] == value:
            return current
        directory = storage.CHAT_DIR / ".preferences"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / (key + ".json")
        with tempfile.NamedTemporaryFile(dir=directory, mode="w", encoding="utf-8", delete=False) as handle:
            temp = Path(handle.name)
            try:
                json.dump(value, handle, ensure_ascii=True, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            except BaseException:
                temp.unlink(missing_ok=True)
                raise
        try:
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        return snapshot(value)
