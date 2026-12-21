#!/bin/bash
set -euo pipefail
root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
bridge_dir="$root/resources/framework"
build_dir="$(mktemp -d "${TMPDIR:-/tmp}/kr-framework.XXXXXXXX")"
trap 'rm -rf -- "$build_dir"' EXIT
jdk_dir="${FRAMEWORK_JAVA_HOME:-/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home}"
if [ ! -x "$jdk_dir/bin/javac" ]; then
  jdk_dir="${JAVA_HOME:-$(dirname "$(dirname "$(command -v javac)")")}"
fi
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}}"
sdk_jar="$sdk/platforms/android-${ANDROID_PLATFORM:-35}/android.jar"
d8_jar="${D8_JAR:-$sdk/build-tools/${ANDROID_BUILD_TOOLS:-37.0.0}/lib/d8.jar}"
for file in "$sdk_jar" "$d8_jar" "$jdk_dir/bin/javac"; do
  [ -f "$file" ] || { echo "Missing build dependency: $file" >&2; exit 1; }
done
mkdir -p "$build_dir/classes" "$build_dir/dex"
"$jdk_dir/bin/javac" -encoding UTF-8 -source 8 -target 8 -cp "$sdk_jar" \
  -d "$build_dir/classes" "$bridge_dir/FrameworkBridge.java"
class_files=()
while IFS= read -r class_file; do class_files+=("$class_file"); done < <(find "$build_dir/classes/app/kiloray/framework" -name 'FrameworkBridge*.class' | sort)
"$jdk_dir/bin/java" -cp "$d8_jar" com.android.tools.r8.D8 --min-api 31 \
  --lib "$sdk_jar" --output "$build_dir/dex" "${class_files[@]}"
cp "$build_dir/dex/classes.dex" "$bridge_dir/classes.dex"
python3 - "$bridge_dir" <<'PY'
import hashlib,json,pathlib,sys
p=pathlib.Path(sys.argv[1]); b=(p/'classes.dex').read_bytes()
m={'version':2,'main_class':'app.kiloray.framework.FrameworkBridge','sha256':hashlib.sha256(b).hexdigest(),
   'source_sha256':hashlib.sha256((p/'FrameworkBridge.java').read_bytes()).hexdigest(),'bytes':len(b),'min_sdk':31}
(p/'manifest.json').write_text(json.dumps(m,indent=2));print(json.dumps(m))
PY
