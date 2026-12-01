"""Context lifecycle tests with scripted CLI sessions and an isolated chat directory."""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import app
from adapters import ModelError, ResumeUnavailable
from context_engine import COMPACT_INSTRUCTIONS
import private_store
import storage


class ContextTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(storage, "CHAT_DIR", Path(directory) / "chats"))
        self.enterContext(patch.dict(storage.SETTINGS, rolling_threshold=40_000, display_name="You"))
        self.enterContext(patch.object(app, "active", {}))
        self.enterContext(patch.object(app, "runs", {}))
        self.enterContext(patch.object(app, "invalidate_usage"))
        catalog = {}
        for name in ("claude", "gpt"):
            catalog[name] = {
                "default_model": name + "-large",
                "models": [{"id": name + "-" + size, "label": size, "efforts": ["low", "high"],
                            "default_effort": "high"} for size in ("large", "mini")]}
        self.enterContext(patch.object(app, "catalog", AsyncMock(return_value=catalog)))
        self.model = self.enterContext(patch.object(app, "run_model", AsyncMock(side_effect=self.respond)))
        self.submitted = []
        self.missing = None
        self.fail = None
        self.hold = None
        self.summary = "The gate closes at six."
        chat = storage.new_chat()
        storage.save(chat)
        self.chat_id = chat["id"]

    async def respond(self, speaker, framing, text, timeout, delta, stop, **options):
        if self.missing == speaker and options.get("session_id"):
            self.missing = None
            raise ResumeUnavailable("Session expired")
        size = len(framing) + len(text)
        options["on_input"](size)
        self.submitted.append(size)
        if framing == COMPACT_INSTRUCTIONS:
            return self.summary
        if self.hold and speaker == "claude":
            self.hold.set()
            await stop.wait()
            raise ModelError("Stopped")
        if self.fail == speaker:
            await delta("Partial response")
            raise ModelError("Fixture failure")
        if "session_dir" in options:
            # GPT often finishes first even though the saved display order starts with Claude.
            if speaker == "claude":
                await asyncio.sleep(.005)
            options["on_session"](options["session_id"] or str(uuid4()))
        return f"{speaker} response {len(self.submitted)}"

    async def start(self, text="", kind="send", models=("claude", "gpt"), **options):
        turn = app.Turn(kind=kind, models=list(models), text=text, **options)
        result = await app.start(self.chat_id, turn)
        return app.runs[result["run_id"]]

    async def complete(self, text="", **options):
        run = await self.start(text, **options)
        await run.task
        return run

    def saved(self):
        return storage.read(self.chat_id)

    def set_note(self, value):
        key = "memory-" + self.chat_id
        current = private_store.read(key, "")
        private_store.update(key, value, "", private_store.snapshot(current)["revision"])

    async def test_parallel_cursors_and_sequential_visibility(self):
        await self.complete("First question")
        first = self.saved()
        await self.complete("Second question")
        later = self.model.await_args_list[-2:]
        for call, own, peer in [(later[0], 1, 2), (later[1], 2, 1)]:
            speaker, _, text, *_ = call.args
            self.assertEqual(call.kwargs["session_id"], first["sessions"][speaker]["id"])
            self.assertIn(first["messages"][peer]["text"], text)
            self.assertNotIn(first["messages"][own]["text"], text)
            self.assertIn("Second question", text)
            self.assertNotIn("First question", text)
        await self.complete(kind="respond")
        saved = self.saved()
        self.assertIn(saved["messages"][-2]["text"], self.model.await_args.args[2])
        self.assertEqual(saved["stats"]["turns"], 3)
        self.assertEqual(saved["stats"]["chars_sent"], sum(self.submitted))
        self.assertNotIn("sessions", storage.view(saved))

    async def test_missing_dirty_and_stopped_sessions_rebuild(self):
        await self.complete("Initial public context")
        self.missing = "gpt"
        await self.complete("@gpt recover")
        rejected, rebuilt = self.model.await_args_list[-2:]
        self.assertIsNotNone(rejected.kwargs["session_id"])
        self.assertIsNone(rebuilt.kwargs["session_id"])
        self.assertIn("Initial public context", rebuilt.args[2])
        self.fail = "gpt"
        await self.complete("@gpt fail")
        self.assertNotIn("gpt", self.saved()["sessions"])
        self.fail = None
        await self.complete("@gpt try again")
        self.assertIn("Partial response", self.model.await_args.args[2])
        self.hold = asyncio.Event()
        run = await self.start("@claude wait")
        try:
            await asyncio.wait_for(self.hold.wait(), 2)
        finally:
            await app.stop(run.id)
            await asyncio.wait_for(run.task, 2)
        self.assertNotIn("claude", self.saved()["sessions"])

    async def test_notes_and_model_changes_reseed(self):
        self.set_note("Keep units in meters.")
        await self.complete("Estimate the distance.", models=("gpt",))
        self.assertIn("Keep units in meters.", self.model.await_args.args[2])
        await self.complete("Continue.", models=("gpt",))
        self.assertIsNotNone(self.model.await_args.kwargs["session_id"])
        self.assertNotIn("Keep units in meters.", self.model.await_args.args[2])
        self.set_note("")
        await self.complete("Use the latest notes.", models=("gpt",))
        self.assertIsNone(self.model.await_args.kwargs["session_id"])
        self.assertNotIn("Keep units in meters.", self.model.await_args.args[2])
        await self.complete("Change model.", models=("gpt",),
                            preferences={"gpt": {"model": "gpt-mini", "effort": "low"}})
        self.assertIsNone(self.model.await_args.kwargs["session_id"])
        self.assertEqual(self.model.await_args.kwargs["model_id"], "gpt-mini")

    async def test_rolling_summary_and_manual_fork_use_configured_utility(self):
        self.set_note("Use our private project terminology.")
        default = {"provider": "auto"}
        private_store.update("summary-model", {"provider": "gpt", "model": "gpt-mini", "effort": "low"},
                             default, private_store.snapshot(default)["revision"])
        await self.complete("question 0")
        for number in range(1, 7):
            await self.complete(f"@claude question {number}")
        self.assertEqual(set(self.saved()["sessions"]), {"claude", "gpt"})
        with patch.dict(storage.SETTINGS, rolling_threshold=20):
            await self.complete("@claude question 7")
        utility, ordinary = self.model.await_args_list[-2:]
        self.assertEqual(utility.args[:2], ("gpt", COMPACT_INSTRUCTIONS))
        self.assertEqual((utility.kwargs["model_id"], utility.kwargs["effort"]), ("gpt-mini", "low"))
        self.assertFalse(utility.kwargs["web_search"])
        self.assertNotIn("session_dir", utility.kwargs)
        self.assertNotIn("private project terminology", utility.args[2])
        self.assertIn("question 0", utility.args[2])
        self.assertNotIn("question 1", utility.args[2])
        self.assertIsNone(ordinary.kwargs["session_id"])
        self.assertIn(self.summary, ordinary.args[2])
        self.assertNotIn("question 0", ordinary.args[2])
        for number in range(1, 8):
            self.assertIn(f"question {number}", ordinary.args[2])
        saved = self.saved()
        self.assertEqual(saved["context_summary"]["through_index"], 3)
        self.assertEqual(saved["context_summary"]["model"], "gpt-mini")
        self.assertNotIn("gpt", saved["sessions"])
        await self.complete("@gpt rejoin")
        self.assertIsNone(self.model.await_args.kwargs["session_id"])
        self.assertIn(self.summary, self.model.await_args.args[2])
        fork = await self.complete(kind="summary")
        call = self.model.await_args
        self.assertEqual((call.args[0], call.kwargs["model_id"]), ("gpt", "gpt-mini"))
        self.assertNotIn("private project terminology", call.args[2])
        target = storage.read(fork.new_chat_id)
        self.assertEqual(target["preferences"], saved["preferences"])
        self.assertEqual(target["messages"][0]["model"], "gpt-mini")

    async def test_rejected_summary_preserves_source_and_replies(self):
        for number in range(7):
            await self.complete(f"Question {number}")
        previous = self.saved()
        self.summary = "word " * 300
        with patch.dict(storage.SETTINGS, rolling_threshold=20):
            await self.complete("Both participants should still answer.")
        saved = self.saved()
        self.assertNotIn("context_summary", saved)
        self.assertTrue(saved["context_warning"])
        self.assertEqual(saved["messages"][:len(previous["messages"])], previous["messages"])
        self.assertEqual([entry["speaker"] for entry in saved["messages"][-2:]], ["claude", "gpt"])
        self.assertEqual(saved["sessions"]["claude"]["id"], previous["sessions"]["claude"]["id"])
