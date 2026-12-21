#!/usr/bin/env python3
"""Build the shell-only screen reader with JDK 17, SDK 36.1 and D8 36.1.0."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / 'Screen.java'


def build(sdk, check):
    android = sdk / 'platforms' / ('android-' + os.getenv('ANDROID_PLATFORM', '36.1')) / 'android.jar'
    d8 = sdk / 'build-tools' / os.getenv('ANDROID_BUILD_TOOLS', '36.1.0') / 'lib/d8.jar'
    java_home = os.getenv('SCREEN_CAPTURE_JAVA_HOME') or os.getenv('JAVA_HOME')
    java = Path(java_home) / 'bin' if java_home else Path()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        subprocess.run([java / 'javac', '--release', '8', '-encoding', 'UTF-8', '-classpath', android,
                        '-d', work, SOURCE], check=True, cwd=work)
        subprocess.run([java / 'java', '-cp', d8, 'com.android.tools.r8.D8', '--lib', android,
                        '--min-api', '31', '--output', work, *sorted(work.rglob('Screen*.class'))],
                       check=True, cwd=work)
        # A fixed timestamp and stored DEX avoid zip tool and timezone differences.
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w') as jar:
            jar.writestr(zipfile.ZipInfo('classes.dex'), (work / 'classes.dex').read_bytes())
        data = out.getvalue()
    manifest = {'version': 1, 'main_class': 'app.kiloray.codec.Screen',
                'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data),
                'source_sha256': hashlib.sha256(SOURCE.read_bytes()).hexdigest(), 'min_sdk': 31}
    for name, blob in [('screen.jar', data), ('manifest.json', (json.dumps(manifest, indent=2) + '\n').encode())]:
        if check:
            if (ROOT / name).read_bytes() != blob:
                raise SystemExit('Rebuild mismatch for ' + name)
        else:
            (ROOT / name).write_bytes(blob)
    print(json.dumps(manifest))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk', type=Path, default=os.getenv('ANDROID_HOME') or os.getenv('ANDROID_SDK_ROOT')
                        or Path.home() / 'Library/Android/sdk')
    parser.add_argument('--check', action='store_true', help='Compare rebuilt files without writing')
    args = parser.parse_args()
    build(args.sdk.resolve(), args.check)
