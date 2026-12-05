"""Offline registry, CLI isolation, cancellation and Ollama transport regression tests."""
import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import adapters
from adapters import gemini, local
import app_preferences
import setup_status


async def discard(_):
    pass


class RegistryTests(unittest.IsolatedAsyncioTestCase):
    async def test_registry_and_missing_clients(self):
        self.assertEqual(list(adapters.REGISTRY)[:4], ["claude", "gpt", "gemini", "local"])
        self.assertEqual([p["id"] for p in adapters.participant_info()], list(adapters.REGISTRY))
        with patch.object(setup_status, "subscription_paths", return_value=[]), patch.object(gemini, "find_cli", return_value=None):
            for name in ("claude", "gpt", "gemini"):
                with self.subTest(name=name):
                    self.assertEqual((await adapters.REGISTRY[name].detect())["status"], "missing")
            self.assertEqual(await gemini.ADAPTER.list_models(), gemini.EMPTY)
        def offline(_):
            raise httpx.ConnectError("offline")
        with patch.object(local, "client", side_effect=offline):
            state = await local.ADAPTER.detect()
            self.assertEqual(state["status"], "missing")
            self.assertIn("ollama serve", state["command"])
            self.assertEqual((await local.ADAPTER.list_models())["models"], [])

        # Exercise the first-run endpoint as a whole with an empty library and no binaries.
        with (tempfile.TemporaryDirectory() as directory,
              patch("storage.CHAT_DIR", Path(directory) / "chats"),
              patch("runtime_paths._installed_clis", return_value=[]),
              patch.object(local, "client", side_effect=offline),
              patch.object(setup_status, "_snapshot", {})):
            rows = await setup_status.status(refresh=True)
            self.assertEqual(set(rows), set(adapters.REGISTRY))
            for row in rows.values():
                self.assertEqual(row["status"], "missing")
                self.assertTrue(row.get("command") or row.get("install_url"))

    async def test_gemini_account_variants_and_native_session(self):
        slug = "gemini-test"
        lines = f"{slug}-medium\tGemini Test (Medium)\n{slug}-high\tGemini Test (High)\n"
        ident = str(uuid4())
        commands = []
        class Call:
            stderr = b""
            async def execute(self, args, prompt=None, on_line=None, on_submit=None):
                if args == ["models"]:
                    return 0, lines.encode()
                commands.append(args)
                self.payload = json.loads(prompt)
                if on_submit:
                    on_submit()
                began = {"event": "init"}
                step = {"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "ok"}}
                end = {"event": "result", "result": {"status": "SUCCESS", "response": "ok", "conversation_id": ident}}
                for event in (began, step, end):
                    await on_line(json.dumps(event).encode())
                return 0, b""
        call = Call()
        @asynccontextmanager
        async def fixture(_):
            yield call
        with tempfile.TemporaryDirectory() as directory, patch.object(gemini, "find_cli", return_value="agy"), patch.object(gemini, "isolated", fixture):
            options = await gemini.ADAPTER.list_models()
            self.assertEqual(options["models"], [{"id": slug, "label": "Gemini Test", "default_effort": "medium", "efforts": ["medium", "high"]}])
            private = Path(directory) / "generation"
            recorded = []
            for session in (None, ident):
                result = await adapters.run_model("gemini", "frame", "quote", 4, discard, asyncio.Event(),
                                                  effort="high", session_dir=private, session_id=session,
                                                  on_session=recorded.append)
                self.assertEqual(result, "ok")
            self.assertEqual(recorded, [ident, ident])
            self.assertIn("--sandbox", commands[0])
            self.assertIn("gemini-test-high", commands[0])
            self.assertIn("strict", commands[0][commands[0].index("--settings")+1])
            policy = json.loads(commands[0][commands[0].index("--settings")+1])
            self.assertNotIn("enableTelemetry", policy)
            self.assertEqual(policy["permissions"]["deny"], gemini.DENY)
            self.assertEqual(commands[-1][-2:], ["--conversation", ident])
            self.assertNotIn("quote", commands[-1])
            self.assertIn("quote", call.payload["message"]["content"])
            with self.assertRaises(adapters.ResumeUnavailable):
                await adapters.run_model("gemini", "f", "t", 4, discard, asyncio.Event(),
                                         session_dir=private, session_id=str(uuid4()))

    async def test_newer_cli_releases_are_accepted(self):
        self.assertTrue(adapters.supported_version("claude", "2.1.280 (Claude Code)"))
        self.assertTrue(adapters.supported_version("claude", "2.10.0 (Claude Code)"))
        for rejected in ("2.1.279 (Claude Code)", "2.1.280", "2.2.0-beta (Claude Code)", ""):
            self.assertFalse(adapters.supported_version("claude", rejected))
        self.assertFalse(adapters.supported_version("gpt", "codex-cli 99.0.0"))
        self.assertTrue(gemini.at_least("1.5.21", gemini.MINIMUM_VERSION))
        self.assertFalse(gemini.at_least("1.5.19", gemini.MINIMUM_VERSION))

    @unittest.skipUnless(os.name == "posix", "macOS keychain link")
    async def test_google_profile_links_the_mac_keychains(self):
        with tempfile.TemporaryDirectory() as d, patch.object(gemini, "data_root", return_value=Path(d)), \
             patch.object(gemini.sys, "platform", "darwin"), patch.object(gemini.Path, "home", return_value=Path(d) / "user"):
            link = gemini.profile() / "Library" / "Keychains"
            self.assertEqual(link.readlink(), Path(d) / "user" / "Library" / "Keychains")
            self.assertEqual(gemini.profile() / "Library" / "Keychains", link)

    async def test_google_profile_rejects_authored_hooks(self):
        with tempfile.TemporaryDirectory() as d, patch.object(gemini, "data_root", return_value=Path(d)):
            home = gemini.profile()
            self.assertTrue(gemini.integrations_off(home))
            config = home / ".gemini/config/config.json"
            initial = config.read_text()
            config.write_text("{}")
            self.assertFalse(gemini.integrations_off(home))
            with patch.object(gemini, "find_cli", return_value="agy"), patch.object(gemini.subprocess, "run") as invoke:
                self.assertEqual(gemini.login(), 1)
                invoke.assert_not_called()
            config.write_text(initial)
            (home / ".gemini/config/hooks.json").write_text("{}")
            self.assertFalse(gemini.integrations_off(home))

    async def test_http_catalog_local_only_and_unfinished_stream(self):
        calls = []
        def handler(req):
            path = req.url.path
            calls.append(path)
            if path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name":"personal:v1"}, {"name":"remote:cloud"}, {"name":"alias","remote_model":"remote"}]})
            if path == "/api/show":
                return httpx.Response(200, json={"capabilities":["completion","vision"]})
            body = json.loads(req.content)
            self.assertEqual(body["options"]["num_ctx"], 2048)
            self.assertTrue(body["stream"])
            self.assertNotIn("tools", body)
            self.assertEqual(body["messages"][0], {"role":"system","content":"frame"})
            return httpx.Response(200, content=b'{"message":{"content":"part"},"done":false}\n')
        def client(_):
            return httpx.AsyncClient(base_url=local.OLLAMA, transport=httpx.MockTransport(handler))
        with patch.object(local, "client", client), patch.object(app_preferences, "get", return_value={"local":{"context_length":2048}}):
            self.assertEqual((await local.ADAPTER.list_models())["default_model"], "personal:v1")
            with self.assertRaisesRegex(adapters.ModelError, "installed"):
                await adapters.run_model("local","frame","quote",4,discard,asyncio.Event(),model_id="remote:cloud")
            self.assertNotIn("/api/chat", calls)
            with self.assertRaisesRegex(adapters.ModelError, "disconnected"):
                await adapters.run_model("local","frame","quote",4,discard,asyncio.Event(),model_id="personal:v1")

    async def test_ollama_reports_why_a_running_server_refused_the_reply(self):
        # A running server that cannot load or finish a model must not be reported as offline.
        memory = "model requires more system memory (9.0 GiB) than is available (4.0 GiB)"
        cases = [
            ("/api/show", httpx.Response(307, json={"error": "Model information moved"}), "Model information moved"),
            ("/api/chat", httpx.Response(500, json={"error": memory}), memory),
            ("/api/chat", httpx.Response(200, content=b'{"message":{"content":"pa"},"done":false}\n'
                                                      b'{"error":"llama runner process has terminated: exit status 2"}\n'),
             "llama runner process has terminated: exit status 2"),
        ]
        for endpoint, response, reason in cases:
            def handler(req):
                if req.url.path == "/api/tags":
                    return httpx.Response(200, json={"models": [{"name": "personal:v1"}]})
                if req.url.path == endpoint:
                    return response
                if req.url.path == "/api/show":
                    return httpx.Response(200, json={"capabilities": ["completion"]})
                self.fail(f"Unexpected request to {req.url.path}")
            with self.subTest(reason=reason), \
                 patch.object(local, "client", lambda _: httpx.AsyncClient(base_url=local.OLLAMA, transport=httpx.MockTransport(handler))), \
                 patch.object(app_preferences, "get", return_value={"local": {"context_length": 2048}}):
                with self.assertRaises(adapters.ModelError) as caught:
                    await adapters.run_model("local", "frame", "quote", 4, discard, asyncio.Event(), model_id="personal:v1")
                self.assertIn(reason, caught.exception.message)
                self.assertNotIn("running", caught.exception.message)
                self.assertIn(reason, caught.exception.stderr)

    async def test_remote_alias_never_receives_transcript(self):
        seen = []
        def handler(req):
            seen.append(req.url.path)
            return httpx.Response(200, json=({"models":[{"name":"alias"}]} if req.method == "GET" else {"remote_host":"cloud"}))
        with patch.object(local, "client", lambda _: httpx.AsyncClient(base_url=local.OLLAMA, transport=httpx.MockTransport(handler))):
            with self.assertRaisesRegex(adapters.ModelError, "on-device"):
                await adapters.run_model("local","test","secret",4,discard,asyncio.Event(),model_id="alias")
        self.assertEqual(seen, ["/api/tags","/api/show"])

    async def test_stop_closes_a_blocked_provider(self):
        entered, closed, stop = asyncio.Event(), asyncio.Event(), asyncio.Event()
        async def waiting(*args, **kwargs):
            try:
                entered.set()
                await asyncio.Event().wait()
                yield "finished"
            finally:
                closed.set()
        with patch.object(local.ADAPTER, "send", waiting):
            task = asyncio.create_task(adapters.run_model("local","frame","text",3,discard,stop))
            await entered.wait()
            stop.set()
            with self.assertRaisesRegex(adapters.ModelError, "Stopped"):
                await task
            self.assertTrue(closed.is_set())
