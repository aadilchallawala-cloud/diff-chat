"""Short-lived, account-level usage snapshots from connected participants."""
import asyncio
from datetime import datetime, timezone
import time
import usage_budget
import app_preferences
import private_store

from adapters import REGISTRY

READERS = {name: adapter.usage for name, adapter in REGISTRY.items()}
cache = {}
locks = {name: asyncio.Lock() for name in READERS}
generation = {name: 0 for name in READERS}


def invalidate_usage(providers):
    for name in providers:
        generation[name] += 1
        cache.pop(name, None)


async def read_provider(name, force):
    async with locks[name]:
        if private_store.is_disconnected(name):
            return {"status": "disconnected", "windows": [], "detail": "Disconnected from diff."}
        moment = time.monotonic()
        saved = cache.get(name)
        if saved:
            data, checked, expires = saved
            if moment < expires and (not force or moment - checked < 5):
                return data
        revision = generation[name]
        try:
            data = await asyncio.wait_for(READERS[name](), timeout=15)
        except Exception:
            data = {"status": "unavailable", "windows": [], "detail": "Usage could not be refreshed.",
                    "checked_at": datetime.now(timezone.utc).isoformat()}
        current = datetime.now(timezone.utc)
        if data is None:
            note = REGISTRY[name].usage_note
            data = {"status": "unmetered" if REGISTRY[name].kind == "http" else "unavailable",
                    "detail": note or "This provider does not report plan usage.", "windows": [],
                    "checked_at": current.isoformat()}
        windows = []
        ttl = min(60, app_preferences.get()["usage_refresh"]) if data["status"] == "available" else 20
        for window in data["windows"]:
            if window.get("reset_at"):
                try:
                    remaining = (datetime.fromisoformat(window["reset_at"]) - current).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    window = {**window, "reset_at": None}
                else:
                    if remaining <= 0:
                        continue
                    ttl = min(ttl, remaining)
            windows.append(window)
        if windows != data["windows"]:
            data = {**data, "windows": windows}
            if not windows:
                ttl = 20
                data.update(status="unavailable", detail="Waiting for the provider’s next usage window.")
        checked = time.monotonic()
        if revision == generation[name]:
            cache[name] = data, checked, checked + ttl
            usage_budget.observe(name, data)
        return data


async def get_usage(force=False):
    snapshots = await asyncio.gather(*(read_provider(name, force) for name in READERS))
    return dict(zip(READERS, snapshots))
