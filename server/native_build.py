"""Shared, project-relative options for Android NDK HAL builds."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
from types import SimpleNamespace
from project_layout import PROJECT


def options(component):
    project = PROJECT
    parser = argparse.ArgumentParser()
    parser.add_argument('--abi', choices=['arm64-v8a', 'x86_64'], default='arm64-v8a')
    parser.add_argument('--runtime-libs', type=Path, default=os.environ.get('KILORAY_RUNTIME_LIBS'),
                        help='Android system link libraries for the selected ABI, including libbinder_ndk.so')
    args = parser.parse_args()
    x86 = args.abi == 'x86_64'
    cache = project / 'state' / ('hal-' + args.abi)
    mac = platform.system() == 'Darwin'
    sdk = Path(os.getenv('ANDROID_HOME') or os.getenv('ANDROID_SDK_ROOT') or
               (Path.home() / ('Library/Android/sdk' if mac else 'Android/Sdk'))).expanduser().resolve()
    ndk = Path(os.getenv('ANDROID_NDK_ROOT') or os.getenv('ANDROID_NDK_HOME') or
               project / 'state/net-build/android-ndk-r30').expanduser().resolve()
    toolchain = ndk / 'toolchains/llvm/prebuilt' / ('darwin-x86_64' if mac else 'linux-x86_64')
    compiler = toolchain / 'bin' / (('x86_64' if x86 else 'aarch64') + '-linux-android31-clang++')
    aidl = sdk / 'build-tools' / os.getenv('ANDROID_BUILD_TOOLS_VERSION', '37.0.0') / 'aidl'
    runtime = (args.runtime_libs or cache / 'runtime-libs').expanduser().resolve()
    if not compiler.is_file():
        parser.error('Set ANDROID_NDK_ROOT to Android NDK r30')
    if component in ('hal', 'radio-aidl') and not aidl.is_file():
        parser.error('Set ANDROID_HOME and ANDROID_BUILD_TOOLS_VERSION to an SDK containing aidl')
    binder = runtime / 'libbinder_ndk.so'
    if not binder.is_file():
        parser.error('Use --runtime-libs or KILORAY_RUNTIME_LIBS for the target Android system libraries')
    if x86 and hashlib.sha256(binder.read_bytes()).hexdigest() != 'c8aa0582e7c6c97c0c053a0420b31b8eb408a0d49c9e3ecf2904c459f56efa5e':
        raise RuntimeError('Expected Android 16 x86_64 libbinder_ndk.so from the pinned stock image')
    if not x86:
        with binder.open('rb') as stream:
            header = stream.read(20)
        if header[:6] != b'\x7fELF\x02\x01' or header[18:20] != b'\xb7\x00':
            parser.error('Expected an ARM64 system libbinder_ndk.so')
    # Stripping debug symbols alone leaves absolute __FILE__ paths in .rodata.
    maps = [f'-ffile-prefix-map={root}={name}' for root, name in
            ((project, '.'), (ndk, 'ndk'), (sdk, 'sdk'))]
    return SimpleNamespace(abi=args.abi, build=cache / component, toolchain=toolchain,
        compiler=compiler, prefix_maps=maps, aidl=str(aidl), runtime=runtime,
        resource=project / 'resources' / (component + ('-x86_64' if x86 else '')))
