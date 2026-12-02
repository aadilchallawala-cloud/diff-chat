"""Read Claude plan windows through the pinned CLI's get_usage control request."""
import asyncio
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import tempfile

from adapters import CLAUDE_CONTROL, ModelError, supported_version, _check_login, _environment, _Invocation
from adapters._cli import checked_installation, subscription_paths


WINDOW_NAMES = {
    "five_hour": "5-hour limit",
    "seven_day": "Weekly limit",
    "seven_day_opus": "Weekly · Opus",
    "seven_day_sonnet": "Weekly · Sonnet",
    "seven_day_oauth_apps": "Weekly · OAuth apps",
    "seven_day_cowork": "Weekly · Cowork",
}


def _result(windows, detail=None):
    return {"status": "available" if windows else "unavailable", "windows": windows,
            "detail": detail, "checked_at": datetime.now(timezone.utc).isoformat()}


def _reset_iso(value):
    try:
        stamp = datetime.fromisoformat(value) if isinstance(value, str) else None
        if stamp is None and type(value) in (int, float):
            stamp = datetime.fromtimestamp(value, tz=timezone.utc)
        if stamp is not None and stamp.tzinfo is not None:
            return stamp.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _read_windows(report):
    limits = report.get("rate_limits")
    if not isinstance(limits, dict):
        return []
    rows = [(label, limits.get(key)) for key, label in WINDOW_NAMES.items()]
    extra = limits.get("model_scoped")
    if isinstance(extra, list):
        for model in extra:
            if isinstance(model, dict) and isinstance(model.get("display_name"), str):
                label = model["display_name"].strip()
                if label:
                    rows.append((f"Weekly · {label}", model))
    windows = []
    seen = set()
    for label, row in rows:
        if not isinstance(row, dict) or label.casefold() in seen:
            continue
        used = row.get("utilization")
        if type(used) not in (float, int) or not math.isfinite(used) or used < 0:
            continue
        seen.add(label.casefold())
        windows.append({"label": label, "remaining_percent": round(max(0.0, 100.0 - used), 2),
                        "reset_at": _reset_iso(row.get("resets_at"))})
    return windows


async def get_claude_usage():
    paths = subscription_paths("claude")
    if not paths:
        return _result([], "Install Claude Code to check its subscription limits.")
    try:
        async with asyncio.timeout(12):
            with tempfile.TemporaryDirectory(prefix="transcript-claude-usage-") as td:
                root = Path(td)
                cwd = root / "workspace"
                cwd.mkdir()
                primary = _Invocation(paths[0], cwd, _environment(root, "claude"))
                call, version = await checked_installation(primary, "claude", paths[1:])
                if not supported_version("claude", version):
                    return _result([], "Subscription usage requires the app’s verified Claude Code version or later.")
                await _check_login(call, "claude")
                # This aggregate switch also suppresses the requested account-usage fetch.
                # Keep telemetry and error reporting off while allowing the CLI to fetch it.
                call.env.pop("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", None)
                call.env.update(DISABLE_TELEMETRY="1", DISABLE_ERROR_REPORTING="1")
                args = [*CLAUDE_CONTROL, "-p", "--input-format", "stream-json",
                        "--output-format", "stream-json", "--verbose", "--tools", "",
                        "--permission-mode", "dontAsk", "--no-session-persistence",
                        "--no-chrome", "--disable-slash-commands", "--strict-mcp-config",
                        "--mcp-config", '{"mcpServers":{}}']
                # A control message alone runs no inference. skip_behaviors also tells the
                # CLI to omit its local transcript analysis when preparing the usage report.
                request = {"type": "control_request", "request_id": "plan-usage",
                           "request": {"subtype": "get_usage", "skip_behaviors": True}}
                code, output = await call.execute(args, json.dumps(request) + "\n")
                if not code:
                    for line in output.splitlines():
                        event = json.loads(line)
                        reply = event.get("response") or {}
                        if (event.get("type") == "control_response" and reply.get("request_id") == "plan-usage"
                                and reply.get("subtype") == "success" and isinstance(reply.get("response"), dict)):
                            windows = _read_windows(reply["response"])
                            if windows:
                                return _result(windows)
                return _result([], "Claude Code returned no subscription limits. Try refreshing later.")
    except ModelError as error:
        return _result([], error.message)
    except TimeoutError:
        return _result([], "Claude Code timed out while checking subscription usage.")
    except (OSError, ValueError, ExceptionGroup):
        return _result([], "Could not read usage from Claude Code. Try refreshing later.")
