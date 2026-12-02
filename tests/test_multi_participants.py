"""Exercise complete conversations with different rosters in an isolated library."""
import asyncio
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

import app
import app_preferences
from archive_schema import ArchiveChat
from context_engine import COMPACT_INSTRUCTIONS
from conversation_actions import ComparisonRef, MessageRef
import storage
import private_store


class ParticipantMatrixTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(storage, "CHAT_DIR", Path(self.enterContext(TemporaryDirectory())) / "chats"))
        self.enterContext(patch.dict(storage.SETTINGS, display_name="you"))
        self.enterContext(patch.object(app, "active", {}))
        self.enterContext(patch.object(app, "runs", {}))
        self.enterContext(patch.object(app, "invalidate_usage"))
        self.order = ("claude", "gpt", "gemini", "local")
        self.assertTrue(all(key in app.MODELS for key in self.order))
        self.options = {p: {"default_model": p + "-test", "models": [
            {"id": p + "-test", "label": p, "efforts": ["default"], "default_effort": "default"}]} for p in self.order}
        self.enterContext(patch.object(app, "catalog", AsyncMock(return_value=self.options)))
        self.model = self.enterContext(patch.object(app, "run_model", new_callable=AsyncMock))
        self.model.side_effect = self.answer
        self.decisions = {}
        self.chat_id = storage.new_chat()
        storage.save(self.chat_id)
        self.chat_id = self.chat_id["id"]

    async def answer(self, speaker, instruction, history, timeout, delta, stop, **options):
        if instruction.startswith("Compare all"):
            return '{"both":["All selected the library."],"differ":[]}'
        if "Control prefix:" in instruction:
            nonce = re.search(r"Control prefix: DISCUSSION (\w+)", instruction).group(1)
            candidate = re.search(r"Candidate ID: (\w+)", instruction)
            decision = self.decisions.get(speaker)
            if not decision:
                decision = ({"action": "accept", "proposal_id": candidate.group(1), "verified": True}
                            if candidate else {"action": "propose", "proposal": "Meet at the library.", "verified": True})
            return "DISCUSSION " + nonce + " " + json.dumps(decision) + "\nThe library has space."
        if instruction == COMPACT_INSTRUCTIONS:
            return "The group is deciding where to meet."
        # Yield control while parallel slots are all still visible.
        await asyncio.sleep(.002 * (len(self.order) - self.order.index(speaker)))
        text = f"{speaker} chooses the library."
        await delta(text)
        return text

    async def action(self, kind, models, **fields):
        response = await app.start(self.chat_id, app.Turn(kind=kind, models=models, **fields))
        run = app.runs[response["run_id"]]
        await asyncio.wait_for(run.task, 3)
        self.assertTrue(run.done)
        self.assertTrue(all(slot["status"] == "done" for slot in run.slots), run.slots)
        return run

    async def matrix(self, selected):
        chat = await self.action("send", selected[::-1], text="Where should we meet?")
        self.assertEqual([s["speaker"] for s in chat.slots], selected)
        for call in self.model.await_args_list:
            self.assertIn(app.VISUAL_INSTRUCTIONS, call.args[1])
        records = chat.chat["messages"]
        self.assertEqual([m["speaker"] for m in records], ["me", *selected])
        local_call = next(call for call in self.model.await_args_list if call.args[0] == "local")
        self.assertNotIn("session_dir", local_call.kwargs)
        self.assertFalse(local_call.kwargs["web_search"])
        self.assertFalse(records[-1]["web_search"])
        ref = MessageRef(message_index=len(selected), message_id=records[-1]["message_id"])
        if len(selected) > 1:
            self.model.reset_mock()
            self.assertEqual(await app.comparison(self.chat_id, ref), {"both":["All selected the library."], "differ":[]})
            await app.comparison(self.chat_id, MessageRef(message_index=1))
            self.model.assert_awaited_once()
            self.assertTrue(all(p + " chooses the library." in self.model.await_args.args[2] for p in selected))
            agree = await self.action("discuss", selected)
            self.assertEqual((agree.discussion["status"], agree.discussion["agreed_by"]), ("agreed", selected))
            self.assertEqual(agree.discussion["agreement"], "Meet at the library.")
            self.assertEqual([s["speaker"] for s in agree.slots], selected)
            challenger = selected[-1]
            challenge = await self.action("challenge", selected, message_index=1, challenger=challenger)
            self.assertEqual([s["speaker"] for s in challenge.slots], [challenger, selected[0]])
            # Default challenger wraps from the last selected author to the first.
            challenge = await self.action("challenge", selected, message_index=ref.message_index)
            self.assertEqual([s["speaker"] for s in challenge.slots], [selected[0], selected[-1]])
        else:
            for kind, more in [("discuss", {}), ("challenge", {"message_index": 1})]:
                with self.assertRaises(HTTPException) as caught:
                    await self.action(kind, selected, **more)
                self.assertEqual(caught.exception.status_code, 400)
            with self.assertRaises(HTTPException) as caught:
                await app.comparison(self.chat_id, ref)
            self.assertEqual(caught.exception.status_code, 409)
        combined = await self.action("synthesis", selected, combiner=selected[-1])
        self.assertEqual([s["speaker"] for s in combined.slots], [selected[-1]])
        self.assertEqual(combined.chat["messages"][-1]["mode"], "synthesis")
        self.assertNotIn("local", combined.chat["sessions"])
        saved = storage.read(self.chat_id)
        self.assertEqual(ArchiveChat.model_validate(saved).messages[-1].speaker, selected[-1])
        mentioned = await self.action("send", selected, text="@local your vote?")
        self.assertEqual([s["speaker"] for s in mentioned.slots], ["local"])

    async def test_four_participant_matrix(self):
        await self.matrix(list(self.order))

    async def test_claude_and_local_matrix(self):
        await self.matrix(["claude", "local"])

    async def test_local_only_matrix_when_other_catalogs_are_empty(self):
        self.options.update({p: {"default_model":"", "models":[]} for p in self.order if p != "local"})
        await self.matrix(["local"])
        self.assertTrue(all(call.args[0] == "local" for call in self.model.await_args_list))

    async def test_retrying_a_late_participant_invalidates_the_whole_round_comparison(self):
        await self.action("send", list(self.order), text="Where should we meet?")
        ref = MessageRef(message_index=1)
        await app.comparison(self.chat_id, ref)
        self.assertEqual(len(storage.read(self.chat_id)["comparisons"]), 1)
        await self.action("retry", ["local"], message_index=4)
        self.assertFalse(storage.read(self.chat_id)["comparisons"])
        await app.comparison(self.chat_id, MessageRef(message_index=4))
        self.assertIn("Compare all 4", self.model.await_args.args[1])
        reply = await self.action("send", list(self.order), text="@GEMINI What is your view?")
        self.assertEqual([slot["speaker"] for slot in reply.slots], ["gemini"])

    async def test_a_local_summarizer_can_compare_historical_cloud_replies(self):
        await self.action("send", ["claude", "gpt"], text="Where should we meet?")
        self.options["claude"] = self.options["gpt"] = {"default_model":"", "models":[]}
        await app.comparison(self.chat_id, ComparisonRef(message_index=1, models=["local"]))
        self.assertEqual(self.model.await_args.args[0], "local")
        self.assertIn("claude chooses the library", self.model.await_args.args[2])
        self.assertIn("gpt chooses the library", self.model.await_args.args[2])

    async def test_gemini_off_never_receives_another_request(self):
        roster = ["claude", "gpt"]
        # An earlier Gemini reply and a preferred Gemini utility model must
        # not re-enlist it after the user switches off its composer chip.
        await self.action("send", list(self.order), text="Where should we meet?")
        self.model.reset_mock()
        preference = {"provider":"gemini","model":"gemini-test","effort":"default"}
        private_store.update("summary-model", preference, {"provider":"auto"}, private_store.snapshot({"provider":"auto"})["revision"])
        for kind in ("send", "respond", "discuss", "synthesis", "summary"):
            run = await self.action(kind, roster, text="A follow-up with @gemini in the body.")
            self.assertNotIn("gemini", [slot["speaker"] for slot in run.slots])
        for kind, fields in [("send", {"text":"@Gemini Your view?"}), ("retry", {"message_index":3}),
                             ("challenge", {"message_index":1, "challenger":"gemini"}),
                             ("synthesis", {"combiner":"gemini"})]:
            with self.subTest(kind=kind), self.assertRaises(HTTPException):
                await self.action(kind, roster, **fields)
        await app.comparison(self.chat_id, ComparisonRef(message_index=1, models=roster))
        self.assertTrue(self.model.await_args_list)
        self.assertNotIn("gemini", [call.args[0] for call in self.model.await_args_list])

    async def test_two_votes_cannot_end_four_person_agreement(self):
        self.decisions["gemini"] = {"action": "open", "sticking_point": "The capacity is unknown."}
        await self.action("send", list(self.order), text="Where should we meet?")
        agree = await self.action("discuss", list(self.order))
        self.assertEqual(agree.discussion["status"], "limit")
        self.assertIsNone(agree.discussion["agreement"])
        self.assertEqual(len(agree.slots), 8)

    async def test_sessionless_seed_keeps_summary_and_six_completed_turns(self):
        chat = storage.read(self.chat_id)
        for index in range(12):
            chat["messages"].extend([{"speaker":"me", "turn_id":str(index), "text":f"Question [{index}]"},
                                     {"speaker":"local", "turn_id":str(index), "text":f"Answer [{index}]"}])
        chat["context_summary"] = {"through_index": 8, "text": "Earlier discussion summary"}
        storage.save(chat)
        await self.action("send", ["local"], text="@local latest question")
        payload = self.model.await_args.args[2]
        self.assertIn("Earlier discussion summary", payload)
        self.assertIn("@local latest question", payload)
        self.assertIn("Question [6]", payload)
        self.assertNotIn("Question [5]", payload)

    async def test_names_come_from_settings_and_are_validated(self):
        self.assertEqual(app_preferences.get()["display_name"], "you")
        await app_preferences.save({"display_name": "Taylor"})
        await self.action("send", ["local"], text="Help me plan.")
        self.assertIn("the user (Taylor)", self.model.await_args.args[1])
        self.assertIn("User (Taylor):", self.model.await_args.args[2])
        with self.assertRaises(HTTPException):
            await app_preferences.save({"display_name":"a\nfake author"})
        with self.assertRaises(ValidationError):
            app.Turn(kind="send", models=["unregistered"])
