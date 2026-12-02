"""Google Antigravity's personal-account headless CLI, with a diff-owned profile."""
import asyncio
from contextlib import asynccontextmanager, suppress
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

from runtime_paths import MODULE_ROOT, cli_path, data_root, find_cli
from ._base import Participant, transcript_text
from ._cli import ModelError, ResumeUnavailable, _Invocation, _private_dir, _tail, _uuid, at_least

MINIMUM_VERSION = "1.5.20"
INSTALL_URL = "https://antigravity.google/docs/getting-started?tab=cli"
DENY = ["read_file(*)", "write_file(*)", "command(*)", "read_url(*)",
        "execute_url(*)", "mcp(*)"]
POLICY = {"agentMode": "plan", "toolPermission": "strict", "enableTerminalSandbox": True,
          "allowNonWorkspaceAccess": False, "disableSlashCommands": True,
          "historySize": 0, "permissions": {"deny": DENY}}
EMPTY = {"default_model": "", "models": []}
PERSONAL_SIGN_IN = ("In Terminal, choose Google OAuth and sign in with your personal Google account. "
                    "If a previous sign-in appears, choose Other sign-in options first.")


def profile():
    home = data_root() / ".runtime" / "antigravity-profile"
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    _private_dir(home)
    shared = home / ".gemini" / "config"
    shared.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = shared / "config.json"
    # The CLI enables its built-in delegation plugin on a fresh profile. Disable it
    # before the first CLI process starts. Never modify a user's Google installation.
    if not config.exists():
        try:
            with config.open("x", encoding="utf-8") as f:
                json.dump({"plugins": {"swarm": {"enabled": False}}}, f)
        except FileExistsError:
            pass
    if sys.platform == "darwin":
        _link_keychains(home)
    return home


def _link_keychains(home):
    """macOS finds the login keychain, where agy keeps its sign-in, through HOME."""
    library = home / "Library"
    library.mkdir(mode=0o700, exist_ok=True)
    _private_dir(library)
    link = library / "Keychains"
    if not link.is_symlink() and not link.exists():
        with suppress(FileExistsError):
            link.symlink_to(Path.home() / "Library" / "Keychains")


def integrations_off(home):
    """An explicitly added hook, plugin or MCP server in diff's private profile blocks chat."""
    shared = home / ".gemini" / "config"
    cli = home / ".gemini" / "antigravity-cli"
    for path in (shared / "hooks.json", cli / "hooks.json", home / ".agents" / "hooks.json"):
        if path.exists():
            return False
    try:
        config = json.loads((shared / "config.json").read_text(encoding="utf-8"))
        if config.get("plugins", {}).get("swarm", {}).get("enabled") is not False:
            return False
        if any(not isinstance(value, dict) or value.get("enabled") is not False
               for value in config.get("plugins", {}).values()) or config.get("sidecars"):
            return False
        mcp = shared / "mcp_config.json"
        if mcp.exists():
            text = mcp.read_text(encoding="utf-8").strip()
            if text and json.loads(text).get("mcpServers"):
                return False
    except (AttributeError, ValueError, OSError):
        return False
    return True


def environment(home, temp):
    env = {key: os.environ[key] for key in ("USER", "LANG", "LC_ALL", "LOGNAME", "SYSTEMROOT",
           "WINDIR", "PATHEXT", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR") if key in os.environ}
    env.update(PATH=cli_path(), HOME=str(home), USERPROFILE=str(home),
               APPDATA=str(home / "Roaming"), LOCALAPPDATA=str(home / "Local"),
               XDG_CONFIG_HOME=str(home / ".config"), XDG_DATA_HOME=str(home / ".local/share"),
               TMPDIR=str(temp), TMP=str(temp), TEMP=str(temp), AGY_CLI_DISABLE_AUTO_UPDATE="true",
               NO_COLOR="1")
    return env


def login_argv():
    args = [sys.executable]
    if not getattr(sys, "frozen", False):
        args.append(str(MODULE_ROOT / "app.py"))
    args.append("--login-gemini")
    return tuple(args)


def login_command():
    args = login_argv()
    library = os.environ.get("TRANSCRIPT_DATA_ROOT")
    if os.name == "nt":
        def quote(arg):
            return "'" + arg.replace("'", "''") + "'"
        command = "& " + " ".join(map(quote, args))
        return "$env:TRANSCRIPT_DATA_ROOT=" + quote(str(data_root())) + "; " + command if library else command
    if library:
        args = ("env", "TRANSCRIPT_DATA_ROOT=" + str(data_root()), *args)
    return shlex.join(args)


def policy_args(*, builtin_command=False):
    # Only a fixed CLI-owned command may expand slash syntax. Chat inputs always
    # use the fully restricted policy, even when a message starts with a slash.
    policy = {**POLICY, "disableSlashCommands": False} if builtin_command else POLICY
    return ["--mode", "plan", "--sandbox", "--settings", json.dumps(policy)]


def login():
    """Interactive provider-owned OAuth, using exactly the profile read by detect/send."""
    binary = find_cli("agy")
    if not binary:
        print(f"Install Antigravity CLI first. {INSTALL_URL}", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="diff-google-login-") as directory:
        home = profile()
        if not integrations_off(home):
            print("Remove enabled hooks, plugins, MCP servers or sidecars from diff’s private Google CLI profile.", file=sys.stderr)
            return 1
        env = environment(home, directory)
        version = subprocess.run([binary, "--version"], cwd=directory, env=env, timeout=8,
                                 capture_output=True, text=True)
        if version.returncode or not at_least(version.stdout.strip(), MINIMUM_VERSION):
            print(f"diff needs Antigravity CLI {MINIMUM_VERSION} or later.", file=sys.stderr)
            return 1
        print(PERSONAL_SIGN_IN, flush=True)
        print("If you see “Select subscription”, press Esc to return to the login methods. "
              "After sign-in, return to diff and choose Check again.", flush=True)
        return subprocess.call([binary, *policy_args()],
                               env=env, cwd=directory)


@asynccontextmanager
async def isolated(binary):
    with tempfile.TemporaryDirectory(prefix="diff-google-") as directory:
        root = Path(directory).resolve()
        cwd = root / "workspace"
        cwd.mkdir(mode=0o700)
        home = profile()
        if not integrations_off(home):
            raise ModelError("Remove enabled hooks, plugins, MCP servers or sidecars from diff’s private Google CLI profile.")
        call = _Invocation(binary, cwd, environment(home, root))
        version, raw = await call.execute(["--version"])
        call.version = raw.decode(errors="replace").strip()
        if version or not at_least(call.version, MINIMUM_VERSION):
            raise ModelError(f"diff needs Antigravity CLI {MINIMUM_VERSION} or later.")
        yield call


def parse_models(output):
    """This release prints slug TAB display name; only offer Google Gemini models."""
    rows = []
    for line in output.decode(errors="replace").splitlines():
        slug, sep, name = line.partition("\t")
        if not sep or not re.fullmatch(r"gemini-[a-z0-9][a-z0-9.-]{0,115}", slug) or len(name) > 128:
            continue
        rows.append((slug, name.strip() or slug))
    # The account catalog lists separate slugs for effort variants. Send only
    # an advertised combination; the picker maps the level back to its exact slug.
    models = {}
    for slug, name in rows:
        family, _, ending = slug.rpartition("-")
        variant = ending in {"low", "medium", "high", "xhigh", "max"}
        identity, effort = (family, ending) if variant else (slug, "default")
        if identity not in models:
            models[identity] = {"id": identity, "label": re.sub(r"\s*\([^)]*\)$", "", name) if variant else name,
                                "default_effort": effort, "efforts": []}
        models[identity]["efforts"].append(effort)
    for model in models.values():
        if "medium" in model["efforts"]:
            model["default_effort"] = "medium"
    return {"default_model": next(iter(models), ""), "models": list(models.values())}


async def catalog(call):
    status, data = await call.execute(["models"])
    if status:
        if "sign in" in _tail(call.stderr).lower():
            raise LoginRequired(PERSONAL_SIGN_IN)
        raise ModelError("Antigravity could not fetch the Google account's model list.")
    options = parse_models(data)
    if not options["models"]:
        raise ModelError("Antigravity returned no supported Gemini model for this account.")
    return options


class LoginRequired(ModelError):
    pass


class Gemini(Participant):
    id, label, cli_name, order = "gemini", "Gemini", "agy", 30
    color, dark_color = "#4A6382", "#7F9BBE"
    character = "/static/characters/gemini.json"

    async def usage(self):
        from usage_gemini import get_gemini_usage
        return await get_gemini_usage()

    def setup_action(self, status):
        from connection_handoff import SetupAction
        if status == "login":
            return SetupAction("login", "Connect Gemini", login_argv())
        return None

    def capabilities(self):
        return {**super().capabilities(), "sessions": True, "reasoning_levels": True}

    def resume(self, session_id):
        if not _uuid(session_id):
            raise ResumeUnavailable("Invalid Google conversation ID.")
        return session_id

    async def detect(self):
        binary = find_cli(self.cli_name)
        if not binary:
            return {"status": "missing", "hint": "Install Google's Antigravity CLI.",
                    "install_url": INSTALL_URL, "command": None}
        details = {"path": binary, "command": None, "version": None}
        try:
            async with asyncio.timeout(12), isolated(binary) as call:
                details["version"] = call.version
                await catalog(call)
                return {**details, "status": "ready", "hint": "Google account connected"}
        except LoginRequired as error:
            return {**details, "status": "login", "hint": str(error), "command": login_command()}
        except (TimeoutError, OSError, ModelError) as error:
            return {**details, "status": "unavailable", "hint": str(error) or "Google CLI check timed out."}

    async def list_models(self):
        if not (binary := find_cli(self.cli_name)):
            return EMPTY
        try:
            async with asyncio.timeout(12), isolated(binary) as call:
                return await catalog(call)
        except (TimeoutError, OSError, ModelError):
            return EMPTY

    async def send(self, messages, model, reasoning, system, attachments, session_id, *, timeout=120,
                   session_dir=None, on_input=None, on_session=None, on_final=None, **runtime):
        from model_options import resolve_choice
        if attachments:
            raise ModelError("Antigravity’s headless input supports text only. Remove images or turn Gemini off.")
        if not (binary := find_cli(self.cli_name)):
            raise ModelError("Install Google Antigravity CLI to use Gemini.")
        marker = None
        if session_dir:
            folder = Path(session_dir)
            _private_dir(folder)
            marker = folder / "google-session"
        if session_id:
            self.resume(session_id)
            if not marker or not marker.is_file() or marker.is_symlink() or marker.read_text() != session_id:
                raise ResumeUnavailable("This Google conversation is no longer available.")
        text = transcript_text(messages)
        async with asyncio.timeout(timeout), isolated(binary) as call:
            options = await catalog(call)
            try:
                selected, effort = resolve_choice(options, model, reasoning)
            except ValueError as error:
                raise ModelError(str(error)) from error
            slug = selected["id"] + ("-" + effort if effort != "default" else "")
            args = [*policy_args(), "--disable-slash-commands",
                    "--input-format", "stream-json", "--output-format", "stream-json",
                    "--print-timeout", f"{max(1, int(timeout))}s", "--model", slug]
            if session_id:
                args.extend(["--conversation", session_id])
            prompt = json.dumps({"event": "user", "message": {"content": system + "\n\n" + text}}) + "\n"
            queue = asyncio.Queue()
            result = {}
            started = False
            async def receive(line):
                nonlocal started
                event = json.loads(line)
                if event.get("event") in {"init", "step_update"}:
                    started = True
                if event.get("event") == "step_update":
                    step = event.get("step_update", {})
                    if step.get("step_type") == "agent_response" and isinstance(step.get("text_delta"), str):
                        queue.put_nowait(step["text_delta"])
                elif event.get("event") == "result":
                    result.update(event["result"])
            async def execute():
                try:
                    return await call.execute(args, prompt, receive,
                                              on_submit=(lambda: on_input(len(system) + len(text))) if on_input else None)
                finally:
                    queue.put_nowait(None)
            task = asyncio.create_task(execute())
            emitted = False
            try:
                async with asyncio.timeout(timeout):
                    while (piece := await queue.get()) is not None:
                        if piece:
                            emitted = True
                            yield piece
                    code, _ = await task
                if code or result.get("status") != "SUCCESS" or not result.get("response"):
                    diagnosis = str(result.get("error", "")) + "\n" + _tail(call.stderr)
                    if (session_id and not started and re.search(
                            r"(?i)(?:conversation(?: id)?[^\n]{0,100}(?:not found|does not exist)|"
                            r"(?:unknown|no such) conversation)", diagnosis)):
                        raise ResumeUnavailable("This Google conversation is no longer available.")
                    raise ModelError("Antigravity could not finish the reply.", _tail(call.stderr))
                identity = _uuid(result.get("conversation_id"))
                if marker and (not identity or (session_id and identity != session_id)):
                    raise ModelError("Antigravity did not confirm the requested conversation.")
                if marker and on_session:
                    marker.write_text(identity, encoding="ascii")
                    on_session(identity)
                final = result["response"]
                if on_final:
                    on_final(final)
                if not emitted:
                    yield final
            finally:
                if not task.done():
                    task.cancel()
                with suppress(asyncio.CancelledError):
                    await task


ADAPTER = Gemini()
