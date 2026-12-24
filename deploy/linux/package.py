"""Build the standalone server installer from a strict allowlist, without host data."""
from pathlib import Path
import gzip
import hashlib
import io
import json
import os
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'server'))
from project_layout import source_path
from runtime_identity import COMPONENT_FILES
import digitalis
RELEASE = '1.0.3'
SCRCPY = '7e70323ba7f259649dd4acce97ac4fefbae8102b2c6d91e2e7be613fd5354be0'
WS_ARCHIVE = 'bc7bd97fb06c7ab1c8f9e7150f39d481813f1b81511f33fa93bc9707a4fd3a69'
HEADER = r'''#!/bin/bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin
unset TAR_OPTIONS GZIP CDPATH
[[ "$(uname -s)" == Linux ]] || { echo '请将此安装包上传到目标 Linux 主机后运行。' >&2; exit 1; }
umask 077
work=$(mktemp -d /tmp/kiloray-install.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
payload=$(awk '/^__KILORAY_ARCHIVE__$/ {print NR+1; exit}' "$0")
tail -n +"$payload" "$0" > "$work/package.tgz"
cd "$work"
printf '%s  package.tgz\n' '@SHA256@' | sha256sum --check --status || { echo 'KILORAY 安装包损坏' >&2; exit 1; }
tar -xzf package.tgz --no-same-owner
sha256sum --check --status SHA256SUMS
if [[ $# -eq 0 && -t 0 && -t 1 ]]; then
  printf '\nKILORAY  ·  Linux 服务端\n\n'
  read -r -p '公网 IPv4 或域名（留空保留当前设置，首次安装仅本机）  ' host
  if [[ -n "$host" ]]; then set -- --host "$host"; fi
  read -r -p 'Android 版本（8.1 或 9–16，留空首次装 16，升级保留已有镜像）  ' android
  if [[ -n "$android" ]]; then set -- "$@" --android "$android"; fi
  if [[ ! -c /dev/ashmem ]]; then
    read -r -p '若内核缺少 ashmem，允许安装 DKMS 兼容模块？[y/N]  ' answer
    if [[ "$answer" == y || "$answer" == Y ]]; then set -- "$@" --with-ashmem; fi
  fi
fi
bash deploy/linux/install.sh "$@"
exit 0
__KILORAY_ARCHIVE__
'''


def websocket_files():
    """Read pinned npm sources without extracting archive paths onto the host."""
    path = os.getenv('KILORAY_WS_DIR')
    if path:
        ws = Path(path).resolve()
        files = {name: (ws / name).read_bytes() for name in [
            'package.json', 'LICENSE', 'index.js', 'wrapper.mjs', 'browser.js',
            *(str(p.relative_to(ws)) for p in (ws / 'lib').glob('*.js'))]}
    else:
        data = (ROOT / 'deploy/linux/vendor/ws-8.20.0.tgz').read_bytes()
        if hashlib.sha256(data).hexdigest() != WS_ARCHIVE:
            raise ValueError('Invalid ws archive')
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
            files = {}
            for item in tar:
                if not item.isfile() or not item.name.startswith('package/'):
                    continue
                name = item.name[len('package/'):]
                if name in ('package.json', 'LICENSE', 'index.js', 'wrapper.mjs', 'browser.js') or (
                        name.startswith('lib/') and name.count('/') == 1 and name.endswith('.js')):
                    files[name] = tar.extractfile(item).read()
    if json.loads(files['package.json'])['version'] != '8.20.0':
        raise ValueError('Expected ws 8.20.0')
    return {'node_modules/ws/' + name: content for name, content in files.items()}


def verify_hal(program, binary, manifest):
    metadata = json.loads(manifest)
    abi = metadata.get('abi')
    expected_machine = {'x86_64': b'\x3e\x00', 'arm64-v8a': b'\xb7\x00'}.get(abi)
    if (binary[:6] != b'\x7fELF\x02\x01' or not expected_machine or binary[18:20] != expected_machine
            or metadata.get('service', program) != program
            or metadata.get('bytes', metadata.get('size')) != len(binary)
            or metadata.get('sha256') != hashlib.sha256(binary).hexdigest()):
        raise ValueError('Android HAL 文件与构建清单不符 ' + program)


def files():
    names = set().union(*COMPONENT_FILES.values())
    names.update(('project_layout.py', 'dashboard.html', 'public-gateway.cjs', 'desktop/electron/secure-transport.cjs',
                  'tools/probe-video-encoders.py',
                  'apk_signing.py', 'LICENSE', 'NOTICE', 'THIRD_PARTY.md', 'deploy/linux/plugin_cli.py', 'resources/radio-aidl/manifest.json'))
    from runtime_paths import ARM64_HAL, X86_HAL
    all_hal = {**X86_HAL, **ARM64_HAL}
    names.update('resources/' + src for src in all_hal)
    programs = [Path('resources') / src for src, dest in all_hal.items() if dest.startswith('bin/hw/')]
    names.update(str(p.with_name('manifest.json')) for p in programs)
    names.update('resources/radio-aidl-x86_64/' + kind + '-build.prop' for kind in ('digitalis', 'stock'))
    names.update('deploy/linux/el9/' + name for name in ('setup.sh', 'kernel.patch', 'filecon.c', 'init.rc', 'zygote.rc',
                 'kiloray_binder.cil', 'kiloray_properties.cil', 'verify-mapping.py', 'COPYING'))
    names.update('deploy/linux/' + name for name in ('install.sh', 'installer.py', 'kernel.py', 'image.py', 'ashmem.sh', 'redroid-modules-1ec533f.tar.gz',
                  'pair.py', 'relay.py', 'tune.py', 'ksm_init.c', 'kiloray-relay.service', 'kiloray', 'kiloray-control.service', 'kiloray-host.service',
                  'kiloray-public.service', 'kiloray-kernel.service'))
    names.update('resources/framework/' + n for n in ('FrameworkBridge.java', 'classes.dex', 'manifest.json'))
    names.update(('resources/gms/README.md', 'build-x86-arm-image.py', 'x86-arm-translation.Dockerfile',
                  'verify-x86-translation.py', 'resources/translation-probe/Arm64Probe.apk'))
    names.update('resources/proxy/' + n for n in ('mihomo-android-arm64-v8-v1.19.30.gz',
                 'mihomo-android-amd64-v1.19.30.gz', 'LICENSE'))
    for directory in ('net', 'net-x86_64'):
        names.update(f'resources/{directory}/' + n for n in
                     ('curl', 'cacert.pem', 'manifest.json', 'CURL-COPYING', 'OPENSSL-LICENSE.txt'))
    # Keep release paths stable for systemd, the CLI and runtime fingerprints.
    data = {name: source_path(name, root=ROOT).read_bytes() for name in names}
    ios_uitree = ROOT / 'server/ios-uitree/libkiloray_uitree.dylib'
    if ios_uitree.is_file():
        data['ios-uitree/libkiloray_uitree.dylib'] = ios_uitree.read_bytes()
    for program in programs:
        verify_hal(program.name, data[str(program)], data[str(program.with_name('manifest.json'))])
    for asset, digest in ((digitalis.ARCHIVE, digitalis.SHA256), (digitalis.RUNTIME, digitalis.RUNTIME_SHA256)):
        bundle = asset.read_bytes()
        if hashlib.sha256(bundle).hexdigest() != digest:
            raise ValueError('Invalid translation component ' + asset.name)
        data[str(asset.relative_to(ROOT))] = bundle
    jar = Path(os.getenv('KILORAY_SCRCPY_SERVER', ROOT / 'resources/scrcpy/scrcpy-server')).read_bytes()
    if hashlib.sha256(jar).hexdigest() != SCRCPY:
        raise ValueError('Expected the verified scrcpy-server 3.3.3 Android artifact')
    data['resources/scrcpy/scrcpy-server'] = jar
    data['deploy/linux/Apache-2.0.txt'] = data['resources/scrcpy/LICENSE'] = (ROOT / 'deploy/linux/Apache-2.0.txt').read_bytes()
    data.update(websocket_files())
    data['KILORAY-RELEASE'] = (RELEASE + '\n').encode()
    data['SHA256SUMS'] = ''.join(f'{hashlib.sha256(data[n]).hexdigest()}  {n}\n' for n in sorted(data)).encode()
    return data


def build():
    data = files()
    out = ROOT / 'desktop/artifacts/linux'
    out.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as tar:
        for name in sorted(data):
            entry = tarfile.TarInfo(name)
            entry.size = len(data[name])
            tar.addfile(entry, io.BytesIO(data[name]))
    archive = gzip.compress(buf.getvalue(), mtime=0)
    packet = HEADER.replace('@SHA256@', hashlib.sha256(archive).hexdigest()).encode() + archive
    dest = out / 'kiloray-linux.run'
    dest.write_bytes(packet)
    dest.chmod(0o755)
    dest.with_suffix('.run.sha256').write_text(hashlib.sha256(packet).hexdigest() + '  ' + dest.name + '\n')
    print(dest)


if __name__ == '__main__':
    build()
