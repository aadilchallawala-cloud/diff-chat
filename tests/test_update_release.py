"""Keep the shipped app, the package and the update checker on the same release."""
import base64
from pathlib import Path
import plistlib
import tomllib
import unittest
from unittest.mock import AsyncMock, patch

import httpx
import app_preferences


class UpdateTests(unittest.IsolatedAsyncioTestCase):
    def test_mac_and_browser_share_the_release_version(self):
        root = Path(__file__).resolve().parents[1]
        bundle = plistlib.loads((root / "macos/Info.plist").read_bytes())
        package = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(bundle["CFBundleShortVersionString"], package["project"]["version"])
        self.assertEqual(app_preferences.VERSION, package["project"]["version"])
        self.assertGreater(int(bundle["CFBundleVersion"]), 1)
        self.assertEqual(len(base64.b64decode(bundle["SUPublicEDKey"], validate=True)), 32)
        self.assertTrue(bundle["SURequireSignedFeed"])
        self.assertTrue(bundle["SUVerifyUpdateBeforeExtraction"])
        self.assertEqual(bundle["SUFeedURL"], "https://github.com/aadilchallawala-cloud/diff-chat/releases/latest/download/appcast.xml")

    async def test_browser_only_offers_a_newer_release(self):
        repo = "example/diff"
        request = httpx.Request("GET", f"https://api.github.com/repos/{repo}/releases/latest")
        for tag, available in [("v0.1.0", False), ("v1.2.3", False), ("v1.10.0", True)]:
            response = httpx.Response(200, request=request, json={"tag_name": tag})
            with (self.subTest(tag=tag), patch.object(app_preferences, "VERSION", "1.2.3"),
                  patch.object(app_preferences, "get", return_value={"repository": repo}),
                  patch.object(httpx.AsyncClient, "get", AsyncMock(return_value=response))):
                result = await app_preferences.check_update()
                self.assertEqual(bool(result["url"]), available)
                if available:
                    self.assertIn(tag, result["message"])
