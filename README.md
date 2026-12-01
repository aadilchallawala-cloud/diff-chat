<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.svg">
  <img src="docs/banner.svg" width="100%" alt="diff">
</picture>

Ask once. Hear from Claude, ChatGPT, Gemini and local models in the same chat — on the plans you already pay for.

[![CI](https://github.com/aadilchallawala-cloud/diff-chat/actions/workflows/tests.yml/badge.svg)](https://github.com/aadilchallawala-cloud/diff-chat/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-536754)](LICENSE)
[![PyPI version](https://img.shields.io/pypi/v/diff-chat)](https://pypi.org/project/diff-chat/)

<!-- I’ll record the real conversation and replace docs/demo.gif before publishing. -->
![Conversation demo](docs/demo.gif)

## Install

For the browser app on macOS, Windows or Linux, use Python 3.11+ with [pipx](https://pipx.pypa.io/stable/installation/). Run the last line in a new terminal if pipx updates your PATH.

```sh
pipx ensurepath
pipx install diff-chat
diff-chat
```

To install from a source checkout, run `pipx install .`. A signed desktop app for Mac is planned.

## Set up participants

Start with any one participant. **Settings → Models → Connect models** shows the supported CLI versions and lets you connect, disconnect or reconnect later. Select a participant’s chip beside the composer to invite them to the next round.

| Participant | Local software | Account or plan | Sign in or start |
| --- | --- | --- | --- |
| Claude | Claude Code | Claude Pro or higher for subscription mode. [Claude Code plans](https://code.claude.com/docs/en/quickstart) | `claude auth login --claudeai` |
| ChatGPT | Codex CLI | Any ChatGPT plan, including Free. [Codex access](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) | `codex login` |
| Gemini | Google Antigravity CLI (`agy`) | An eligible Google account, including the free tier. [Google account eligibility](https://antigravity.google/docs/faq) | **Connect Gemini** or `diff-chat --login-gemini`, then choose Google OAuth |
| Local | Ollama | Free, runs on your computer. [Ollama setup](https://docs.ollama.com/quickstart) | Open Ollama or run `ollama serve`. Install a model with e.g. `ollama pull gemma3:4b`. |

Have Claude Pro? Add a free ChatGPT account for the full experience.

## Features

- **Group chat.** Ask everyone, use @mentions, or choose participants, models, reasoning levels and roles for the next turn.
- **Conversation actions.** Continue the exchange, Find agreement across bounded rounds, Combine answers, or Challenge one reply.
- **Diff view.** Read two replies side by side, with a short comparison of common ground and disagreements.
- **Shared memory.** Keep notes for one chat or all chats. **Import from another AI** lets you review and edit each profile fact before saving.
- **Usage.** See the remaining plan allowance and reset time for each window Claude, ChatGPT and Gemini report. Gemini uses Antigravity’s built-in `/usage`. Local has no plan limits.
- **Chat tools.** Edit, retry, branch, pin and search conversations. Attach documents and supported images, and export Markdown or JSON.
- **Appearance.** Choose light or dark themes, type and accents. Animated participant characters follow the conversation and respect reduced motion.

## How it works

A small server binds to `127.0.0.1` and opens a private URL in your browser or the Mac app. A fresh token protects each server’s API and event streams.

For remote participants, diff starts the official CLI in an empty temporary working directory with its supported read-only or no-tools configuration. Optional web search uses the provider’s tools where available. Local talks to Ollama’s loopback HTTP API and only offers installed, on-device models. Supported CLIs resume a private session and receive the new turns. After a long conversation, a configurable summary model carries decisions and recent context into fresh sessions. [Adapter details](docs/cli-adapters.md)

## Privacy

diff runs on your computer, collects **no telemetry**, and keeps the saved chats, memory and preferences in your local library. **Settings → Data** shows its location. Cloud participants receive the context, selected attachments and shared notes they need to answer. Provider data handling and telemetry settings apply to those requests. Optional API fallback uses a separately billed key in the OS keychain. For on-device inference throughout, choose Local for both replies and summaries. A manual update check contacts GitHub.

## Limitations

- Access depends on each provider’s CLI, account eligibility and terms. Supported versions, available tools and plan limits can change. [Anthropic’s CLI guidance](https://code.claude.com/docs/en/legal-and-compliance) · [OpenAI’s terms](https://openai.com/policies/terms-of-use/) · [Google’s Antigravity terms](https://antigravity.google/terms)
- Cloud replies, summaries and comparisons use plan allowance. Some accounts report only a weekly window. A missing meter means there is no current reading.
- **Find agreement** can use several replies and can end with an unresolved disagreement. The app shows the reply estimate before starting.
- Small local models can lose context or give weaker answers on complex questions. Image support depends on the model. Codex may return its completed message in one event.
- The browser app runs on macOS, Windows and Linux. On Windows, Codex may require Developer Mode to link its local credential file into the isolated CLI session.

Unofficial. Not affiliated with or endorsed by Anthropic, OpenAI, or Google.

## Contributing

See [Contributing](CONTRIBUTING.md) for local setup and tests, the [adapter guide](adapters/README.md) to add a participant, and the [security policy](SECURITY.md) for private reports.

## License

diff is available under the [MIT license](LICENSE). Bundled fonts and libraries retain their [third-party notices](static/vendor/LICENSES.txt). [Character credits](static/characters/CREDITS.md)
