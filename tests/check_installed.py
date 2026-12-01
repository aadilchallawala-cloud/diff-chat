"""Exercise the installed console script from outside the checkout, without contacting providers."""
import json
from importlib.metadata import version
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


def check(directory):
    home = directory / "home"
    home.mkdir()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with patch.dict(os.environ, {
        "HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home / "Local"),
        "XDG_RUNTIME_DIR": str(home / "run"), "TRANSCRIPT_DATA_ROOT": str(directory / "private data"),
        "TRANSCRIPT_NO_BROWSER": "1", "TRANSCRIPT_PORT": str(port),
    }):
        from adapters import REGISTRY
        from adapters.gemini import login_command
        from runtime_paths import RESOURCE_ROOT
        from server_security import read_instance
        assert RESOURCE_ROOT.name == "diff_chat_assets", "run against an installed wheel"
        assert set(REGISTRY) >= {"claude", "gpt", "gemini", "local"}
        if os.name != "nt":
            argv = shlex.split(login_command())
            assert Path(argv[-2]).is_file(), "packaged sign-in script is missing"
            assert "TRANSCRIPT_DATA_ROOT=" + str((directory / "private data").resolve()) in argv
        suffix = ".exe" if os.name == "nt" else ""
        entry = Path(sys.executable).parent / ("diff-chat" + suffix)
        if not entry.is_file():
            # A system Python installation may use a separate scripts directory.
            import sysconfig
            entry = Path(sysconfig.get_path("scripts")) / ("diff-chat" + suffix)
        assert entry.is_file(), "installed console entry point is missing"
        subprocess.run([entry, "--help"], cwd=directory, check=True, timeout=20)
        server = subprocess.Popen([entry], cwd=directory)
        opener = build_opener(ProxyHandler({}))
        origin = f"http://127.0.0.1:{port}"

        def fetch(path, token=None, extra=None):
            headers = {"Authorization": "Bearer " + token} if token else {}
            headers.update(extra or {})
            req = Request(origin + path, headers=headers)
            with opener.open(req, timeout=4) as response:
                return response.read()

        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError(f"diff exited during startup ({server.returncode})")
                token = read_instance(port)
                if token:
                    try:
                        if json.loads(fetch("/api/setup/ping", token))["application"] == "diff":
                            break
                    except (OSError, URLError):
                        pass
                time.sleep(.1)
            else:
                raise RuntimeError("installed diff did not become ready")
            assert b"/static/session.js" in fetch("/")
            for group in ("static", "prompts"):
                expected = Path(__file__).resolve().parents[1] / group
                installed = RESOURCE_ROOT / group
                files = [p for p in expected.rglob("*") if p.is_file() and not p.name.startswith(".")]
                assert files, f"source assets missing: {group}"
                for source in files:
                    assert (installed / source.relative_to(expected)).read_bytes() == source.read_bytes(), source.name
            profile = json.loads(fetch("/api/settings/memory/import", token))
            assert profile["prompt"] == (RESOURCE_ROOT / "prompts/about_you_export.md").read_text(encoding="utf-8").rstrip("\n")
            assert profile["limit"] == 4000 and not profile["replace"]
            for adapter in REGISTRY.values():
                if adapter.character:
                    manifest = json.loads(fetch(adapter.character))
                    png = adapter.character.rsplit("/", 1)[0] + "/" + manifest["atlas"]["png"]
                    assert fetch(png).startswith(b"\x89PNG\r\n\x1a\n"), adapter.id
            events = "/api/runs/" + "0" * 32 + "/events"
            for path, bearer, extra, code in [
                ("/api/settings", None, {}, 401), ("/api/settings", "incorrect", {}, 401),
                ("/api/settings", token, {"Host": "example.invalid"}, 403),
                ("/api/settings", token, {"Origin": "https://example.invalid"}, 403),
                (events, None, {}, 401), (events + "?session=incorrect", None, {}, 401),
            ]:
                try:
                    fetch(path, bearer, extra)
                except HTTPError as error:
                    assert error.code == code, (path, error.code)
                else:
                    raise AssertionError("boundary accepted request: " + path)
            settings = json.loads(fetch("/api/settings", token, {"Origin": origin}))
            assert settings["value"]["display_name"] == "you"
            assert settings["version"] == version("diff-chat")
            subprocess.run([entry], cwd=directory, check=True, timeout=10)
            assert server.poll() is None, "second launch must reuse the running instance"
        finally:
            if server.poll() is None:
                if os.name == "nt":
                    # The Windows console-script launcher may have a Python child.
                    subprocess.run([Path(os.environ["SYSTEMROOT"]) / "System32" / "taskkill.exe",
                                    "/pid", str(server.pid), "/t", "/f"], check=True)
                else:
                    server.terminate()
                server.wait(timeout=20)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="diff-installed-") as temporary:
        check(Path(temporary))
    print("PASS: installed diff-chat, bundled assets, authenticated API, SSE token guard, Host/Origin validation, second launch and shutdown.")
