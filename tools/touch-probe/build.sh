#!/usr/bin/env bash
# Local Android SDK only. Never read the user's signing keys.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
if [[ -z "$sdk" ]]; then
  for candidate in "$HOME/Library/Android/sdk" "$HOME/Android/Sdk"; do
    if [[ -d "$candidate" ]]; then sdk="$candidate"; break; fi
  done
fi
platform="$sdk/platforms/android-35/android.jar"
tools="$sdk/build-tools/${BUILD_TOOLS_VERSION:-36.1.0}"
if [[ -z "$sdk" || ! -r "$platform" || ! -x "$tools/d8" ]]; then
  echo '请设置 ANDROID_HOME，并安装 Android 35 平台及对应版本的 Build Tools。' >&2
  exit 1
fi
if [[ -n "${JAVA_HOME:-}" ]]; then export PATH="$JAVA_HOME/bin:$PATH"; fi
if ! javac -version 2>&1 | grep -Eq '^javac (1[7-9]|[2-9][0-9])([.]|$)'; then
  echo '请设置 JAVA_HOME 指向 JDK 17。' >&2
  exit 1
fi

mkdir -p artifacts
work="$(mktemp -d "$PWD/artifacts/.build.XXXXXXXX")"
trap 'rm -rf -- "$work"' EXIT
export TMPDIR="$work"
mkdir "$work/classes"
javac --release 8 -classpath "$platform" -d "$work/classes" MainActivity.java
"$tools/d8" --lib "$platform" --min-api 30 --output "$work" "$work"/classes/dev/kiloray/touchprobe/*.class
"$tools/aapt2" link --manifest AndroidManifest.xml -I "$platform" -o "$work/raw.apk"
(cd "$work" && zip -q -0 raw.apk classes.dex)
"$tools/zipalign" -f -p 4 "$work/raw.apk" "$work/aligned.apk"

# A new test key each build. Keep only the verified APK.
openssl rand -hex 24 > "$work/password"
keytool -genkeypair -keystore "$work/probe.p12" -storetype PKCS12 -storepass:file "$work/password" \
  -alias probe -keyalg RSA -keysize 2048 -validity 365 -dname 'CN=KILORAY Local Test'
"$tools/apksigner" sign --ks "$work/probe.p12" --ks-pass "file:$work/password" --ks-key-alias probe \
  --out "$work/kiloray-touch.apk" "$work/aligned.apk"
"$tools/apksigner" verify --verbose "$work/kiloray-touch.apk"
"$tools/aapt" dump permissions "$work/kiloray-touch.apk"
mv -f "$work/kiloray-touch.apk" artifacts/kiloray-touch.apk
printf 'APK  %s\n' "$PWD/artifacts/kiloray-touch.apk"
