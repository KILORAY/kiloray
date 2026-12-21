#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
ndk=${ANDROID_NDK_ROOT:-state/net-build/android-ndk-r30}
tc=$ndk/toolchains/llvm/prebuilt/$(uname -s|tr 'A-Z' 'a-z')-x86_64/bin
mkdir -p resources/graphics
"$tc/x86_64-linux-android31-clang++" -O2 -std=c++17 -shared -fPIC -static-libstdc++ -Wl,-z,defs -Wl,-soname,gralloc.kiloray.so native/gralloc_guard.cpp -ldl -llog -o resources/graphics/gralloc.kiloray.so
"$tc/llvm-strip" resources/graphics/gralloc.kiloray.so
