"""Read ChatGPT subscription limits through the official Codex app-server RPC."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile

from adapters import (
    CODEX_DISABLE, INSTALL, VERSIONS, ModelError, _environment, _Invocation,
    _prepare_codex, _terminate,
)
from probe import find_cli
from app_preferences import VERSION


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _unavailable(message: str) -> dict:
    return {"status": "unavailable", "windows": [], "detail": message, "checked_at": _utc_now()}


def _reset_time(seconds) -> str | None:
    if type(seconds) not in (int, float) or seconds <= 0:
        return None
    try:
        return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OverflowError, OSError):
        return None


def _window_name(minutes, kind: str) -> str:
    if type(minutes) is not int or minutes <= 0:
        return f"{kind.title()} window"
    if minutes == 10080:
        return "Weekly"
    if minutes % 1440 == 0:
        return f"{minutes // 1440}-day window"
    if minutes % 60 == 0:
        return f"{minutes // 60}-hour window"
    return f"{minutes}-minute window"


def _format_limits(result: dict) -> dict:
    # rateLimits is the compatibility copy of the main bucket. Prefer the
    # keyed collection and append the legacy main bucket only if it is absent.
    buckets = result.get("rateLimitsByLimitId")
    buckets = dict(buckets) if isinstance(buckets, dict) else {}
    main = result.get("rateLimits")
    if isinstance(main, dict):
        main_id = main.get("limitId") or "codex"
        if isinstance(main_id, str):
            buckets.setdefault(main_id, main)
    windows = []
    for key in sorted(buckets, key=lambda item: (item != "codex", item)):
        snapshot = buckets[key]
        if not isinstance(snapshot, dict):
            continue
        name = snapshot.get("limitName") or key
        for kind in ("primary", "secondary"):
            record = snapshot.get(kind)
            if not isinstance(record, dict):
                continue
            used = record.get("usedPercent")
            if type(used) not in (int, float) or not 0 <= used <= 100:
                continue
            label = _window_name(record.get("windowDurationMins"), kind)
            if key != "codex":
                label = f"{name} · {label}"
            windows.append({"label": label, "remaining_percent": 100 - used,
                            "reset_at": _reset_time(record.get("resetsAt"))})
    if not windows:
        return _unavailable("Codex did not report a plan usage window for this account.")
    detail = None
    if result.get("ordinaryUsageAllowed") is False:
        detail = "Codex reports that included usage is currently unavailable."
    return {"status": "available", "windows": windows, "detail": detail, "checked_at": _utc_now()}


async def _query_server(call: _Invocation) -> dict:
    # No thread or model turn is created. The stdio connection performs only
    # the handshake and the provider's read-only account/rateLimits/read method.
    args = ["--no-daemon", "-a", "never", "-s", "read-only", "app-server",
            "--stdio", "--strict-config", "-c", f'cli_auth_credentials_store="{call.codex_store}"',
            "-c", 'forced_login_method="chatgpt"', "-c", "analytics.enabled=false",
            "-c", 'chatgpt_base_url="https://chatgpt.com/backend-api/"',
            "-c", "mcp_servers={}", "-c", "agents.enabled=false"]
    for feature in CODEX_DISABLE:
        args.extend(["--disable", feature])
    spawn = asyncio.create_task(asyncio.create_subprocess_exec(
        *call.prefix, call.binary, *args, cwd=call.cwd, env=call.env,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=os.name == "posix",
        limit=2 * 1024 * 1024,
    ))
    try:
        process = await asyncio.shield(spawn)
    except asyncio.CancelledError:
        await _terminate(await spawn)
        raise

    async def send(message: dict) -> None:
        process.stdin.write(json.dumps(message).encode() + b"\n")
        await process.stdin.drain()

    async def response(request_id: int) -> dict:
        while line := await process.stdout.readline():
            message = json.loads(line)
            if not isinstance(message, dict) or message.get("id") != request_id:
                continue
            error = message.get("error")
            if error:
                # Avoid returning raw server errors or account objects to the UI.
                diagnostic = str(error).lower()
                if any(word in diagnostic for word in ("authentication", "unauthorized", "401")):
                    raise ModelError("Sign in again with codex login to read ChatGPT usage.")
                if "429" in diagnostic:
                    raise ModelError("Codex is rate-limiting usage checks. Try again shortly.")
                raise ModelError("Codex could not retrieve usage from ChatGPT.")
            data = message.get("result")
            if isinstance(data, dict):
                return data
            break
        raise ModelError("Codex ended the usage check without a result.")

    try:
        await send({"id": 1, "method": "initialize", "params": {
            "clientInfo": {"name": "diff", "version": VERSION},
            "capabilities": {"explicitGatewayOauth": True},
        }})
        await response(1)
        await send({"method": "initialized"})
        await send({"id": 2, "method": "account/rateLimits/read",
                    "params": {"excludeResetCreditDetails": True}})
        return await response(2)
    finally:
        await _terminate(process)


async def get_codex_usage() -> dict:
    """Get the provider's timestamped plan percentages without requesting inference."""
    binary = find_cli("codex")
    if not binary:
        return _unavailable(f"Install Codex with {INSTALL['gpt']}.")
    try:
        async with asyncio.timeout(12):
            with tempfile.TemporaryDirectory(prefix="transcript-codex-usage-") as directory:
                root = Path(directory).resolve()
                cwd, home = root / "workspace", root / "codex"
                cwd.mkdir()
                home.mkdir(mode=0o700)
                env = _environment(root, "gpt")
                account_home = Path(env["CODEX_HOME"]).expanduser().resolve()
                env["CODEX_HOME"] = str(home)
                call = _Invocation(str(Path(binary).absolute()), cwd, env)
                code, version = await call.execute(["--version"])
                if code or version.decode(errors="replace").strip() != VERSIONS["gpt"]:
                    return _unavailable(f"Usage needs {VERSIONS['gpt']}. Install with {INSTALL['gpt']}.")
                await _prepare_codex(call, account_home)
                return _format_limits(await _query_server(call))
    except TimeoutError:
        return _unavailable("The ChatGPT usage check timed out.")
    except ModelError as error:
        return _unavailable(error.message)
    except (OSError, ValueError, ExceptionGroup):
        return _unavailable("The local Codex usage check could not complete.")
