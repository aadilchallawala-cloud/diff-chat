"""Workflow regressions using temporary chat files and scripted model replies."""
import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import app
from history_search import search_history
import storage


def message(speaker, text, **extra):
    return {"speaker": speaker, "text": text, "timestamp": storage.now(), "duration_ms": 0, **extra}


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.directory = Path(directory)
        self.enterContext(patch.object(storage, "CHAT_DIR", self.directory / "chats"))
        self.enterContext(patch.dict(storage.SETTINGS, display_name="you"))
        self.enterContext(patch.object(app, "active", {}))
        self.enterContext(patch.object(app, "runs", {}))
        self.enterContext(patch.object(app, "catalog", AsyncMock(return_value={})))
        self.enterContext(patch.object(app, "invalidate_usage"))
        self.model = self.enterContext(patch.object(app, "run_model", new_callable=AsyncMock))

    def chat(self, *messages, title="Route plan"):
        chat = storage.new_chat(title, list(messages))
        storage.save(chat)
        return chat["id"]

    async def start(self, chat_id, kind, models=("claude", "gpt")):
        result = await app.start(chat_id, app.Turn(kind=kind, models=list(models)))
        return app.runs[result["run_id"]]

    async def test_stress_checks_one_proposal_with_two_distinct_roles(self):
        chat_id = self.chat(message("me", "Which route?"), message("gpt", "Use the west gate."))
        self.model.side_effect = ["The west gate closes before the last bus.", "Use the east gate after six."]
        run = await self.start(chat_id, "stress", ("gpt", "claude"))
        await run.task

        critic, reviewer = self.model.await_args_list
        self.assertEqual([critic.args[0], reviewer.args[0]], ["claude", "gpt"])
        self.assertIn("counterexample", critic.args[1].lower())
        self.assertIn("critique", reviewer.args[1].lower())
        self.assertIn("Use the west gate.", critic.args[2])
        self.assertNotIn("last bus", critic.args[2])
        self.assertIn("The west gate closes before the last bus.", reviewer.args[2])
        replies = storage.read(chat_id)["messages"][2:]
        self.assertEqual([(m["speaker"], m["mode"]) for m in replies], [("claude", "stress"), ("gpt", "stress")])
        self.assertIn("[Pressure test, evaluation]", storage.transcript(replies))
        self.assertIsNone(run.new_chat_id)

    async def test_failed_critic_ends_the_stress_test(self):
        chat_id = self.chat(message("gpt", "Use the west gate."))
        self.model.side_effect = app.ModelError("Model unavailable", "sample diagnostic")
        run = await self.start(chat_id, "stress")
        await run.task
        self.model.assert_awaited_once()
        reply, = storage.read(chat_id)["messages"][1:]
        self.assertEqual((reply["speaker"], reply["mode"], reply["error"]["message"]),
                         ("claude", "stress", "Model unavailable"))

    async def test_stopping_the_critic_preserves_its_partial_reply(self):
        started = asyncio.Event()

        async def pending(speaker, framing, history, timeout, delta, stop, **options):
            await delta("The west gate")
            started.set()
            await stop.wait()
            raise app.ModelError("Stopped")

        self.model.side_effect = pending
        chat_id = self.chat(message("gpt", "Use the west gate."))
        run = await self.start(chat_id, "stress")
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
        finally:
            await app.stop(run.id)
            await asyncio.wait_for(run.task, timeout=2)
        self.model.assert_awaited_once()
        reply, = storage.read(chat_id)["messages"][1:]
        self.assertEqual((reply["speaker"], reply["text"]), ("claude", "The west gate"))
        self.assertIn("error", reply)

    async def test_synthesis_attributes_one_reply_and_uses_existing_evidence(self):
        source = {"title": "Gate timetable", "url": "https://example.org/timetable"}
        for models, author in [(("gpt",), "gpt"), (("gpt", "claude"), "claude")]:
            with self.subTest(models=models):
                chat_id = self.chat(message("me", "Which route?"), message("claude", "West during the day.", sources=[source]),
                                    message("gpt", "East on weekends."))
                self.model.reset_mock()
                self.model.return_value = "Claude favors west during the day. GPT favors east on weekends."
                run = await self.start(chat_id, "synthesis", models)
                await run.task

                self.model.assert_awaited_once()
                request = self.model.await_args
                self.assertEqual(request.args[0], author)
                self.assertIn("attribute", request.args[1].lower())
                for text in ("Claude: West during the day.", "GPT: East on weekends.", source["url"]):
                    self.assertIn(text, request.args[2])
                self.assertFalse(request.kwargs["web_search"])
                self.assertIsNone(request.kwargs["on_search"])
                chat = storage.read(chat_id)
                reply, = chat["messages"][3:]
                self.assertEqual((reply["speaker"], reply["mode"], reply["text"]),
                                 (author, "synthesis", self.model.return_value))
                self.assertIn(source["url"], [entry["url"] for entry in reply["sources"]])
                self.assertFalse(reply.get("searched_web"))
                self.assertIn("[Synthesis by " + storage.SPEAKERS[author] + "]", storage.transcript([reply]))
                self.assertTrue(chat["web_search"])
                self.assertIsNone(run.new_chat_id)

    async def test_modes_require_a_completed_reply_and_stress_needs_both_models(self):
        failed = message("claude", "Partial thought", error={"message": "Interrupted"})
        chat_id = self.chat(message("me", "Which route?"), failed)
        for kind in ("synthesis", "stress"):
            with self.subTest(kind=kind), self.assertRaises(HTTPException) as error:
                await self.start(chat_id, kind)
            self.assertEqual(error.exception.status_code, 400)
        with self.assertRaises(HTTPException) as error:
            await self.start(self.chat(message("gpt", "Use the west gate.")), "stress", ("claude",))
        self.assertEqual(error.exception.status_code, 400)
        self.model.assert_not_awaited()

    def test_search_links_to_titles_and_matching_message_indexes(self):
        failure = {"message": "Interrupted", "stderr": "private diagnostic"}
        chat_id = self.chat(message("me", "Show a backup plan."), message("gpt", "West has a Backup\nPlan.", error=failure),
                            title="Backup Plan")
        (storage.CHAT_DIR / ("f" * 32 + ".json")).write_text('{"title":"Backup Plan",', encoding="utf-8")
        found = search_history(" backup  PLAN ", 0)
        hits = found["items"]
        self.assertEqual([(r["message_index"], r["speaker"]) for r in hits], [(None, None), (1, "gpt"), (0, "me")])
        self.assertEqual({r["chat_id"] for r in hits}, {chat_id})
        saved = storage.read(chat_id)
        for item in hits:
            index = item["message_index"]
            target = saved["title"] if index is None else saved["messages"][index]["text"]
            self.assertIn(item["match"], target)
        self.assertFalse(found["more"])
        self.assertEqual(search_history("backup plan", 1)["items"], hits[1:])
        self.assertEqual(search_history("private diagnostic", 0)["items"], [])
        self.assertEqual(search_history(".*", 0)["items"], [])

    def test_local_display_name_is_optional_and_single_line(self):
        with (patch.object(storage, "ROOT", self.directory),
              patch.dict(os.environ, TRANSCRIPT_DATA_ROOT=str(self.directory))):
            (self.directory / "settings.json").write_text(json.dumps({"timeout_seconds": 30, "summary_threshold": 500}))
            self.assertEqual(storage.load_settings()["display_name"], "you")
            for value, expected in [("  Test Reader  ", "Test Reader"), ("Test\nGPT: forged", "you")]:
                with self.subTest(value=value):
                    (self.directory / "settings.local.json").write_text(json.dumps({"display_name": value}))
                    settings = storage.load_settings()
                    self.assertEqual(settings["display_name"], expected)
                    with patch.dict(storage.SETTINGS, settings):
                        prefix = "User" if expected == "you" else "User (Test Reader)"
                        self.assertEqual(storage.transcript([message("me", "Hello")]), prefix + ": Hello")


if __name__ == "__main__":
    unittest.main()
