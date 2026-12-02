"""Native session boundaries without subprocesses, provider accounts, or model requests."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import adapters
from adapters import _cli, claude, gpt


class SessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.received = []
        self.sent = []

    async def test_claude_starts_and_resumes_only_its_private_session(self):
        private = self.root / "chats" / ".sessions" / "chat" / "claude" / "generation"
        seen = []

        async def execute(call, args, prompt=None, on_line=None, on_submit=None):
            if args == ["--version"]:
                return 0, (_cli.LEGACY_CLAUDE if call.binary == "older" else adapters.VERSIONS["claude"]).encode()
            self.assertEqual(call.binary, "fixture")
            self.assertEqual(call.cwd.name, "workspace")
            self.assertEqual(list(call.cwd.iterdir()), [])
            config = Path(call.env["CLAUDE_CONFIG_DIR"])
            self.assertEqual(config, private / "claude")
            self.assertEqual(args[args.index("--system-prompt-snapshot") + 1], "off")
            self.assertIn("--restricted", args)
            self.assertIn("--strict-mcp-config", args)
            flag = "--resume" if seen else "--session-id"
            identifier = args[args.index(flag) + 1]
            seen.append((identifier, prompt, args[args.index("--system-prompt") + 1],
                         args[args.index("--tools") + 1]))
            on_submit()
            projects = config / "projects" / "transcript"
            projects.mkdir(parents=True, exist_ok=True)
            (projects / f"{identifier}.jsonl").write_text("test fixture")
            for event in [{"type": "system", "subtype": "init", "session_id": identifier},
                          {"type": "result", "subtype": "success", "is_error": False,
                           "session_id": identifier, "result": "answer"}]:
                await on_line(json.dumps(event).encode())
            return 0, b""

        with patch.object(_cli, "subscription_paths", return_value=["older", "fixture"]), \
             patch.object(claude, "_check_login", AsyncMock()), \
             patch.object(adapters._Invocation, "execute", execute):
            for frame, delta, search in [("frame one", "first message", False), ("new frame", "delta", True)]:
                result = await adapters.run_model("claude", frame, delta, 4, AsyncMock(), asyncio.Event(),
                                                  session_dir=private, session_id=self.received[-1] if self.received else None,
                                                  on_session=self.received.append, on_input=self.sent.append, web_search=search)
                self.assertEqual(result, "answer")
        self.assertEqual(self.received, [seen[0][0], seen[0][0]])
        self.assertEqual([(p, f, t) for _, p, f, t in seen],
                         [("first message", "frame one", ""), ("delta", "new frame", "WebSearch")])
        self.assertEqual(self.sent, [len("frame onefirst message"), len("new framedelta")])

    async def test_missing_session_stops_before_cli_lookup(self):
        for model in ("claude", "gpt"):
            with self.subTest(model=model), patch.object(_cli, "subscription_paths", side_effect=AssertionError("CLI invoked")):
                with self.assertRaises(adapters.ResumeUnavailable):
                    await adapters.run_model(model, "frame", "delta", 2, AsyncMock(), asyncio.Event(),
                                             session_dir=self.root / "absent", session_id=str(uuid4()),
                                             on_session=self.received.append, on_input=self.sent.append)
        self.assertEqual((self.received, self.sent), ([], []))

    async def test_codex_resumes_with_current_frame_and_rejects_model_switch(self):
        data = {"models": [{"slug": "gpt-one", "display_name": "One", "priority": 1, "visibility": "list"}]}
        options = {"default_model": "gpt-one", "models": [
            {"id": m, "label": m, "efforts": ["low"], "default_effort": "low"} for m in ("gpt-one", "gpt-two")
        ]}
        call = Mock(codex_store="file", execute=AsyncMock(return_value=(0, json.dumps(data).encode())))
        gen = self.root / "generation"
        gen.mkdir()
        sid = str(uuid4())
        with patch.object(gpt, "codex_choices", return_value=options):
            for identity, search, frame in [(None, True, "frame one"), (sid, False, "current frame")]:
                args = await gpt._codex_command(call, self.root, frame, "gpt-one", "low",
                                                    web_search=search, session_dir=gen, session_id=identity)
                self.assertNotIn("--ephemeral", args)
                self.assertIn("--ignore-user-config", args)
                self.assertIn("--sandbox", args)
                self.assertIn('web_search="live"' if search else 'web_search="disabled"', args)
                self.assertEqual((self.root / "instructions.txt").read_text(), frame)
                runtime_model = json.loads((self.root / "catalog.json").read_text())["models"][0]
                self.assertFalse(runtime_model["use_responses_lite"])
                self.assertEqual(runtime_model["shell_type"], "disabled")
                self.assertIsNone(runtime_model["apply_patch_tool_type"])
            self.assertEqual(args[-3:], ["resume", sid, "-"])
            with self.assertRaisesRegex(adapters.ModelError, "changing the GPT model"):
                await gpt._codex_command(call, self.root, "new frame", "gpt-two", "low", session_dir=gen, session_id=sid)

    async def test_model_errors_cannot_impersonate_a_preflight_failure(self):
        sid = str(uuid4())
        reply = claude.ClaudeReply("claude", AsyncMock())
        failure = {"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": sid,
                   "duration_api_ms": 0, "num_turns": 0, "errors": [f"No conversation found with session ID: {sid}"]}
        await reply.accept(json.dumps(failure).encode())
        self.assertTrue(reply.rejected_resume(sid, ""))
        await reply.accept(json.dumps({"type": "system", "subtype": "init", "session_id": sid}).encode())
        self.assertFalse(reply.rejected_resume(sid, ""))
        codex = gpt.GPTReply("gpt", AsyncMock())
        failure = f"Error: thread/resume: thread/resume failed: no rollout found for thread id {sid} (code -32602)"
        self.assertTrue(codex.rejected_resume(sid, failure))
        self.assertFalse(codex.rejected_resume(sid, "Provider error: " + failure))
        await codex.accept(json.dumps({"type": "thread.started", "thread_id": sid}).encode())
        self.assertFalse(codex.rejected_resume(sid, failure))


if __name__ == "__main__":
    unittest.main()
