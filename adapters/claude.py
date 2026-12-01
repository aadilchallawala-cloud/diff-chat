"""Claude Code subscription, scoped tools, model choices and stream protocol."""
import json
from uuid import uuid4

from model_options import CLAUDE_OPTIONS, resolve_choice
from ._base import CliParticipant
from ._cli import (CLAUDE_CONTROL, INSTALL, ModelError, Reply, _check_login, _private_dir, _uuid)


class ClaudeReply(Reply):
    async def accept_event(self, kind, event):
        if (kind == "system" and event.get("subtype") == "init") or kind == "result":
            self.session_id = _uuid(event.get("session_id")) or self.session_id
        if kind == "system" and event.get("subtype") == "init":
            self.session_started = True
        if kind == "stream_event":
            part = event.get("event") or {}
            delta = part.get("delta") or {}
            if part.get("type") == "message_start":
                self.reported = (part.get("message") or {}).get("model", "")
            if part.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                if self._matches_selection():
                    await self.on_delta(delta["text"])
        elif kind == "assistant":
            message = event.get("message") or {}
            self.reported = message.get("model", "") or self.reported
            for block in message.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") in {"tool_use", "server_tool_use"} and block.get("name") in {"WebSearch", "web_search"}:
                    if isinstance(block.get("id"), str):
                        self.search_ids.add(block["id"])
                    self.search_activity()
                if block.get("type") == "text" and block.get("citations"):
                    web_citations = [c for c in block["citations"] if isinstance(c, dict) and c.get("url")]
                    if web_citations:
                        self.search_activity(web_citations)
        elif kind == "user" and self.on_search:
            # Claude Code returns hosted results under the outer WebSearch tool call.
            result = event.get("tool_use_result")
            content = (event.get("message") or {}).get("content") or []
            matched = any(isinstance(b, dict) and b.get("type") == "tool_result"
                          and b.get("tool_use_id") in self.search_ids for b in content)
            if matched and isinstance(result, dict) and isinstance(result.get("results"), list):
                for group in result["results"]:
                    if isinstance(group, dict) and isinstance(group.get("content"), list):
                        self.search_activity(group["content"])
        elif kind == "result":
            self.finished = True
            if event.get("is_error") or event.get("subtype") != "success":
                self.error = event.get("result") or "Claude could not complete the reply."
                if (event.get("subtype") == "error_during_execution" and event.get("num_turns") == 0
                        and event.get("duration_api_ms") == 0 and self.session_id
                        and event.get("errors") == [f"No conversation found with session ID: {self.session_id}"]):
                    self.missing_id = self.session_id
            else:
                if self.expected and not self.reported:
                    usage = event.get("modelUsage") or {}
                    if len(usage) == 1:
                        self.reported = next(iter(usage))
                if self._matches_selection():
                    self.text = event.get("result", "")
                elif self.reported:
                    self.error = f"Claude reported {self.reported} for the requested {self.expected}."
                else:
                    self.error = f"Claude did not confirm the selected model {self.expected}."


class Claude(CliParticipant):
    login_args = ("auth", "login", "--claudeai")
    id, label, cli_name, order = "claude", "Claude", "claude", 10
    color, dark_color, fill, dark_fill = "#994727", "#e69b78", "#c66941", "#d68a66"
    default_enabled = True
    search_tool = "WebSearch"
    character = "/static/characters/claude.json"
    reply = ClaudeReply

    def expected_model(self, model_id):
        return model_id if model_id == "claude-opus-5-5" else None

    async def list_models(self):
        return CLAUDE_OPTIONS

    async def usage(self):
        from usage_claude import get_claude_usage
        return await get_claude_usage()

    async def command(self, call, root, framing, transcript, model_id, effort, web_search, images,
                      session_dir, session_id, legacy, credential_links):
        native = session_dir is not None
        target_id = session_id
        model = self.id
        if native and legacy:
            if session_id:
                raise ModelError("Install the verified Claude Code 2.1.280 to resume this session.")
            native = False
        if native:
            private = session_dir / "claude"
            _private_dir(private)
            # This pinned build routes file/keychain credentials and refresh to
            # secure storage separately from its settings and conversation data.
            call.env["CLAUDE_SECURESTORAGE_CONFIG_DIR"] = call.env.get("CLAUDE_CONFIG_DIR", "")
            call.env.update(CLAUDE_CONFIG_DIR=str(private), CLAUDE_CODE_PROJECT_DIR_NAME="transcript")
        try:
            choice, level = resolve_choice(CLAUDE_OPTIONS, "default" if model_id is None else model_id, effort)
        except ValueError as error:
            raise ModelError(str(error)) from error
        if legacy and choice["id"] == "claude-opus-5-5":
            raise ModelError(f"Opus 5.5 requires Claude Code 2.1.280 or later. "
                             f"Install the verified version with {INSTALL['claude']}.")
        await _check_login(call, model)
        args = [*CLAUDE_CONTROL, "-p", "--tools", "WebSearch" if web_search else "", "--permission-mode", "dontAsk",
                "--disable-slash-commands", "--no-chrome",
                "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                "--system-prompt", framing, "--output-format", "stream-json",
                "--verbose", "--include-partial-messages"]
        if native:
            target_id = session_id or str(uuid4())
            args.extend(["--resume" if session_id else "--session-id", target_id])
        else:
            args.append("--no-session-persistence")
        if web_search:
            args.extend(["--allowedTools", "WebSearch"])
        if not legacy:
            args.extend(["--restricted", "--system-prompt-snapshot", "off"])
        if choice["id"] != "default":
            args.extend(["--model", choice["id"]])
        if level != "default":
            args.extend(["--effort", level])
        prompt = transcript
        if images:
            blocks = [{"type": "text", "text": transcript}]
            for image in images:
                blocks.append({"type": "text", "text": f"Image from the user at {image.get('message_time', '')}: {image['name']}"})
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": image["type"], "data": image["data"]}})
            args.extend(["--input-format", "stream-json"])
            prompt = json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}) + "\n"
        return args, prompt, native, target_id


ADAPTER = Claude()
