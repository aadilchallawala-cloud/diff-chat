"""Search saved chat titles and messages on disk. Results link to a stable message index."""
from pathlib import Path
import re

from fastapi import APIRouter, Query

import storage


router = APIRouter()
PAGE_SIZE = 24


def recent_files():
    dates = []
    for path in storage.CHAT_DIR.glob("*.json"):
        try:
            dates.append((path.stat().st_mtime_ns, path))
        except OSError:
            continue
    return (path for _, path in sorted(dates, reverse=True))


def excerpt(text, match):
    start, end = match.span()
    left = max(0, start - 55)
    right = min(len(text), end + 85)
    return {
        "before": ("…" if left else "") + text[left:start],
        "match": text[start:end],
        "after": text[end:right] + ("…" if right < len(text) else ""),
    }


def chat_matches(path: Path, pattern):
    try:
        chat = storage.read(path.stem)
    except (OSError, ValueError, TypeError, KeyError):
        return
    base = {"chat_id": chat["id"], "title": chat["title"]}
    match = pattern.search(chat["title"])
    if match:
        yield {**base, "message_index": None, "speaker": None, **excerpt(chat["title"], match)}
    for index in range(len(chat["messages"]) - 1, -1, -1):
        message = chat["messages"][index]
        match = pattern.search(message["text"])
        if match:
            yield {**base, "message_index": index, "speaker": message["speaker"],
                   **excerpt(message["text"], match)}


@router.get("/api/search")
def search_history(q: str = Query("", max_length=160), offset: int = Query(0, ge=0)):
    words = q.split()
    if not words:
        return {"items": [], "more": False}
    pattern = re.compile(r"\s+".join(map(re.escape, words)), re.IGNORECASE)
    items = []
    skipped = 0
    for path in recent_files():
        for item in chat_matches(path, pattern):
            if skipped < offset:
                skipped += 1
                continue
            if len(items) == PAGE_SIZE:
                return {"items": items, "more": True}
            items.append(item)
    return {"items": items, "more": False}
