#!/usr/bin/env python3
"""Build the independent Android ARM64 reference-RIL transport."""
import hashlib
import json
import os
import platform
import pathlib
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'native'
TOOLCHAIN = pathlib.Path(os.environ['ANDROID_NDK_ROOT']) / 'toolchains/llvm/prebuilt' / ('darwin-x86_64' if platform.system() == 'Darwin' else 'linux-x86_64')


def main():
    resource = ROOT / 'resources/radio'
    resource.mkdir(parents=True, exist_ok=True)
    source = NATIVE / 'virtual_radio.cpp'
    output = resource / 'kiloray-virtual-radio'
    subprocess.run([str(TOOLCHAIN / 'bin/aarch64-linux-android31-clang++'), '-std=c++17',
                    '-O2', '-fPIE', '-pie', '-static-libstdc++', str(source), '-o', str(output)], check=True)
    subprocess.run([str(TOOLCHAIN / 'bin/llvm-strip'), str(output)], check=True)
    output.chmod(0o755)
    for name in ['kiloray-radio.rc', 'kiloray-radio.xml', 'kiloray-telephony-features.xml']:
        shutil.copy2(NATIVE / name, resource / name)
    manifest = {'version': 1, 'abi': 'arm64-v8a', 'min_sdk': 31,
                'transport': 'AOSP reference-ril local AT socket', 'physical_modem': False,
                'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                'sha256': hashlib.sha256(output.read_bytes()).hexdigest(), 'bytes': output.stat().st_size}
    (resource / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest), flush=True)


if __name__ == '__main__':
    main()
