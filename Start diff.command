#!/bin/sh
# Open from Finder or run from a terminal. All dependencies stay inside the app.
set -eu
cd -P "$(dirname "$0")"
PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"
export PATH
runtime=""
for candidate in .venv/bin/python python3 python3.14 python3.13 python3.12 python3.11; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
        runtime="$candidate"
        break
    fi
done
if [ -z "$runtime" ]; then
    echo 'Install Python 3.11 or later from python.org, then open Start diff again.' >&2
    exit 1
fi
if [ ! -d .venv ]; then
    echo 'Preparing diff for the first launch…'
    "$runtime" -m venv .venv
fi
if ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo 'The .venv folder needs Python 3.11 or later. Move it aside, then open Start diff again.' >&2
    exit 1
fi
if ! .venv/bin/python - <<'PY'
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path
import sys
try:
    for line in Path('requirements.txt').read_text().splitlines():
        name, expected = line.split('==')
        if version(name) != expected:
            sys.exit(1)
except PackageNotFoundError:
    sys.exit(1)
PY
then
    .venv/bin/python -m pip --disable-pip-version-check install -r requirements.txt
fi
exec .venv/bin/python diff_launcher.py
