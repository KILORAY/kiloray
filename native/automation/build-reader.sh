#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
jdk=${KILORAY_JDK:-/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home}
sdk=${ANDROID_HOME:-$HOME/Library/Android/sdk}
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
"$jdk/bin/javac" -encoding UTF-8 -source 8 -target 8 -cp "$sdk/platforms/android-35/android.jar" -d "$out" PageReader.java
"$jdk/bin/java" -cp "$sdk/build-tools/37.0.0/lib/d8.jar" com.android.tools.r8.D8 --min-api 31 --lib "$sdk/platforms/android-35/android.jar" --output "$out" "$out/app/kiloray/automation/PageReader.class"
cp "$out/classes.dex" ../../resources/automation/page-reader.dex
