#!/usr/bin/env python3
"""Build the pinned AOSP minradio adapter as an independent NDK executable."""
import concurrent.futures
import hashlib
import json
import pathlib
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'server'))
from native_build import options
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'native'


def main():
    config = options('radio-aidl')
    BUILD, TOOLCHAIN = config.build, config.toolchain
    aidl = NATIVE / 'radio-aidl'
    provenance = json.loads((aidl / 'provenance.json').read_text())
    for entry in provenance['files']:
        if hashlib.sha256((aidl / entry['path']).read_bytes()).hexdigest() != entry['sha256']:
            raise RuntimeError('Pinned AOSP radio interface source hash mismatch')
    generated = BUILD / 'generated'
    (generated / 'include').mkdir(parents=True, exist_ok=True)
    (generated / 'src').mkdir(exist_ok=True)
    (BUILD / 'objects').mkdir(exist_ok=True)
    common = [config.aidl, '--lang=ndk', '--structured',
              '--stability=vintf', '--version=4', '-I' + str(aidl),
              '--out=' + str(generated / 'src'), '--header_out=' + str(generated / 'include')]
    for source in sorted(aidl.rglob('*.aidl')):
        package = 'android.hardware.radio'
        relative = source.relative_to(aidl / 'android/hardware/radio')
        if len(relative.parts) > 1:
            package += '.' + relative.parts[0]
        digest = (aidl / 'hashes' / package).read_text().splitlines()[-1]
        result = subprocess.run(common + ['--hash=' + digest, str(source)], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr[-3000:])
    sources = sorted((generated / 'src').rglob('*.cpp')) + sorted((NATIVE / 'minradio/libminradio').rglob('*.cpp')) + [NATIVE / 'radio_aidl_service.cpp']
    headers = list((generated / 'include').rglob('*.h')) + list((NATIVE / 'binder-ndk').rglob('*.h'))
    header_digest = hashlib.sha256(b''.join(p.read_bytes() for p in sorted(headers))).digest()
    native_headers = list((NATIVE / 'compat').rglob('*.h')) + list((NATIVE / 'minradio/libminradio').rglob('*.h'))
    native_digest = hashlib.sha256(header_digest + b''.join(p.read_bytes() for p in sorted(native_headers))).digest()
    compiler = config.compiler
    flags = ['-std=c++23', '-O2', '-fPIE', '-DBINDER_STABILITY_SUPPORT', *config.prefix_maps,
             '-I' + str(generated / 'include'), '-I' + str(NATIVE / 'binder-ndk'),
             '-I' + str(NATIVE / 'compat'), '-I' + str(NATIVE / 'minradio/libminradio/include')]

    def compile(source):
        native = not str(source).startswith(str(generated))
        unit_flags = flags + (['-include', str(NATIVE / 'compat/kiloray-prelude.h')] if native else [])
        key = hashlib.sha256(str(source).encode() + source.read_bytes() + (native_digest if native else header_digest) + repr(unit_flags).encode()).hexdigest()
        object_file = BUILD / 'objects' / (key + '.o')
        if object_file.exists():
            return object_file
        result = subprocess.run([str(compiler), *unit_flags, '-c', str(source), '-o', str(object_file)], capture_output=True, text=True)
        if result.returncode:
            (BUILD / (source.stem + '.errors.log')).write_text(result.stderr)
            raise RuntimeError(str(source.relative_to(ROOT)) + '\n' + result.stderr[:4000])
        return object_file

    print('Compiling', len(sources), 'pinned radio AIDL/minradio source units', flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        objects = list(pool.map(compile, sources))
    resource = config.resource
    resource.mkdir(parents=True, exist_ok=True)
    output = resource / 'kiloray-radio-aidl-service'
    result = subprocess.run([str(compiler), '-pie', '-static-libstdc++', *map(str, objects),
          '-L' + str(config.runtime),
          '-Wl,--allow-shlib-undefined', '-lbinder_ndk', '-llog', '-o', str(output)], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr[-4500:])
    subprocess.run([str(TOOLCHAIN / 'bin/llvm-strip'), str(output)], check=True)
    output.chmod(0o755)
    for name in ['kiloray-radio-aidl.rc', 'kiloray-radio-aidl.xml']:
        shutil.copy2(NATIVE / name, resource / name)
    manifest = {'version': 1, 'abi': config.abi, 'min_sdk': 31, 'aidl_version': 4,
                'aosp_commit': provenance['commit'], 'physical_modem': False,
                'source_sha256': hashlib.sha256((NATIVE / 'radio_aidl_service.cpp').read_bytes()).hexdigest(),
                'network_source_sha256': hashlib.sha256((NATIVE / 'minradio/libminradio/network/RadioNetwork.cpp').read_bytes()).hexdigest(),
                'sha256': hashlib.sha256(output.read_bytes()).hexdigest(), 'bytes': output.stat().st_size}
    (resource / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest), flush=True)


if __name__ == '__main__':
    main()
