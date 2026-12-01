"""Console entry point for a browser window connected to this user's local instance."""
import asyncio
import hmac
import json
import os
import secrets
import sys
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import webbrowser

from server_security import BIND_HOST, instance_proof, read_instance


class DirectOnly(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def open_window(url):
    """Use the platform browser, or show a private link in an interactive terminal."""
    if os.getenv("TRANSCRIPT_NO_BROWSER") != "1":
        try:
            if webbrowser.open(url):
                return
        except (OSError, webbrowser.Error):
            pass
    if sys.stdout.isatty():
        print("Private launch link: " + url, flush=True)


def existing_url(port):
    token = read_instance(port)
    if not token:
        return None
    origin = f"http://{BIND_HOST}:{port}/"
    client = build_opener(ProxyHandler({}), DirectOnly())
    nonce = secrets.token_hex(16)
    try:
        with client.open(origin + "instance-proof/" + nonce, timeout=2) as response:
            proof = json.loads(response.read(512))
        if not isinstance(proof, dict) or not isinstance(proof.get("proof"), str):
            return None
        if not hmac.compare_digest(instance_proof(token, nonce).encode("ascii"), proof["proof"].encode("utf-8")):
            return None
        req = Request(origin + "api/setup/ping", headers={"Authorization": "Bearer " + token})
        with client.open(req, timeout=2) as response:
            state = json.loads(response.read(2048))
        if isinstance(state, dict) and state.get("application") == "diff" and state.get("protocol") == 2 and not state.get("closing"):
            return origin + "#token=" + token
    except (OSError, URLError, ValueError):
        pass
    return None


def login_args(args):
    """Run an adapter's interactive account setup only when explicitly requested."""
    if len(args) == 1 and args[0].startswith("--login-"):
        from importlib import import_module
        from adapters import REGISTRY
        provider = args[0][len("--login-"):]
        if provider in REGISTRY:
            login = getattr(import_module("adapters." + provider), "login", None)
            if callable(login):
                return login() or 0
        raise SystemExit("Interactive account setup is unavailable for this participant.")
    return None


def main():
    if sys.argv[1:]:
        code = login_args(sys.argv[1:])
        if code is not None:
            return code
        if sys.argv[1:] in (["--help"], ["-h"]):
            print("Usage: diff-chat [--login-gemini]\nOpens diff on this computer.")
            return 0
        raise SystemExit("Unknown option. Run diff-chat --help.")
    from app import serve

    port = int(os.getenv("TRANSCRIPT_PORT", "8765"))
    url = existing_url(port)
    if url:
        open_window(url)
        return
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
