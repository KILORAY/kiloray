"""Opt-in local GMS layer for the tested ReDroid 16 ARM64 and x86_64 Digitalis bases.

The release is fetched separately. Never run a recovery update script or pass a
ZIP filename, an archive path, or user-supplied Docker instructions to Docker.
"""
import hashlib
from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from engine import Fault
from project_layout import PROJECT

BASE = 'redroid/redroid:16.0.0_64only-latest'
BASE_ID = 'sha256:7b1e389bd15f37af3bcd06138f5b2ffa7cfba4332bd5ef54c53e99c2f160a15b'
OVERLAY = PROJECT / 'resources/gms/KiloraySafetyCenter.apk'
OVERLAY_HASH = 'ddd277634f0c9ac92959e662976600f7d60c640c452485e7db1156040683aabe'
RELEASE = 'MindTheGapps-16.0.0-arm64-20261023_034858'
URL = f'https://github.com/MindTheGapps/16.0.0-arm64/releases/download/{RELEASE}/{RELEASE}.zip'
SIZE = 523923293
SHA256 = '6929593937cd85541228e4e5db9cbb5455338bf33c75eabf610de632ac155810'
# These exact APKs were checked with Android apksigner for SDK 36.
APKS = {
    'product/priv-app/GmsCore/GmsCore.apk':
        ('com.google.android.gms', '7e8da09f20d490af64f3432ffa0b82fd035546e54bc6c7b9ac6650edbe8533b3'),
    'product/priv-app/Phonesky/Phonesky.apk':
        ('com.android.vending', '8ee254546102d2a6accf269abe62869c54b098e1ba54fd538a47d2f79b9991d2'),
    'system_ext/priv-app/GoogleServicesFramework/GoogleServicesFramework.apk':
        ('com.google.android.gsf', '41c0d547ac1466e87ccf783e36192cacbda0f6010128327a2503b4330dc8b534'),
}
X86_BASE = 'kiloray/android16-x86_64-digitalis:75f62f9202b7'
X86_RELEASE = 'MindTheGapps-16.0.0-x86_64-20261201'
X86_URL = f'https://github.com/tling0001/MindTheGappsBuilds-for-x86_64/releases/download/20261201/{X86_RELEASE}.zip'
X86_SIZE = 268716892
X86_SHA256 = '86865aa07c9de2c21a168540c5687cc0b54adedafae69c74b9020dc886802518'
# The older Play clients in the 16 archive require a removed GSF provider.
# Use only the two SDK 36 compatible x86_64 apps from Bliss, never its SDK 37 framework.
CLIENT_RELEASE = 'MindTheGapps-17.0.0-x86_64-20261128_194424'
CLIENT_URL = f'https://github.com/BlissOS/vendor_gapps/releases/download/17.0.0/{CLIENT_RELEASE}.zip'
CLIENT_SIZE = 261270032
CLIENT_SHA256 = '89330f156abcb483472d0225e3bc9176a49444f405bad1f2a4e7f6322068c88c'
X86_APKS = {
    'product/priv-app/PrebuiltGmsCore/PrebuiltGmsCore.apk':
        ('com.google.android.gms', '51c4c8ef83f586139cfc678c4daff8fcab059c0a30e1470e19f3657b0cb1bf8f'),
    'product/priv-app/Phonesky/Phonesky.apk':
        ('com.android.vending', 'f8927c214b64ba7155d2d515406b7d39fe429a7cacd285ab96b2115042c9252f'),
    'system_ext/priv-app/GoogleServicesFramework/GoogleServicesFramework.apk':
        APKS['system_ext/priv-app/GoogleServicesFramework/GoogleServicesFramework.apk'],
}
PERMISSIONS = {
    'product': 'privapp-permissions-google-product.xml',
    'system_ext': 'privapp-permissions-google-system-ext.xml',
}
REQUIRED_GMS_PACKAGES = ('com.google.android.gms', 'com.android.vending', 'com.google.android.gsf')
# Official MindTheGapps release repositories per Android version (arm64).
# For amd64 or air-gapped hosts, pre-staged zips in <root>/gms-cache/MindTheGapps-<ver>-<arch>.zip are also accepted.
MINDTHEGAPPS_ARM64_REPOS = {
    '16': 'MindTheGapps/16.0.0-arm64',
    '15': 'MindTheGapps/15.0.0-arm64',
    '14': 'MindTheGapps/14.0.0-arm64',
    '13': 'MindTheGapps/13.0.0-arm64',
    '12': 'MindTheGapps/12.1.0-arm64',
    '11': 'MindTheGapps/11.0.0-arm64',
    '10': 'MindTheGapps/10.0.0-arm64',
    '9': 'MindTheGapps/9.0.0-arm64',
    '8': 'MindTheGapps/8.1.0-arm64',
}


def _matching_redroid_base(base, android):
    if not isinstance(base, str) or not base.startswith('redroid/redroid:'):
        return False
    tag = base.split(':', 1)[1]
    return tag.split('.', 1)[0] == str(android)


def validate_request(data):
    if type(data.get('include_gms', False)) is not bool:
        raise Fault('GMS 选项无效', 400)
    if not data.get('include_gms'):
        return
    if data.get('require_gms') is not True:
        raise Fault('加入 Google 服务需要同时开启 GMS 组件核验', 409)
    android = str(data.get('android', ''))
    arch = data.get('architecture')
    base = data.get('base')
    if arch == 'arm64' and android in MINDTHEGAPPS_ARM64_REPOS and _matching_redroid_base(base, android):
        return
    if arch == 'amd64' and android == '16' and base == X86_BASE:
        return
    if arch == 'amd64' and android in MINDTHEGAPPS_ARM64_REPOS and android != '16' and _matching_redroid_base(base, android):
        return
    raise Fault('加入 Google 服务需要对应版本的 ReDroid 基础镜像或已验证的 Android 16 x86_64 Digitalis 镜像及组件核验', 409)


def _verified_stream(src, dst, expected_size, digest, deadline=None):
    total, actual = 0, hashlib.sha256()
    while True:
        chunk = src.read(1024 ** 2)
        if not chunk:
            break
        total += len(chunk)
        if total > expected_size:
            raise Fault('Google 组件包大小不符', 422)
        if deadline is not None and time.monotonic() > deadline:
            raise Fault('下载 Google 组件超时', 504)
        actual.update(chunk)
        dst.write(chunk)
    if total != expected_size or actual.hexdigest() != digest:
        raise Fault('Google 组件包校验失败，未构建镜像', 422)


def verify_source(profile, inspected, arch, android=16):
    android = str(android)
    if arch == 'arm64':
        if android == '16' and profile.get('reference') == BASE:
            if inspected['Id'] != BASE_ID or profile.get('native_runtime') or profile.get('imported'):
                raise Fault('请选择已核验的 Android 16 ARM64 纯净基础镜像', 409)
            return
        if profile.get('native_runtime') or profile.get('imported') or not _matching_redroid_base(profile.get('reference'), android):
            raise Fault(f'请选择 Android {android} ARM64 纯净 ReDroid 基础镜像', 409)
        return
    if android != '16':
        if profile.get('native_runtime') or profile.get('imported') or not _matching_redroid_base(profile.get('reference'), android):
            raise Fault(f'请选择 Android {android} x86_64 纯净 ReDroid 基础镜像', 409)
        return
    import digitalis
    from image_profiles import verified_translation_id
    layers = (inspected.get('RootFS') or {}).get('Layers') or []
    if not (arch == 'amd64' and profile.get('reference') == X86_BASE
            and profile.get('arm_translation') == 'digitalis'
            and profile.get('overlay_sha256') == digitalis.OVERLAY_SHA256
            and verified_translation_id(profile) == inspected['Id']
            and len(layers) == 3
            and layers[0] == 'sha256:e60f58361d455fd8c1aae141e009755d9925f5c5df9792075e55dfbe998017c9'):
        raise Fault('请选择已通过 ARM64 实测的 Android 16 x86_64 Digitalis 基础镜像', 409)


def _release(root, arch='arm64', *, clients=False):
    if arch == 'amd64' and clients:
        release, size, digest, url = CLIENT_RELEASE, CLIENT_SIZE, CLIENT_SHA256, CLIENT_URL
    elif arch == 'amd64':
        release, size, digest, url = X86_RELEASE, X86_SIZE, X86_SHA256, X86_URL
    elif arch == 'arm64' and not clients:
        release, size, digest, url = RELEASE, SIZE, SHA256, URL
    else:
        raise Fault('不支持该 Google 组件架构', 400)
    cache = root / 'gms-cache'
    cache.mkdir(mode=0o700, exist_ok=True)
    dest = cache / (release + '.zip')
    if dest.is_file() and not dest.is_symlink():
        with dest.open('rb') as src, open(os.devnull, 'wb') as sink:
            try:
                _verified_stream(src, sink, size, digest)
                return dest
            except Fault:
                pass  # Replace corrupted cache only after a verified download.
    if shutil.disk_usage(cache).free < size + 1024 ** 3:
        raise Fault('镜像构建空间不足，请至少预留 1.5 GiB', 507)
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as output:
        pending = Path(output.name)
        try:
            deadline = time.monotonic() + 360
            with urllib.request.urlopen(url, timeout=45) as response:
                if response.status != 200 or not response.geturl().startswith('https://'):
                    raise Fault('下载 Google 组件失败', 502)
                _verified_stream(response, output, size, digest, deadline)
            output.flush()
            os.fsync(output.fileno())
            os.replace(pending, dest)
        except (OSError, urllib.error.URLError) as exc:
            raise Fault('主机无法下载 MindTheGapps，请检查主机网络或离线缓存', 502) from exc
        finally:
            pending.unlink(missing_ok=True)
    return dest


def _files(archive, folder, arch='arm64', clients=None):
    apks = X86_APKS if arch == 'amd64' else APKS
    from gms_image import manifest_package
    from image_builder import read_apk_manifest
    # Destination paths and package IDs are constants, never archive file names.
    for name, (package, digest) in apks.items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        source = clients if arch == 'amd64' and name.startswith('product/') else archive
        if source is None:
            raise Fault('缺少 x86_64 Play 组件', 422)
        info = source.getinfo('system/' + name)
        if not 0 < info.file_size < 256 * 1024 ** 2:
            raise Fault('Google 组件大小异常', 422)
        with source.open(info) as src, target.open('xb') as dst:
            _verified_stream(src, dst, info.file_size, digest)
        with target.open('rb') as f:
            if manifest_package(read_apk_manifest(f, info.file_size)) != package:
                raise Fault('Google 组件包名不符', 422)
    for partition, filename in PERMISSIONS.items():
        expected = {p for name, (p, _) in apks.items() if name.startswith(partition + '/')}
        source = ET.fromstring(archive.read('system/' + partition + '/etc/permissions/' + filename))
        selected = ET.Element('permissions')
        for item in source.findall('privapp-permissions'):
            if item.get('package') in expected:
                selected.append(item)
        if {item.get('package') for item in selected} != expected:
            raise Fault('Google 组件权限配置不完整', 422)
        xml = folder / partition / 'etc/permissions/privapp-permissions-kiloray-gms.xml'
        xml.parent.mkdir(parents=True, exist_ok=True)
        ET.ElementTree(selected).write(xml, encoding='utf-8', xml_declaration=True)
    # Preserve only the two power-management entries for these system apps.
    # No additional permissions, location overrides or recovery scripts.
    source = ET.fromstring(archive.read('system/product/etc/sysconfig/google.xml'))
    selected = ET.Element('config')
    for tag, package in (('allow-in-power-save', 'com.google.android.gms'),
                         ('allow-in-power-save-except-idle', 'com.android.vending')):
        if source.find(f"{tag}[@package='{package}']") is None:
            raise Fault('Google 组件的电源管理配置不完整', 422)
        ET.SubElement(selected, tag, package=package)
    config = folder / 'product/etc/sysconfig/kiloray-gms.xml'
    config.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(selected).write(config, encoding='utf-8', xml_declaration=True)
    # The SDK 36 resource is tied to BASE_ID. It retains the platform sources
    # and registers the additional GMS source with the signer's SHA-256.
    overlay = folder / 'product/overlay/KiloraySafetyCenter.apk'
    overlay.parent.mkdir(parents=True, exist_ok=True)
    data = OVERLAY.read_bytes()
    if hashlib.sha256(data).hexdigest() != OVERLAY_HASH:
        raise Fault('Android 安全中心配置校验失败，未构建镜像', 422)
    overlay.write_bytes(data)
    # The host service uses umask 077. Android's PackageManager needs traversal.
    for path in [folder, *folder.rglob('*')]:
        path.chmod(0o755 if path.is_dir() else 0o644)


def _resolve_multi_version_release(root, android, arch):
    """Locate a cached or official MindTheGapps zip for Android 8..15."""
    import json
    cache = root / 'gms-cache'
    cache.mkdir(mode=0o700, exist_ok=True)
    # 1. Check pre-staged local cache first: MindTheGapps-<android>-<arch>*.zip
    for pattern in (f'MindTheGapps-{android}-{arch}.zip', f'MindTheGapps-{android}.*-{arch}*.zip'):
        matches = sorted(p for p in cache.glob(pattern) if p.is_file() and not p.is_symlink())
        if matches:
            return matches[-1]
    if arch != 'arm64' or str(android) not in MINDTHEGAPPS_ARM64_REPOS:
        raise Fault(f'主机离线缓存缺少 Android {android} ({arch}) Google 组件包，请放入 gms-cache/MindTheGapps-{android}-{arch}.zip', 409)
    repo = MINDTHEGAPPS_ARM64_REPOS[str(android)]
    api_url = f'https://api.github.com/repos/{repo}/releases/latest'
    try:
        req = urllib.request.Request(api_url, headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'KILORAY-GMS'})
        with urllib.request.urlopen(req, timeout=30) as resp:
            meta = json.loads(resp.read(1024 * 1024).decode('utf-8'))
        asset = next((a for a in meta.get('assets', []) if str(a.get('name', '')).endswith('.zip')), None)
        if not asset or not str(asset.get('browser_download_url', '')).startswith('https://'):
            raise Fault(f'未找到 Android {android} ARM64 的 MindTheGapps 发布包', 502)
        dest = cache / f'MindTheGapps-{android}-{arch}.zip'
        expected_size = int(asset.get('size', 0))
        if expected_size <= 0 or expected_size > 1024 ** 3:
            raise Fault('Google 组件包大小异常', 422)
        if shutil.disk_usage(cache).free < expected_size + 1024 ** 3:
            raise Fault('镜像构建空间不足，请至少预留 1.5 GiB', 507)
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as output:
            pending = Path(output.name)
            try:
                deadline = time.monotonic() + 360
                total = 0
                with urllib.request.urlopen(asset['browser_download_url'], timeout=45) as resp:
                    while True:
                        chunk = resp.read(1024 ** 2)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > expected_size or time.monotonic() > deadline:
                            raise Fault('下载 Google 组件超限或超时', 504)
                        output.write(chunk)
                if total != expected_size:
                    raise Fault('Google 组件包下载不完整', 422)
                output.flush()
                os.fsync(output.fileno())
                os.replace(pending, dest)
                return dest
            finally:
                pending.unlink(missing_ok=True)
    except Fault:
        raise
    except (OSError, urllib.error.URLError, ValueError) as exc:
        raise Fault(f'无法获取 Android {android} Google 组件包，请检查网络或放入 gms-cache', 502) from exc


def _extract_generic_gms_layer(archive, folder, android):
    """Extract and manifest-verify core GMS APKs and permissions for Android 8..15."""
    from gms_image import manifest_package
    from image_builder import read_apk_manifest
    android_int = int(android)
    found = {}
    for info in archive.infolist():
        name = info.filename.lstrip('/')
        if info.is_dir() or '..' in name.split('/') or not name.endswith('.apk'):
            continue
        if not name.startswith('system/') or not 0 < info.file_size < 256 * 1024 ** 2:
            continue
        if '/priv-app/' not in name:
            continue
        with archive.open(info) as raw_apk:
            data = raw_apk.read()
        try:
            with tempfile.TemporaryFile() as tmp:
                tmp.write(data)
                tmp.seek(0)
                pkg = manifest_package(read_apk_manifest(tmp, len(data)))
        except Exception:
            continue
        if pkg in REQUIRED_GMS_PACKAGES and pkg not in found:
            rel = name[len('system/'):]
            if android_int <= 9 and (rel.startswith('product/') or rel.startswith('system_ext/')):
                rel = 'priv-app/' + Path(rel).parent.name + '/' + Path(rel).name
            target = folder / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            found[pkg] = rel
    missing = set(REQUIRED_GMS_PACKAGES) - set(found)
    if missing:
        raise Fault('Google 组件包缺少核心应用: ' + ', '.join(sorted(missing)), 422)
    # Extract privapp-permissions for the 3 core packages from any XML in the archive.
    selected_perms = ET.Element('permissions')
    seen_pkgs = set()
    for info in archive.infolist():
        name = info.filename.lstrip('/')
        if '..' in name.split('/') or not name.endswith('.xml') or '/etc/permissions/' not in name:
            continue
        try:
            root_xml = ET.fromstring(archive.read(info))
        except ET.ParseError:
            continue
        for item in root_xml.findall('privapp-permissions'):
            pkg = item.get('package')
            if pkg in REQUIRED_GMS_PACKAGES and pkg not in seen_pkgs:
                selected_perms.append(item)
                seen_pkgs.add(pkg)
    perm_dir = folder / ('etc/permissions' if android_int <= 9 else 'product/etc/permissions')
    perm_dir.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(selected_perms).write(perm_dir / 'privapp-permissions-kiloray-gms.xml', encoding='utf-8', xml_declaration=True)
    sysconfig_dir = folder / ('etc/sysconfig' if android_int <= 9 else 'product/etc/sysconfig')
    sysconfig_dir.mkdir(parents=True, exist_ok=True)
    sysconfig = ET.Element('config')
    ET.SubElement(sysconfig, 'allow-in-power-save', package='com.google.android.gms')
    ET.SubElement(sysconfig, 'allow-in-power-save-except-idle', package='com.android.vending')
    ET.ElementTree(sysconfig).write(sysconfig_dir / 'kiloray-gms.xml', encoding='utf-8', xml_declaration=True)
    for path in [folder, *folder.rglob('*')]:
        path.chmod(0o755 if path.is_dir() else 0o644)


def add_layer(root, context, arch='arm64', android=16):
    android = str(android)
    try:
        if android == '16':
            with ExitStack() as stack:
                archive = stack.enter_context(zipfile.ZipFile(_release(root, arch)))
                clients = (stack.enter_context(zipfile.ZipFile(_release(root, arch, clients=True)))
                           if arch == 'amd64' else None)
                _files(archive, context / 'gms', arch, clients)
        else:
            zip_path = _resolve_multi_version_release(root, android, arch)
            with zipfile.ZipFile(zip_path) as archive:
                _extract_generic_gms_layer(archive, context / 'gms', android)
        with (context / 'Dockerfile').open('a') as out:
            out.write('COPY --link ["gms/", "/system/"]\n')
    except Fault:
        raise
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError, ValueError) as exc:
        raise Fault('无法准备 Google 组件，未发布镜像', 422) from exc
