#!/bin/bash
# Build the Apple silicon app and drag-to-Applications disk image on macOS.
set -euo pipefail
release=false
if [[ $# == 1 && $1 == --release ]]; then
    release=true
elif [[ $# != 0 ]]; then
    echo 'Usage: ./macos/build.sh [--release]' >&2
    exit 2
fi
root=$(cd "$(dirname "$0")/.." && pwd -P)
work=${TRANSCRIPT_BUILD_DIR:-"$root/build/macos-arm64"}
out=${TRANSCRIPT_DMG_DIR:-"$root/dist"}
if [[ $(uname -s) != Darwin || $(uname -m) != arm64 ]]; then
    echo 'Use an Apple silicon Mac running macOS 15 or later to build diff.' >&2
    exit 1
fi
mkdir -p "$work" "$out"
work=$(cd "$work" && pwd -P)
out=$(cd "$out" && pwd -P)
runtime=${PYTHON:-python3.13}
if ! "$runtime" -c 'import platform,sys; sys.exit(sys.version_info[:2] != (3,13) or platform.machine() != "arm64")'; then
    echo 'Builds require an arm64 Python 3.13 installation.' >&2
    exit 1
fi
if [[ ! -x "$work/venv/bin/python" ]]; then "$runtime" -m venv "$work/venv"; fi
py="$work/venv/bin/python"
"$py" -m pip --disable-pip-version-check install --only-binary=:all: -r "$root/requirements.txt" -r "$root/macos/build-requirements.txt"
stage=$(mktemp -d "$work/stage.XXXXXX")
trap 'rm -rf "$stage"' EXIT
sparkle_version=2.10.1
sparkle_digest=1a856d2a9edb8e628de88121d7be04cf0e2167f8641650b78fca00b14244cf27
archive="$work/Sparkle-$sparkle_version.tar.xz"
if [[ ! -f "$archive" ]] || [[ "$(shasum -a 256 "$archive" | cut -d ' ' -f 1)" != "$sparkle_digest" ]]; then
    curl --fail --silent --show-error --location --retry 3 --proto '=https' --proto-redir '=https' \
        "https://github.com/sparkle-project/Sparkle/releases/download/$sparkle_version/Sparkle-$sparkle_version.tar.xz" -o "$stage/sparkle.tar.xz"
    [[ "$(shasum -a 256 "$stage/sparkle.tar.xz" | cut -d ' ' -f 1)" == "$sparkle_digest" ]] || { echo 'Sparkle checksum mismatch.' >&2; exit 1; }
    mv "$stage/sparkle.tar.xz" "$archive"
fi
sparkle="$stage/sparkle"
mkdir "$sparkle"
tar -xf "$archive" -C "$sparkle"
version=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$root/macos/Info.plist")
if $release; then
    signing_account=org.transcriptchat.Transcript.diff-releases
    public_key=$("$sparkle/bin/generate_keys" --account "$signing_account" -p)
    expected=$(/usr/libexec/PlistBuddy -c 'Print :SUPublicEDKey' "$root/macos/Info.plist")
    [[ "$public_key" == "$expected" ]] || { echo 'This Mac needs the diff release signing key in Keychain.' >&2; exit 1; }
fi
identity=${TRANSCRIPT_SIGN_IDENTITY:-}
freeze_sign=()
if [[ -n "$identity" ]]; then freeze_sign+=(--codesign-identity "$identity"); fi
# Reusing the analysis cache speeds up repeat builds. The distribution directory is fresh every time.
# The generated spec runs collect_submodules before Analysis adds the entry point directory.
# Make the source package visible even when this script is launched from another folder.
PYTHONPATH="$root" "$py" -m PyInstaller --noconfirm --onedir --name diff-server --target-architecture arm64 \
    --workpath "$work/freeze" --distpath "$stage/server" --specpath "$work" \
    --add-data "$root/static:static" --add-data "$root/settings.json:." --add-data "$root/prompts:prompts" \
    --collect-submodules adapters --hidden-import keyring.backends.macOS --copy-metadata keyring --recursive-copy-metadata fastapi --recursive-copy-metadata uvicorn \
    --exclude-module tkinter --exclude-module pytest --exclude-module IPython \
    --exclude-module setuptools --exclude-module pip --exclude-module _curses \
    ${freeze_sign[@]+"${freeze_sign[@]}"} "$root/app.py"
app="$stage/volume/diff.app"
resources="$app/Contents/Resources"
mkdir -p "$resources" "$app/Contents/MacOS"
mkdir "$app/Contents/Frameworks"
ditto "$sparkle/Sparkle.framework" "$app/Contents/Frameworks/Sparkle.framework"
cp "$root/macos/Info.plist" "$app/Contents/Info.plist"
cp "$root/macos/diff.icns" "$resources/diff.icns"
mv "$stage/server/diff-server" "$resources/server"
"$py" "$root/macos/notices.py" "$root" "$resources/Licenses"
cp "$sparkle/LICENSE" "$resources/Licenses/Sparkle.txt"
xcrun clang -arch arm64 -mmacosx-version-min=15.0 -fobjc-arc -Os -framework AppKit -framework WebKit -framework ServiceManagement -framework UserNotifications \
    -F"$sparkle" -framework Sparkle -Wl,-rpath,@executable_path/../Frameworks \
    "$root/macos/main.m" -o "$app/Contents/MacOS/diff"
if [[ -n "$identity" ]]; then
    codesign --force --options runtime --timestamp --sign "$identity" "$app"
else
    codesign --force --sign - "$app"
fi
codesign --verify --deep --strict "$app"
ln -s /Applications "$stage/volume/Applications"
mkdir "$stage/release"
image="$stage/release/diff-macOS-arm64.dmg"
hdiutil create -quiet -volname diff -fs HFS+ -format UDZO -srcfolder "$stage/volume" "$image"
if [[ -n "$identity" ]]; then codesign --timestamp --sign "$identity" "$image"; fi
if [[ -n "${TRANSCRIPT_NOTARY_PROFILE:-}" ]]; then
    if [[ -z "$identity" ]]; then echo 'Notarization requires TRANSCRIPT_SIGN_IDENTITY.' >&2; exit 1; fi
    xcrun notarytool submit "$image" --keychain-profile "$TRANSCRIPT_NOTARY_PROFILE" --wait
    xcrun stapler staple "$image"
    xcrun stapler validate "$image"
fi
hdiutil verify -quiet "$image"
if $release; then
    url="https://github.com/aadilchallawala-cloud/diff-chat/releases/download/v$version/"
    "$sparkle/bin/generate_appcast" --account "$signing_account" --maximum-deltas 0 \
        --download-url-prefix "$url" --link "https://github.com/aadilchallawala-cloud/diff-chat" \
        -o "$stage/release/appcast.xml" "$stage/release"
    "$sparkle/bin/sign_update" --account "$signing_account" --verify "$stage/release/appcast.xml"
    mv -f "$stage/release/appcast.xml" "$out/appcast.xml"
fi
mv -f "$image" "$out/diff-macOS-arm64.dmg"
printf 'Built %s\n' "$out/diff-macOS-arm64.dmg"
