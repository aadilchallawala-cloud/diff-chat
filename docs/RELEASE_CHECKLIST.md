# Launch checklist · v0.1.0

Run from the diff-chat source checkout in Bash or zsh. Before the public launch, the maintainer approves the actual demo GIF and confirms the PyPI pending publisher is configured.

- [ ] Confirm the private repository and check CI for the initial commit and any fixes.

  ```sh
  REPO=aadilchallawala-cloud/diff-chat
  gh auth status
  gh repo view "$REPO" --json visibility,url
  gh run list --repo "$REPO" --workflow tests.yml --branch main
  ```

- [ ] Configure a **GitHub** pending publisher on PyPI, then confirm setup. Use the workflow filename by itself. [PyPI pending publisher form](https://pypi.org/manage/account/publishing/) · [PyPI setup guide](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)

  | PyPI field | Value |
  | --- | --- |
  | PyPI Project Name | `diff-chat` |
  | Owner | `aadilchallawala-cloud` |
  | Repository name | `diff-chat` |
  | Workflow name | `publish.yml` |
  | Environment name | `pypi` |

- [ ] Record a fresh demonstration using the [shot list](DEMO_SCRIPT.md). Show the GIF for review. After approval and pending-publisher confirmation, commit the GIF, MP4 and README. Embed the published GIF URL in the release notes. Mention the planned signed desktop app in the notes.

  ```sh
  git add README.md docs/demo.gif docs/demo.mp4 docs/RELEASE_NOTES_v0.1.0.md
  git commit -m "Add the approved diff demo"
  git push origin main
  gh run list --repo "$REPO" --workflow tests.yml --commit "$(git rev-parse HEAD)"
  ```

  Use `gh run watch RUN_ID --repo "$REPO" --exit-status` for that commit. Replace `RUN_ID` with the identifier printed by `gh run list`. All six jobs must pass.

- [ ] Make the repository public, configure its website and topics, and enable Issues, Discussions and private vulnerability reporting.

  ```sh
  gh repo edit "$REPO" --visibility public --accept-visibility-change-consequences
  gh repo edit "$REPO" --homepage "https://pypi.org/project/diff-chat/" --enable-issues --enable-discussions
  gh repo edit "$REPO" --add-topic ai,llm,claude,chatgpt,gemini,ollama,multi-model,chat,local-first,open-source
  gh api --method PUT "repos/$REPO/private-vulnerability-reporting"
  ```

- [ ] Confirm the release notes embed the approved recording, tag the tested commit, and publish the GitHub release. The link below is also suitable for the PyPI README.

  ```md
  ![diff demo](https://raw.githubusercontent.com/aadilchallawala-cloud/diff-chat/v0.1.0/docs/demo.gif)
  ```

  ```sh
  git tag -a v0.1.0 -m "diff v0.1.0"
  git push origin v0.1.0
  gh release create v0.1.0 --repo "$REPO" --verify-tag --title "diff v0.1.0" \
    --notes-file docs/RELEASE_NOTES_v0.1.0.md
  ```

  The GitHub release publishes the notes and links to the source and demo. The Python installation is the supported download for v0.1.0. A signed desktop app is planned.

- [ ] Confirm the publish workflow passed. The build job validates the tag, builds the wheel and source distribution, and checks their metadata. The publish job exchanges its GitHub OIDC identity for a short-lived PyPI credential. [Publishing with a trusted publisher](https://docs.pypi.org/trusted-publishers/using-a-publisher/)

  ```sh
  gh run list --repo "$REPO" --workflow publish.yml --event release --commit "$(git rev-parse 'v0.1.0^{commit}')"
  gh release view v0.1.0 --repo "$REPO" --json url,assets,isDraft
  ```

  Watch the publish run with `gh run watch RUN_ID --repo "$REPO" --exit-status`.

- [ ] Install from PyPI into a fresh pipx home and verify the installed version and entry point.

  ```sh
  FRESH="$(mktemp -d)"
  export PIPX_HOME="$FRESH/pipx" PIPX_BIN_DIR="$FRESH/bin" PIPX_MAN_DIR="$FRESH/man"
  pipx install diff-chat --index-url https://pypi.org/simple
  pipx runpip diff-chat show diff-chat
  "$PIPX_BIN_DIR/diff-chat" --help
  ```
