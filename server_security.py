"""Per-process loopback identity and the private handoff used by the launchers."""
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile

from starlette.responses import JSONResponse
from runtime_paths import user_directory

BIND_HOST = "127.0.0.1"
RUN_ID = re.compile(r"^/api/runs/[a-f0-9]{32}/events$")
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
       "connect-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


def instance_file(port):
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    elif os.name == "nt":
        base = user_directory("LOCALAPPDATA", Path.home() / "AppData" / "Local")
    else:
        base = user_directory("XDG_RUNTIME_DIR", Path.home() / ".cache")
    return base / "diff-chat" / f"instance-{int(port)}.json"


def instance_proof(token, nonce):
    return hmac.digest(token.encode("ascii"), ("diff-instance-v1/" + nonce).encode("ascii"), "sha256").hex()


def read_instance(port):
    try:
        value = json.loads(instance_file(port).read_text(encoding="utf-8"))
        token = value["token"]
        if isinstance(token, str) and TOKEN_PATTERN.fullmatch(token):
            return token
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


class LocalSession:
    def __init__(self):
        self.token = secrets.token_urlsafe(32)
        self.port = None

    def launch_url(self, origin):
        return origin.rstrip("/") + "/#token=" + self.token

    def publish(self, port):
        self.token = secrets.token_urlsafe(32)
        self.port = port
        path = instance_file(port)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as f:
            temporary = Path(f.name)
            json.dump({"token": self.token}, f)
        try:
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def retire(self):
        if self.port and read_instance(self.port) == self.token:
            instance_file(self.port).unlink(missing_ok=True)

    async def guard(self, request, call_next):
        server = request.scope.get("server")
        port = self.port or (server[1] if server else None)
        authority = BIND_HOST if port == 80 else f"{BIND_HOST}:{port}"
        hosts = request.headers.getlist("host")
        origins = request.headers.getlist("origin")
        path = request.scope["path"]
        if hosts != [authority] or (origins and origins != ["http://" + authority]):
            response = JSONResponse({"detail": "Use the local diff window."}, 403)
        elif path.startswith("/api/") and not self.authorized(request, path):
            response = JSONResponse({"detail": "Open diff from its launcher to connect this tab."}, 401)
        elif request.method in {"POST", "PUT", "PATCH"} and request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            response = JSONResponse({"detail": "Expected application/json."}, 415)
        else:
            response = await call_next(request)
        response.headers.update({"Content-Security-Policy": CSP, "Referrer-Policy": "no-referrer",
                                 "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                                 "Cache-Control": "no-cache" if path.startswith("/static/") else "no-store"})
        return response

    def authorized(self, request, path):
        headers = request.headers.getlist("authorization")
        candidates = []
        if len(headers) == 1 and headers[0].startswith("Bearer "):
            candidates = [headers[0][7:]]
        elif not headers and request.method == "GET" and RUN_ID.fullmatch(path):
            # Native EventSource has no request-header option. Only this endpoint accepts a query token.
            candidates = request.query_params.getlist("session")
        return (len(candidates) == 1 and TOKEN_PATTERN.fullmatch(candidates[0]) is not None
                and hmac.compare_digest(candidates[0], self.token))
