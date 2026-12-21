"""Pinned Android 16 NativeBridge distribution. No host binfmt or init scripts."""
import hashlib
import io
import json
import re
import tarfile
import tempfile

from image_builder import require
from project_layout import PROJECT

RELEASE = 'android16-2026-11-23-246557a3'
ARCHIVE = PROJECT / f'resources/translation/digitalis-prebuilts-{RELEASE}.tar.gz'
SHA256 = 'd9e7c41595be5b8a1e5b51ccb81d2d209d326eda3a6f885c794878409d202b7d'
RUNTIME = ARCHIVE.parent / 'com.android.runtime-15581820.apex'
RUNTIME_SHA256 = '0d73fcc83094483ae7b4e4d5288de2955595085969d6b033c42699efc3a49354'
OVERLAY_SHA256 = hashlib.sha256((SHA256 + RUNTIME_SHA256).encode('ascii')).hexdigest()
BRIDGE = 'libberberis_arm64.so'
# Only APK/JNI translation. Running the upstream init rules would write the
# shared kernel's binfmt_misc registry from a privileged Android container.
ALLOWED = re.compile(r'system/(?:lib64/(?:libberberis_[A-Za-z0-9_]+|arm64/[A-Za-z0-9_+.-]+)\.so'
                     r'|bin/arm64/(?:app_process64|linker64)|etc/ld\.config\.arm64\.txt)')
REQUIRED = {'system/lib64/' + BRIDGE, 'system/lib64/libberberis_exec_region.so',
            'system/lib64/arm64/libc.so', 'system/lib64/arm64/libnative_bridge_vdso.so',
            'system/bin/arm64/linker64', 'system/etc/ld.config.arm64.txt'}


def unpack(destination, archive=ARCHIVE):
    """Reject unknown releases before parsing. Never use archive names for extraction."""
    data = archive.read_bytes()
    require(hashlib.sha256(data).hexdigest() == SHA256, 'Digitalis 发布包校验失败', 409)
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        prefix = 'digitalis-prebuilts/'
        lines = tar.extractfile(prefix + 'SHA256SUMS').read().decode('ascii').splitlines()
        entries = {path: digest for digest, path in (line.split('  ') for line in lines)}
        require(len(entries) == len(lines) == 74 and REQUIRED <= entries.keys(), '转译组件清单不完整')
        count = 0
        for path, digest in entries.items():
            item = tar.getmember(prefix + path)
            require(item.isfile() and 0 < item.size < 32 * 1024**2, '无效的转译组件')
            blob = tar.extractfile(item).read()
            require(hashlib.sha256(blob).hexdigest() == digest, '转译组件文件校验失败')
            if not ALLOWED.fullmatch(path):
                continue
            if not path.endswith('.txt'):
                machine = 183 if '/arm64/' in path else 62
                require(blob[:7] == b'\x7fELF\x02\x01\x01' and blob[18:20] == bytes([machine, 0]),
                        '转译组件架构错误')
                if path == 'system/lib64/' + BRIDGE:
                    require(b'NativeBridgeItf\0' in blob, '转译接口缺失')
            target = destination / path
            target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            with target.open('xb') as out:
                out.write(blob)
            target.chmod(0o755 if '/bin/' in path else 0o644)
            count += 1
        require(count == 69, '转译组件数量不符')
        return count


def read_build_prop(docker, cid, path, work):
    # Docker cp streams an untrusted tar. Only consume one small plain file.
    with tempfile.NamedTemporaryFile(dir=work) as output:
        docker.transfer(['cp', cid + ':/' + path, '-'], output=output, limit=1024**2, timeout=30)
        output.seek(0)
        with tarfile.open(fileobj=output, mode='r:') as tar:
            item = tar.next()
            require(item and item.isfile() and item.name == 'build.prop' and 0 < item.size <= 256 * 1024,
                    '无法读取 Android 系统属性')
            return tar.extractfile(item).read().decode('utf-8')


def system_properties(docker, image_id, work, paths):
    # Nothing from the selected image is executed while inspecting it.
    cid = docker.run(['create', '--pull=never', '--network=none', '--entrypoint', '/system/bin/true',
                      image_id]).strip()
    require(re.fullmatch('[0-9a-f]{64}', cid), '无法确认待检查的镜像容器')
    try:
        return {p: read_build_prop(docker, cid, p, work) for p in paths}
    finally:
        docker.run(['rm', '--volumes', cid], 60)


BASE_REFERENCE = 'redroid/redroid:16.0.0_64only-latest'
BASE_ID = 'sha256:281aa23c50705da1eb751bc58a5c22a3ff2c4ed1b0884f58fe5b24c797283970'


BASE_LAYER = 'sha256:e60f58361d455fd8c1aae141e009755d9925f5c5df9792075e55dfbe998017c9'


def compatible(info):
    # Classic Docker exposes the image config ID, the containerd store exposes
    # a platform manifest or index ID. Always pin the uncompressed root layer.
    lock = json.loads((ARCHIVE.parents[1] / 'redroid-images.json').read_text())['16.0.0_64only-latest']
    return (info.get('Id') in (BASE_ID, lock['amd64'], lock['index'])
            and (info.get('RootFS') or {}).get('Layers') == [BASE_LAYER])


def configure_vendor(prop):
    required = ['ro.zygote=zygote64', 'ro.vendor.build.version.sdk=36', 'ro.dalvik.vm.isa.arm64=x86_64',
                'ro.vendor.product.cpu.abilist=x86_64,arm64-v8a']
    overrides = {'ro.dalvik.vm.native.bridge=libnb.so': 'ro.dalvik.vm.native.bridge=' + BRIDGE,
                 'ro.enable.native.bridge.exec=1': 'ro.enable.native.bridge.exec=0'}
    lines = prop.splitlines()
    require(all(lines.count(pair) == 1 for pair in [*required, *overrides]), '基础镜像与转译库不匹配')
    return '\n'.join(overrides.get(line, line) for line in lines) + '\n'


def stage(docker, info, work):
    require(compatible(info), 'Digitalis 需要指定的 Android 16 x86_64 纯 64 位镜像')
    unpack(work)
    # The QPR2 ARM linker shares pthread TLS with the x86_64 runtime. The
    # original Android 16 r1 runtime has a different bionic_tls offset.
    # Only replace it in the derived image with the matching, intact AOSP APEX.
    runtime = RUNTIME.read_bytes()
    require(hashlib.sha256(runtime).hexdigest() == RUNTIME_SHA256, 'Android 运行库校验失败')
    apex = work / 'system/apex/com.android.runtime.apex'
    apex.parent.mkdir()
    apex.write_bytes(runtime)
    apex.chmod(0o644)
    props = system_properties(docker, info['Id'], work, ['vendor/build.prop'])
    vendor = work / 'vendor'
    vendor.mkdir()
    (vendor / 'build.prop').write_text(configure_vendor(props['vendor/build.prop']))
    (vendor / 'build.prop').chmod(0o644)
    (work / 'system/lib64/libnb.so').symlink_to(BRIDGE)
