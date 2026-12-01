"""Regression checks for the settings store, credential boundary, archive, deletion and usage estimates."""
import asyncio
import base64
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from zipfile import ZipFile

import httpx
from fastapi import HTTPException

import api_fallback
import app_preferences as prefs
from adapters import ModelError, ResumeUnavailable
import library_manager as library
import private_store
import shared_memory
import storage
import usage_budget


class SettingsAndLibrary(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(storage, "CHAT_DIR", self.root))
        self.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(active={})))

    async def test_defaults_paths_roles_and_existing_chat(self):
        older = storage.new_chat()
        await prefs.save({"characters": False, "agreement_rounds": 6, "max_replies": 12,
                          "web_search": False, "claude": {"timeout": 60, "role": {"mode": "for"}}})
        latest = storage.new_chat()
        self.assertTrue(older["web_search"])
        self.assertFalse(latest["web_search"])
        self.assertIn("case for", prefs.role_instruction(latest, "claude"))
        self.assertEqual(prefs.get()["claude"]["timeout"], 60)
        with self.assertRaises(HTTPException):
            await prefs.save({"gpt": {"cli_path": "not-an-executable"}})
        with self.assertRaises(HTTPException):
            await prefs.save({"repository":"https://example.invalid"})
        self.assertFalse(prefs.get()["characters"])

    async def test_secret_stays_in_vault_and_is_removable(self):
        class Vault:
            def __init__(self): self.store = {}
            def set_password(self, service, name, value): self.store[(service, name)] = value
            def get_password(self, service, name): return self.store.get((service, name))
            def delete_password(self, service, name): self.store.pop((service, name), None)
        self.enterContext(patch.object(api_fallback, "vault", return_value=Vault()))
        key = "synthetic-test-" + uuid4().hex
        for p in ("claude", "gpt"):
            await api_fallback.save_key(p, api_fallback.KeyChange(key=key))
            await prefs.save({p: {"api_fallback": True}})
            self.assertTrue(prefs.get()[p]["api_fallback"])
            self.assertNotIn(key, json.dumps(prefs.current()))
            self.assertTrue(all(key.encode() not in f.read_bytes() for f in self.root.rglob("*") if f.is_file()))
            await api_fallback.remove_key(p)
            self.assertFalse(prefs.get()[p]["api_fallback"])
            self.assertIsNone(api_fallback.credential(p))

    async def test_fallback_wire_for_both_providers_and_resume_stop(self):
        for p in ("claude", "gpt"):
            observed = []
            async def reply(request):
                body = json.loads(request.content)
                observed.append(body)
                self.assertEqual(body["model"], "test-model")
                self.assertIn("tools", body)
                if p == "gpt":
                    self.assertEqual(body["input"][0]["content"][0]["type"], "input_image")
                    return httpx.Response(200, json={"status":"completed","output":[{"type":"message","content":[{"type":"output_text","text":"Ready"}]}]})
                self.assertEqual(body["messages"][0]["content"][0]["type"], "image")
                return httpx.Response(200,json={"stop_reason":"end_turn","content":[{"type":"text","text":"Ready"}]})
            client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
            with patch.object(api_fallback, "cli_model", AsyncMock(side_effect=ModelError("Sign in again."))), patch.object(
                    prefs, "get", return_value={p:{"api_fallback":True,"api_model":"test-model"}}), patch.object(
                    api_fallback, "credential", return_value="test-key"), patch.object(api_fallback.httpx, "AsyncClient", return_value=client):
                with self.assertRaises(ResumeUnavailable):
                    await api_fallback.run_model(p, "Role", "only a delta", 10, AsyncMock(), asyncio.Event(), session_id=str(uuid4()))
                self.assertFalse(observed)
                delta = AsyncMock()
                result = await api_fallback.run_model(p, "Role", "full seed", 10, delta, asyncio.Event(),
                    images=[{"name":"sample.png","type":"image/png","data":"AA=="}], web_search=True, effort="low")
                self.assertEqual(result,"Ready");delta.assert_awaited_once_with("Ready")
                stop=asyncio.Event();stop.set()
                with self.assertRaises(ModelError):
                    await api_fallback.run_model(p, "Role", "full seed", 10, delta, stop)
                self.assertEqual(len(observed),1)

    async def test_round_trip_and_invalid_import_rollback(self):
        from attachments import validate_attachments
        doc = {"name":"readme.txt","type":"text/plain","data":base64.b64encode(b"Attachment text").decode()}
        chat=storage.new_chat("Studio", [{"speaker":"me","text":"Look","timestamp":storage.now(),"attachments":validate_attachments([doc])},
            {"speaker":"claude","text":"Yes","timestamp":storage.now(),"request_kind":"send","web_search":False}])
        storage.save(chat)
        archive=json.loads((await library.export_library("json")).body)
        md=ZipFile(io.BytesIO((await library.export_library("markdown")).body))
        self.assertTrue(any(k.endswith("readme.txt") for k in md.namelist()))
        imported=await library.import_library(archive)
        copy=storage.read(imported["first"])
        self.assertEqual(copy["messages"], chat["messages"])
        self.assertEqual(copy["updated_at"],chat["updated_at"])
        self.assertNotEqual(chat["id"],copy["id"])
        for malformed in ({"messages":[{"speaker":"claude","text":"oops","timestamp":"whenever"}]},
                          {"messages":[{"speaker":"gpt","text":"oops","effort":{},"message_id":[]}]},
                          {"comparisons":{"0"*64:{"both":[{}],"differ":[]}}},
                          {"discussions":[{"id":"a","round":1,"status":"limit","start_index":0,"end_index":5,"max_rounds":4}]}):
            with self.assertRaises(HTTPException):
                await library.import_library({"format":"diff.library","version":1,
                    "chats":[archive["chats"][0],{**archive["chats"][0],**malformed}]})
            self.assertEqual(len(storage.list_chats()),2)

    async def test_pin_rename_active_guard_undo_and_clear(self):
        chat=storage.new_chat();storage.save(chat);identifier=chat["id"]
        await library.change_chat(identifier,library.ChatChange(pinned=True,title="New name"),self.request)
        self.assertTrue(storage.list_chats()[0]["pinned"])
        self.request.app.state.active[identifier]="running"
        with self.assertRaises(HTTPException):
            await library.delete_chat(identifier,self.request)
        self.request.app.state.active.clear()
        gone=await library.delete_chat(identifier,self.request)
        self.assertFalse(storage.list_chats())
        restored=await library.restore(identifier,library.Restore(token=gone["token"]))
        self.assertEqual(restored["title"],"New name")
        with self.assertRaises(HTTPException):
            await library.delete_all(library.Confirmation(confirmation="DELETE"), self.request)
        await library.delete_all(library.Confirmation(confirmation="DELETE ALL CHATS"),self.request)
        self.assertFalse(storage.list_chats())

    async def test_clear_memory_includes_legacy_and_chat_files(self):
        chat=storage.new_chat();storage.save(chat)
        private_store.update("memory","Old global note","",private_store.snapshot("")["revision"])
        private_store.update("memory-"+chat["id"],"Specific","",private_store.snapshot("")["revision"])
        self.assertIn("Old global note",shared_memory.context(chat))
        prefs.change_memory(prefs.NoteEdit(text="New global note",revision=prefs.memory()["revision"]))
        self.assertEqual((self.root/".preferences/memory.md").read_text(),"New global note")
        with self.assertRaises(HTTPException):
            shared_memory.clear_memory({})
        shared_memory.clear_memory({"confirmation":"CLEAR MEMORY"})
        self.assertEqual(shared_memory.context(chat),"")

    async def test_warn_only_when_estimate_can_be_grounded_or_plan_empty(self):
        def report(left):
            return {"windows":[{"label":"5-hour limit","remaining_percent":left,"reset_at":"2030-01-01T00:00:00Z"}]}
        current=report(40)
        with patch("plan_usage.read_provider",AsyncMock(side_effect=lambda *_:current)):
            usage_budget.observe("claude",current)
            req=usage_budget.Estimate(replies=["claude"]*4)
            self.assertFalse((await usage_budget.estimate(req))["warnings"])
            usage_budget.completed(["claude","claude"])
            current=report(32);usage_budget.observe("claude",current)
            warnings=(await usage_budget.estimate(req))["warnings"]
            self.assertEqual(warnings[0]["fraction"],50)
            current=report(0)
            self.assertIsNone((await usage_budget.estimate(req))["warnings"][0]["fraction"])
