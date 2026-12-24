"""Build local Android derivatives from data, never from a client-supplied Dockerfile."""
import base64
import json
import os
import re
import shutil
import stat
import struct
import tempfile
import uuid
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path

from engine import Fault
import gms_bundle
from image_defaults import LABEL, WALLPAPER, read_image_defaults, validate_defaults
from image_profiles import selectable_profile, verified_gms_id

MIB = 1024 ** 2
LIMITS = {'apk': 1024, 'wallpaper': 8, 'overlay': 256}
SETTINGS = {'locale', 'country', 'timezone', 'launcher'}
ARCH = {'arm64': 'arm64', 'aarch64': 'arm64', 'amd64': 'amd64', 'x86_64': 'amd64'}
PART = r'[a-z0-9]+(?:(?:[.]|__?|-+)[a-z0-9]+)*'
REPOSITORY = rf'(?:[a-z0-9.-]+:[1-9][0-9]{{0,4}}/)?{PART}(?:/{PART})*'
TAG = REPOSITORY + r':[a-z0-9_][a-z0-9_.-]{0,127}'
BASE = REPOSITORY + r'(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[a-f0-9]{64})?'
DIGEST = r'sha256:[a-f0-9]{64}'


def require(ok, message='镜像构建包无效', code=400):
    if not ok:
        raise Fault(message, code)


@contextmanager
def staged_directory(root, kit_dir):
    """Only open immediate gateway uploads. Pin both directories against symlink swaps."""
    require(isinstance(kit_dir, (str, Path)))
    kit = Path(kit_dir)
    require(kit.is_absolute() and kit.parent.name == 'image-builds' and kit.parent.parent.resolve() == root
            and re.fullmatch('[a-zA-Z0-9_-]{1,96}', kit.name.removeprefix('recipe-')) and kit.name.startswith('recipe-'))
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(root / 'image-builds', flags)
    try:
        directory = os.open(kit.name, flags, dir_fd=parent)
        try:
            yield directory
        finally:
            os.close(directory)
    finally:
        os.close(parent)


def source(directory, name, maximum):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= maximum:
        os.close(fd)
        raise Fault('构建文件无效或超过大小限制', 400)
    return os.fdopen(fd, 'rb')


def manifest(directory):
    with source(directory, 'kiloray.json', 128 * 1024) as stream:
        data = json.loads(stream.read(128 * 1024 + 1).decode('utf-8'))
    require(isinstance(data, dict) and not set(data) - SETTINGS - {
        'version', 'android', 'architecture', 'base', 'tag', 'assets', 'require_gms', 'include_gms', 'include_attestation'})
    require(type(data.get('require_gms', False)) is bool, 'GMS 检查选项无效')
    require(type(data.get('include_attestation', False)) is bool, '设备认证层选项无效')
    require(type(data.get('version')) is int and data['version'] == 1)
    require(type(data.get('android')) is int and 1 <= data['android'] <= 99)
    require(data.get('architecture') in ('arm64', 'amd64'))
    for key, pattern in (('tag', TAG), ('base', BASE)):
        value = data.get(key)
        require(isinstance(value, str) and len(value) <= 255 and re.fullmatch(pattern, value), '无效的镜像名称或版本')
    gms_bundle.validate_request(data)
    assets = data.get('assets')
    require(isinstance(assets, list) and len(assets) <= 65)
    files = {'asset-' + str(slot) for slot in range(len(assets))}
    require(set(os.listdir(directory)) == files | {'kiloray.json'}, '构建文件清单不匹配')
    return data


def defaults(data):
    result = validate_defaults({key: data[key] for key in (SETTINGS | {'version', 'android'}) if key in data},
                               data['android'])
    if 'country' in result:
        result['country'] = result['country'].upper()
    pair = re.fullmatch(r'(.+)[-_]([A-Za-z]{2})', result.get('locale', ''))
    if pair:
        region = pair[2].upper()
        require(result.get('country', region) == region, '语言和地区不一致')
        result.update(locale=pair[1], country=region)
    return result


def read_apk_manifest(stream, size):
    # Bound the ZIP directory before zipfile parses it. Never extract APK entries.
    stream.seek(max(0, size - 65557))
    end = stream.read()
    pos = end.rfind(b'PK\x05\x06')
    require(pos >= 0 and pos + 22 <= len(end) and 0 < struct.unpack_from('<I', end, pos + 12)[0] <= 16 * MIB
            and end[max(pos-20, 0):pos-16] != b'PK\x06\x07', '无效的 APK 目录')
    with zipfile.ZipFile(stream) as archive:
        records = [item for item in archive.infolist() if item.filename == 'AndroidManifest.xml']
        require(len(records) == 1, 'APK 缺少独立的应用清单')
        item = records[0]
        require(item.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)
                and 0 < item.compress_size <= 16 * MIB and 8 <= item.file_size <= 16 * MIB
                and not (item.flag_bits & 1), '无效的 APK 清单')
        xml = archive.read(item)
    require(len(xml) >= 8 and struct.unpack_from('<II', xml) == (0x80003, len(xml)), '无效的 APK 清单')
    return xml


def check_apk(path):
    with path.open('rb') as stream:
        xml = read_apk_manifest(stream, path.stat().st_size)
    for key in ('split', 'uses-split', 'configForSplit'):
        token = chr(len(key)) + key + '\0'
        require(token.encode() not in xml and token.encode('utf-16le') not in xml, '请使用独立 APK')


def system_target(target):
    return (isinstance(target, str) and len(target) <= 512 and
            not target.startswith('/system/etc/kiloray/') and
            all(re.fullmatch('[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,254}', part) for part in target.split('/')[1:]) and
            re.fullmatch(r'/(?:system|vendor)/(?:bin/.+|etc/init/.+\.rc|etc/.+\.(?:xml|conf|cfg|json|ini|prop|txt|pb|toml|yaml|yml))'
                         r'|/vendor/lib(?:64)?/hw/[^/]+\.so', target))


def copy_assets(directory, context, assets, settings):
    copies, targets = [], []
    counts = dict.fromkeys(LIMITS, 0)
    total = 0
    for slot, item in enumerate(assets):
        require(isinstance(item, dict) and type(item.get('slot')) is int and item['slot'] == slot)
        kind, name = item.get('kind'), item.get('name')
        require(isinstance(kind, str) and kind in LIMITS)
        require(isinstance(name, str) and name not in ('.', '..') and
                re.fullmatch(r'[^/\\\x00-\x1f\x7f]{1,255}', name))
        require(set(item) == {'slot', 'name', 'kind'} | ({'target', 'executable'} if kind == 'overlay' else set()))
        counts[kind] += 1
        require(counts[kind] <= (1 if kind == 'wallpaper' else 32), '构建文件过多')
        filename = 'asset-' + str(slot)
        path = context / filename
        with source(directory, filename, LIMITS[kind] * MIB) as src, path.open('xb') as dst:
            size = os.fstat(src.fileno()).st_size
            total += size
            require(total <= 4096 * MIB, '构建包超过 4 GiB', 413)
            shutil.copyfileobj(src, dst, MIB)
            require(size == dst.tell(), '构建过程中源文件已改变')
        if kind == 'apk':
            require(name.lower().endswith('.apk'))
            check_apk(path)
            target = '/system/app/Kiloray' + uuid.uuid4().hex + '/base.apk'
        elif kind == 'wallpaper':
            require(name.lower().endswith(('.jpg', '.jpeg', '.png')))
            with path.open('rb') as f:
                require(f.read(8).startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff')), '无效的壁纸文件')
            target = WALLPAPER
            settings['wallpaper'] = True
        else:
            target = item['target']
            require(system_target(target) and type(item['executable']) is bool, '系统文件目标路径或权限无效')
        require(not any(old == target or old.startswith(target + '/') or target.startswith(old + '/')
                        for old in targets), '文件目标路径冲突')
        targets.append(target)
        # BuildKit may apply a numeric --chmod to newly created parent directories
        # as well. Set normal file modes at source so directories retain traversal.
        path.chmod(0o755 if item.get('executable') else 0o644)
        copies.append('COPY --link ' + json.dumps([filename, target]))
    return copies


def stage(root, kit_dir, context):
    try:
        with staged_directory(root, kit_dir) as directory:
            data = manifest(directory)
            settings = defaults(data)
            copies = copy_assets(directory, context, data['assets'], settings)
    except (ValueError, OSError, RecursionError, EOFError, zipfile.BadZipFile,
            NotImplementedError, zlib.error, struct.error) as error:
        raise Fault('无法读取镜像构建包或预设无效', 400) from error
    encoded = base64.b64encode(json.dumps(settings).encode()).decode()
    lines = ['FROM ' + data['base'], *copies, f'LABEL {LABEL}="{encoded}"']
    (context / 'Dockerfile').write_text('\n'.join(lines) + '\n')
    return data, settings


def inspect_image(docker, reference, architecture):
    try:
        images = json.loads(docker.run(['image', 'inspect', reference]))
    except ValueError as error:
        raise Fault('无法读取镜像信息', 502) from error
    require(isinstance(images, list) and len(images) == 1 and isinstance(images[0], dict), '找不到目标镜像', 502)
    info = images[0]
    require(info.get('Os') == 'linux' and ARCH.get(info.get('Architecture')) == architecture,
            '实际镜像架构与选择不符', 409)
    require(re.fullmatch(DIGEST, str(info.get('Id'))) and isinstance(info.get('Config'), dict)
            and not info['Config'].get('OnBuild'), '无法验证镜像或镜像带有额外构建指令', 409)
    return info


def ensure_new_tag(docker, tag):
    # Let Docker resolve equivalent names such as docker.io/library/NAME:TAG.
    try:
        docker.run(['image', 'inspect', tag])
    except Fault as error:
        if error.code == 502 and re.search(r'\bNo such image:\s*\S+', str(error)):
            return
        raise
    raise Fault('镜像标签已存在，请使用新版本', 409)


def inherit_translation(profile, original, layers):
    # The parent passed selectable_profile and its ID and layer prefix were checked.
    # The derivative still needs a JNI probe of its own, including on EL9.
    mode = original.get('arm_translation')
    if not mode:
        return
    profile['arm_translation'] = mode
    if mode != 'digitalis' or profile['android'] != '16' or profile['architecture'] != 'x86_64':
        return
    import digitalis
    if (original.get('overlay_sha256') != digitalis.OVERLAY_SHA256
            or len(layers) < 3 or layers[0] != digitalis.BASE_LAYER):
        return
    profile['overlay_sha256'] = digitalis.OVERLAY_SHA256
    node = original.get('gpu_node')
    if profile['gpu'] == 'host' and isinstance(node, str) and re.fullmatch(r'/dev/dri/renderD[0-9]+', node):
        profile['gpu_node'] = node


def bundle_metadata(android, arch):
    if android != '16':
        return {'release': f'MindTheGapps-{android}-{arch}', 'android': android}
    if arch == 'amd64':
        return dict(release=gms_bundle.X86_RELEASE, sha256=gms_bundle.X86_SHA256,
                    safety_center_sha256=gms_bundle.OVERLAY_HASH,
                    clients=gms_bundle.CLIENT_RELEASE, clients_sha256=gms_bundle.CLIENT_SHA256)
    return dict(release=gms_bundle.RELEASE, sha256=gms_bundle.SHA256,
                safety_center_sha256=gms_bundle.OVERLAY_HASH)


def build_recipe(app, kit_dir):
    # Caller owns images.lock. The Docker context only contains our own instructions
    # and numbered copies of approved input files, never the uploaded directory.
    with tempfile.TemporaryDirectory(prefix='build-', dir=app.root) as temp:
        context = Path(temp) / 'context'
        context.mkdir()
        data, settings = stage(app.root, kit_dir, context)
        base, tag, arch = data['base'], data['tag'], data['architecture']
        key = re.sub(r'[^a-z0-9_.-]+', '-', tag)[:64].strip('-')
        android = str(data['android'])
        profiles = app.profiles()
        matches = [p for p in profiles.values() if p.get('reference') == base and selectable_profile(p)]
        require(len(matches) == 1 and str(matches[0].get('android')) == android
                and ARCH.get(matches[0].get('architecture')) == arch, '请重新选择已安装的同版本基础镜像', 409)
        original = matches[0]
        if data.get('require_gms') and not data.get('include_gms'):
            require(original.get('imported') is True, '请选择自行导入的含 GMS 的完整基础镜像', 409)
        require(key not in profiles and not any(p.get('reference') == tag for p in profiles.values()),
                '镜像配置名或标签已存在，请使用新版本', 409)
        before = inspect_image(app.docker, base, arch)
        require(not original.get('image_id') or before['Id'] == original['image_id'], '基础镜像已变更', 409)
        ensure_new_tag(app.docker, tag)
        if data.get('include_gms'):
            gms_bundle.verify_source(original, before, arch, android=android)
            gms_bundle.add_layer(app.root, context, arch, android=android)
        attestation_meta = None
        if data.get('include_attestation'):
            from device_authenticity import add_attestation_layer
            attestation_meta = add_attestation_layer(app.root, context, android=android)
        # Build an untagged image first. No public tag changes until the result is verified.
        receipt = Path(temp) / 'iid'
        app.docker.run(['build', '--quiet', '--network=none', '--pull=false', '--platform', 'linux/' + arch,
                        '--iidfile', str(receipt), str(context)], 600)
        image_id = receipt.read_text().strip() if receipt.is_file() else ''
        require(re.fullmatch(DIGEST, image_id), '构建未返回镜像标识', 502)
        result = inspect_image(app.docker, image_id, arch)
        require(inspect_image(app.docker, base, arch)['Id'] == before['Id'], '基础镜像在构建时已更换', 409)
        layers = (before.get('RootFS') or {}).get('Layers')
        built = (result.get('RootFS') or {}).get('Layers') or []
        require(layers and built[:len(layers)] == layers and result['Id'] == image_id and result['Id'] != before['Id']
                and read_image_defaults(result, android) == settings, '构建结果与基础镜像或预设不符', 502)
        # Validate the final unpublished layer, including any new system APKs.
        gms = None
        parent_has_gms = verified_gms_id(original) == before['Id']
        if data.get('require_gms') or parent_has_gms:
            from gms_image import check_gms_image, record_gms
            gms = check_gms_image(app.docker, image_id, temp)
            require(gms['image_id'] == image_id, 'GMS 检查结果与构建镜像不符', 502)
            require(gms['complete'], '基础镜像的 priv-app 中未核实 ' + '、'.join(gms['missing']), 422)
        ensure_new_tag(app.docker, tag)
        app.docker.run(['image', 'tag', image_id, tag])
        final = inspect_image(app.docker, tag, arch)
        require(final['Id'] == result['Id'], '无法确认镜像标签', 502)
        profile = dict(reference=tag, architecture='x86_64' if arch == 'amd64' else arch, android=android,
                       gpu=original.get('gpu', 'guest'), imported=True, validated=False,
                       image_id=final['Id'], kiloray_defaults=settings)
        inherit_translation(profile, original, layers)
        if gms:
            record_gms(profile, gms)
            bundle = bundle_metadata(android, arch)
            if data.get('include_gms') or (parent_has_gms and original.get('gms_bundle') == bundle):
                profile['gms_bundle'] = bundle
        if attestation_meta:
            profile['attestation'] = attestation_meta
        profiles[key] = profile
        app._write_profiles(profiles)
        return {'name': key, **profile}
