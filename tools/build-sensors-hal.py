#!/usr/bin/env python3
"""Compile the independent AIDL Sensors HAL against pinned AOSP interfaces."""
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
AIDL_HASH = 'b051523be857524c99057b69f253a7d0bd295400'


def main():
    config = options('hal')
    BUILD, TOOLCHAIN = config.build, config.toolchain
    source = json.loads((NATIVE / 'aidl/provenance.json').read_text())
    for entry in source['files']:
        if hashlib.sha256((NATIVE / 'aidl' / entry['path']).read_bytes()).hexdigest() != entry['sha256']:
            raise RuntimeError('Pinned AOSP interface source hash mismatch')
    generated = BUILD / 'generated'
    (generated / 'include').mkdir(parents=True, exist_ok=True)
    (generated / 'src').mkdir(exist_ok=True)
    (BUILD / 'objects').mkdir(exist_ok=True)
    command = [config.aidl, '--lang=ndk', '--structured',
               '--stability=vintf', '--version=3', '--hash=' + AIDL_HASH, '-I' + str(NATIVE / 'aidl'),
               '--out=' + str(generated / 'src'), '--header_out=' + str(generated / 'include')]
    for file in sorted((NATIVE / 'aidl').rglob('*.aidl')):
        subprocess.run(command + [str(file)], check=True, capture_output=True)
    sources = sorted((generated / 'src').rglob('*.cpp')) + [NATIVE / 'sensors_service.cpp']
    compiler = config.compiler
    def compile(file):
        object_file = BUILD / 'objects' / (hashlib.sha256(str(file).encode()).hexdigest()[:16] + '.o')
        result = subprocess.run([str(compiler), '-std=c++17', '-O2', '-fPIE', '-DBINDER_STABILITY_SUPPORT', *config.prefix_maps,
            '-I' + str(generated / 'include'), '-I' + str(NATIVE / 'binder-ndk'),
            '-c', str(file), '-o', str(object_file)], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr[-6000:])
        return object_file
    print('Compiling native Sensors HAL and', len(sources) - 1, 'AIDL source units', flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        objects = list(pool.map(compile, sources))
    resource = config.resource
    resource.mkdir(parents=True, exist_ok=True)
    output = resource / 'kiloray-sensors-service'
    result = subprocess.run([str(compiler), '-pie', '-static-libstdc++', *map(str, objects),
          '-L' + str(config.runtime), '-Wl,--allow-shlib-undefined',
          '-lbinder_ndk', '-llog', '-o', str(output)], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr[-6000:])
    subprocess.run([str(TOOLCHAIN / 'bin/llvm-strip'), str(output)], check=True)
    output.chmod(0o755)
    for name in ['kiloray-sensors.rc', 'kiloray-sensors.xml']:
        shutil.copy2(NATIVE / name, resource / name)
    dynamic = subprocess.check_output([str(TOOLCHAIN / 'bin/llvm-readelf'), '-d', str(output)], text=True)
    print(dynamic)
    manifest = {'version': 1, 'abi': config.abi, 'min_sdk': 31, 'interface': 'android.hardware.sensors.ISensors/default',
                'aidl_version': 3, 'aidl_hash': AIDL_HASH, 'aosp_commit': source['commit'],
                'source_sha256': hashlib.sha256((NATIVE / 'sensors_service.cpp').read_bytes()).hexdigest(),
                'sha256': hashlib.sha256(output.read_bytes()).hexdigest(), 'bytes': output.stat().st_size}
    (resource / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest), flush=True)


if __name__ == '__main__':
    main()
