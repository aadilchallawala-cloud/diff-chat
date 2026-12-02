"""Subscription CLI adapters with optional provider-hosted web search."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import signal
import stat
import sys
import tempfile
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from runtime_paths import cli_candidates, cli_path, find_cli


class ModelError(Exception):
    def __init__(self, message: str, stderr: str = ""):
        super().__init__(message)
        self.message = message
        self.stderr = stderr


class SetupRequired(ModelError):
    """The operating system or installation requires a configuration change."""


class ResumeUnavailable(ModelError):
    """The CLI could not open its saved history before starting a model turn."""


def _uuid(value):
    try:
        return value if isinstance(value, str) and str(UUID(value)) == value else None
    except ValueError:
        return None


def _private_dir(path):
    if not path.parent.exists():
        _private_dir(path.parent)
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode)
            or (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
        raise ModelError("The CLI session directory must be a private directory owned by this user.")


def _session_exists(directory, model, session_id):
    # Only the generated native transcript can establish that the requested
    # conversation exists. Never let either CLI fall back to its latest session.
    if model == "claude":
        matches = (directory / "claude" / "projects").glob(f"*/{session_id}.jsonl")
    else:
        matches = (directory / "codex" / "sessions").glob(f"*/*/*/rollout-*-{session_id}.jsonl*")
    return any(path.is_file() and not path.is_symlink() for path in matches)


# These builds were checked against a loopback provider. Codex's tool registry is
# version-specific, so Codex must match exactly. Claude Code updates itself, so
# its verified build is a minimum.
VERSIONS = {"claude": "2.1.280 (Claude Code)", "gpt": "codex-cli 0.166.0"}
LEGACY_CLAUDE = "2.1.202 (Claude Code)"
CLAUDE_NPM_PACKAGE = "@anthropic-ai/claude-code@2.1.280"
INSTALL = {
    "claude": f"npm install -g {CLAUDE_NPM_PACKAGE}",
    "gpt": "npm install -g @openai/codex@0.166.0",
}
CLAUDE_NPM_REPAIR = ("npm install -g --allow-scripts=@anthropic-ai/claude-code "
                     f"--ignore-scripts=false --include=optional {CLAUDE_NPM_PACKAGE}")
LOGIN = {"claude": "claude auth login --claudeai", "gpt": "codex login"}
CODEX_DISABLE = (
    "shell_tool unified_exec view_image shell_snapshot code_mode code_mode_only "
    "code_mode_host plugins remote_plugin in_app_browser browser_use browser_use_external "
    "browser_use_full_cdp_access computer_use apps multi_agent multi_agent_v2 memories "
    "hooks tool_suggest sleep_tool goals chronicle workspace_dependencies skill_search "
    "skill_mcp_dependency_install plugin_discovery_prefetch image_generation "
    "request_permissions_tool"
).split()


def at_least(version: str, minimum: str) -> bool:
    """Compare plain x.y.z releases. Anything else, including prereleases, is unsupported."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        return False
    return tuple(map(int, version.split("."))) >= tuple(map(int, minimum.split(".")))


def supported_version(model: str, installed: str) -> bool:
    if model != "claude":
        return installed == VERSIONS[model]
    suffix = " (Claude Code)"
    return installed.endswith(suffix) and at_least(
        installed.removesuffix(suffix), VERSIONS[model].removesuffix(suffix))


def _environment(root: Path, model: str) -> dict[str, str]:
    # Never pass API keys, provider endpoints, injected tool hosts, or desktop
    # session identifiers. Leave credential management to the signed-in CLI.
    names = ("HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "LC_CTYPE",
             "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "USERPROFILE",
             "SYSTEMROOT", "WINDIR", "PATHEXT", "APPDATA", "LOCALAPPDATA")
    env = {key: os.environ[key] for key in names if key in os.environ}
    env["PATH"] = cli_path()
    env.update(TMPDIR=str(root), TMP=str(root), TEMP=str(root), NO_COLOR="1")
    if model == "claude":
        if "CLAUDE_CONFIG_DIR" in os.environ:
            env["CLAUDE_CONFIG_DIR"] = os.environ["CLAUDE_CONFIG_DIR"]
        env.update(CLAUDE_CODE_DISABLE_ATTACHMENTS="1", DISABLE_AUTOUPDATER="1",
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                   ENABLE_CLAUDEAI_MCP_SERVERS="false")
    else:
        env["CODEX_HOME"] = os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))
    return env


def _tail(data: bytes | bytearray) -> str:
    value = data[-8192:].decode("utf-8", "replace").strip()
    value = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", value)
    value = re.sub(r"(?i)(bearer\s+)\S+", r"\1[redacted]", value)
    return re.sub(r"\b(?:sk-|eyJ)[A-Za-z0-9_./-]{12,}", "[redacted]", value)


async def _terminate(process: asyncio.subprocess.Process) -> None:
    """Kill the subprocess group, including children that inherited its pipes."""
    if os.name == "posix":
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    elif process.returncode is None:
        killer = await asyncio.create_subprocess_exec(
            os.path.join(os.environ["SYSTEMROOT"], "System32", "taskkill.exe"),
            "/pid", str(process.pid), "/t", "/f",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await killer.wait()
        with suppress(ProcessLookupError):
            process.kill()
    # A failed streaming reader might have left a full pipe. Drain after killing.
    await process.communicate()


class _Invocation:
    def __init__(self, binary: str, cwd: Path, env: dict[str, str]):
        self.binary = binary
        self.cwd = cwd
        self.env = env
        self.stderr = bytearray()
        self.prefix: list[str] = []
        self.codex_store = "file"

    async def execute(self, args: list[str], prompt: str | None = None,
                      on_line: Callable[[bytes], Awaitable[None]] | None = None,
                      on_submit=None
                      ) -> tuple[int, bytes]:
        self.stderr.clear()
        spawn = asyncio.create_task(asyncio.create_subprocess_exec(
            *self.prefix, self.binary, *args, cwd=self.cwd, env=self.env,
            stdin=asyncio.subprocess.PIPE if prompt is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=os.name == "posix", limit=16 * 1024 * 1024,
            **({"umask": 0o077} if os.name == "posix" else {}),
        ))
        try:
            process = await asyncio.shield(spawn)
        except asyncio.CancelledError:
            # Stop may arrive during process creation, before the PID is returned.
            await _terminate(await spawn)
            raise

        async def feed():
            if prompt is not None:
                try:
                    process.stdin.write(prompt.encode("utf-8"))
                    await process.stdin.drain()
                    if on_submit:
                        on_submit()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    process.stdin.close()

        async def stdout():
            if on_line is None:
                return await process.stdout.read()
            async for line in process.stdout:
                if line.strip():
                    await on_line(line)
            return b""

        async def stderr():
            while chunk := await process.stderr.read(16384):
                self.stderr.extend(chunk)
                del self.stderr[:-8192]

        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(feed())
                out = group.create_task(stdout())
                group.create_task(stderr())
            return await process.wait(), out.result()
        except BaseException:
            await _terminate(process)
            raise


def subscription_paths(model):
    if model == "claude":
        return list(cli_candidates("claude"))
    binary = find_cli("codex")
    return [binary] if binary else []


async def _reported_version(call, timeout=None):
    try:
        async with asyncio.timeout(timeout):
            code, raw = await call.execute(["--version"])
    except (OSError, TimeoutError):
        return ""
    version = raw.decode(errors="replace").strip()
    return version if not code and version.isprintable() and len(version) <= 120 else ""


def incomplete_claude_install(call):
    return b"claude native binary not installed" in call.stderr.lower()


async def checked_installation(primary, model, alternatives, *, allow_legacy=False):
    """Use a supported install even when an older one shadows it on PATH."""
    version = await _reported_version(primary, 3 if alternatives else None)
    fallback = primary, version
    if supported_version(model, version):
        return fallback
    for path in alternatives:
        other = _Invocation(path, primary.cwd, primary.env)
        reported = await _reported_version(other, 3)
        if supported_version(model, reported):
            return other, reported
        if allow_legacy and reported == LEGACY_CLAUDE and fallback[1] != LEGACY_CLAUDE:
            fallback = other, reported
        elif not allow_legacy and incomplete_claude_install(other) and not incomplete_claude_install(fallback[0]):
            fallback = other, reported
    return fallback


CLAUDE_CONTROL = [
    "--safe-mode", "--setting-sources", "", "--settings", json.dumps({
        "disableAllHooks": True, "forceLoginMethod": "claudeai",
        "permissions": {"deny": ["Read", "Write", "Edit", "Bash", "Grep", "Glob"]},
    }),
]


async def _check_login(call: _Invocation, model: str):
    auth_args = ([*CLAUDE_CONTROL, "auth", "status", "--json"] if model == "claude" else
                 ["-c", f'cli_auth_credentials_store="{call.codex_store}"', "login", "status"])
    code, raw = await call.execute(auth_args)
    if model == "claude":
        try:
            status = json.loads(raw)
        except ValueError:
            status = {}
        ok = (isinstance(status, dict) and status.get("loggedIn") is True
              and status.get("authMethod") == "claude.ai"
              and status.get("apiProvider") == "firstParty")
    else:
        ok = b"Logged in using ChatGPT" in (raw + call.stderr).splitlines()
    if code or not ok:
        raise ModelError(f"Sign in with your subscription. Run {LOGIN[model]} in Terminal.",
                         _tail(call.stderr))


class Reply:
    def __init__(self, model: str, on_delta: Callable[[str], Awaitable[None]],
                 expected: str | None = None, on_search=None):
        self.model = model
        self.on_delta = on_delta
        self.expected = expected
        self.reported = ""
        self.text = ""
        self.error = ""
        self.finished = False
        self.on_search = on_search
        self.sources = {}
        self.searched = False
        self.search_ids = set()
        self.session_id = None
        self.session_started = False
        self.saw_event = False
        self.missing_id = None

    def rejected_resume(self, session_id, stderr):
        if self.model == "claude":
            return self.missing_id == session_id and not self.session_started
        # Pinned Codex emits these local thread-store errors before thread.started.
        # Provider/network errors and unreadable-but-present files cannot trigger a retry.
        return (not self.saw_event and stderr.startswith("Error: thread/resume: thread/resume failed:")
                and (f"no rollout found for thread id {session_id} " in stderr
                     or ("failed to read session metadata " in stderr
                         and stderr.endswith(f"{session_id}.jsonl is empty (code -32603)"))))

    def search_activity(self, citations=()):
        if not self.on_search:
            return
        count = len(self.sources)
        for citation in citations:
            if not isinstance(citation, dict):
                continue
            url = citation.get("url")
            if (not isinstance(url, str) or len(url) > 8192 or
                    any(char.isspace() or ord(char) < 32 or char == "\\" for char in url)):
                continue
            try:
                parts = urlsplit(url)
                if parts.scheme not in ("https", "http") or not parts.hostname or parts.username is not None:
                    continue
            except ValueError:
                continue
            title = citation.get("title")
            self.sources[url] = {"url": url, "title": title[:500] if isinstance(title, str) and title else parts.hostname}
        if not self.searched or len(self.sources) != count:
            self.searched = True
            self.on_search(list(self.sources.values()))

    def _matches_selection(self) -> bool:
        # A fixed release may be returned with its YYYYMMDD snapshot suffix.
        return self.expected is None or re.fullmatch(
            re.escape(self.expected) + r"(?:-\d{8})?", self.reported
        ) is not None

    async def accept(self, line: bytes):
        try:
            event = json.loads(line)
        except ValueError:
            self.error = "The CLI returned an unreadable response."
            return
        if not isinstance(event, dict):
            self.error = "The CLI returned an unexpected response."
            return
        kind = event.get("type")
        self.saw_event = True
        await self.accept_event(kind, event)

async def run_cli(adapter, framing: str, transcript: str, timeout: int,
                    on_delta: Callable[[str], Awaitable[None]], stop: asyncio.Event, *,
                    model_id: str | None = None, effort: str | None = None,
                    web_search: bool = False, on_search=None, session_dir: Path | None = None,
                    session_id: str | None = None, on_session: Callable[[str], None] | None = None,
                    on_input: Callable[[int], None] | None = None, images=None) -> str:
    model = adapter.id
    if stop.is_set():
        raise ModelError("Stopped.")
    if session_id is not None and (not _uuid(session_id) or session_dir is None):
        raise ModelError("Invalid CLI session reference.")
    if session_dir is not None:
        session_dir = Path(session_dir)
        if not session_dir.is_absolute():
            raise ModelError("The CLI session directory must have an absolute path.")
        try:
            if session_id and not _session_exists(session_dir, model, session_id):
                raise ResumeUnavailable("This CLI's saved session is no longer available.")
            _private_dir(session_dir)
            if session_id is None and any(session_dir.iterdir()):
                raise ModelError("Start a new CLI session in an empty private directory.")
        except OSError as error:
            raise ModelError("Could not access this app's private CLI session directory.") from error
    name = adapter.cli_name
    paths = subscription_paths(model)
    if not paths:
        raise ModelError(f"{name} is missing from PATH. Install with {INSTALL[model]}.")

    with tempfile.TemporaryDirectory(prefix="transcript-") as temporary:
        root = Path(temporary).resolve()
        cwd = root / "workspace"
        cwd.mkdir()
        call = _Invocation(paths[0], cwd, _environment(root, model))
        confirmed_id = None
        credential_links = []

        async def invoke():
            nonlocal call, confirmed_id
            call, installed = await checked_installation(call, model, paths[1:], allow_legacy=model == "claude")
            legacy = model == "claude" and installed == LEGACY_CLAUDE
            if not (supported_version(model, installed) or legacy):
                needed = VERSIONS[model] + (" or later" if model == "claude" else "")
                raise ModelError(f"This app needs {needed}. "
                                 f"Install with {INSTALL[model]}.", _tail(call.stderr))
            args, prompt, native, target_id = await adapter.command(
                call, root, framing, transcript, model_id, effort, web_search, images,
                session_dir, session_id, legacy, credential_links)
            reply = adapter.reply(model, on_delta, adapter.expected_model(model_id),
                                  on_search if web_search else None)
            sent = counted = False

            def count_input():
                nonlocal counted
                if sent and not counted and on_input:
                    counted = True
                    on_input(len(framing) + len(transcript))

            def submitted():
                nonlocal sent
                sent = True
                if not session_id or reply.session_started:
                    count_input()

            async def accept(line):
                await reply.accept(line)
                if reply.session_started:
                    count_input()

            try:
                code, _ = await call.execute(args, prompt, accept, on_submit=submitted)
            except BaseException:
                count_input()
                raise
            details = _tail(call.stderr)
            if code and session_id and reply.rejected_resume(session_id, details):
                raise ResumeUnavailable("This CLI's saved session is no longer available.", details)
            count_input()
            if code or not reply.finished or not isinstance(reply.text, str) or not reply.text.strip():
                error = _tail(str(reply.error).encode()) or f"{name} exited with status {code}."
                if re.search(r"not logged in|not authenticated|login expired|unauthorized|\b401\b",
                             f"{details}\n{error}", flags=re.I):
                    error = f"Sign in again with {LOGIN[model]}."
                if not code and not reply.error:
                    error = f"{name} finished without a complete reply."
                raise ModelError(error, details)
            if native:
                if not reply.session_id or (target_id and reply.session_id != target_id):
                    raise ModelError("The CLI did not confirm the requested conversation.")
                if _session_exists(session_dir, model, reply.session_id):
                    confirmed_id = reply.session_id
            return reply.text

        result = asyncio.create_task(invoke())
        stopped = asyncio.create_task(stop.wait())
        try:
            done, _ = await asyncio.wait((result, stopped), timeout=timeout,
                                         return_when=asyncio.FIRST_COMPLETED)
            if stopped in done:
                raise ModelError("Stopped.", _tail(call.stderr))
            if result not in done:
                raise ModelError(f"Timed out after {timeout}s.", _tail(call.stderr))
            answer = result.result()
            if confirmed_id and on_session:
                on_session(confirmed_id)
            return answer
        except (OSError, ExceptionGroup) as error:
            raise ModelError(f"{name} could not complete the request: {error}",
                             _tail(call.stderr)) from error
        finally:
            for task in (result, stopped):
                if not task.done():
                    task.cancel()
            await asyncio.gather(result, stopped, return_exceptions=True)
            for link in credential_links:
                if link.is_symlink():
                    link.unlink(missing_ok=True)
