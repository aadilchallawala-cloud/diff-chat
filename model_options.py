"""Single-agent model and reasoning choices supported by the pinned CLI adapters."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from runtime_paths import cli_path, find_cli

CLAUDE_EFFORTS = ["low", "medium", "high", "xhigh", "max"]
CLAUDE_OPTIONS = {
    "default_model": "claude-opus-5-5",
    "models": [
        {"id": "claude-opus-5-5", "label": "Claude Opus 5.5", "efforts": CLAUDE_EFFORTS,
         "default_effort": "medium"},
        {"id": "claude-opus-4-8", "label": "Claude Opus 4.8", "efforts": CLAUDE_EFFORTS,
         "default_effort": "high"},
        {"id": "claude-sonnet-5", "label": "Claude Sonnet 5", "efforts": CLAUDE_EFFORTS,
         "default_effort": "high"},
        {"id": "claude-haiku-4-5-20251001", "label": "Claude Haiku 4.5", "efforts": ["default"],
         "default_effort": "default"},
        {"id": "default", "label": "Account default", "efforts": ["default"],
         "default_effort": "default"},
    ],
}
# Ultra and Persistent include automatic delegation. Their wire-level reasoning
# is a different, lower level when the Codex agent tools have been removed.
SINGLE_AGENT_LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def _codex_choices(catalog: dict) -> dict:
    options = {}
    entries = catalog.get("models", []) if isinstance(catalog, dict) else []
    if not isinstance(entries, list):
        return {"default_model": "", "models": []}
    for model in entries:
        # The upstream picker uses visibility for ChatGPT subscriptions;
        # supported_in_api is a separate filter for API-key-authenticated users.
        if not isinstance(model, dict) or model.get("visibility") != "list":
            continue
        slug = model.get("slug")
        if not isinstance(slug, str) or not re.fullmatch(r"gpt-[a-z0-9][a-z0-9.-]{0,63}", slug):
            continue
        # 0.166's embedded catalog predates the ChatGPT retirement of GPT-5.5.
        if slug == "gpt-5.5":
            continue
        levels = model.get("supported_reasoning_levels")
        if not isinstance(levels, list):
            continue
        advertised = [item.get("effort") for item in levels if isinstance(item, dict)]
        efforts = [level for level in SINGLE_AGENT_LEVELS if level in advertised]
        if not efforts:
            continue
        default = model.get("default_reasoning_level")
        # Derive the display name from the canonical slug; never expose user
        # instructions, identity fields, or other raw account catalog metadata.
        version, _, family = slug.removeprefix("gpt-").partition("-")
        label = f"GPT-{version}" + (f" {family.replace('-', ' ').title()}" if family else "")
        priority = model.get("priority")
        options[slug] = (priority if type(priority) is int else 9999,
                         {"id": slug, "label": label, "efforts": efforts,
                          "default_effort": default if default in efforts else efforts[0]})
    models = [pair[1] for pair in sorted(options.values(), key=lambda pair: (pair[0], pair[1]["id"]))]
    return {"default_model": models[0]["id"] if models else "", "models": models}


def _cached_choices() -> dict | None:
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()
    try:
        path = home / "models_cache.json"
        if path.stat().st_size > 16 * 1024 * 1024:
            return None
        choices = _codex_choices(json.loads(path.read_bytes()))
    except (OSError, ValueError, RecursionError):
        return None
    return choices if choices["models"] else None


def codex_choices(bundled: dict) -> dict:
    """Prefer the current account's CLI model list; the bundle also works offline."""
    return _cached_choices() or _codex_choices(bundled)


def resolve_choice(provider: dict, model_id: str | None, effort: str | None) -> tuple[dict, str]:
    requested = provider["default_model"] if model_id is None else model_id
    model = next((item for item in provider["models"] if item["id"] == requested), None)
    if not model:
        raise ValueError("That model is unavailable. Choose a current model in Model settings.")
    level = model["default_effort"] if effort is None else effort
    if level not in model["efforts"]:
        raise ValueError(f"Choose a supported reasoning level for {model['label']} in Model settings.")
    return model, level


def _list_local_codex() -> dict:
    empty = {"default_model": "", "models": []}
    binary = find_cli("codex")
    if not binary:
        return empty
    if choices := _cached_choices():
        return choices
    # --bundled prints the embedded model list locally without starting a turn.
    try:
        with tempfile.TemporaryDirectory(prefix="transcript-models-") as temporary:
            root = Path(temporary)
            cwd = root / "workspace"
            cwd.mkdir()
            home = root / "codex"
            home.mkdir()
            env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR") if key in os.environ}
            env['PATH'] = cli_path()
            env.update(HOME=str(root), CODEX_HOME=str(home), TMPDIR=str(root))
            result = subprocess.run([str(Path(binary).absolute()), "debug", "models", "--bundled"],
                                    cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=5, check=True)
        return _codex_choices(json.loads(result.stdout))
    except (OSError, ValueError, subprocess.SubprocessError):
        return empty


async def get_model_options() -> dict:
    from adapters import REGISTRY
    from private_store import is_disconnected
    async def options(adapter):
        if is_disconnected(adapter.id):
            return {"default_model": "", "models": [], "disconnected": True, "detail": "Disconnected from diff."}
        return await adapter.list_models()
    return dict(zip(REGISTRY, await asyncio.gather(*(options(a) for a in REGISTRY.values()))))
