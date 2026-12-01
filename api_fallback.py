"""Opt-in stateless provider transport, using credentials held in the operating system vault."""
import asyncio
import re
import sys
import time
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, SecretStr
from adapters import REGISTRY, ModelError, ResumeUnavailable, require_connection, run_model as cli_model
import app_preferences

router = APIRouter()
SERVICE = "diff.provider-api"
ENDPOINTS = {"claude": "https://api.anthropic.com/v1/messages", "gpt": "https://api.openai.com/v1/responses"}


def supports_fallback(provider):
    return provider in ENDPOINTS and REGISTRY[provider].capabilities().get("api_fallback", False)


def vault():
    # Select a real OS credential store explicitly. Third-party plaintext keyrings
    # and environment overrides are never eligible for storing a provider key.
    if sys.platform == "darwin":
        from keyring.backends.macOS import Keyring
    elif sys.platform == "win32":
        from keyring.backends.Windows import WinVaultKeyring as Keyring
    elif sys.platform.startswith("linux"):
        from keyring.backends.SecretService import Keyring
    else:
        raise RuntimeError("No supported system keychain")
    return Keyring()


def credential(provider):
    try:
        return vault().get_password(SERVICE, provider)
    except Exception:
        raise HTTPException(503, "The system keychain is unavailable or locked.")


def require_fallback(provider):
    if not supports_fallback(provider):
        raise HTTPException(400, "This participant has no API-key fallback.")


class KeyChange(BaseModel):
    key: SecretStr


@router.post("/api/settings/keys/{provider}")
async def save_key(provider: app_preferences.Provider, change: KeyChange):
    require_fallback(provider)
    secret = change.key.get_secret_value().strip()
    if len(secret) > 1024 or not re.fullmatch(r"[!-~]+", secret):
        raise HTTPException(400, "Enter a valid provider API key.")
    try:
        await asyncio.to_thread(lambda: vault().set_password(SERVICE, provider, secret))
    except Exception:
        raise HTTPException(503, "Could not save the key. Unlock the system keychain and try again.")
    return {"stored": True}


@router.post("/api/settings/keys/{provider}/remove")
async def remove_key(provider: app_preferences.Provider):
    require_fallback(provider)
    await app_preferences.save({provider: {"api_fallback": False}})
    try:
        if await asyncio.to_thread(credential, provider):
            await asyncio.to_thread(lambda: vault().delete_password(SERVICE, provider))
    except Exception:
        raise HTTPException(503, "Could not remove the credential from the system keychain.")
    return {"stored": False}


def request_body(provider, model, effort, instruction, text, images, web):
    if provider == "claude":
        content = [{"type": "image", "source": {"type": "base64", "media_type": item["type"], "data": item["data"]}} for item in images]
        content.append({"type": "text", "text": text})
        body = {"model": model, "system": instruction, "max_tokens": 8192,
                "messages": [{"role": "user", "content": content}]}
        if effort and effort != "default":
            body["output_config"] = {"effort": effort}
        if web:
            body["tools"] = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}]
    else:
        content = [{"type": "input_image", "image_url": "data:" + item["type"] + ";base64," + item["data"]} for item in images]
        content.append({"type": "input_text", "text": text})
        body = {"model": model, "instructions": instruction, "store": False,
                "input": [{"role": "user", "content": content}]}
        if effort and effort != "default":
            body["reasoning"] = {"effort": effort}
        if web:
            body["tools"] = [{"type": "web_search"}]
    return body


def response_text(provider, result):
    if provider == "gpt":
        if result.get("status") != "completed":
            raise ModelError("The OpenAI API returned an incomplete reply.")
        blocks = [b for item in result.get("output", []) if item.get("type") == "message" for b in item.get("content", [])]
    else:
        if result.get("stop_reason") in {"max_tokens", "pause_turn"}:
            raise ModelError("The Claude API returned an incomplete reply.")
        blocks = result.get("content", [])
    parts, sources = [], {}
    for block in blocks:
        if block.get("type") not in {"text", "output_text"}:
            continue
        parts.append(block.get("text", ""))
        for citation in block.get("citations", []) + block.get("annotations", []):
            url = citation.get("url", "")
            if isinstance(url, str) and urlsplit(url).scheme in {"http", "https"}:
                sources[url] = {"url": url, "title": citation.get("title") or url}
    text = "\n\n".join(parts).strip()
    if not text:
        raise ModelError("The fallback API returned an empty reply.")
    return text, list(sources.values())


async def run_model(provider, framing, transcript, timeout, on_delta, stop, **options):
    settings = app_preferences.get()[provider]
    if not supports_fallback(provider) or not settings["api_fallback"]:
        return await cli_model(provider, framing, transcript, timeout, on_delta, stop, **options)
    began = time.monotonic()
    emitted = False

    async def cli_delta(piece):
        nonlocal emitted
        emitted = True
        await on_delta(piece)

    try:
        return await cli_model(provider, framing, transcript, timeout, cli_delta, stop, **options)
    except ResumeUnavailable:
        raise
    except ModelError as error:
        # Never submit a second paid request on stop, after output, or for an
        # ambiguous network failure where the subscription turn may have run.
        eligible = re.search(r"missing from PATH|sign in|login|log in|logged in|keychain|credential|rate.limit|usage.limit|hit your limit|out of credits|quota|verified tool isolation", error.message, re.I)
        if stop.is_set() or emitted or not eligible:
            raise
        if options.get("session_id"):
            raise ResumeUnavailable("Rebuild the recent history before using the API fallback.") from error
    require_connection(provider)
    try:
        key = await asyncio.to_thread(credential, provider)
    except HTTPException as error:
        raise ModelError(error.detail) from error
    if not key:
        raise ModelError("Save the fallback API key in Settings → Models.")
    model = settings["api_model"] or options.get("model_id")
    if not model or model == "default":
        raise ModelError("Choose a fallback API model ID in Settings → Models.")
    body = request_body(provider, model, options.get("effort"), framing, transcript, options.get("images") or [], options.get("web_search", False))
    url = ENDPOINTS[provider]
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"} if provider == "claude" else {"Authorization": "Bearer " + key}
    remaining = timeout - (time.monotonic() - began)
    if remaining <= 0 or stop.is_set():
        raise ModelError("The turn stopped before the fallback request.")
    async with httpx.AsyncClient(timeout=remaining, trust_env=False) as client:
        require_connection(provider)
        if options.get("on_input"):
            options["on_input"](len(framing) + len(transcript))
        send = asyncio.create_task(client.post(url, json=body, headers=headers))
        cancel = asyncio.create_task(stop.wait())
        try:
            done, _ = await asyncio.wait((send, cancel), timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
            if cancel in done:
                raise ModelError("Stopped.")
            if send not in done:
                raise ModelError("The fallback API timed out.")
            response = send.result()
            if not response.is_success:
                raise ModelError(f"The fallback API returned HTTP {response.status_code}. Check the key, API model and billing in Settings.")
            text, sources = response_text(provider, response.json())
            if sources and options.get("on_search"):
                options["on_search"](sources)
            await on_delta(text)
            return text
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as error:
            raise ModelError("The fallback API could not return a reply.") from error
        finally:
            for task in (send, cancel):
                task.cancel()
            await asyncio.gather(send, cancel, return_exceptions=True)
