"""Prepare a fresh library and an empty, fictional conversation for the demo recording."""
import argparse
import asyncio
import os
from pathlib import Path
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, help="Use an empty directory for this recording.")
    parser.add_argument("--launch", action="store_true", help="Open the demo in a separate local browser instance.")
    args = parser.parse_args()
    root = args.directory.expanduser().resolve() if args.directory else Path(tempfile.mkdtemp(prefix="diff-demo-"))
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if any(root.iterdir()):
        parser.error("Choose an empty demo directory. Your existing library is kept.")
    os.environ["TRANSCRIPT_DATA_ROOT"] = str(root)
    # A separate loopback port also gives the demo its own browser storage.
    os.environ["TRANSCRIPT_PORT"] = "0"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import app_preferences
    import private_store
    import storage

    defaults = app_preferences.get()
    private_store.update("application", defaults, {}, private_store.snapshot({})["revision"])
    storage.save(storage.new_chat("The Friday question"))
    print(f"Demo library: {root}", flush=True)
    print("One empty chat, default settings, and no shared notes. Recording prompt: Should a six-person team try a four-day week?", flush=True)
    if args.launch:
        from app import serve
        os.environ.pop("TRANSCRIPT_NO_BROWSER", None)
        try:
            asyncio.run(serve())
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
