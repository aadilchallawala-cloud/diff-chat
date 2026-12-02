"""Readiness checks using the same subscription logins the chat adapters require."""
import asyncio
from pathlib import Path
import subprocess
import tempfile
import time

from fastapi import APIRouter, HTTPException, Request
from connection_handoff import open_terminal
import private_store
from adapters import VERSIONS, supported_version, LOGIN, ModelError, _Invocation, _check_login, _environment, _prepare_codex
from adapters._cli import SetupRequired
from probe import find_cli

router = APIRouter()
INSTALL = {"claude": "npm install -g @anthropic-ai/claude-code@2.1.280",
           "gpt": "npm install -g @openai/codex@0.166.0"}
_lock = asyncio.Lock()
_last = 0.0
_snapshot = {}


@router.get("/api/setup/ping")
def ping(request: Request):
    status = {"application": "diff", "protocol": 2}
    if request.app.state.draining:
        status["closing"] = True
    return status


async def check_subscription(provider):
    path = find_cli("claude" if provider == "claude" else "codex")
    if not path:
        return {"status": "missing", "hint": "Install the CLI", "command": INSTALL[provider]}
    details = {"path": str(path), "version": None}
    try:
        async with asyncio.timeout(8):
            with tempfile.TemporaryDirectory(prefix="transcript-check-") as directory:
                root = Path(directory)
                cwd = root / "workspace"
                cwd.mkdir()
                env = _environment(root, provider)
                if provider == "gpt":
                    original = Path(env["CODEX_HOME"]).expanduser().resolve()
                    home = root / "codex"
                    home.mkdir(mode=0o700)
                    env["CODEX_HOME"] = str(home)
                call = _Invocation(path, cwd, env)
                code, output = await call.execute(["--version"])
                details["version"] = output.decode(errors="replace").strip()[:120]
                if code or not supported_version(provider, details["version"]):
                    return {**details, "status": "update", "hint": "Install the supported version", "command": INSTALL[provider]}
                if provider == "gpt":
                    await _prepare_codex(call, original)
                else:
                    await _check_login(call, provider)
                return {**details, "status": "ready", "hint": "Subscription connected", "command": None}
    except SetupRequired as error:
        return {**details, "status": "setup", "hint": str(error), "command": None}
    except ModelError:
        return {**details, "status": "login", "hint": "Sign in with your subscription", "command": LOGIN[provider]}
    except (TimeoutError, OSError, ExceptionGroup):
        return {**details, "status": "unavailable", "hint": "Couldn’t check the local CLI. Try checking again.", "command": None}


async def check(provider):
    from adapters import REGISTRY
    if private_store.is_disconnected(provider):
        return {"status": "disconnected", "hint": "Disconnected from diff.",
                "action": {"id": "reconnect", "label": "Reconnect"}}
    adapter = REGISTRY[provider]
    row = await adapter.detect()
    if action := adapter.setup_action(row["status"]):
        return dict(row, action={"id": action.id, "label": action.label})
    return row


@router.post("/api/setup/{provider}/actions/{action_id}")
async def launch_setup(provider: str, action_id: str):
    global _last, _snapshot
    from adapters import REGISTRY
    adapter = REGISTRY.get(provider)
    if adapter is None:
        raise HTTPException(404, "Unknown participant.")
    if action_id in {"disconnect", "reconnect"}:
        from plan_usage import invalidate_usage
        async with _lock:
            private_store.set_disconnected(provider, action_id == "disconnect")
            _last, _snapshot = 0.0, {}
            invalidate_usage({provider})
        return {"disconnected": action_id == "disconnect"}
    if private_store.is_disconnected(provider):
        raise HTTPException(409, "Reconnect this participant in diff first.")
    row = await adapter.detect()
    action = adapter.setup_action(row["status"])
    if not action or action.id != action_id or private_store.is_disconnected(provider):
        raise HTTPException(409, "Connection status changed. Choose Check again.")
    try:
        await asyncio.to_thread(open_terminal, action)
    except (OSError, subprocess.SubprocessError):
        raise HTTPException(503, "Couldn’t open a terminal. Use the setup command below.") from None
    return {"opened": True}


@router.get("/api/setup/disconnected")
def disconnected_participants():
    from adapters import REGISTRY
    return [p for p in REGISTRY if private_store.is_disconnected(p)]


@router.get("/api/setup")
async def status(refresh: bool = False):
    global _last, _snapshot
    requested = time.monotonic()
    async with _lock:
        cached_off = {p for p, item in _snapshot.items() if item["status"] == "disconnected"}
        if (not _snapshot or requested - _last >= 60 or (refresh and requested > _last)
                or cached_off != set(disconnected_participants())):
            from adapters import REGISTRY
            values = await asyncio.gather(*(check(name) for name in REGISTRY))
            _snapshot = dict(zip(REGISTRY, values))
            _last = time.monotonic()
        return _snapshot
