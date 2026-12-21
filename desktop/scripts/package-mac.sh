#!/bin/bash
# Assemble a local, ad-hoc signed macOS build from the pinned Electron runtime.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p artifacts
out=artifacts
if [[ "${1:-}" == --preview ]]; then
  out=artifacts/preview
  mkdir -p "$out"
fi
work=$(mktemp -d "$PWD/artifacts/.mac-XXXXXX")
trap 'rm -rf "$work"' EXIT
bundle="$work/KILORAY.app"
contents="$bundle/Contents"
resources="$contents/Resources"
iconset="$work/KILORAY.iconset"
mkdir "$iconset"
for size in 16 32 128 256 512; do
  for scale in 1 2; do
    suffix=''
    if [[ "$scale" = 2 ]]; then suffix='@2x'; fi
    sips -Z "$((size * scale))" public/brand/kiloray-icon.png --out "$iconset/icon_${size}x${size}${suffix}.png" >/dev/null
  done
done
ditto node_modules/electron/dist/Electron.app "$bundle"
iconutil -c icns "$iconset" -o "$resources/KILORAY.icns"
rm "$resources/default_app.asar" "$resources/electron.icns"
mkdir "$resources/app"
cp -R package.json dist electron "$resources/app/"
cp ../LICENSE ../NOTICE ../THIRD_PARTY.md "$resources/"
node scripts/copy-runtime-licenses.cjs "$resources"
cp ../resources/redroid-images.json "$resources/app/electron/"
if [[ -f artifacts/linux/kiloray-linux.run ]]; then
  cp artifacts/linux/kiloray-linux.run "$resources/"
fi
mv "$contents/MacOS/Electron" "$contents/MacOS/KILORAY"
plist="$contents/Info.plist"
version=$(node -p "require('./package.json').version")
for key in CFBundleName CFBundleDisplayName CFBundleExecutable; do
  plutil -replace "$key" -string KILORAY "$plist"
done
plutil -replace CFBundleIdentifier -string 'app.kiloray.desktop' "$plist"
plutil -replace CFBundleIconFile -string KILORAY.icns "$plist"
plutil -replace CFBundleShortVersionString -string "$version" "$plist"
plutil -replace CFBundleVersion -string "$version" "$plist"
plutil -remove ElectronAsarIntegrity "$plist"
codesign --force --deep --sign - "$bundle"
codesign --verify --deep --strict "$bundle"
if [[ -e "$out/KILORAY.app" ]]; then
  mv "$out/KILORAY.app" "$work/previous.app"
fi
mv "$bundle" "$out/KILORAY.app"
echo "$PWD/$out/KILORAY.app"
