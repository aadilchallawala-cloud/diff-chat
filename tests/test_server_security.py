import os
import asyncio
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

import app
import server_security as security


class ServerBoundaryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.session = app.app.state.security
        self.enterContext(patch.object(self.session, "port", 9234))
        self.origin = "http://127.0.0.1:9234"
        self.bearer = {"Authorization": "Bearer " + self.session.token}

    async def get(self, path, headers=None):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url=self.origin) as client:
            return await client.get(path, headers=headers or {})

    async def test_server_binds_ipv4_loopback_even_with_external_host_env(self):
        with patch.dict(os.environ, TRANSCRIPT_PORT="0", HOST="0.0.0.0"):
            def inspect_bind(_sock, address):
                self.assertEqual(address, ("127.0.0.1", 0))
                raise OSError("observed bind")
            with patch.object(socket.socket, "bind", inspect_bind), self.assertRaisesRegex(SystemExit, "observed bind"):
                await app.serve()

    async def test_each_api_route_requires_session_and_sse_reconnects_authenticated(self):
        for route in app.app.routes:
            path = getattr(route, "path", "")
            if path.startswith("/api/"):
                self.assertEqual((await self.get(path)).status_code, 401, path)
        ping = "/api/setup/ping"
        self.assertEqual((await self.get(ping, self.bearer)).status_code, 200)
        self.assertEqual((await self.get(ping + "?session=" + self.session.token)).status_code, 401)
        path = "/api/runs/" + "0"*32 + "/events"
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            self.assertEqual((await self.get(path, headers)).status_code, 401)
        self.assertEqual((await self.get(path+"?session="+self.session.token)).status_code, 404)

    async def test_requires_exact_origin_and_host_including_port(self):
        for headers in ({"Host": "example.test:9234"}, {"Host": "127.0.0.1:9235"},
                        {"Origin": "null"}, {"Origin": "http://example.test"},
                        {"Origin": "http://127.0.0.1:9235"}):
            self.assertEqual((await self.get("/api/setup/ping", self.bearer | headers)).status_code, 403)
        ok = await self.get("/api/setup/ping", self.bearer | {"Origin": self.origin})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.headers["referrer-policy"], "no-referrer")
        self.assertEqual(ok.headers["cache-control"], "no-store")

    async def test_completed_stream_checks_token_on_each_connection(self):
        run_id = "a" * 32
        path = "/api/runs/" + run_id + "/events"
        finished = SimpleNamespace(done=True, changed=asyncio.Event(), snapshot=lambda: {"done": True})
        with patch.dict(app.runs, {run_id: finished}):
            for _ in range(2):
                stream = await self.get(path + "?session=" + self.session.token)
                self.assertEqual(stream.status_code, 200)
                self.assertIn("text/event-stream", stream.headers["content-type"])
                self.assertIn('event: state\ndata: {"done":true}', stream.text)
                self.assertEqual((await self.get(path)).status_code, 401)

    def test_browser_unavailable_only_displays_the_launch_link_in_a_terminal(self):
        import diff_launcher
        url = self.session.launch_url(self.origin)
        with (patch.dict(os.environ, TRANSCRIPT_NO_BROWSER="0"),
              patch.object(diff_launcher.webbrowser, "open", return_value=False),
              patch("builtins.print") as output):
            with patch.object(diff_launcher.sys.stdout, "isatty", return_value=False):
                diff_launcher.open_window(url)
                output.assert_not_called()
            with patch.object(diff_launcher.sys.stdout, "isatty", return_value=True):
                diff_launcher.open_window(url)
                self.assertIn(url, output.call_args.args[0])

    def test_private_launch_record_rotates_and_only_owner_removes_it(self):
        with TemporaryDirectory() as temp, patch.object(security, "instance_file", return_value=Path(temp)/"session.json"):
            first, second = security.LocalSession(), security.LocalSession()
            first.publish(9234)
            self.assertTrue(first.launch_url(self.origin).endswith("/#token="+security.read_instance(9234)))
            if os.name != "nt":
                self.assertEqual(security.instance_file(9234).stat().st_mode & 0o777, 0o600)
            second.publish(9234)
            self.assertNotEqual(first.token, second.token)
            first.retire()
            self.assertEqual(security.read_instance(9234), second.token)
            second.retire()
            self.assertIsNone(security.read_instance(9234))

    async def test_launchers_verify_the_listener_before_sending_the_bearer(self):
        from io import BytesIO
        from unittest.mock import Mock
        import json
        import diff_launcher
        fake = Mock()
        fake.open.side_effect = lambda url, timeout: BytesIO(b'{"proof":"incorrect"}')
        with patch.object(diff_launcher, "read_instance", return_value=self.session.token), patch.object(diff_launcher, "build_opener", return_value=fake):
            self.assertIsNone(diff_launcher.existing_url(9234))
        fake.open.assert_called_once()
        self.assertIsInstance(fake.open.call_args.args[0], str)
        nonce = "a"*32
        response = await self.get("/instance-proof/" + nonce)
        self.assertEqual(response.json(), {"proof": security.instance_proof(self.session.token, nonce)})
        self.assertNotIn(self.session.token, response.text)
