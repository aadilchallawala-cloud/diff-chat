"""Round comparisons, edits and targeted actions on isolated chat libraries."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import app
import app_preferences
import attachments
import conversation_actions as actions
import private_store
import storage
from adapters import ModelError


class ConversationTests(IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(storage, "CHAT_DIR", Path(directory) / "chats"))
        self.enterContext(patch.object(app, "catalog", AsyncMock(return_value={})))
        self.enterContext(patch.object(app, "active", {}))
        self.enterContext(patch.object(app, "runs", {}))
        self.enterContext(patch.object(app, "invalidate_usage"))
        self.model = self.enterContext(patch.object(app, "run_model", new_callable=AsyncMock))
        self.chat = storage.new_chat("Hold shelves")
        for i, (speaker, text) in enumerate((("me", "How should pickups work?"), ("claude", "Self-service shelves."),
                                             ("gpt", "Offer staff pickup."), ("me", "What about privacy?"),
                                             ("gpt", "Use pickup codes."))):
            self.chat["messages"].append({"speaker": speaker, "text": text, "message_id": str(i),
                                          "turn_id": str(i >= 3), "request_kind": "send", "timestamp": storage.now()})
        storage.save(self.chat)
        self.cid = self.chat["id"]
        self.first = actions.MessageRef(message_index=1, message_id="1")

    async def run_action(self, kind, **kw):
        request = app.Turn(kind=kind, models=["claude", "gpt"], **kw)
        started = await app.start(self.cid, request)
        run = app.runs[started["run_id"]]
        await run.task
        return run

    async def test_comparison_shares_inflight_task_and_retains_other_edits(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def generate(*args, **kwargs):
            entered.set()
            await release.wait()
            kwargs["on_input"](599)
            return '{"both":["Both address pickups."],"differ":["Claude suggests shelves; GPT prefers staff."]}'
        self.model.side_effect = generate
        one = asyncio.create_task(app.comparison(self.cid, self.first))
        await entered.wait()
        two = asyncio.create_task(app.comparison(self.cid, self.first))
        updated = storage.read(self.cid)
        updated["title"] = "Library"
        storage.save(updated)
        release.set()
        a, b = await asyncio.gather(one, two)
        self.assertEqual(a, b)
        self.assertEqual(a, await app.comparison(self.cid, self.first))
        self.assertEqual(self.model.await_count, 1)
        saved = storage.read(self.cid)
        self.assertEqual(saved["stats"]["chars_sent"], 599)
        self.assertEqual(saved["title"], "Library")

    async def test_comparison_can_retry_after_configuration_and_format_errors(self):
        with patch.object(app.utility_models, "select_utility", return_value=None):
            with self.assertRaises(HTTPException) as missing:
                await app.comparison(self.cid, self.first)
        self.assertEqual(missing.exception.status_code, 503)
        self.assertFalse(app.comparison_tasks)
        self.model.side_effect = ["invalid JSON", '{"both":[],"differ":[]}']
        with self.assertRaises(HTTPException) as invalid:
            await app.comparison(self.cid, self.first)
        self.assertEqual(invalid.exception.status_code, 502)
        self.assertFalse(app.comparison_tasks)
        self.assertFalse(storage.read(self.cid).get("comparisons"))
        self.assertEqual(await app.comparison(self.cid, self.first), {"both": [], "differ": []})
        self.assertEqual(self.model.await_count, 2)

    async def test_retry_changes_only_one_reply_and_invalidates_that_comparison(self):
        self.model.return_value = '{"both":[],"differ":[]}'
        await app.comparison(self.cid, self.first)
        self.model.return_value = "Use a private pickup shelf."
        await self.run_action("retry", message_index=2, message_id="2")
        saved = storage.read(self.cid)
        new = saved["messages"]
        self.assertEqual(self.chat["messages"][:2] + self.chat["messages"][3:], new[:2] + new[3:])
        self.assertEqual(new[2]["turn_id"], "False")
        self.assertEqual(new[2]["text"], self.model.return_value)
        self.assertEqual(saved["comparisons"], {})
        call = self.model.await_args
        self.assertEqual(call.args[0], "gpt")
        self.assertIn("How should pickups work?", call.args[2])
        self.assertNotIn("Self-service shelves.", call.args[2])
        self.assertNotIn("privacy", call.args[2])

    async def test_failed_retry_keeps_answer_and_cache(self):
        self.model.return_value = '{"both":[],"differ":[]}'
        await app.comparison(self.cid, self.first)
        self.model.side_effect = ModelError("Disconnected")
        run = await self.run_action("retry", message_index=1)
        saved = storage.read(self.cid)
        self.assertEqual(saved["messages"], self.chat["messages"])
        self.assertEqual(len(saved["comparisons"]), 1)
        self.assertIn("original reply was kept", run.save_error)

    async def test_retry_keeps_a_carry_forward_summary_without_its_source_history(self):
        self.model.return_value = "The group chose private pickup codes."
        summary = await self.run_action("summary")
        continued = storage.read(summary.new_chat_id)
        message, = continued["messages"]
        self.assertEqual(message["request_kind"], "summary")
        self.model.reset_mock()

        # Earlier chat files can have the same opening reply without action metadata.
        legacy = storage.new_chat("Earlier summary", [{"speaker": message["speaker"], "text": message["text"]}])
        storage.save(legacy)
        for chat in (continued, legacy):
            with self.subTest(title=chat["title"]):
                saved = storage.read(chat["id"])
                with self.assertRaises(HTTPException) as denied:
                    await app.start(chat["id"], app.Turn(
                        kind="retry", models=[message["speaker"]], message_index=0,
                        message_id=saved["messages"][0].get("message_id"),
                    ))
                self.assertEqual(denied.exception.status_code, 400)
                self.assertEqual(storage.read(chat["id"]), saved)
                self.assertNotIn(chat["id"], app.active)
                self.model.assert_not_awaited()

    async def test_legacy_retry_uses_the_context_of_the_original_round(self):
        messages = [
            {"speaker": "me", "text": "How should pickups work?"},
            {"speaker": "claude", "text": "Use shelves."},
            {"speaker": "gpt", "text": "Use a counter."},
            {"speaker": "claude", "text": "The counter can be staffed."},
            {"speaker": "gpt", "text": "That also helps with privacy."},
        ]
        self.chat["messages"] = messages
        storage.save(self.chat)
        self.model.return_value = "Assign a staff member."

        # Continue was sequential. A retry sees every reply that preceded it.
        await self.run_action("retry", message_index=4)
        self.assertEqual(self.model.await_args.args[2], storage.transcript(messages[:4]))
        self.assertEqual(storage.read(self.cid)["messages"][4]["request_kind"], "respond")

        # The initial round was parallel. Its second speaker saw only the user prompt.
        await self.run_action("retry", message_index=2)
        self.assertEqual(self.model.await_args.args[2], storage.transcript(messages[:1]))

    async def test_challenge_targets_either_participant_then_returns_floor(self):
        self.model.side_effect = ["An objection.", "My response."]
        await self.run_action("challenge", message_index=1, message_id="1")
        self.assertEqual([c.args[0] for c in self.model.await_args_list], ["gpt","claude"])
        self.assertIn("Self-service shelves.", self.model.await_args_list[0].args[2].split("[Specific reply")[-1])
        self.assertIn("An objection.", self.model.await_args_list[1].args[2])
        self.assertEqual([m["challenge_index"] for m in storage.read(self.cid)["messages"][-2:]], [1,1])
        with self.assertRaises(HTTPException):
            await self.run_action("challenge", message_index=1, message_id="stale")

    async def test_branch_and_edit_trim_derived_context_and_preserve_attachments(self):
        original = storage.read(self.cid)
        original["messages"][0]["attachments"] = attachments.validate_attachments([{"name":"notes.txt","data":"dGVzdA=="}])
        original["context_summary"] = {"through_index":4,"text":"Future information."}
        storage.save(original)
        private_store.update("memory-"+self.cid,"Prefer concise replies.","",private_store.snapshot("")["revision"])
        branch = await app.branch_chat(self.cid, actions.MessageRef(message_index=0,message_id="0"))
        self.assertEqual(branch["messages"], storage.view(original)["messages"][:1])
        self.assertNotIn("context_summary", branch)
        self.assertEqual(branch["title"], "Hold shelves (branch)")
        self.assertEqual(storage.read(branch["id"])["sessions"], {})
        self.assertEqual(private_store.read("memory-"+branch["id"],""),"Prefer concise replies.")
        self.model.return_value = "Reserve a shelf."
        await self.run_action("edit", message_index=0, message_id="0", text="Help me choose a shelf.")
        edited = storage.read(self.cid)
        self.assertEqual(len(edited["messages"]), 3)
        self.assertEqual(edited["messages"][0]["attachments"], original["messages"][0]["attachments"])
        self.assertNotIn("context_summary", edited)
        for call in self.model.await_args_list:
            self.assertNotIn("Future information.",call.args[2])
            self.assertNotIn("pickup codes",call.args[2])

    async def test_agreement_stops_exactly_at_odd_reply_budget_with_specific_sticking_point(self):
        config = app_preferences.get()
        self.enterContext(patch.object(app_preferences,"get",return_value={**config,"agreement_rounds":6,"max_replies":5}))
        def unresolved(speaker, instruction, *_args, **_kw):
            nonce = instruction.split("Control prefix: DISCUSSION ")[1].splitlines()[0]
            return 'DISCUSSION ' + nonce + ' {"action":"open","sticking_point":"The staffing cost remains unknown."}\nWe still need the staffing cost.'
        self.model.side_effect = unresolved
        run = await self.run_action("discuss")
        self.assertEqual(self.model.await_count,5)
        self.assertEqual(run.discussion["round"],3)
        self.assertEqual(run.discussion["status"],"limit")
        self.assertEqual(run.discussion["detail"],"The staffing cost remains unknown.")
