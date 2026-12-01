# diff v0.1.0

Ask once and compare how Claude, ChatGPT, Gemini and local models answer. This is the first public release of diff, an MIT-licensed local group chat.

![Claude and ChatGPT reach agreement in diff](https://raw.githubusercontent.com/aadilchallawala-cloud/diff-chat/v0.1.0/docs/demo.gif)

- Invite participants with @mentions, assign roles, choose each model and reasoning level, then continue, challenge, combine or look for agreement.
- Compare a round side by side, including where participants agree and where their reasoning differs.
- Branch and edit conversations. Bring attachments and shared memory, including a reviewed profile imported from another AI.
- Check the plan windows each provider reports. Gemini reads the official Antigravity CLI’s usage command. Ollama runs locally.
- Choose a lightweight summary model, resume supported CLI sessions and keep your library on your computer.
- Switch themes or enable the illustrated participants, including Gemini’s new periwinkle snail.

A signed desktop app for Mac is planned. This release ships the browser app for macOS, Windows and Linux.

Install with `pipx install diff-chat` on Python 3.11 or later, then run `diff-chat`. Open **Settings → Models → Connect models** to connect your first participant.

Cloud participants receive the selected chat context through your account. Provider limits apply, and a multi-round discussion can end without agreement. The [README](https://github.com/aadilchallawala-cloud/diff-chat/blob/v0.1.0/README.md) covers setup, privacy and provider limits.
