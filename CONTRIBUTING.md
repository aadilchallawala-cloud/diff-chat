# Contributing to diff

Use Python 3.11 or newer and Node.js 20 or newer for the browser parser tests. From the source checkout, create a virtual environment with `python -m venv .venv`. Activate it with `source .venv/bin/activate` in a POSIX shell or `.venv\Scripts\Activate.ps1` in PowerShell.

```sh
python -m pip install -e .
diff-chat
```

Set `TRANSCRIPT_DATA_ROOT` to an empty directory for private development data. `TRANSCRIPT_PORT` selects a separate loopback port if your regular app is running.

```sh
python -m unittest discover -s tests -v
node --test tests/test_about_you_parser.cjs tests/test_reply_visuals.cjs tests/test_chat_ui_races.cjs
```

The offline tests exercise chat history, resuming and summarizing sessions, participant selection, local-server security and shared memory. Use `scripts/clean_install_test.sh` or `scripts/clean_install_test.ps1` to check a built package in a fresh environment. The optional live check, `python scripts/sandbox_test.py`, uses synthetic prompts and consumes provider allowance.

For a new participant, implement the registry adapter and test discovery, sending, cancellation and unsupported capabilities. Describe the operating systems and provider versions you checked in your pull request. [Adapter interface](adapters/README.md)

Use fictional examples in screenshots, bug reports and fixtures. For private security reports, follow the [security policy](SECURITY.md). Contributions use the [MIT license](LICENSE).
