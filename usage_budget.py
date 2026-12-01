"""Estimate a plan action from observed same-window meter changes per completed reply."""
import asyncio
from statistics import median

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import app_preferences
import private_store

router = APIRouter()


def modify(provider, transform):
    key = "usage-samples-" + provider
    old = private_store.read(key, {})
    new = transform(dict(old))
    if new != old:
        try:
            private_store.update(key, new, {}, private_store.snapshot(old)["revision"])
        except (OSError, HTTPException):
            # A quota estimate is optional; the conversation still finishes if it cannot be saved.
            pass


def completed(providers):
    for provider in set(providers):
        def advance(record):
            record["replies"] = record.get("replies", 0) + providers.count(provider)
            return record
        modify(provider, advance)


def observe(provider, data):
    window = next((w for w in data.get("windows", []) if w["label"].startswith("5-hour")), None)
    if not window or not window.get("reset_at"):
        return
    def update(record):
        remaining = window["remaining_percent"]
        same = record.get("window") == window["reset_at"]
        count = record.get("replies", 0)
        used = record.get("remaining", remaining) - remaining
        if same and used == 0:
            return record
        samples = record.get("samples", [])
        if same and count and used > 0:
            samples = (samples + [used / count])[-12:]
        return {"remaining": remaining, "window": window["reset_at"], "replies": 0, "samples": samples}
    modify(provider, update)


class Estimate(BaseModel):
    replies: list[app_preferences.Provider] = Field(max_length=6 * len(app_preferences.REGISTRY))


@router.post("/api/usage/estimate")
async def estimate(request: Estimate):
    from plan_usage import read_provider
    threshold = app_preferences.get()["usage_warning"]
    warnings = []
    if threshold > 0:
        providers = sorted(set(request.replies))
        results = await asyncio.gather(*(read_provider(p, False) for p in providers))
        for provider, result in zip(providers, results):
            window = next((w for w in result.get("windows", []) if w["label"].startswith("5-hour")), None)
            if not window:
                continue
            remaining = window["remaining_percent"]
            record = private_store.read("usage-samples-" + provider, {})
            samples = record.get("samples", [])
            if remaining <= 0:
                warnings.append({"provider": provider, "remaining": 0, "fraction": None})
            elif samples:
                fraction = median(samples) * request.replies.count(provider) * 100 / remaining
                if fraction >= threshold:
                    warnings.append({"provider": provider, "remaining": remaining, "fraction": round(fraction, 1)})
    return {"warnings": warnings}
