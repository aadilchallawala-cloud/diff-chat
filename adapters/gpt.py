"""Codex subscription, sanitized tool catalog, session storage and response protocol."""
import asyncio
import base64
import json
from pathlib import Path
import sys

from model_options import _list_local_codex, codex_choices, resolve_choice
from ._base import CliParticipant
from ._cli import (CODEX_DISABLE, ModelError, SetupRequired, Reply, _Invocation, _check_login, _private_dir,
                   _tail, _uuid)

async def _prepare_codex(call: _Invocation, account_home: Path):
    clean_home = Path(call.env["CODEX_HOME"])
    # 0.166.0 always reads CODEX_HOME/AGENTS*.md, even at project_doc_max_bytes=0.
    # Only expose the credential file and its native refresh lock. No token
    # enters Python. The pinned CLI refreshes via open+truncate under that lock.
    for name in ("auth.json", "auth.lock"):
        link = clean_home / name
        if link.is_symlink() and link.readlink() == account_home / name:
            continue
        try:
            link.symlink_to(account_home / name)
        except OSError as error:
            if getattr(error, "winerror", None) == 1314:
                raise SetupRequired("Enable Windows Developer Mode to let Codex securely link its credentials into "
                                 "a private session, then try again.") from error
            raise
    try:
        await _check_login(call, "gpt")
        return
    except ModelError as file_login:
        if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file():
            if (account_home / "auth.json").is_file():
                raise
            raise ModelError(
                "Sign in with codex login. If you use a keyring-only account, "
                "use codex -c 'cli_auth_credentials_store=\"file\"' login "
                "to authorize Codex's private on-disk credential store.",
                file_login.stderr,
            ) from file_login

        # Keychain IDs are derived from the canonical Codex home. Preserve that
        # ID and deny the CLI access to both global instruction paths at OS level.
        blocked = set()
        for name in ("AGENTS.md", "AGENTS.override.md"):
            path = account_home / name
            blocked.update([str(path), str(path.resolve())])
        rules = " ".join(f"(literal {json.dumps(path)})" for path in sorted(blocked))
        policy = f"(version 1)(allow default)(deny file-read* {rules})"
        call.prefix = ["/usr/bin/sandbox-exec", "-p", policy]
        call.env["CODEX_HOME"] = str(account_home)
        call.codex_store = "keyring"
        try:
            await _check_login(call, "gpt")
        except ModelError:
            raise file_login


async def _codex_command(call: _Invocation, root: Path, framing: str,
                         model_id: str | None = None, effort: str | None = None,
                         web_search: bool = False, *, session_dir: Path | None = None,
                         session_id: str | None = None) -> list[str]:
    code, raw = await call.execute(["debug", "models", "--bundled"])
    if code:
        raise ModelError("Codex could not read its bundled model catalog.", _tail(call.stderr))
    try:
        bundled = json.loads(raw)
        models = sorted((m for m in bundled["models"] if m["visibility"] == "list"),
                        key=lambda m: m["priority"])
        if not models:
            raise ValueError("empty bundled catalog")
    except (TypeError, ValueError, KeyError) as error:
        raise ModelError("Codex returned an incompatible model catalog.") from error
    try:
        choice, level = resolve_choice(codex_choices(bundled), model_id, effort)
    except ValueError as error:
        raise ModelError(str(error)) from error

    # New account models can arrive before a client update. Build their runtime
    # entry from the pinned client's schema, never from a newer client's tool
    # declarations. Prefer the same family's bundled entry when available.
    slug = choice["id"]
    if session_dir is not None:
        # Codex preserves <model_switch> developer messages when a native thread
        # changes models. Start a separate generation to keep old mode framing out.
        binding = session_dir / "model.json"
        if session_id:
            if not binding.is_file() or binding.read_text(encoding="utf-8") != json.dumps(slug):
                raise ModelError("Start a fresh CLI session after changing the GPT model.")
        else:
            binding.write_text(json.dumps(slug), encoding="utf-8")
            binding.chmod(0o600)
    family = slug.rsplit("-", 1)[-1]
    by_slug = {m["slug"]: m for m in models}
    template = by_slug.get(slug) or next((m for m in models if m["slug"].endswith("-" + family)), models[0])
    model = dict(template, slug=slug, display_name=choice["label"],
                 default_reasoning_level=choice["default_effort"],
                 supported_reasoning_levels=[{"effort": item, "description": item}
                                             for item in choice["efforts"]],
                 shell_type="disabled", tool_mode="direct", apply_patch_tool_type=None,
                 experimental_supported_tools=[], supports_search_tool=False, node_repl_disabled=True)
    if web_search or session_dir is not None:
        # Lite omits hosted tools and can persist old developer messages in a
        # resumed thread. Full Responses renders only the current instructions.
        model["use_responses_lite"] = False

    # Put all support files beside the empty working directory. Pin the model
    # to the sanitized entry so the client cannot select a default tool profile.
    catalog = root / "catalog.json"
    catalog.write_text(json.dumps({"models": [model]}), encoding="utf-8")
    instructions = root / "instructions.txt"
    instructions.write_text(framing, encoding="utf-8")
    settings = [
        'forced_login_method="chatgpt"', f'cli_auth_credentials_store="{call.codex_store}"',
        f"model_reasoning_effort={json.dumps(level)}",
        f"model_catalog_json={json.dumps(str(catalog))}",
        f"model_instructions_file={json.dumps(str(instructions))}",
        f"sqlite_home={json.dumps(str(session_dir or root))}", f"log_dir={json.dumps(str(root))}",
        'history.persistence="none"', "tools.update_plan.enabled=false",
        "tools.experimental_request_user_input.enabled=false", "agents.enabled=false",
        'web_search="live"' if web_search else 'web_search="disabled"', "skills.include_instructions=false",
        "skills.bundled.enabled=false", "mcp_servers={}", "project_doc_max_bytes=0",
        "analytics.enabled=false", "include_environment_context=false",
        "include_environment_context_time=false", "include_apps_instructions=false",
        "include_permissions_instructions=false", "include_collaboration_mode_instructions=false",
    ]
    args = ["--no-daemon", "-a", "never", "exec", "--strict-config", "--json",
            "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
            "--sandbox", "read-only", "-m", slug, "--enable", "skip_host_skill_discovery"]
    if session_dir is None:
        args.append("--ephemeral")
    for feature in CODEX_DISABLE:
        args.extend(["--disable", feature])
    for setting in settings:
        args.extend(["-c", setting])
    if session_id:
        args.extend(["resume", session_id])
    return [*args, "-"]


class GPTReply(Reply):
    async def accept_event(self, kind, event):
        if kind == "thread.started":
            self.session_id = _uuid(event.get("thread_id"))
            self.session_started = True
        elif kind in {"item.started", "item.completed"}:
            item = event.get("item") or {}
            if item.get("type") == "web_search":
                action = item.get("action") or {}
                self.search_activity([action] if isinstance(action, dict) and action.get("url") else [])
            if kind == "item.completed" and item.get("type") == "agent_message":
                self.text = item.get("text", "")
        elif kind == "turn.completed":
            self.finished = True
        elif kind == "turn.failed":
            self.error = (event.get("error") or {}).get("message", "Codex could not complete the reply.")
        elif kind == "error":
            # Transient connection notices can precede a successful Codex retry.
            self.error = event.get("message", "")


class GPT(CliParticipant):
    login_args = ("login",)
    id, label, cli_name, order = "gpt", "GPT", "codex", 20
    color, dark_color, fill, dark_fill = "#46674c", "#a5c4a8", "#658368", "#91b295"
    default_enabled = True
    search_tool = "web_search"
    character = "/static/characters/gpt.json"
    reply = GPTReply
    streaming = False

    async def list_models(self):
        return await asyncio.to_thread(_list_local_codex)

    async def usage(self):
        from usage_codex import get_codex_usage
        return await get_codex_usage()

    async def command(self, call, root, framing, transcript, model_id, effort, web_search, images,
                      session_dir, session_id, legacy, credential_links):
        native = session_dir is not None
        target_id = session_id
        account_home = Path(call.env["CODEX_HOME"]).expanduser().resolve()
        clean_home = root / "codex"
        clean_home.mkdir(mode=0o700)
        call.env["CODEX_HOME"] = str(clean_home)
        if native:
            private = session_dir / "codex"
            _private_dir(private)
            credential_links.extend(private / name for name in ("auth.json", "auth.lock"))
            call.env["CODEX_HOME"] = str(private)
        await _prepare_codex(call, account_home)
        if native and call.codex_store == "keyring":
            # The keyring identity and rollout location both depend on CODEX_HOME.
            # Keep the keyring-only compatibility route ephemeral.
            if session_id:
                raise ModelError("Codex needs its file-backed ChatGPT login to resume this private session.")
            native = False
        args = await _codex_command(call, root, framing, model_id, effort, web_search=web_search,
                                    session_dir=session_dir if native else None, session_id=session_id)
        prompt = transcript
        if images:
            # A generated private path avoids interpreting the original filename as a CLI argument.
            files = []
            for index, image in enumerate(images):
                suffix = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[image["type"]]
                path = root / f"image-{index}{suffix}"
                path.write_bytes(base64.b64decode(image["data"], validate=True))
                files.extend(["--image", str(path)])
            args[-1:-1] = files
            labels = [f"{i}. {img['name']} — {img.get('message_time', '')}" for i, img in enumerate(images, 1)]
            prompt += "\n\n[User images, in attachment order]\n" + "\n".join(labels)
        return args, prompt, native, target_id


ADAPTER = GPT()
