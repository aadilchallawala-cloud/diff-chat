"""Print the installed clients' help and versions without making model requests."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from runtime_paths import cli_path, find_cli

COMMANDS = (
    ("claude", "--help"), ("codex", "exec", "--help"), ("codex", "exec", "resume", "--help"),
    ("claude", "--version"), ("codex", "--version"),
    ("claude", "auth", "--help"), ("codex", "--help"),
    ("claude", "auth", "login", "--help"), ("claude", "auth", "status", "--help"),
    ("codex", "login", "--help"), ("codex", "features", "list"),
    ("codex", "debug", "models", "--help"),
)

REQUIRED_HELP = {
    ("claude", "--help"): ("--session-id", "--resume", "--system-prompt", "--system-prompt-snapshot",
                           "--tools", "--input-format", "--restricted", "--safe-mode", "--strict-mcp-config"),
    ("codex", "exec", "--help"): ("--strict-config", "--ignore-user-config", "--ignore-rules",
                                  "--sandbox", "--ephemeral", "--json", "--image"),
    ("codex", "exec", "resume", "--help"): ("[SESSION_ID]", "[PROMPT]", "read from stdin", "--json", "--image"),
}

VERIFIED_PROFILES = {
    "2.1.280 (Claude Code)": (
        "Claude replaces its coding prompt with --system-prompt on every turn. "
        "--system-prompt-snapshot off also refreshes it on resume. A short vendor identity remains. "
        "An empty --tools list removes model tools. Safe mode, restricted mode, disabled attachments "
        "and an empty strict MCP configuration keep local integrations out. Search-enabled turns allow only WebSearch."
    ),
    "codex-cli 0.166.0": (
        "Codex replaces its coding instructions using model_instructions_file. For native sessions, "
        "Full Responses keeps the current developer prompt when resuming the same model. "
        "The app supplies a sanitized model catalog and disables local features, including shell, patch and file tools. "
        "Search-off requests have zero tools. Search-on requests have only the provider's live web search."
    ),
}


def antigravity_report(binary=None):
    """Print the standalone client's version, full help and headless capability findings."""
    binary = binary or find_cli("agy")
    print("Google Antigravity CLI probe")
    print("Executable: agy" if binary else "Executable: agy (not found)")
    if not binary:
        print("Install the standalone CLI from https://antigravity.google/docs/getting-started?tab=cli")
        return 1
    binary = str(Path(binary).absolute())
    with tempfile.TemporaryDirectory(prefix="diff-agy-help-") as scratch:
        root = Path(scratch)
        cwd, clean = root / "workspace", root / "profile"
        cwd.mkdir()
        clean.mkdir()
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "PATHEXT") if k in os.environ}
        env.update(HOME=str(clean), USERPROFILE=str(clean), XDG_CONFIG_HOME=str(clean / ".config"),
                   APPDATA=str(clean / "Roaming"), LOCALAPPDATA=str(clean / "Local"), NO_COLOR="1",
                   AGY_CLI_DISABLE_AUTO_UPDATE="true", TMPDIR=scratch, TEMP=scratch, TMP=scratch)
        commands = (("--version",), ("--help",), ("--print", "--help"), ("help", "print"),
                    ("help", "exec"), ("models", "--help"), ("conversations", "--help"))
        outputs = {}
        for args in commands:
            print("\n$ agy " + " ".join(args), flush=True)
            try:
                proc = subprocess.run([binary, *args], cwd=cwd, env=env,
                                      stdin=subprocess.DEVNULL, capture_output=True,
                                      text=True, errors="replace", timeout=12)
            except (OSError, subprocess.TimeoutExpired) as exc:
                print(f"Could not run the probe ({type(exc).__name__}).")
                return 1
            output = (proc.stdout + proc.stderr).rstrip().replace(scratch, "<temporary directory>")
            print(output)
            print(f"[exit {proc.returncode}]")
            outputs[args] = (proc.returncode, output)
        version = outputs[("--version",)][1]
        helptext = outputs[("--help",)][1]
        checks = ("--print", "--input-format", "--output-format", "--conversation", "--model",
                  "--settings", "--sandbox", "--mode", "--disable-slash-commands", "--print-timeout")
        missing = [name for name in checks if name not in helptext]
        from adapters._cli import at_least
        from adapters.gemini import MINIMUM_VERSION
        if not at_least(version.strip(), MINIMUM_VERSION) or missing:
            print("\nUnverified CLI profile. Version:", version, "Missing options:", missing or "none")
            return 1
        from adapters.gemini import policy_args
        # Empty stdin and a fresh, signed-out home exercise the real argument
        # parser without submitting a prompt or starting an OAuth session.
        print("\nChecking diff’s sign-in and chat settings with the installed parser.")
        try:
            parsed = subprocess.run([binary, *policy_args(), "--disable-slash-commands",
                                     "--input-format", "stream-json", "--output-format", "stream-json",
                                     "--print-timeout", "2s"], cwd=cwd, env=env, input="",
                                    capture_output=True, text=True, errors="replace", timeout=8)
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"Could not verify settings ({type(exc).__name__}).")
            return 1
        if "--settings:" in parsed.stderr or "authentication required" not in parsed.stderr.lower():
            print("Policy validation failed:", parsed.stderr.strip()[:500])
            return 1
        print("Accepted the complete policy and reached authentication with zero prompts.")
    print("""
Observed interface and integration decisions for agy 1.5.20

• Standalone agy is separate from the Antigravity desktop launcher. Print mode lives at the top level.
• Run agy interactively and choose personal Google OAuth. Free, Pro and Ultra accounts may sign in.
  In diff choose Connect models → Connect Gemini. It launches the official CLI in diff's private profile.
• -p/--print runs a single prompt. For private transcript input, send a user event on stdin using
  --input-format stream-json and --output-format stream-json. Print outputs include text, JSON and NDJSON.
• agy models lists account choices as a slug and display name. --model selects an exact choice.
  --effort is advertised. diff resolves each reasoning level to an explicitly listed model variant.
• --conversation <id> resumes a specific conversation. --continue would select the most recent one.
  diff associates an explicit conversation ID with a single chat generation.
• --sandbox restricts terminal execution. There is no advertised switch to remove every tool or replace
  the system prompt. diff uses --mode plan, strict permissions, explicit wildcard deny rules for files,
  shell, URLs and MCP, and --disable-slash-commands. User framing is provided as text.
• diff creates an empty working directory, uses a dedicated private Google profile, sets the CLI timeout
  and cancels the process tree on Stop. This profile uses the CLI's own sign-in and credential storage.
• Headless NDJSON supports text and text blocks. Selected text and extracted document contents can
  enter the transcript. diff does not grant file-reading tools or forward images to this adapter.
• The standalone built-in 'agy -p /usage --output-format json' returns grouped quota windows,
  remaining fractions and reset times, with zero model turns. Each account's windows can differ.
  Only this fixed quota query enables slash commands. Google web tools stay disabled in chats.

Google authentication guide: https://antigravity.google/docs/install?tab=cli
Headless protocol: https://antigravity.google/docs/cli/headless/
Permission rules: https://antigravity.google/docs/permissions/?tab=cli
Settings schema: https://antigravity.google/schemas/v1/settings.json
""")
    return 0


def main():
    if sys.argv[1:] == ["--antigravity"]:
        return antigravity_report()
    if sys.argv[1:]:
        print("Usage: python probe.py [--antigravity]")
        return 2
    google = antigravity_report()
    for name in ("claude", "codex"):
        print(f"{name} executable: {find_cli(name) or 'not installed'}", flush=True)
    missing = False
    help_checks = {}
    versions = []
    for command in COMMANDS:
        print(f"\n$ {' '.join(command)}", flush=True)
        binary = find_cli(command[0])
        if not binary:
            print(f"Missing executable: {command[0]}")
            missing = True
            continue
        try:
            with tempfile.TemporaryDirectory(prefix="transcript-probe-") as cwd:
                # Even help and catalog commands can initialize per-user state.
                # Use an empty workspace, home and credential namespace for this probe.
                root = Path(cwd)
                workspace = root / "workspace"
                workspace.mkdir()
                codex = root / "codex"
                codex.mkdir()
                env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "PATHEXT")
                       if key in os.environ}
                env['PATH'] = cli_path()
                env.update(HOME=cwd, USERPROFILE=cwd, XDG_CONFIG_HOME=cwd, CODEX_HOME=str(codex),
                           CLAUDE_CONFIG_DIR=str(root / "claude"), CLAUDE_SECURESTORAGE_CONFIG_DIR=str(root / "claude"),
                           CLAUDE_CODE_SAFE_MODE="1", DISABLE_AUTOUPDATER="1", NO_COLOR="1",
                           CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
                result = subprocess.run(
                    [str(Path(binary).absolute()), *command[1:]],
                    cwd=workspace, stdin=subprocess.DEVNULL, env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, errors="replace", timeout=20,
                )
            print(result.stdout.rstrip())
            missing |= result.returncode != 0
            if command[1:] == ("--version",) and not result.returncode:
                versions.append(result.stdout.strip())
            if command in REQUIRED_HELP:
                help_checks[command] = [flag for flag in REQUIRED_HELP[command] if flag not in result.stdout]
        except (OSError, subprocess.TimeoutExpired) as error:
            print(f"Probe failed: {error}")
            missing = True
    print("\nSession and isolation capabilities advertised by these clients:")
    for command, required in REQUIRED_HELP.items():
        absent = help_checks.get(command, required)
        findings = "missing " + ", ".join(absent) if absent else "present: " + ", ".join(required)
        print(f"  {' '.join(command)}: {findings}")
        missing |= bool(absent)
    print("\nPreviously verified with the app's loopback request fixtures, by installed version:")
    for version in versions:
        print(f"  {version}. {VERIFIED_PROFILES.get(version, 'No recorded profile for this build.')}")
    return int(missing or google)


if __name__ == "__main__":
    raise SystemExit(main())
