#!/usr/bin/env python3
"""Build and register an x86_64 ReDroid Android image with ARM binary translation.

Supports:
  --bridge ndk      AOSP / Waydroid libndk_translation (ARM64 + ARM32 on x86_64)
  --bridge houdini  Intel libhoudini (ARM64 + ARM32 on x86_64)

Overlay layout expected under --overlay <dir>:
  system/lib/libndk_translation.so   (or libhoudini.so)
  system/lib64/libndk_translation.so (or libhoudini.so)
  system/etc/init/*.rc               (native bridge init script)
  system/etc/binfmt_misc/*           (optional, recommended for native ARM ELF exec)
"""
import argparse
import fcntl
import hashlib
import json
import pathlib
import re
import shutil
import secrets
import sys
import tempfile

# Linux runs this entry point under python -I from a flat release directory.
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE if (HERE / 'KILORAY-RELEASE').is_file() else HERE.parent / 'server'))
from project_layout import PROJECT as SERVICE, source_path
from engine import Docker, Fault, ImageCatalog
import digitalis
from image_builder import BASE, DIGEST, ensure_new_tag, inspect_image, require

REQUIRED_BY_BRIDGE = {
    'ndk': ('system/lib64/libndk_translation.so', 'system/lib/libndk_translation.so'),
    'houdini': ('system/lib64/libhoudini.so', 'system/lib/libhoudini.so'),
}


def validate_overlay(overlay_dir, bridge):
    if bridge not in REQUIRED_BY_BRIDGE:
        raise ValueError('bridge must be ndk or houdini')
    base = pathlib.Path(overlay_dir).resolve()
    if not base.is_dir() or (base / 'system').is_symlink():
        raise ValueError('Overlay directory does not exist: ' + str(base))
    missing = [rel for rel in REQUIRED_BY_BRIDGE[bridge] if not (base / rel).is_file()]
    if missing:
        raise ValueError('Overlay missing required bridge libraries: ' + ', '.join(missing))
    if not any(p.is_file() and p.stat().st_size for p in (base / 'system/etc/init').glob('*.rc')):
        raise ValueError('Overlay missing init script under system/etc/init/*.rc')
    manifest = []
    for path in sorted((base / 'system').rglob('*')):
        rel = path.relative_to(base).as_posix()
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError('Overlay must contain ordinary files and directories: ' + rel)
        if path.is_dir():
            continue
        if rel in REQUIRED_BY_BRIDGE[bridge]:
            # Native bridge libraries themselves run on the Intel/AMD CPU.
            elf_class, machine = (2, 62) if '/lib64/' in rel else (1, 3)
            with path.open('rb') as stream:
                header = stream.read(64)
            if (len(header) < 64 or header[:7] != b'\x7fELF' + bytes([elf_class, 1, 1])
                    or header[16:20] != bytes([3, 0, machine, 0])):
                raise ValueError('Expected an x86 shared object for ' + rel)
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        manifest.append({'path': rel, 'sha256': digest.hexdigest(), 'bytes': path.stat().st_size})
    overall = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    return {'bridge': bridge, 'file_count': len(manifest), 'overlay_sha256': overall, 'files': manifest}


def detect_host_gpu():
    """Prefer Intel/AMD DRM render nodes (i915/xe/amdgpu) over nouveau/software."""
    dri = pathlib.Path('/dev/dri')
    if not dri.is_dir():
        return 'guest', None
    preferred = []
    fallback = []
    for node in sorted(dri.glob('renderD*')):
        uevent = pathlib.Path('/sys/class/drm') / node.name / 'device/uevent'
        driver = ''
        if uevent.is_file():
            for line in uevent.read_text(errors='ignore').splitlines():
                if line.startswith('DRIVER='):
                    driver = line.split('=', 1)[1].strip().lower()
                    break
        if driver in ('i915', 'xe', 'amdgpu', 'radeon'):
            preferred.append(str(node))
        elif driver and driver != 'nouveau':
            fallback.append(str(node))
    chosen = (preferred or fallback or [None])[0]
    return ('host', chosen) if chosen else ('guest', None)


def register_profile(state_dir, profile_name, tag, android_version, bridge, overlay_sha, image_id,
                     gpu='guest', gpu_node=None):
    """Caller holds images.lock and verified the exact published tag."""
    profile_file = pathlib.Path(state_dir) / 'images.json'
    profiles = json.loads(profile_file.read_text()) if profile_file.exists() else {}
    require(profile_name not in profiles and not any(p.get('reference') == tag for p in profiles.values()),
            '已有同名配置或镜像，已保留原来的配置', 409)
    require(re.fullmatch(DIGEST, image_id), '无效的镜像 ID')
    entry = {
        'reference': tag, 'image_id': image_id,
        'architecture': 'x86_64', 'android': str(android_version), 'gpu': gpu,
        'arm_translation': bridge, 'overlay_sha256': overlay_sha,
        'imported': True, 'validated': False,
    }
    if gpu == 'host' and gpu_node:
        entry['gpu_node'] = gpu_node
    profiles[profile_name] = entry
    ImageCatalog(state_dir, None)._write_profiles(profiles)


def stage_overlay(context, args, summary):
    # Never submit the source folder's Dockerfile, ignore rules or unrelated files.
    shutil.copytree(args.overlay / 'system', context / 'system', symlinks=True)
    require(validate_overlay(context, args.bridge) == summary, '准备期间转译文件发生变化')
    for path in context.rglob('*'):
        path.chmod(0o755 if path.is_dir() or path.stat().st_mode & 0o111 else 0o644)
    # Stock ReDroid 16 also refers to the bridge via libnb.so. Generate
    # only these two relative aliases, never accept links from the overlay.
    for name in REQUIRED_BY_BRIDGE[args.bridge]:
        library = context / name
        alias = library.with_name('libnb.so')
        require(not alias.exists(), '请移除转译目录中的 libnb.so，打包时会自动关联所选转译库')
        alias.symlink_to(library.name)
    shutil.copyfile(source_path('x86-arm-translation.Dockerfile', SERVICE), context / 'Dockerfile')


def build_layer(docker, args, summary, before):
    # Only COPY/LABEL, so the layer can also be checked by a cross-builder.
    with tempfile.TemporaryDirectory(dir=args.state) as tmp:
        context = pathlib.Path(tmp) / 'context'
        context.mkdir()
        if args.bridge == 'digitalis':
            digitalis.stage(docker, before, context)
            # umask 077 in the self-extracting installer must not prevent app access.
            for path in context.rglob('*'):
                if path.is_dir():
                    path.chmod(0o755)
            (context / 'Dockerfile').write_text(
                'ARG BASE\nFROM ${BASE}\nARG BRIDGE\nLABEL kiloray.x86-arm-bridge="${BRIDGE}"\n'
                'COPY system/ /system/\nCOPY vendor/build.prop /vendor/build.prop\n')
        else:
            stage_overlay(context, args, summary)
        receipt = pathlib.Path(tmp) / 'iid'
        docker.run(['build', '--quiet', '--platform', 'linux/amd64', '--network=none', '--pull=false',
                    '--build-arg', 'BASE=' + args.base, '--build-arg', 'BRIDGE=' + args.bridge,
                    '--iidfile', str(receipt), str(context)], 600)
        image_id = receipt.read_text().strip()
    require(re.fullmatch(DIGEST, image_id), '无法验证新镜像标识')
    after = inspect_image(docker, image_id, 'amd64')
    layers = (before.get('RootFS') or {}).get('Layers')
    result = (after.get('RootFS') or {}).get('Layers') or []
    require(layers and result[:len(layers)] == layers and len(result) > len(layers)
            and after['Id'] == image_id and inspect_image(docker, args.base, 'amd64')['Id'] == before['Id']
            and (after['Config'].get('Labels') or {}).get('kiloray.x86-arm-bridge') == args.bridge,
            '构建结果与基础镜像或转译配置不符')
    return image_id


def build(docker, args, summary):
    host = docker.info()
    require(host.get('OSType') == 'linux' and host.get('Architecture') in ('amd64', 'x86_64'),
            '仅能在 Linux x86_64 主机上注册转译镜像')
    require(re.fullmatch(BASE, args.base) and re.fullmatch(r'[1-9][0-9]?', args.android),
            '无效的基础镜像或 Android 版本')
    before = inspect_image(docker, args.base, 'amd64')
    if args.bridge == 'digitalis':
        require(digitalis.compatible(before) and args.android == '16', 'Digitalis 基础镜像不匹配')
    suffix = summary['overlay_sha256'][:12]
    profile_name = f'redroid{args.android}-x86_64-{args.bridge}-{suffix}'
    if args.bridge == "digitalis" and getattr(args, "name", ""):
        profile_name = args.name
    tag = f'kiloray/android{args.android}-x86_64-{args.bridge}:{suffix}'
    catalog = args.state / 'images.json'
    profiles = json.loads(catalog.read_text()) if catalog.exists() else {}
    require(profile_name not in profiles and not any(p.get('reference') == tag for p in profiles.values()),
            '已有同名配置或镜像，已保留原来的配置', 409)
    try:
        ensure_new_tag(docker, tag)
    except Fault as exc:
        if args.bridge != 'digitalis' or exc.code != 409:
            raise
        # An installer rollback can leave the built tag without a catalog
        # entry. Never trust or replace an unregistered tag on a retry.
        tag += '-' + secrets.token_hex(5)
    image_id = build_layer(docker, args, summary, before)
    ensure_new_tag(docker, tag)
    docker.run(['image', 'tag', image_id, tag])
    require(inspect_image(docker, tag, 'amd64')['Id'] == image_id, '发布后镜像 ID 不符')
    gpu_mode = getattr(args, 'gpu', 'guest')
    gpu_node = None
    if gpu_mode == 'auto':
        gpu_mode, gpu_node = detect_host_gpu()
    elif gpu_mode == 'host':
        _, gpu_node = detect_host_gpu()
    register_profile(args.state, profile_name, tag, args.android, args.bridge, summary['overlay_sha256'], image_id,
                     gpu=gpu_mode, gpu_node=gpu_node)
    return dict(built=True, profile=profile_name, image=tag, bridge=args.bridge, image_id=image_id, validated=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', default='redroid/redroid:16.0.0-latest')
    parser.add_argument('--android', default='16')
    parser.add_argument('--bridge', choices=['ndk', 'houdini'], default='ndk')
    parser.add_argument('--overlay', type=pathlib.Path, required=True)
    parser.add_argument('--socket', default='/var/run/docker.sock')
    parser.add_argument('--state', type=pathlib.Path, default=SERVICE / 'state/linux-runtime')
    parser.add_argument('--gpu', choices=['auto', 'host', 'guest'], default='auto')
    parser.add_argument('--verify-only', action='store_true')
    args = parser.parse_args()

    summary = validate_overlay(args.overlay, args.bridge)
    if args.verify_only:
        print(json.dumps({'overlay_checked': True, 'validated': False, 'bridge': args.bridge, 'file_count': summary['file_count'],
                          'overlay_sha256': summary['overlay_sha256']}, indent=2))
        return

    args.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (args.state / 'images.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = build(Docker(socket=str(pathlib.Path(args.socket).resolve())), args, summary)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    try:
        main()
    except BlockingIOError:
        raise SystemExit('主机正在执行其他镜像任务')
    except (OSError, ValueError, RuntimeError, Fault) as exc:
        raise SystemExit(str(exc))
