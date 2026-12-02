"""Returning users can launch a provider's current setup step from either client."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import httpx
import app
import api_fallback
from adapters import _cli
from adapters import REGISTRY, ModelError
from adapters.gemini import login_argv
import connection_handoff
from connection_handoff import SetupAction
import setup_status
import plan_usage
import private_store
import storage
import utility_models


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(storage, "CHAT_DIR", Path(self.enterContext(TemporaryDirectory())) / "chats"))
        self.enterContext(patch.object(setup_status, "_snapshot", {}))
        self.enterContext(patch.object(app, "model_catalog", None))

    async def test_claude_recheck_login_and_usage_follow_new_npm_install(self):
        paths = ["older"]
        signed_in = False
        native_installed = False
        async def execute(call, args, prompt=None):
            if args == ["--version"]:
                if call.binary == "older":
                    return 0, _cli.LEGACY_CLAUDE.encode()
                if not native_installed:
                    call.stderr.extend(b"Error: claude native binary not installed.\n")
                    return 1, b""
                return 0, _cli.VERSIONS["claude"].encode()
            self.assertEqual(call.binary, "npm install/claude")
            if "auth" in args:
                return 0, json.dumps({"loggedIn": signed_in, "authMethod": "claude.ai",
                                      "apiProvider": "firstParty"}).encode()
            self.assertIn("get_usage", prompt)
            limits = {"rate_limits": {"five_hour": {"utilization": 20}}}
            return 0, json.dumps({"type": "control_response", "response": {"request_id": "plan-usage",
                                  "subtype": "success", "response": limits}}).encode()

        with (patch.object(_cli, "cli_candidates", side_effect=lambda name: iter(paths)),
              patch.object(_cli._Invocation, "execute", execute)):
            row = await setup_status.check("claude")
            self.assertEqual((row["status"], row["path"], row["version"]), ("update", "older", _cli.LEGACY_CLAUDE))
            paths.append("npm install/claude")
            broken = await setup_status.check("claude")
            self.assertEqual((broken["status"], broken["path"]), ("repair", paths[1]))
            self.assertIn("--allow-scripts=@anthropic-ai/claude-code", broken["command"])
            native_installed = True
            login = await setup_status.check("claude")
            self.assertEqual((login["status"], login["path"], login["action"]["id"]), ("login", paths[1], "login"))
            self.assertIn(paths[1], login["command"])
            with patch.object(setup_status, "open_terminal") as terminal:
                await setup_status.launch_setup("claude", "login")
                self.assertEqual(terminal.call_args.args[0].argv, (paths[1], "auth", "login", "--claudeai"))
            signed_in = True
            self.assertEqual((await setup_status.check("claude"))["status"], "ready")
            usage = await REGISTRY["claude"].usage()
            self.assertEqual(usage["windows"][0]["remaining_percent"], 80)

    async def test_disconnect_blocks_each_transport_until_reconnected(self):
        for name, adapter in REGISTRY.items():
            with self.subTest(provider=name), patch.object(adapter, "detect", AsyncMock(return_value={"status":"ready"})) as detect:
                await setup_status.launch_setup(name, "disconnect")
                await setup_status.launch_setup(name, "disconnect")
                self.assertEqual(setup_status.disconnected_participants(), [name])
                self.assertEqual((await setup_status.check(name))["action"]["id"], "reconnect")
                with patch.dict(plan_usage.READERS, {name: AsyncMock()}) as readers:
                    self.assertEqual((await plan_usage.read_provider(name, True))["status"], "disconnected")
                    readers[name].assert_not_awaited()
                with (patch.object(adapter, "send") as transport, patch.object(api_fallback, "credential") as credential,
                      patch.object(api_fallback.app_preferences, "get", return_value={name: {"api_fallback": True}})):
                    with self.assertRaisesRegex(ModelError, "disconnected"):
                        await api_fallback.run_model(name,"frame","chat",5,AsyncMock(),asyncio.Event())
                    transport.assert_not_called()
                    credential.assert_not_called()
                detect.assert_not_awaited()
                await setup_status.launch_setup(name, "reconnect")
                self.assertEqual((await setup_status.check(name))["status"], "ready")
                detect.assert_awaited_once()

    async def test_catalogs_chat_and_utilities_respect_disconnect_after_a_cached_read(self):
        for name, adapter in REGISTRY.items():
            self.enterContext(patch.object(adapter, "list_models", AsyncMock(return_value={
                "default_model":name,"models":[{"id":name,"efforts":["default"],"default_effort":"default"}]})))
        await app.catalog()
        chat = storage.new_chat()
        chat["preferences"] = {"gemini": {"model":"gemini","effort":"default"}}
        storage.save(chat)
        await setup_status.launch_setup("gemini", "disconnect")
        REGISTRY["gemini"].list_models.reset_mock()
        options = await app.catalog()
        self.assertTrue(options["gemini"]["disconnected"])
        self.assertFalse(options["gemini"]["models"])
        self.assertIsNone(utility_models.select_utility(options, ["gemini"], {}))
        self.assertEqual(app.preferences_for(chat, {}, options)["gemini"], chat["preferences"]["gemini"])
        with self.assertRaisesRegex(app.HTTPException, "disconnected"):
            await app.start(chat["id"], app.Turn(kind="send", models=["gemini"], text="Draft"))
        self.assertEqual(storage.read(chat["id"])["messages"], [])
        REGISTRY["gemini"].list_models.assert_not_awaited()
        with TemporaryDirectory() as other, patch.object(storage, "CHAT_DIR", Path(other)):
            self.assertFalse(private_store.is_disconnected("gemini"))
        self.assertTrue(private_store.is_disconnected("gemini"))
        await setup_status.launch_setup("gemini", "reconnect")
        self.assertEqual((await app.catalog())["gemini"]["default_model"], "gemini")
    async def test_status_and_handoff_use_the_same_gemini_library(self):
        adapter = REGISTRY["gemini"]
        with patch.object(adapter, "detect", AsyncMock(return_value={"status": "login"})):
            row = await setup_status.check(adapter.id)
            self.assertEqual(row["action"], {"id": "login", "label": "Connect Gemini"})
            with patch.object(setup_status, "open_terminal") as launch:
                result = await setup_status.launch_setup(adapter.id, row["action"]["id"])
            self.assertTrue(result["opened"])
            self.assertEqual(launch.call_args.args[0].argv, login_argv())

    async def test_post_requires_auth_and_an_available_provider_action(self):
        origin = "http://127.0.0.1:12345"
        session = app.app.state.security
        adapter = REGISTRY["gemini"]
        path = "/api/setup/gemini/actions/login"
        with patch.object(session, "port", 12345), patch.object(setup_status, "open_terminal") as launch:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url=origin) as client:
                self.assertEqual((await client.post(path)).status_code, 401)
                client.headers["Authorization"] = "Bearer " + session.token
                client.headers["Content-Type"] = "application/json"
                self.assertEqual((await client.post(path, headers={"Origin": "https://example.org"})).status_code, 403)
                self.assertEqual((await client.post("/api/setup/unknown/actions/login")).status_code, 404)
                with patch.object(adapter, "detect", AsyncMock(return_value={"status": "ready"})):
                    self.assertEqual((await client.post(path)).status_code, 409)
                with patch.object(adapter, "detect", AsyncMock(return_value={"status": "login"})):
                    self.assertEqual((await client.post("/api/setup/gemini/actions/install")).status_code, 409)
                    launch.assert_not_called()
                    launch.side_effect = OSError("No terminal")
                    self.assertEqual((await client.post(path)).status_code, 503)

    def test_subscription_and_ollama_actions_follow_readiness(self):
        with patch("runtime_paths.find_cli", side_effect=lambda name: "/tools/" + name):
            self.assertEqual(REGISTRY["claude"].setup_action("login").argv, ("/tools/claude", "auth", "login", "--claudeai"))
            self.assertEqual(REGISTRY["gpt"].setup_action("login").argv, ("/tools/codex", "login"))
            self.assertEqual(REGISTRY["local"].setup_action("missing").argv, ("/tools/ollama", "serve"))
            self.assertEqual(REGISTRY["local"].setup_action("setup").argv, ("/tools/ollama", "pull", "gemma3:4b"))
            self.assertTrue(all(adapter.setup_action("ready") is None for adapter in REGISTRY.values()))

    @unittest.skipUnless(sys.platform == "darwin", "Mac terminal launcher")
    def test_terminal_preserves_profile_and_arguments_and_removes_script(self):
        run = subprocess.run
        with TemporaryDirectory(prefix="diff user's library ") as directory:
            result = Path(directory) / "result.json"
            sample = "a path with an apostrophe ' and spaces"
            code = "import json,os,pathlib,sys; pathlib.Path(sys.argv[1]).write_text(json.dumps([os.environ['TRANSCRIPT_DATA_ROOT'],sys.argv[2]]))"
            action = SetupAction("login", "Connect", (sys.executable, "-c", code, str(result), sample))

            def terminal(argv, **kwargs):
                self.assertEqual(argv[:3], ["/usr/bin/open", "-a", "Terminal"])
                script = Path(argv[3])
                self.assertEqual(script.stat().st_mode & 0o777, 0o700)
                run(["/bin/sh", str(script)], check=True)
                self.assertFalse(script.exists())

            with patch.dict(os.environ, TRANSCRIPT_DATA_ROOT=directory), patch.object(connection_handoff.subprocess, "run", side_effect=terminal):
                connection_handoff.open_terminal(action)
            self.assertEqual(json.loads(result.read_text()), [str(Path(directory).resolve()), sample])
