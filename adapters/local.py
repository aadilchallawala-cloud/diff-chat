"""Ollama over loopback HTTP. Only installed, on-device models may receive chat data."""
import asyncio
import json
import re

import httpx
from ._base import Participant, transcript_text
from ._cli import ModelError, _tail

OLLAMA = "http://127.0.0.1:11434"
SUGGESTION = "ollama pull gemma3:4b"
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}")


def client(timeout):
    return httpx.AsyncClient(base_url=OLLAMA, trust_env=False, follow_redirects=False, timeout=timeout)


def model_names(payload):
    rows = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError("Unexpected model catalog")
    names = []
    for row in rows:
        if not isinstance(row, dict) or row.get("remote_model") or row.get("remote_host"):
            continue
        name = row.get("name")
        if (not isinstance(name, str) or not MODEL_NAME.fullmatch(name) or
                name.endswith((":cloud", "-cloud")) or name in names):
            continue
        caps = row.get("capabilities")
        if caps and "completion" not in caps:
            continue
        names.append(name)
    return names


def server_error(reason, raw, prefix="Ollama could not run this model"):
    """A running server explained its refusal, so report that rather than an outage."""
    text = " ".join(_tail(reason.encode()).split())[:300] if isinstance(reason, str) else ""
    return ModelError(f"{prefix}: {text}" if text else prefix + ".", _tail(raw))


async def checked(response):
    if response.is_error:
        await response.aread()
        try:
            reason = response.json().get("error")
        except (ValueError, AttributeError):
            reason = None
        raise server_error(reason or f"HTTP {response.status_code}", response.content)


async def tags(connection):
    response = await connection.get("/api/tags")
    response.raise_for_status()
    return model_names(response.json())


class Local(Participant):
    id, label, order, kind = "local", "Local", 40, "http"
    color, dark_color = "#A9832F", "#CFA95A"
    character = "/static/characters/local.json"
    usage_note = "Runs on this computer · no plan limits"

    def setup_action(self, status):
        from connection_handoff import SetupAction
        from runtime_paths import find_cli
        if status in ("missing", "setup") and (binary := find_cli("ollama")):
            if status == "missing":
                return SetupAction("start", "Start Ollama", (binary, "serve"))
            return SetupAction("pull", "Download gemma3:4b", (binary, *SUGGESTION.split()[1:]))
        return None

    def capabilities(self):
        return {**super().capabilities(), "images": True}

    async def detect(self):
        try:
            async with client(2) as connection:
                names = await tags(connection)
                response = await connection.get("/api/version")
                version = response.json().get("version") if response.is_success else None
        except (httpx.HTTPError, ValueError, AttributeError):
            return {"status": "missing", "hint": "Install Ollama and start its local server.",
                    "command": "ollama serve", "install_url": "https://ollama.com/download",
                    "suggestion": SUGGESTION, "version": None}
        if not names:
            return {"status": "setup", "hint": "Ollama is running. Download a chat model.",
                    "command": SUGGESTION, "version": version}
        return {"status": "ready", "hint": self.usage_note, "command": None, "version": version}

    async def list_models(self):
        try:
            async with client(2) as connection:
                names = await tags(connection)
        except (httpx.HTTPError, ValueError):
            names = []
        return {"default_model": names[0] if names else "", "models": [
            {"id": name, "label": name, "efforts": ["default"], "default_effort": "default"}
            for name in names]}

    async def send(self, messages, model, reasoning, system, attachments, session_id, *,
                   timeout=120, on_input=None, **runtime):
        import app_preferences
        if session_id:
            self.resume(session_id)
        text = transcript_text(messages)
        try:
            async with asyncio.timeout(timeout), client(timeout) as connection:
                names = await tags(connection)
                chosen = model or (names[0] if names else "")
                if chosen not in names:
                    raise ModelError("Select an installed Ollama chat model in Model settings.")
                # Aliases can point to cloud models. Check the on-device manifest before sending conversation data.
                details = await connection.post("/api/show", json={"model": chosen})
                await checked(details)
                info = details.json()
                if not isinstance(info, dict) or info.get("remote_model") or info.get("remote_host"):
                    raise ModelError("Choose an on-device Ollama model. This model is hosted remotely.")
                caps = info.get("capabilities", ())
                if caps and "completion" not in caps:
                    raise ModelError("Choose a model that supports chat.")
                user = {"role": "user", "content": text}
                if attachments:
                    if "vision" not in caps:
                        raise ModelError("This Ollama model cannot accept images. Choose an installed vision model.")
                    user["images"] = [item["data"] for item in attachments]
                context = app_preferences.get().get(self.id, {}).get("context_length", 4096)
                body = {"model": chosen, "stream": True, "messages": [{"role": "system", "content": system}, user],
                        "options": {"num_ctx": context}}
                if "thinking" in caps:
                    # Ollama's GPT-OSS family selects a level rather than a boolean.
                    family = (info.get("details") or {}).get("family", "")
                    body["think"] = "low" if family == "gptoss" else False
                if on_input:
                    on_input(len(system) + len(text))
                async with connection.stream("POST", "/api/chat", json=body) as response:
                    await checked(response)
                    got_text = False
                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        event = json.loads(line)
                        if not isinstance(event, dict):
                            raise ModelError("Ollama could not complete this reply.")
                        if event.get("error"):
                            raise server_error(event["error"], line.encode(), "Ollama could not complete this reply")
                        piece = event.get("message", {}).get("content", "")
                        if isinstance(piece, str) and piece:
                            got_text = True
                            yield piece
                        if event.get("done"):
                            if not got_text:
                                raise ModelError("Ollama finished without a reply.")
                            return
                    raise ModelError("Ollama disconnected before completing its response.")
        except (httpx.TimeoutException, TimeoutError) as error:
            raise ModelError(f"Ollama timed out after {timeout}s.") from error
        except (ValueError, AttributeError, httpx.HTTPError) as error:
            raise ModelError("Could not read a reply from Ollama. Check that its local server is running.") from error


ADAPTER = Local()
