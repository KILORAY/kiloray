"""Versioned ReDroid sources shared by the installer, CLI and desktop."""
import hashlib
from importlib import import_module
import json
import re
import subprocess
import sys
from types import SimpleNamespace

import digitalis
from engine import Fault
from image_builder import ARCH, BASE, DIGEST, inspect_image, require
from image_profiles import verified_translation_id
from project_layout import PROJECT, SERVER, TOOLS

ANDROID_SDK = {'8': ('26', '27'), '9': ('28',), '10': ('29',), '11': ('30',),
               '12': ('31', '32'), '13': ('33',), '14': ('34',), '15': ('35',),
               '16': ('36',), '17': ('37',)}
# The two image tools are imported lazily by name. Linux releases include them beside the server.
if TOOLS != SERVER and str(TOOLS) not in sys.path:
    sys.path.append(str(TOOLS))

LOCKFILE = PROJECT / 'resources/redroid-images.json'
SOURCES = {'redroid/redroid:' + tag: data for tag, data in json.loads(LOCKFILE.read_text()).items()}
VERSIONS = tuple(dict.fromkeys(ref.split(':')[1].split('.')[0] for ref in SOURCES))


def architecture(docker):
    host = docker.info()
    target = ARCH.get(host.get('Architecture'))
    require(host.get('OSType') == 'linux' and target, '仅支持 ARM64 或 x86_64 Linux 主机')
    return target


def sources(docker):
    target = architecture(docker)
    rows = []
    for ref, meta in SOURCES.items():
        if target not in meta:
            continue
        row = dict(android=ref.split(':')[1].split('.')[0], reference=ref,
                   compressed_bytes=meta['compressed_bytes'][target],
                   architecture='x86_64' if target == 'amd64' else 'arm64')
        if target == 'amd64' and ref == digitalis.BASE_REFERENCE:
            rows.append(dict(row, arm_translation='digitalis'))
        rows.append(row)
    return rows


def preset(android, target, mode='auto'):
    require(mode in ('auto', 'off', 'required'), '转译模式无效')
    require(android in VERSIONS, '请选择已提供的 Android 版本')
    use_bridge = target == 'amd64' and android == '16' and mode != 'off'
    require(use_bridge or mode != 'required', '自带转译仅支持 Android 16 x86_64')
    only64 = use_bridge or (target == 'arm64' and int(android) >= 12)
    return next(ref for ref in SOURCES if ref.startswith('redroid/redroid:' + android + '.')
                and ('_64only' in ref) == only64), use_bridge


def cached_image(docker, reference, target):
    try:
        return inspect_image(docker, reference, target)
    except Fault as exc:
        if exc.code == 502 and re.search(r'\bNo such (?:image|object):\s*\S+', str(exc)):
            return None
        raise


def fetch(docker, reference, target, no_pull=False):
    """Never overwrite a local tag. Fetch built-in releases by platform digest."""
    lock = SOURCES.get(reference)
    local = cached_image(docker, reference, target)
    if local is not None:
        if lock:
            digests = {item.split('@')[-1] for item in local.get('RepoDigests', []) or []}
            require(digests.intersection((lock['index'], lock[target])) or
                    (reference == digitalis.BASE_REFERENCE and target == 'amd64'
                     and local['Id'] == digitalis.BASE_ID), '本地同名镜像与预设摘要不符，已保留原镜像', 409)
        return local
    pinned = 'redroid/redroid@' + lock[target] if lock else reference
    if not no_pull:
        print(f'正在拉取 Android 镜像 ({pinned[:48]}…，约 700–800 MB，请耐心等待)…', flush=True)
        docker.run(['pull', '--quiet', '--platform', 'linux/' + target, pinned], 900)
    info = cached_image(docker, pinned, target)
    require(info, '本机缺少 ' + reference, 409)
    if lock:
        require(cached_image(docker, reference, target) is None, '下载期间标签已被占用', 409)
        docker.run(['image', 'tag', info['Id'], reference])
        require(inspect_image(docker, reference, target)['Id'] == info['Id'], '镜像标签核对失败', 409)
    return info


def check_custom(store, image_id, android):
    prop = digitalis.system_properties(store.docker, image_id, store.root, ['system/build.prop'])['system/build.prop']
    release = re.search(r'^ro\.(?:system\.)?build\.version\.release=(\d+)(?:\.\d+)*$', prop, re.M)
    sdk = re.search(r'^ro\.(?:system\.)?build\.version\.sdk=(\d+)$', prop, re.M)
    require(release and release[1] == android and (android not in ANDROID_SDK or
            sdk and sdk[1] in ANDROID_SDK[android]), '镜像内的 Android 版本与选择不符', 409)


def ensure_stock(store, target, reference, android, name='', no_pull=False, boot=None):
    profiles = store.profiles() if store.profiles_file.exists() else {}
    match = next((key for key, item in profiles.items() if item.get('reference') == reference), '')
    default = 'redroid' + android
    if reference not in SOURCES:
        default += '-' + hashlib.sha256(reference.encode()).hexdigest()[:10]
    elif default in profiles and not match:
        default += '-64only' if '_64only' in reference else '-standard'
    key = name or match or default
    require((not match or key == match) and (key not in profiles or match == key),
            '已有同名配置或引用，请选择已有镜像', 409)
    prior = profiles.get(key, {})
    require(not prior.get('disabled') and not prior.get('arm_translation')
            and str(prior.get('android', android)) == android, '现有镜像配置不匹配', 409)
    info = fetch(store.docker, reference, target, no_pull)
    require(prior.get('image_id', info['Id']) == info['Id'], '同名镜像 ID 已变化，请先核对镜像', 409)
    if reference not in SOURCES:
        check_custom(store, info['Id'], android)
    row = dict(architecture='x86_64' if target == 'amd64' else 'arm64', android=android,
               gpu='guest', validated=False)
    row.update(prior, reference=reference, image_id=info['Id'])
    require(ARCH.get(row['architecture']) == target, '原有镜像架构不匹配', 409)
    if not prior and reference not in SOURCES:
        row['imported'] = True
    if boot and not row.get('validated'):
        abi = boot(row['image_id'], target, android)
        row.update(boot_abi=abi, validated=True)
    if prior != row:
        profiles[key] = row
        store._write_profiles(profiles)
    return key


def verify_locked(store, key, ref):
    try:
        import_module('verify-x86-translation').verify_locked(store, key, ref)
    except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
        raise Fault(str(exc), 409) from exc
    return dict(store.profiles()[key], name=key)


def verify_request(store, body):
    require(set(body) == {'name', 'reference'} and all(isinstance(v, str) and v for v in body.values()),
            '镜像核验参数无效')
    with store.image_operation():
        return verify_locked(store, body['name'], body['reference'])


def ensure_translation(store, base_key, name=''):
    """Caller holds images.lock. A retry resumes the same image, even after a failed probe."""
    profiles = store.profiles()
    stock = profiles[base_key]
    require(stock['reference'] == digitalis.BASE_REFERENCE and stock.get('image_id') ==
            inspect_image(store.docker, stock['reference'], 'amd64')['Id'],
            'Digitalis 需要匹配的 Android 16 x86_64 镜像')
    tag = 'kiloray/android16-x86_64-digitalis:' + digitalis.OVERLAY_SHA256[:12]
    key = next((k for k, p in profiles.items() if p.get('reference') == tag
                or str(p.get('reference', '')).startswith(tag + '-')), None)
    if key:
        row = profiles[key]
        tag = row['reference']
        require((not name or key == name) and row.get('overlay_sha256') == digitalis.OVERLAY_SHA256
                and row.get('arm_translation') == 'digitalis' and not row.get('disabled'),
                '转译镜像已存在，请核对镜像列表', 409)
        require(inspect_image(store.docker, tag, 'amd64')['Id'] == row.get('image_id'),
                '转译镜像 ID 已变化，未启用', 409)
        if verified_translation_id(row):
            return key
    else:
        args = SimpleNamespace(state=store.root, base=stock['reference'], bridge='digitalis', android='16', name=name)
        key = import_module('build-x86-arm-image').build(store.docker, args, {'overlay_sha256': digitalis.OVERLAY_SHA256})['profile']
    verify_locked(store, key, tag)
    return key


def pull(store, body):
    require(not set(body) - {'name', 'reference', 'android', 'arm_translation'}, '镜像参数无效')
    reference, name = body.get('reference'), body.get('name', '')
    android, bridge = str(body.get('android')), body.get('arm_translation')
    require(isinstance(reference, str) and len(reference) <= 255 and re.fullmatch(BASE, reference)
            and (':' in reference.split('/')[-1] or '@sha256:' in reference)
            and isinstance(name, str) and (not name or re.fullmatch('[a-zA-Z0-9_.][a-zA-Z0-9_.-]{0,63}', name)
            and name not in ('.', '..') and not name.endswith('-')), '镜像引用或配置名无效')
    require(re.fullmatch('[1-9][0-9]?', android) and
            (reference not in SOURCES or reference.startswith('redroid/redroid:' + android + '.')), 'Android 版本错误')
    target = architecture(store.docker)
    require(bridge in (None, '') or (bridge == 'digitalis' and target == 'amd64'
            and reference == digitalis.BASE_REFERENCE), '此镜像不支持内置 ARM64 转译')
    with store.image_operation():
        key = ensure_stock(store, target, reference, android, '' if bridge else name)
        if bridge:
            key = ensure_translation(store, key, name)
        return dict(store.profiles()[key], name=key, imported=True)
