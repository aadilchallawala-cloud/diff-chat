# Changelog

## v0.1.1

- The Mac app checks for signed updates and can install them when you quit. Choose **diff → Check for Updates…** to check now. Install this version manually once if you have v0.1.0.
- Replies can include interactive charts, diagrams and calculators. Adjusting a value happens locally.
- Onboarding finds Claude in npm and Node installations, including installs with a missing global command. An incomplete install gets repair instructions, and signing in uses the copy diff detected.

- Accept Claude Code 2.1.280 or later and Antigravity CLI 1.5.20 or later instead of those exact releases.
- Fix Gemini sign-in on macOS: diff's private Antigravity profile can now reach your login keychain.

## v0.1.0

First public release of diff.

- Start a shared conversation with Claude Code, Codex, Antigravity and installed Ollama models. Select participants with chips or @mentions. Choose a model, reasoning level and role for each participant.
- Continue a round, invite a challenge, combine answers with a participant of your choice, or run a bounded discussion to find agreement. Stop a run at any time.
- Compare two replies side by side and read a cached summary of common ground and disagreements. Larger rounds support choosing a pair.
- Share notes across a library or within one chat. Import a profile from another AI, review each fact and see how much memory it uses. Choose a separate model for summaries and comparisons.
- Resume supported CLI sessions, send new turns incrementally and carry a rolling summary into fresh sessions. View duration, character counts and provider-reported usage.
- Attach supported text, documents and images. Enable provider-hosted web search on compatible participants.
- Edit, retry, branch, pin, rename and search chats. Export Markdown or JSON and import a JSON library.
- Use the Mac Dock app or a local browser. Settings include light and dark themes, type choices, animated characters, reduced-motion support and background notifications.
- Connect and disconnect individual participants at any time. Each local server uses a fresh access token, checks the request origin and host, and limits CLI tool access.
