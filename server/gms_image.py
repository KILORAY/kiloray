"""Read system APK metadata from a stopped, image-only container.

This check establishes package names in privileged app directories. It cannot
establish Google certification, signing identity or runtime readiness.
"""
import re
import struct
import tarfile
import tempfile
import zipfile
import zlib

from engine import Fault
from image_builder import ARCH, BASE, inspect_image, read_apk_manifest
from image_profiles import GMS_PACKAGES as PACKAGES, verified_gms_id

PARTITIONS = ('/product', '/system', '/system_ext', '/system/product', '/system/system_ext')
MIB = 1024 ** 2
NO_INDEX = 0xffffffff


def _check(ok):
    if not ok:
        raise ValueError('Invalid binary manifest')


def _strings(xml, start, end):
    count, styles, flags, data, spans = struct.unpack_from('<5I', xml, start + 8)
    _check(28 + 4 * (count + styles) <= data < end - start)
    limit = start + spans if spans else end
    _check(start + data < limit <= end)

    def get(index):
        _check(index < count)
        at = start + data + struct.unpack_from('<I', xml, start + 28 + index * 4)[0]
        _check(at < limit)
        if flags & 0x100:
            # UTF-8 strings store both UTF-16 and byte lengths.
            at += 2 if xml[at] & 0x80 else 1
            size = xml[at]
            at += 1
            if size & 0x80:
                size = ((size & 127) << 8) | xml[at]
                at += 1
            _check(size <= 1024 and at + size < limit and xml[at + size] == 0)
            return xml[at:at + size].decode('utf-8')
        size = 2 * struct.unpack_from('<H', xml, at)[0]
        at += 2
        _check(size <= 2048 and at + size + 2 <= limit and xml[at + size:at + size + 2] == b'\0\0')
        return xml[at:at + size].decode('utf-16le')
    return get


def manifest_package(xml):
    """Read only the unqualified package attribute of a base APK's manifest."""
    _check(struct.unpack_from('<II', xml) == (0x80003, len(xml)))
    pos, string = 8, None
    while pos < len(xml):
        kind, header, length = struct.unpack_from('<HHI', xml, pos)
        end = pos + length
        _check(8 <= header <= length and end <= len(xml))
        if kind == 1:  # RES_STRING_POOL_TYPE
            _check(header == 28 and string is None)
            string = _strings(xml, pos, end)
        elif kind == 0x102:  # RES_XML_START_ELEMENT_TYPE
            _check(string is not None and header == 16 and length >= 36)
            ext = pos + header
            ns, name, first, stride, count = struct.unpack_from('<IIHHH', xml, ext)
            _check(ns == NO_INDEX and string(name) == 'manifest' and first >= 20 and stride == 20
                   and count <= 256 and ext + first + stride * count <= end)
            package = None
            for slot in range(count):
                ns, key, raw, size, _, kind, value = struct.unpack_from(
                    '<IIIHBBI', xml, ext + first + stride * slot)
                if ns != NO_INDEX:
                    continue
                name = string(key)
                if name == 'split':
                    return None
                if name == 'package':
                    _check(package is None and size == 8 and kind == 3)
                    package = string(value)
                    _check(raw == NO_INDEX or string(raw) == package)
            _check(package)
            return package
        pos = end
    raise ValueError('Manifest element missing')


def _read_directory(stream, partition, found):
    invalid = 0
    directory_seen = False
    stream.seek(0)
    with tarfile.open(fileobj=stream, mode='r:') as archive:
        for index, item in enumerate(archive):
            if index >= 32768:
                raise Fault('GMS 系统目录条目过多', 413)
            name = item.name.removeprefix('./')
            if (name == 'priv-app' and item.isdir()) or name.startswith('priv-app/'):
                directory_seen = True
            if not re.fullmatch(r'priv-app/(?:[^/]+/)?[^/]+\.apk', name):
                continue
            if (not item.isreg() or '..' in name.split('/') or item.sparse is not None
                    or not 0 < item.size <= 1024 * MIB):
                raise Fault('GMS 系统应用路径或大小无效', 422)
            try:
                with archive.extractfile(item) as apk:
                    package = manifest_package(read_apk_manifest(apk, item.size))
            except (Fault, ValueError, IndexError, EOFError, struct.error, zipfile.BadZipFile,
                    NotImplementedError, zlib.error):
                invalid += 1
                continue
            if package in PACKAGES:
                found[package] = partition + '/' + name
    if not directory_seen:
        raise Fault('无法核实镜像的 priv-app 目录归档', 502)
    return invalid


def check_gms_image(docker, image_id, directory):
    # Do not boot Android, mount a user volume or copy /data. Resolve the
    # immutable image ID rather than a mutable tag. Never extract tar paths.
    cid = docker.run(['create', '--pull=never', '--network=none', '--read-only',
                      '--entrypoint=/system/bin/true', image_id]).strip()
    if not re.fullmatch('[0-9a-f]{64}', cid):
        raise Fault('无法确认 GMS 检查容器', 502)
    found, readable, invalid = {}, 0, 0
    try:
        for partition in PARTITIONS:
            with tempfile.NamedTemporaryFile(dir=directory) as stream:
                try:
                    docker.transfer(['cp', cid + ':' + partition + '/priv-app', '-'],
                                    output=stream, timeout=90, limit=4096 * MIB, missing_path=True)
                except Fault as error:
                    # Skip only an explicitly absent optional partition.
                    if error.code == 404:
                        continue
                    if error.code == 502:
                        raise Fault('无法读取镜像的系统应用目录', 502) from error
                    raise
                invalid += _read_directory(stream, partition, found)
                readable += 1
            if len(found) == len(PACKAGES):
                break
    except (tarfile.TarError, OSError) as error:
        raise Fault('无法读取 GMS 系统应用归档', 502) from error
    finally:
        docker.run(['rm', '--volumes', cid])
    if not readable:
        raise Fault('无法读取基础镜像的 priv-app 系统目录', 422)
    missing = [p for p in PACKAGES if p not in found]
    if missing and invalid:
        raise Fault(f'{invalid} 个系统应用清单无法解析，未能核实 ' + '、'.join(missing), 422)
    result = dict(image_id=image_id, packages=found, missing=missing, complete=not missing)
    if not missing and not verified_gms_id(dict(image_id=image_id, gms_check=result)):
        raise Fault('无法核实 GMS 系统组件路径', 422)
    return result


def record_gms(profile, result):
    profile.update(image_id=result['image_id'], gms_check=result)
    if result['complete']:
        profile['gms_system_apks'] = {k: result[k] for k in ('image_id', 'packages')}
    else:
        profile.pop('gms_system_apks', None)


def check_catalog_image(app, body):
    """Inspect only the exact enabled local catalog entry selected by the caller."""
    if not isinstance(body, dict) or set(body) != {'name', 'reference'}:
        raise Fault('请选择已安装的镜像', 400)
    name, ref = body['name'], body['reference']
    if (not isinstance(name, str) or name in ('.', '..') or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', name)
            or not isinstance(ref, str) or len(ref) > 255 or not re.fullmatch(BASE, ref)):
        raise Fault('无效的镜像名称或引用', 400)
    with app.image_operation():
        profile = app.profiles().get(name)
        if not profile or profile.get('disabled') or (profile.get('native_runtime') and not profile.get('validated')):
            raise Fault('找不到可用的本地镜像配置', 404)
        arch = ARCH.get(profile.get('architecture'))
        if profile.get('reference') != ref or not arch:
            raise Fault('镜像配置已变更，请刷新列表', 409)
        image_id = inspect_image(app.docker, ref, arch)['Id']
        expected = profile.get('image_id')
        if not expected:
            # Older receipts may be the only source of a pinned ID.
            check = profile.get('gms_check') or profile.get('gms_system_apks')
            expected = check.get('image_id') if isinstance(check, dict) else None
        if expected and expected != image_id:
            raise Fault('本地镜像与已登记的镜像标识不一致', 409)
        with tempfile.TemporaryDirectory(prefix='gms-', dir=app.root) as directory:
            result = check_gms_image(app.docker, image_id, directory)
        if inspect_image(app.docker, ref, arch)['Id'] != image_id:
            raise Fault('检查过程中镜像已更换，请刷新列表', 409)
        profiles = app.profiles()
        if profiles.get(name) != profile:
            raise Fault('检查过程中镜像配置已变更，请刷新列表', 409)
        record_gms(profiles[name], result)
        app._write_profiles(profiles)
        return result
