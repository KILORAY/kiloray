#!/usr/bin/env python3
"""Build the standalone ARM64 JNI probe using Android SDK 36.1.0, JDK 17 and Clang."""
import argparse
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent


def build(sdk):
    tools = sdk / 'build-tools/36.1.0'
    android = sdk / 'platforms/android-36.1/android.jar'
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)

        def run(*args):
            subprocess.run(args, cwd=work, check=True)

        run('clang', '--target=aarch64-linux-android31', '-O2', '-fPIC', '-c', ROOT / 'probe.c', '-o', 'probe.o')
        run(tools / 'lld', '-flavor', 'gnu', '-shared', '-z', 'max-page-size=16384',
            '-soname', 'libarmprobe.so', 'probe.o', '-o', 'libarmprobe.so')
        run('javac', '--release', '8', '-classpath', android, '-d', '.', ROOT / 'MainActivity.java')
        run(tools / 'd8', '--lib', android, '--min-api', '31', 'app/kiloray/armprobe/MainActivity.class')
        run(tools / 'aapt2', 'link', '-I', android, '--manifest', ROOT / 'AndroidManifest.xml',
            '-o', 'unsigned.apk')
        with ZipFile(work / 'unsigned.apk', 'a', compression=ZIP_DEFLATED) as apk:
            apk.write(work / 'classes.dex', 'classes.dex')
            apk.write(work / 'libarmprobe.so', 'lib/arm64-v8a/libarmprobe.so')
        run(tools / 'zipalign', '-f', '4', 'unsigned.apk', 'aligned.apk')
        # Throwaway signing key. The host verifies the packaged APK's exact SHA-256.
        (work / 'keypass').write_text(secrets.token_hex(32))
        run('keytool', '-genkeypair', '-alias', 'armprobe', '-keystore', 'probe.p12', '-storetype', 'PKCS12',
            '-keyalg', 'RSA', '-keysize', '3072', '-storepass:file', 'keypass', '-keypass:file', 'keypass',
            '-dname', 'CN=KILORAY ARM64 Probe', '-validity', '7300')
        run(tools / 'apksigner', 'sign', '--ks', 'probe.p12', '--ks-pass', 'file:keypass',
            '--v4-signing-enabled', 'false', '--out', 'signed.apk', 'aligned.apk')
        run(tools / 'apksigner', 'verify', '--min-sdk-version', '31', '--max-sdk-version', '36', 'signed.apk')
        data = (work / 'signed.apk').read_bytes()
        (ROOT / 'Arm64Probe.apk').write_bytes(data)
        print('Update verify-x86-translation.py PROBE_SHA256 to', hashlib.sha256(data).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk', type=Path, default=os.getenv('ANDROID_HOME', str(Path.home() / 'Library/Android/sdk')))
    build(parser.parse_args().sdk.resolve())
