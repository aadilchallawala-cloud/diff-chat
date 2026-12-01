#!/bin/sh
# Test a local checkout, .whl or .tar.gz in a disposable environment.
# PYTHON selects the Python 3.11+ interpreter. No provider accounts are used.
set -eu
root=$(CDPATH= cd -P "$(dirname "$0")/.." && pwd)
python_exe=${PYTHON:-python3}
case "${1:-$root}" in
    /*) package=${1:-$root} ;;
    *) package=$PWD/$1 ;;
esac
if [ "$#" -gt 1 ] || [ ! -e "$package" ]; then
    echo 'Usage: scripts/clean_install_test.sh [local-package-or-checkout]' >&2
    exit 2
fi
stage=$(mktemp -d "${TMPDIR:-/tmp}/diff-clean.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
trap 'exit 1' HUP INT TERM
"$python_exe" -m venv "$stage/venv"
"$stage/venv/bin/python" -m pip --disable-pip-version-check install "$package"
"$stage/venv/bin/python" -m pip check
cd "$stage"
"$stage/venv/bin/python" -I "$root/tests/check_installed.py"
