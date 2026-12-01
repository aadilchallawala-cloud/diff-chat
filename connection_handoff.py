"""Open a participant's interactive setup in a local terminal."""
from dataclasses import dataclass
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

from runtime_paths import cli_path, data_root


@dataclass(frozen=True)
class SetupAction:
    id: str
    label: str
    argv: tuple[str, ...]


def profile_environment():
    overrides = {"TRANSCRIPT_DATA_ROOT": str(data_root()), "PATH": cli_path()}
    for key in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "CLAUDE_SECURESTORAGE_CONFIG_DIR"):
        if os.environ.get(key):
            overrides[key] = os.environ[key]
    if "CLAUDE_CONFIG_DIR" in overrides:
        overrides.setdefault("CLAUDE_SECURESTORAGE_CONFIG_DIR", overrides["CLAUDE_CONFIG_DIR"])
    if getattr(sys, "frozen", False):
        overrides["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return overrides


def open_terminal(action):
    overrides = profile_environment()
    if sys.platform == "darwin":
        # LaunchServices opens Terminal without requesting Apple Events access.
        # Only explicit profile paths and adapter-owned arguments enter this file.
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix="diff-connect-",
                                         suffix=".command", delete=False) as script:
            path = Path(script.name)
            try:
                argv = ["/usr/bin/env", *(f"{k}={v}" for k, v in overrides.items()), *action.argv]
                script.write('#!/bin/sh\n/bin/rm -f "$0"\ncd ' + shlex.quote(tempfile.gettempdir()) +
                             ' || exit 1\nexec ' + shlex.join(argv) + '\n')
                script.flush()
                path.chmod(0o700)
                subprocess.run(["/usr/bin/open", "-a", "Terminal", str(path)], check=True, timeout=10,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        return
    env = os.environ | overrides
    if os.name == "nt":
        subprocess.Popen(action.argv, env=env, cwd=tempfile.gettempdir(),
                         creationflags=subprocess.CREATE_NEW_CONSOLE)
        return
    for terminal, flag in (("x-terminal-emulator", "-e"), ("gnome-terminal", "--"),
                           ("konsole", "-e"), ("xterm", "-e")):
        if binary := shutil.which(terminal):
            subprocess.Popen([binary, flag, *action.argv], env=env, cwd=tempfile.gettempdir(),
                             start_new_session=True)
            return
    raise OSError("No graphical terminal available.")
