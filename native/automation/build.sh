#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
dst=../../resources/automation
npm ci --ignore-scripts --no-fund --no-audit
../../desktop/node_modules/.bin/esbuild runtime.cjs --bundle --platform=node --minify --outfile="$dst/quickjs.cjs"
base=node_modules/@jitl/quickjs-wasmfile-release-sync
cp "$base/dist/emscripten-module.wasm" "$dst/quickjs.wasm"
cp "$base/LICENSE" "$dst/LICENSE.quickjs"
