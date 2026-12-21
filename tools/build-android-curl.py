#!/usr/bin/env python3
"""Cross-build the pinned curl/OpenSSL for ARM64 or x86_64 Android with NDK r30.

Set ANDROID_NDK_ROOT to the NDK directory, then run once per target.
    python3 tools/build-android-curl.py --abi x86_64
    python3 tools/build-android-curl.py --abi arm64-v8a

The build requires Python 3.9+, make, Perl and the pinned Conscrypt CA bundle
in resources/net. Verified source archives are cached in state/net-build.
"""
import argparse
import hashlib
import json
import os
import pathlib
import platform
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
CACHE = ROOT / 'state/net-build'
TARGETS = {
    'arm64-v8a': ('android-arm64', 'aarch64-linux-android', 'net', 183),
    'x86_64': ('android-x86_64', 'x86_64-linux-android', 'net-x86_64', 62),
}
SOURCES = [
    ('openssl-3.5.9.tar.gz', 'https://github.com/openssl/openssl/releases/download/openssl-3.5.9/',
     '603f5602e2eef00d77fbd429d34dcd5822bb301757a1bc9cdb24c670f1eb859a'),
    ('curl-8.23.0.tar.xz', 'https://github.com/curl/curl/releases/download/curl-8_23_0/',
     '8dadd7d2536a314f982ad05a651b713f426bf7d02cc2c76cffb9796f2218e6c5')]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--abi', choices=TARGETS, default='arm64-v8a')
    parser.add_argument('--ndk', type=pathlib.Path, default=os.environ.get('ANDROID_NDK_ROOT') or os.environ.get('ANDROID_NDK_HOME'))
    parser.add_argument('--jobs', type=int, default=4)
    args = parser.parse_args()
    if not args.ndk or args.jobs < 1:
        parser.error('Set --ndk or ANDROID_NDK_ROOT to the NDK installation and --jobs to a positive number')
    ndk = args.ndk.resolve()
    host = 'darwin-x86_64' if platform.system() == 'Darwin' else 'linux-' + platform.machine().replace('aarch64', 'arm64')
    tools = ndk / 'toolchains/llvm/prebuilt' / host / 'bin'
    compiler = tools / (TARGETS[args.abi][1] + '31-clang')
    if not compiler.is_file():
        parser.error('Missing NDK target compiler: ' + str(compiler))
    (CACHE / 'sources').mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=args.abi + '-', dir=CACHE) as tmp:
        build(pathlib.Path(tmp), args, ndk, tools, compiler)


def build(work, args, ndk, tools, compiler):
    for filename, base, digest in SOURCES:
        archive = CACHE / 'sources' / filename
        if not archive.exists():
            pending = work / filename
            with urllib.request.urlopen(base + filename, timeout=45) as source, pending.open('xb') as target:
                total = 0
                while True:
                    data = source.read(1024 * 1024)
                    if not data:
                        break
                    total += len(data)
                    if total > 80 * 1024 * 1024:
                        raise RuntimeError('Source archive exceeds expected size')
                    target.write(data)
            if hashlib.sha256(pending.read_bytes()).hexdigest() != digest:
                raise RuntimeError('Pinned upstream source hash mismatch')
            pending.replace(archive)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
            raise RuntimeError('Pinned upstream source hash mismatch')
        with tarfile.open(archive) as source:
            for member in source.getmembers():
                member_path = (work / member.name).resolve()
                if not member_path.is_relative_to(work):
                    raise RuntimeError('Source archive path escapes build directory')
                if member.issym() or member.islnk():
                    link = (member_path.parent / member.linkname if member.issym() else work / member.linkname).resolve()
                    if not link.is_relative_to(work):
                        raise RuntimeError('Source archive link escapes build directory')
            source.extractall(work)
    target, triple, folder, machine = TARGETS[args.abi]
    env = dict(os.environ, ANDROID_NDK_ROOT=str(ndk), PATH=str(tools) + os.pathsep + os.environ['PATH'])
    openssl = work / 'openssl-3.5.9'
    # DESTDIR is a build staging area. OpenSSL embeds --prefix in its library,
    # so that prefix must be a guest path, never the developer's home directory.
    staging = work / 'openssl-install'
    install = staging / 'system'
    jobs = '-j' + str(args.jobs)
    log_file = CACHE / (args.abi + '.log')
    with log_file.open('wb', buffering=0) as log:
        def run(command, directory, environment=env):
            result = subprocess.run(command, cwd=directory, env=environment, stdout=log, stderr=log)
            if result.returncode:
                print(log_file.read_text(errors='replace')[-7000:], flush=True)
                raise RuntimeError('Pinned native network build failed')
        print('Building upstream OpenSSL 3.5.9 for Android ' + args.abi, flush=True)
        run(['./Configure', target, '-D__ANDROID_API__=31', 'no-shared', 'no-tests', 'no-docs', 'no-module', 'no-dso',
             '--libdir=lib', '--prefix=/system', '--openssldir=/system/etc/kiloray'], openssl)
        run(['make', jobs, 'build_sw'], openssl)
        run(['make', 'DESTDIR=' + str(staging), 'install_sw'], openssl)
        curl = work / 'curl-8.23.0'
        curl_env = dict(env, CC=str(compiler), AR=str(tools / 'llvm-ar'), RANLIB=str(tools / 'llvm-ranlib'),
                        CFLAGS='-O2 -fPIE -ffunction-sections -fdata-sections', LDFLAGS='-pie -Wl,--gc-sections')
        print('Building upstream curl 8.23.0 with verified TLS support', flush=True)
        build_host = subprocess.check_output(['sh', 'config.guess'], cwd=curl, text=True).strip()
        run(['./configure', '--host=' + triple, '--build=' + build_host,
             '--disable-shared', '--enable-static', '--with-openssl=' + str(install),
             '--without-libpsl', '--without-libidn2', '--without-zstd', '--without-brotli',
             '--without-nghttp2', '--without-nghttp3', '--without-ngtcp2', '--without-zlib',
             '--disable-ldap', '--disable-ldaps', '--disable-manual', '--disable-docs',
             '--with-ca-bundle=/data/local/tmp/kiloray-net/cacert.pem', '--without-ca-path'], curl, curl_env)
        run(['make', jobs], curl, curl_env)
    binary = curl / 'src/curl'
    subprocess.run([str(tools / 'llvm-strip'), str(binary)], check=True)
    executable = binary.read_bytes()
    if executable[:6] != b'\x7fELF\x02\x01' or int.from_bytes(executable[18:20], 'little') != machine:
        raise RuntimeError('Unexpected Android ELF architecture')
    if str(work).encode() in executable or str(ndk).encode() in executable:
        raise RuntimeError('Android curl contains host-specific build paths')
    if not all(item in executable for item in (b'/system/bin/linker64', b'OpenSSL 3.5.9', b'/data/local/tmp/kiloray-net/cacert.pem')):
        raise RuntimeError('Missing expected Android linker, TLS runtime or CA bundle path')
    ca = (ROOT / 'resources/net/cacert.pem').read_bytes()
    ca_hash = hashlib.sha256(ca).hexdigest()
    if ca_hash != 'a3aa1fa1ea9b934de842d60f357bfdc76d805d7cf48a2667afe65cb105117627':
        raise RuntimeError('Pinned Conscrypt CA bundle mismatch')
    resource = ROOT / 'resources' / folder
    resource.mkdir(parents=True, exist_ok=True)
    shutil.copy2(binary, resource / 'curl')
    if folder != 'net':
        (resource / 'cacert.pem').write_bytes(ca)
    shutil.copy2(curl / 'COPYING', resource / 'CURL-COPYING')
    shutil.copy2(openssl / 'LICENSE.txt', resource / 'OPENSSL-LICENSE.txt')
    manifest = {'curl_version': '8.23.0', 'openssl_version': '3.5.9', 'min_sdk': 31, 'abi': args.abi,
                'ca_bundle_sha256': ca_hash,
                'ca_bundle_source': 'Android Conscrypt system trust store captured from the dedicated empty native-runtime validation guest',
                'sha256': hashlib.sha256(executable).hexdigest(), 'bytes': len(executable),
                'sources': [{'url': base + name, 'sha256': digest} for name, base, digest in SOURCES]}
    (resource / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest), flush=True)


if __name__ == '__main__':
    main()
