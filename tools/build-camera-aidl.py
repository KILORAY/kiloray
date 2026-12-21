#!/usr/bin/env python3
"""Build the x86_64 camera provider with the same NDK and binder runtime as the radio."""
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from native_build import options


def main():
    config = options('camera')
    if config.abi != 'x86_64':
        raise SystemExit('Use --abi x86_64 for the Android 16 camera provider')
    native = Path(__file__).resolve().parents[1] / 'native'
    source = native / 'camera_aidl_service.cpp'
    with TemporaryDirectory(dir=config.resource) as folder:
        output = Path(folder) / 'kiloray-camera-service'
        subprocess.run([config.compiler, '-O2', '-std=c++17', '-fPIE', '-pie', '-static-libstdc++',
                        '-I' + str(native / 'binder-ndk'), source, '-L' + str(config.runtime),
                        '-Wl,--allow-shlib-undefined', '-lbinder_ndk', '-llog', '-ldl', '-o', output], check=True)
        subprocess.run([config.toolchain / 'bin/llvm-strip', output], check=True)
        output.chmod(0o755)
        metadata = dict(abi=config.abi, service=output.name,
                        interface='android.hardware.camera.provider.ICameraProvider/internal/0',
                        version=2, sha256=hashlib.sha256(output.read_bytes()).hexdigest(),
                        size=output.stat().st_size, source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
        manifest = output.with_name('manifest.json')
        manifest.write_text(json.dumps(metadata, indent=2) + '\n')
        output.replace(config.resource / output.name)
        manifest.replace(config.resource / manifest.name)


if __name__ == '__main__':
    main()
