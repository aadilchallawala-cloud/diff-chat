# diff v0.1.1

**[Download for Mac](https://github.com/aadilchallawala-cloud/diff-chat/releases/download/v0.1.1/diff-macOS-arm64.dmg)** · Apple silicon · macOS 15 or later

If you have v0.1.0, quit diff, open the disk image and drag **diff** into **Applications**. Choose **Replace** and reopen it. Your chats, connections and shared memory live outside the app. If macOS asks you to approve this copy, follow the [first-open instructions](https://github.com/aadilchallawala-cloud/diff-chat#first-open-on-macos).

From v0.1.1 onward, the Mac app checks GitHub daily while it’s open. It verifies the update signature before installation. You can check immediately from **diff → Check for Updates…** or change automatic downloads in **Settings → About**.

- Explore charts, diagrams and calculators directly inside a reply. Moving a slider updates the result locally.
- **Check again** can find Claude after an npm install, even when the global command is missing or an older copy is also installed. If the installation is incomplete, diff shows a repair command.
- Claude Code 2.1.280 and Antigravity CLI 1.5.20 now work with newer stable releases too. Gemini’s sign-in on macOS can reach the login keychain. Thanks to [@alexmtc765](https://github.com/aadilchallawala-cloud/diff-chat/pull/1) for these fixes.

For the browser version installed through pipx, stop the running server, run `pipx upgrade diff-chat`, then start `diff-chat` again. [diff-chat on PyPI](https://pypi.org/project/diff-chat/0.1.1/)
