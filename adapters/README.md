# Adding a participant

A participant is a Python module in this directory. Copy the structure of `local.py` for a service or `claude.py` for a CLI. Define a `Participant` subclass with a stable lowercase ID matching the filename and export one instance named `ADAPTER`. The registry discovers modules inside the installed package and sorts them by `order` and then ID. Prefix private helper modules with an underscore.

Declare `id`, `label`, `order`, `color` and `dark_color`. Optional attributes include `fill`, `dark_fill`, `character` (the URL of a sprite manifest), `cli_name`, `kind` (`cli` or `http`), `usage_note`, `search_tool` and `default_enabled`. The application uses these values for ordering, controls, setup and presentation. New participants default to off. Adding an adapter never installs its underlying service.

| Method | Contract |
| --- | --- |
| `async detect()` | Return a mapping with `status`, `hint`, and optionally `version`, `path`, `command`, `install_url` or `suggestion`. Use `ready` only when the account or local service can be used. Setup checks must not spend model tokens. |
| `async list_models()` | Return `{"default_model": "...", "models": [...]}`. Each choice supplies `id`, `label`, `efforts` and `default_effort`. Use `["default"]` for an unconfigurable effort and an empty list of models when unavailable. |
| `send(messages, model, reasoning, system, attachments, session_id, **runtime)` | An async iterator yielding visible strings. Accept a speaker-labelled transcript or a list of role/content dictionaries. Prepared image attachments contain a display name, MIME type and base64 image data. The host has already extracted selected text documents into the transcript. Raise `ModelError` for an incomplete reply and reject unsupported attachments explicitly. |
| `resume(session_id)` | Validate an explicit, app-owned session handle before using the provider's resume facility. Sessionless participants inherit a `ResumeUnavailable` implementation. The actual resumed turn streams through `send`. |
| `async usage()` | Return the plan-meter schema used in `plan_usage.py` or `None` if the provider has no such report. |
| `capabilities()` | Return booleans for streaming, sessions, reasoning_levels, web_search, attachments, images and api_fallback. Describe features usable **through this adapter**. Model-specific restrictions can further narrow capabilities. |

`runtime` supplies a timeout, Stop event, optional private session directory and four callbacks. `on_input(count)` records accepted input. `on_session(id)` commits a provider-confirmed session. `on_search(sources)` carries checked citations. `on_final(text)` supplies authoritative final text when a CLI's partial events differ. The host cancels the iterator on timeout or Stop. Close every request or subprocess in a `finally` block. A canceled subprocess must also terminate its children.

The CLI launcher uses an empty working directory and an environment restricted to required values. Recheck the actual executable's help before adopting flags. Block model access to local tools, hooks, external plugins and arbitrary files. Keep account sign-in with the official provider client. Do not persist raw keys, automatically open local file paths mentioned in chat, or enable cloud transport in an adapter labelled local.

Run `python -m unittest discover -s tests` for offline regression tests. `python probe.py` prints actual CLI help. The optional live `python scripts/sandbox_test.py` sends synthetic canary prompts through installed providers and reports skipped providers separately. It uses provider credits and creates no real chat.

## Built-in transports

Adapters can also implement `setup_action(status)` to return a `SetupAction(id, label, argv)` for a specific readiness state. diff shows the label in **Connect models** and rechecks that state before opening the local terminal. Supply the executable and each argument separately. The display-only setup command is a manual alternative.

- Claude and GPT retain their original subscription command profiles. Claude exposes incremental text. The pinned Codex JSON protocol returns completed agent messages. Both support explicit session IDs, attached images, and optional service-hosted web search.
- Gemini uses Antigravity CLI 1.5.20. diff owns its Google profile and launches Google's interactive OAuth from setup. The account catalog supplies all selectable model/effort variants. The CLI's framing is an input prefix. Strict tool permissions deny files, commands, MCP and URL actions. Its headless protocol accepts text. Provider-native history lives in the private Google profile, and each chat keeps its own confirmed conversation ID. Deleting a diff chat does not guarantee erasure of the CLI's private native history. See the [headless protocol](https://antigravity.google/docs/cli/headless/) and [CLI permissions](https://antigravity.google/docs/permissions/?tab=cli).
- Local uses a fixed loopback HTTP connection, ignores proxy variables, and refuses remote-backed models. It discovers installed tags at runtime. Vision requires the selected model to advertise vision. Text is streamed from NDJSON, with no client-side tool execution. It gets the summary and recent turns on each request. `ollama pull gemma3:4b` is an optional starting point, verified in the public catalog. See the [tag API](https://docs.ollama.com/api/tags), [chat API](https://docs.ollama.com/api/chat) and [Gemma 3 4B listing](https://ollama.com/library/gemma3:4b).
