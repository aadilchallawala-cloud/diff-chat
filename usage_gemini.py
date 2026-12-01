"""Read the official Antigravity CLI's standalone /usage command (zero model turns)."""
import asyncio
from datetime import datetime, timezone
import json
import re

from adapters.gemini import ModelError, find_cli, isolated, policy_args


def windows_from_report(report):
    if not isinstance(report, dict) or report.get("status") != "SUCCESS" or report.get("num_turns") != 0:
        return []
    command = report.get("command")
    if not isinstance(command, dict) or command.get("name") != "usage":
        return []
    data = command.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        return []
    windows, seen = [], set()
    for group in data["groups"]:
        if not isinstance(group, dict) or not isinstance(group.get("buckets"), list):
            continue
        group_name = group.get("name", "")
        gemini_group = isinstance(group_name, str) and re.fullmatch(r"Gemini(?: [a-zA-Z0-9 .-]{1,48})?", group_name)
        for bucket in group["buckets"]:
            if not isinstance(bucket, dict) or bucket.get("disabled"):
                continue
            key, fraction = bucket.get("id"), bucket.get("remaining_fraction")
            if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9-]{1,64}", key) or key in seen:
                continue
            if not gemini_group and not key.startswith("gemini-"):
                continue
            if type(fraction) not in (float, int) or not 0 <= fraction <= 1:
                continue
            period = bucket.get("window")
            if not isinstance(period, str) or not re.fullmatch(r"[a-zA-Z0-9 _-]{1,40}", period):
                continue
            period = period.lower().replace("_", "-")
            if key.endswith("-5h") or period in {"5h", "5-hour", "5-hours", "five-hour", "five-hours", "fivehour"}:
                label = "5-hour limit"
            else:
                label = period.capitalize() + " limit"
            if gemini_group and group_name.casefold() not in {"gemini", "gemini models"}:
                label += " · " + group_name
            reset = bucket.get("reset_time")
            try:
                stamp = datetime.fromisoformat(reset) if isinstance(reset, str) else None
                reset = stamp.astimezone(timezone.utc).isoformat() if stamp and stamp.tzinfo else None
            except (ValueError, OverflowError):
                reset = None
            seen.add(key)
            windows.append({"label": label, "remaining_percent": round(fraction * 100, 2), "reset_at": reset})
    return windows


async def get_gemini_usage():
    windows = []
    detail = "Install Antigravity CLI to check plan usage."
    if binary := find_cli("agy"):
        try:
            async with asyncio.timeout(12), isolated(binary) as call:
                code, raw = await call.execute([*policy_args(builtin_command=True), "--output-format", "json",
                                                "--print-timeout", "8s", "-p", "/usage"])
            if not code:
                windows = windows_from_report(json.loads(raw))
            detail = None if windows else "No Gemini quota window reported. Check your Google sign-in or use /usage in Antigravity."
        except (TimeoutError, OSError, ValueError, ModelError):
            detail = "Couldn’t refresh Gemini usage. Check your Antigravity connection and try again."
    return {"status": "available" if windows else "unavailable", "windows": windows, "detail": detail,
            "checked_at": datetime.now(timezone.utc).isoformat()}
