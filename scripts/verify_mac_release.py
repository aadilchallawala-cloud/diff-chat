"""Verify the public Sparkle feed and Mac download with the app's pinned public key."""
import base64
from pathlib import Path
import plistlib
import re
import sys
import xml.etree.ElementTree as ET

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def verify(directory):
    info = plistlib.loads((Path(__file__).resolve().parents[1] / "macos/Info.plist").read_bytes())
    key = Ed25519PublicKey.from_public_bytes(base64.b64decode(info["SUPublicEDKey"], validate=True))
    feed = (directory / "appcast.xml").read_bytes()
    content, separator, trailer = feed.rpartition(b"<!-- sparkle-signatures:\n")
    signature = re.fullmatch(rb"edSignature: ([A-Za-z0-9+/=]+)\nlength: ([0-9]+)\n-->\s*", trailer)
    if not separator or not signature or len(content) != int(signature[2]):
        raise ValueError("The feed is missing its signature or has the wrong length.")
    key.verify(base64.b64decode(signature[1], validate=True), content)

    ns = "{http://www.andymatuschak.org/xml-namespaces/sparkle}"
    version = info["CFBundleShortVersionString"]
    items = [item for item in ET.fromstring(content).findall("./channel/item")
             if item.findtext(ns + "version") == info["CFBundleVersion"]
             and item.findtext(ns + "shortVersionString") == version]
    if len(items) != 1:
        raise ValueError("The feed must contain the build and version of the shipped Mac app.")
    archive = directory / "diff-macOS-arm64.dmg"
    releases = info["SUFeedURL"].removesuffix("/latest/download/appcast.xml")
    enclosure = items[0].find("enclosure")
    if enclosure is None or enclosure.get("url") != f"{releases}/download/v{version}/{archive.name}":
        raise ValueError("The update must point to the DMG attached to this release.")
    if archive.stat().st_size != int(enclosure.attrib["length"]):
        raise ValueError("The DMG length differs from its signed feed.")
    key.verify(base64.b64decode(enclosure.attrib[ns + "edSignature"], validate=True), archive.read_bytes())
    print(f"Verified the signed feed and Mac download for diff {version}.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/verify_mac_release.py RELEASE_DIRECTORY")
    verify(Path(sys.argv[1]))
