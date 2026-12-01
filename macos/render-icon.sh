#!/bin/sh
# Regenerate the multi-resolution Dock icon with the macOS image tools.
set -eu
cd -P "$(dirname "$0")"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
setdir="$stage/diff.iconset"
mkdir "$setdir"
sips -s format png Icon.svg --out "$stage/master.png" >/dev/null
for base in 16 32 128 256 512; do
    sips -z "$base" "$base" "$stage/master.png" --out "$setdir/icon_${base}x${base}.png" >/dev/null
    retina=$((base * 2))
    sips -z "$retina" "$retina" "$stage/master.png" --out "$setdir/icon_${base}x${base}@2x.png" >/dev/null
done
iconutil -c icns -o "$stage/diff.icns" "$setdir"
mv "$stage/diff.icns" diff.icns
