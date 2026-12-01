# diff v0.1.0

Ask once and compare how Claude, ChatGPT, Gemini and local models answer. This is the first public release of diff, an MIT-licensed local group chat.

**[Download for Mac](https://github.com/aadilchallawala-cloud/diff-chat/releases/download/v0.1.0/diff-macOS-arm64.dmg)** · Apple silicon · macOS 15 or later. Open the DMG, drag **diff** into **Applications**, then double-click it there. Apple hasn’t notarized this build. If macOS says it can’t verify diff, click **Done**, open **System Settings → Privacy & Security**, and choose **Open Anyway** for diff. [Step-by-step first-open instructions](https://github.com/aadilchallawala-cloud/diff-chat#first-open-on-macos)

![Claude and ChatGPT reach agreement in diff](https://raw.githubusercontent.com/aadilchallawala-cloud/diff-chat/v0.1.0/docs/demo.gif)

- Invite participants with @mentions, assign roles, choose each model and reasoning level, then continue, challenge, combine or look for agreement.
- Compare a round side by side, including where participants agree and where their reasoning differs.
- Branch and edit conversations. Bring attachments and shared memory, including a reviewed profile imported from another AI.
- Check the plan windows each provider reports. Gemini reads the official Antigravity CLI’s usage command. Ollama runs locally.
- Choose a lightweight summary model, resume supported CLI sessions and keep your library on your computer.
- Switch themes or enable the illustrated participants, including Gemini’s new periwinkle snail.

For the browser version on macOS, Windows or Linux, install with `pipx install diff-chat` on Python 3.11 or later, then run `diff-chat`. In either version, open **Settings → Models → Connect models** to connect your first participant.

Cloud participants receive the selected chat context through your account. Provider limits apply, and a multi-round discussion can end without agreement. The [README](https://github.com/aadilchallawala-cloud/diff-chat#readme) covers setup, privacy and provider limits.
