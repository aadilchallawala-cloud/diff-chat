# CLI adapters

diff uses the official subscription-authenticated clients. Run `python probe.py` to inspect the versions and flags available on your machine. The Python server starts each invocation from an empty temporary workspace, supplies a small environment, and omits API keys and provider endpoint overrides. It checks versions and login before supplying the conversation. Stop and timeout terminate the CLI process group on macOS.

| Capability | Claude Code 2.1.280 | Codex CLI 0.166.0 |
| --- | --- | --- |
| New chat session | `claude -p --session-id UUID`, input on stdin | `codex -a never exec … -` with JSON events, input on stdin |
| Resume | `--resume UUID` | `codex -a never exec resume … UUID -` |
| Task instructions | `--system-prompt` replaces the built-in prompt | `model_instructions_file` points to the short task instructions |
| Output | `--output-format stream-json --verbose --include-partial-messages` streams text deltas | `--json` reports completed assistant items |
| Selected images | Base64 image blocks via `--input-format stream-json` | Repeated `--image` arguments on `exec` and `exec resume` |
| One-off call | `--no-session-persistence` | `--ephemeral` |
| Hosted search | Explicit `WebSearch` allowlist, or `--tools ""` when off | Isolated model profile exposing only live `web_search`, or zero tools when off |
| Subscription | `claude auth login --claudeai` | `codex login` |

## Native conversation state

Each session-capable participant has an independent session history in each chat. Ollama uses a summary plus recent turns. A successful native call must report a valid session ID. The app stores the reference, generation, transcript cursor and last own reply ID in the chat JSON. On the next turn it supplies only unseen public messages, plus the instructions for the current action. Parallel participants read the same snapshot. Sequential participants also read earlier replies from that action. A fresh generation follows a change to shared notes, selected model, effort or search policy. One-off summary and synthesis calls use the shared evidence independently of the participants’ private sessions.

For Claude and Codex, CLI history is stored in private per-generation directories under `chats/.sessions/`. A missing session triggers a bounded fresh start. An ordinary inference failure, timeout or stopped call is surfaced to the user. The app invalidates a session reference before submitting new work so a partly saved response cannot silently reappear on resume. On successful rolling compaction the app saves the summary and invalidates the session references before removing the superseded session directories. Full public messages stay in chat JSON.

The visible character counter measures app-supplied framing and input when written to the CLI. The CLI clients can reconstruct previous conversation turns in the requests they send to their providers. The counter cannot determine billed tokens, cache hits or remaining plan quota. Plan usage bars use each provider’s own reports.

## Provider isolation

Claude runs with safe mode, a restricted permission policy, an explicit tool allowlist and empty MCP configuration. `CLAUDE_CODE_DISABLE_ATTACHMENTS=1` keeps literal `@file` mentions from expanding to file contents. For persistent sessions the adapter gives Claude a private settings and history directory while retaining its subscription credential identity.

Codex uses a read-only sandbox and a separate model profile with local shell, file, agent and connector capabilities removed. The native session path uses the full Responses transport so a resumed call honors the current task instructions and search policy. With file-backed ChatGPT credentials, the isolated Codex home temporarily links the account credential file and refresh lock for the official CLI. The Python app does not parse tokens. The macOS keyring-only compatibility path preserves the account home identity and masks its global instruction files from the subprocess.

The keyring-only Codex path uses bounded, stateless calls. The pinned CLI ties both its Keychain identity and its native rollout directory to the same Codex home. File-backed ChatGPT login supports isolated native resume. The legacy Claude Code 2.1.202 compatibility path also uses one-off calls. Opus 5.5 and Claude native sessions require 2.1.280 or later. Claude Code and Antigravity releases newer than the verified builds are accepted; their tool isolation has not been verified against a loopback provider.

## Uploaded files and usage limits

Only explicit attachments enter the transcript. Text, text-layer PDFs and DOCX document paragraphs are extracted locally. Images use the provider’s native image input, including on resumed turns. A fresh seed includes images from its retained messages. Image data is stored in the private chat JSON and JSON library exports. The browser receives only file metadata in live transcript updates.

Codex reports completed assistant items in this CLI version. The UI shows those items when they arrive. Claude sends partial text events, which the UI groups into small fades. Neither CLI predicts a turn’s share of a five-hour quota. diff can estimate it after observing a change in the provider’s usage meter across completed replies. Other activity on the same account can affect that estimate.

## Verification

On macOS, tests with the pinned CLIs captured three consecutive requests per provider and checked native session continuity, replacement of task instructions and changes between an empty tool list and hosted search. Live app tests used both subscription logins. Both models recalled an earlier fact from the same session, received the other participant’s new reply, and read a user-maintained shared note. Deleting a test chat’s GPT session journal exercised recovery. A Haiku carry-forward summary kept the chat’s ordinary Sonnet and Sol choices intact.

Earlier live exchanges verified Claude Opus 5.5, dated search sources through both subscriptions, and a bounded group discussion that reached explicit agreement. Offline regressions cover context ordering, failed and stopped calls, summary selection, scoped memory, usage accounting, and chat workflows. The primary live Codex login used file-backed credentials. Other operating systems and organization-managed CLI policies have not been exercised end to end.

## Gemini and Local

Gemini uses the official Antigravity CLI with its private library profile, an empty working directory and a restrictive tool policy. The quota reader executes the built-in `/usage` command separately from conversation turns. The interface shows the windows and reset times the account reports. [CLI probe](antigravity-probe.txt) · [Antigravity quota](https://antigravity.google/docs/cli/commands/usage)

Ollama uses its loopback HTTP API. diff verifies that the selected model is installed locally and supplies no tool definitions. The user can configure the context length. Local inference has no subscription meter.
