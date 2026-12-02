"""Registered participants and the transport used by diff's conversation engine."""
import asyncio
from contextlib import aclosing
from ._cli import (supported_version, CLAUDE_CONTROL, CODEX_DISABLE, INSTALL, LOGIN, VERSIONS, ModelError,
                   ResumeUnavailable, _Invocation, _check_login, _environment, _terminate)
from .gpt import _prepare_codex
from .registry import REGISTRY, participant_info, public_registry


def require_connection(provider):
    from private_store import is_disconnected
    if is_disconnected(provider):
        raise ModelError(f"{REGISTRY[provider].label} is disconnected from diff. Reconnect it in Connect models.")


async def run_model(model, framing, transcript, timeout, on_delta, stop, *,
                    model_id=None, effort=None, images=None, session_id=None, **runtime):
    adapter = REGISTRY.get(model)
    if adapter is None:
        raise ModelError("Unknown participant.")
    require_connection(model)
    if stop.is_set():
        raise ModelError("Stopped.")
    complete = []
    chunks = []
    stream = adapter.send(transcript, model_id, effort, framing, images or [], session_id,
                          timeout=timeout, stop=stop, on_final=complete.append, **runtime)
    async def consume():
        async with aclosing(stream):
            async for chunk in stream:
                chunks.append(chunk)
                await on_delta(chunk)
        return complete[-1] if complete else "".join(chunks)

    request = asyncio.create_task(consume())
    stopped = asyncio.create_task(stop.wait())
    try:
        done, _ = await asyncio.wait((request, stopped), timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        if stopped in done:
            raise ModelError("Stopped.")
        if request not in done:
            raise ModelError(f"Timed out after {timeout}s.")
        return request.result()
    finally:
        for task in (request, stopped):
            if not task.done():
                task.cancel()
        await asyncio.gather(request, stopped, return_exceptions=True)
