"""Participant contract and shared CLI lifecycle. All participant IO is asynchronous."""
import asyncio
from contextlib import suppress
from typing import AsyncIterator

from ._cli import ModelError, ResumeUnavailable, _uuid, run_cli


class Participant:
    kind = "cli"
    cli_name = None
    character = None
    usage_note = None
    default_enabled = False
    fill = dark_fill = None

    def capabilities(self):
        return dict(streaming=True, sessions=False, reasoning_levels=False, web_search=False,
                    attachments=True, images=False, api_fallback=False)

    def resume(self, session_id):
        raise ResumeUnavailable(f"{self.label} uses a fresh context for each turn.")

    async def usage(self):
        return None

    async def detect(self):
        raise NotImplementedError

    def setup_action(self, status):
        """Optional interactive action for the verified connection status."""
        return None

    def checked_setup_action(self, row):
        return self.setup_action(row["status"])

    async def list_models(self):
        raise NotImplementedError

    def send(self, messages, model, reasoning, system, attachments, session_id, **runtime) -> AsyncIterator[str]:
        raise NotImplementedError


def transcript_text(messages):
    """Existing chat framing already labels each speaker; also accept structured callers."""
    if isinstance(messages, str):
        return messages
    return "\n\n".join(f"[{m['role']}]\n{m['content']}" for m in messages)


class CliParticipant(Participant):
    streaming = True
    login_args = ()

    def setup_action(self, status, path=None):
        from connection_handoff import SetupAction
        from runtime_paths import find_cli
        if status == "login" and self.login_args and (binary := path or find_cli(self.cli_name)):
            return SetupAction("login", "Connect " + self.label, (binary, *self.login_args))
        return None

    def checked_setup_action(self, row):
        return self.setup_action(row["status"], row.get("path"))

    def capabilities(self):
        return dict(streaming=self.streaming, sessions=True, reasoning_levels=True, web_search=True,
                    attachments=True, images=True, api_fallback=True)

    def expected_model(self, model_id):
        return None

    def resume(self, session_id):
        if not _uuid(session_id):
            raise ResumeUnavailable("Invalid CLI session reference.")
        return session_id

    async def detect(self):
        from setup_status import check_subscription
        return await check_subscription(self.id)

    async def send(self, messages, model, reasoning, system, attachments, session_id, *,
                   timeout=120, stop=None, on_final=None, **runtime):
        delta = asyncio.Queue()
        if session_id:
            session_id = self.resume(session_id)
        async def execute():
            try:
                return await run_cli(self, system, transcript_text(messages), timeout, delta.put,
                                     stop or asyncio.Event(), model_id=model, effort=reasoning,
                                     images=attachments, session_id=session_id, **runtime)
            finally:
                delta.put_nowait(None)
        task = asyncio.create_task(execute())
        try:
            emitted = False
            while (part := await delta.get()) is not None:
                emitted = True
                yield part
            result = await task
            if on_final:
                on_final(result)
            if not emitted:
                yield result
        finally:
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError):
                await task
