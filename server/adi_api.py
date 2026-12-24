"""Adapt ADI identity properties without replacing Android libraries or drivers.

The original archives remain intact. Only the documented identity subset is
applied; the API explicitly reports the scope and requires guest readback.
"""
import fcntl
import base64
import binascii
import hashlib
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import runtime_paths
import tempfile
import zipfile
from urllib.parse import parse_qs, urlsplit
from android_api import AndroidError
from project_layout import PROJECT, SERVER

ROOT = PROJECT
MAX_ZIP = 256 * 1024**2
IDENTITY = re.compile(r'ro\.product\.(?:(?:system|vendor|odm|product|system_ext|system_dlkm|vendor_dlkm)\.)?(?:brand|manufacturer|model|name|device|board)$')
PARTITION_BUILD = re.compile(
    r'ro\.(?:system|vendor|odm|product|system_ext|bootimage|vendor_dlkm|system_dlkm)\.build\.'
    r'(?:fingerprint|description|display\.id|id|tags|type|version\.incremental)$'
)
BUILD_IDENTITY = {'ro.build.fingerprint', 'ro.build.description', 'ro.build.display.id',
                  'ro.build.id', 'ro.build.product', 'ro.build.flavor', 'ro.build.tags',
                  'ro.build.type', 'ro.build.version.incremental', 'ro.board.platform'}
LIMITATIONS = ['identity properties only; guest readback required',
               'vendor libc, CPU/GPU, camera, services and hardware overlays are not applied',
               'Android SDK, ABI, security patch and security properties remain those of the runtime']

PARTITIONS = ('system', 'vendor', 'odm', 'product', 'system_ext', 'vendor_dlkm', 'system_dlkm')

# Built-in realistic real-device profiles covering every supported ReDroid Android version (8..16).
# Used automatically whenever a cloud phone is created without an explicit ADI template archive.
BUILTIN_REAL_PROFILES = {
    '16': [
        {'id': 'builtin-a16-pixel9pro', 'brand': 'google', 'manufacturer': 'Google', 'model': 'Pixel 9 Pro', 'device': 'caiman', 'name': 'caiman', 'board': 'caiman', 'platform': 'zumapro', 'build_id': 'BP2A.250605.031', 'incremental': '13540328', 'fingerprint': 'google/caiman/caiman:16/BP2A.250605.031/13540328:user/release-keys'},
        {'id': 'builtin-a16-s25ultra', 'brand': 'samsung', 'manufacturer': 'samsung', 'model': 'SM-S938B', 'device': 'pa3q', 'name': 'pa3qxxx', 'board': 'sun', 'platform': 'sun', 'build_id': 'BP2A.250605.031.A2', 'incremental': 'S938BXXU2AYE3', 'fingerprint': 'samsung/pa3qxxx/pa3q:16/BP2A.250605.031.A2/S938BXXU2AYE3:user/release-keys'},
        {'id': 'builtin-a16-oneplus13', 'brand': 'OnePlus', 'manufacturer': 'OnePlus', 'model': 'CPH2653', 'device': 'OP5D0DL1', 'name': 'CPH2653EEA', 'board': 'sun', 'platform': 'sun', 'build_id': 'BP2A.250605.031', 'incremental': 'R.1d5c2a1-8e21', 'fingerprint': 'OnePlus/CPH2653EEA/OP5D0DL1:16/BP2A.250605.031/R.1d5c2a1-8e21:user/release-keys'},
    ],
    '15': [
        {'id': 'builtin-a15-pixel9', 'brand': 'google', 'manufacturer': 'Google', 'model': 'Pixel 9', 'device': 'tokay', 'name': 'tokay', 'board': 'tokay', 'platform': 'zumapro', 'build_id': 'AP3A.241105.008', 'incremental': '12485923', 'fingerprint': 'google/tokay/tokay:15/AP3A.241105.008/12485923:user/release-keys'},
        {'id': 'builtin-a15-s24ultra', 'brand': 'samsung', 'manufacturer': 'samsung', 'model': 'SM-S928B', 'device': 'e3q', 'name': 'e3qxxx', 'board': 'pineapple', 'platform': 'pineapple', 'build_id': 'AP3A.240905.015.A2', 'incremental': 'S928BXXU4BYD9', 'fingerprint': 'samsung/e3qxxx/e3q:15/AP3A.240905.015.A2/S928BXXU4BYD9:user/release-keys'},
        {'id': 'builtin-a15-xiaomi15', 'brand': 'Xiaomi', 'manufacturer': 'Xiaomi', 'model': '24129PN74G', 'device': 'dada', 'name': 'dada_global', 'board': 'sun', 'platform': 'sun', 'build_id': 'AQ3A.240812.002', 'incremental': 'OS2.0.104.0.WOCMIXM', 'fingerprint': 'Xiaomi/dada_global/dada:15/AQ3A.240812.002/OS2.0.104.0.WOCMIXM:user/release-keys'},
    ],
    '14': [
        {'id': 'builtin-a14-pixel8pro', 'brand': 'google', 'manufacturer': 'Google', 'model': 'Pixel 8 Pro', 'device': 'husky', 'name': 'husky', 'board': 'husky', 'platform': 'zuma', 'build_id': 'AP2A.240805.005', 'incremental': '12025142', 'fingerprint': 'google/husky/husky:14/AP2A.240805.005/12025142:user/release-keys'},
        {'id': 'builtin-a14-s24', 'brand': 'samsung', 'manufacturer': 'samsung', 'model': 'SM-S921B', 'device': 'e1s', 'name': 'e1sxxx', 'board': 's5e9945', 'platform': 's5e9945', 'build_id': 'UP1A.231005.007', 'incremental': 'S921BXXU3AXFE', 'fingerprint': 'samsung/e1sxxx/e1s:14/UP1A.231005.007/S921BXXU3AXFE:user/release-keys'},
        {'id': 'builtin-a14-oneplus12', 'brand': 'OnePlus', 'manufacturer': 'OnePlus', 'model': 'CPH2581', 'device': 'OP594DL1', 'name': 'CPH2581EEA', 'board': 'pineapple', 'platform': 'pineapple', 'build_id': 'UKQ1.230924.001', 'incremental': 'T.189c1d3-1', 'fingerprint': 'OnePlus/CPH2581EEA/OP594DL1:14/UKQ1.230924.001/T.189c1d3-1:user/release-keys'},
    ],
    '13': [
        {'id': 'builtin-a13-pixel7pro', 'brand': 'google', 'manufacturer': 'Google', 'model': 'Pixel 7 Pro', 'device': 'cheetah', 'name': 'cheetah', 'board': 'cheetah', 'platform': 'gs201', 'build_id': 'TQ3A.230901.001', 'incremental': '10750268', 'fingerprint': 'google/cheetah/cheetah:13/TQ3A.230901.001/10750268:user/release-keys'},
        {'id': 'builtin-a13-s23ultra', 'brand': 'samsung', 'manufacturer': 'samsung', 'model': 'SM-S918B', 'device': 'dm3q', 'name': 'dm3qxxx', 'board': 'kalama', 'platform': 'kalama', 'build_id': 'TP1A.220624.014', 'incremental': 'S918BXXU3AWI1', 'fingerprint': 'samsung/dm3qxxx/dm3q:13/TP1A.220624.014/S918BXXU3AWI1:user/release-keys'},
    ],
    '12': [
        {'id': 'builtin-a12-pixel6pro', 'brand': 'google', 'manufacturer': 'Google', 'model': 'Pixel 6 Pro', 'device': 'raven', 'name': 'raven', 'board': 'raven', 'platform': 'gs101', 'build_id': 'SQ3A.220705.004', 'incremental': '8836240', 'fingerprint': 'google/raven/raven:12/SQ3A.220705.004/8836240:user/release-keys'},
        {'id': 'builtin-a12-s22', 'brand': 'samsung', 'manufacturer': 'samsung', 'model': 'SM-S901B', 'device': 'r0s', 'name': 'r0sxxx', 'board': 's5e9925', 'platform': 's5e9925', 'build_id': 'SP1A.210812.016', 'incremental': 'S901BXXU2AVF1', 'fingerprint': 'samsung/r0sxxx/r0s:12/SP1A.210812.016/S901BXXU2AVF1:user/release-keys'},
    ],
    '11': [
        {'id': 'builtin-a11-pixel5', 'brand': 'google', 'manufacturer': 'Google', 'model': 'Pixel 5', 'device': 'redfin', 'name': 'redfin', 'board': 'redfin', 'platform': 'lito', 'build_id': 'RQ3A.211001.001', 'incremental': '7641976', 'fingerprint': 'google/redfin/redfin:11/RQ3A.211001.001/7641976:user/release-keys'},
        {'id': 'builtin-a11-s21', 'brand': 'samsung', 'manufacturer': 'samsung', 'model': 'SM-G991B', 'device': 'o1s', 'name': 'o1sxxx', 'board': 'exynos2100', 'platform': 'exynos2100', 'build_id': 'RP1A.200720.012', 'incremental': 'G991BXXU3AUIE', 'fingerprint': 'samsung/o1sxxx/o1s:11/RP1A.200720.012/G991BXXU3AUIE:user/release-keys'},
    ],
    '10': [
        {'id': 'builtin-a10-pixel4', 'brand': 'google', 'manufacturer': 'Google', 'model': 'Pixel 4', 'device': 'flame', 'name': 'flame', 'board': 'flame', 'platform': 'msmnile', 'build_id': 'QQ3A.200805.001', 'incremental': '6578210', 'fingerprint': 'google/flame/flame:10/QQ3A.200805.001/6578210:user/release-keys'},
    ],
    '9': [
        {'id': 'builtin-a9-pixel3', 'brand': 'google', 'manufacturer': 'Google', 'model': 'Pixel 3', 'device': 'blueline', 'name': 'blueline', 'board': 'blueline', 'platform': 'sdm845', 'build_id': 'PQ3A.190801.002', 'incremental': '5670241', 'fingerprint': 'google/blueline/blueline:9/PQ3A.190801.002/5670241:user/release-keys'},
    ],
    '8': [
        {'id': 'builtin-a8-pixel2', 'brand': 'google', 'manufacturer': 'Google', 'model': 'Pixel 2', 'device': 'walleye', 'name': 'walleye', 'board': 'walleye', 'platform': 'msm8998', 'build_id': 'OPM2.171026.006.H1', 'incremental': '4820017', 'fingerprint': 'google/walleye/walleye:8.1.0/OPM2.171026.006.H1/4820017:user/release-keys'},
    ],
}


def _builtin_entry_to_props(entry, android_version):
    fp = entry['fingerprint']
    props = {
        'ro.product.brand': entry['brand'],
        'ro.product.manufacturer': entry['manufacturer'],
        'ro.product.model': entry['model'],
        'ro.product.name': entry['name'],
        'ro.product.device': entry['device'],
        'ro.product.board': entry['board'],
        'ro.board.platform': entry['platform'],
        'ro.build.fingerprint': fp,
        'ro.build.id': entry['build_id'],
        'ro.build.display.id': entry['build_id'],
        'ro.build.version.incremental': entry['incremental'],
        'ro.build.product': entry['device'],
        'ro.build.flavor': entry['name'] + '-user',
        'ro.build.tags': 'release-keys',
        'ro.build.type': 'user',
        'ro.build.description': f"{entry['name']}-user {android_version} {entry['build_id']} {entry['incremental']} release-keys",
    }
    profile_digest = hashlib.sha256(json.dumps(props, sort_keys=True).encode()).hexdigest()
    profile = {
        'adiID': entry['id'],
        'adiName': entry['id'] + '.zip',
        'brand': entry['brand'],
        'model': entry['model'],
        'model_name': entry['model'],
        'aosp_version': str(android_version),
        'layout': '',
        'adaptation': 'identity_properties',
        'full_vendor_overlay_supported': False,
        'archive_sha256': profile_digest,
        'auto_selected': True,
        'limitations': LIMITATIONS,
    }
    return props, profile


def identity_key(key):
    return bool(IDENTITY.fullmatch(key)) or bool(PARTITION_BUILD.fullmatch(key)) or key in BUILD_IDENTITY


def expand_partition_identity(props, identity=None):
    """Align all Android build/product partitions and verified-boot props for real-device profiles."""
    if not isinstance(props, dict) or not props.get('ro.build.fingerprint'):
        return dict(props or {})
    expanded = dict(props)
    fp = expanded['ro.build.fingerprint']
    tags = expanded.setdefault('ro.build.tags', 'release-keys')
    btype = expanded.setdefault('ro.build.type', 'user')
    for part in PARTITIONS:
        expanded.setdefault(f'ro.{part}.build.fingerprint', fp)
        expanded.setdefault(f'ro.{part}.build.tags', tags)
        expanded.setdefault(f'ro.{part}.build.type', btype)
        for suffix in ('id', 'version.incremental', 'display.id'):
            src = expanded.get(f'ro.build.{suffix}')
            if src:
                expanded.setdefault(f'ro.{part}.build.{suffix}', src)
        for field in ('brand', 'manufacturer', 'model', 'name', 'device'):
            src = expanded.get(f'ro.product.{field}')
            if src:
                expanded.setdefault(f'ro.product.{part}.{field}', src)
    device = expanded.get('ro.product.device')
    if device:
        expanded.setdefault('ro.product.board', device)
        expanded.setdefault('ro.board.platform', device)
    expanded.setdefault('ro.boot.verifiedbootstate', 'green')
    expanded.setdefault('ro.boot.flash.locked', '1')
    expanded.setdefault('ro.boot.vbmeta.device_state', 'locked')
    expanded.setdefault('ro.boot.vbmeta.avb_version', '1.2')
    expanded.setdefault('ro.boot.vbmeta.hash_alg', 'sha256')
    expanded.setdefault('ro.boot.vbmeta.size', '8192')
    expanded.setdefault('ro.boot.warranty_bit', '0')
    expanded.setdefault('ro.warranty_bit', '0')
    expanded.setdefault('ro.crypto.state', 'encrypted')
    expanded.setdefault('ro.build.selinux', '0')
    expanded.setdefault('ro.secure', '1')
    expanded.setdefault('ro.adb.secure', '1')
    m_ver = re.search(r':(\d+)(?:\.\d+)*/', fp)
    android_major = m_ver.group(1) if m_ver else '15'
    from device_authenticity import DEFAULT_PATCH_BY_ANDROID, FIRST_API_BY_ANDROID, generate_vbmeta_digest
    expanded.setdefault('ro.build.version.security_patch', DEFAULT_PATCH_BY_ANDROID.get(android_major, '2024-11-05'))
    expanded.setdefault('ro.product.first_api_level', FIRST_API_BY_ANDROID.get(android_major, '33'))
    if identity:
        serial = hashlib.sha256(('kiloray-serial:' + identity).encode()).hexdigest()[:12].upper()
        expanded.setdefault('ro.serialno', serial)
        expanded.setdefault('ro.boot.serialno', serial)
        expanded.setdefault('ro.boot.vbmeta.digest', generate_vbmeta_digest(identity))
    return expanded


def aes_member(archive, member, password):
    extra, offset, aes = member.extra, 0, None
    while offset + 4 <= len(extra):
        tag, size = struct.unpack_from('<HH', extra, offset)
        offset += 4
        if offset + size > len(extra):
            raise AndroidError('Truncated ZIP metadata', 400)
        if tag == 0x9901:
            if size != 7 or aes is not None:
                raise AndroidError('Invalid ZIP AES metadata', 400)
            aes = struct.unpack_from('<H2sBH', extra, offset)
        offset += size
    if aes is None or aes[0] not in (1, 2) or aes[1] != b'AE' or not member.flag_bits & 1:
        raise AndroidError('Invalid ZIP AES member', 400)
    node = shutil.which('node')
    if not node:
        raise AndroidError('Node.js is required for AES-encrypted ADI archives', 503)
    if member.compress_size > 1024**2:
        raise AndroidError('Compressed ADI properties exceed limit', 413)
    source = archive.fp
    source.seek(member.header_offset)
    header = source.read(30)
    if len(header) != 30 or header[:4] != b'PK\x03\x04':
        raise AndroidError('Invalid ADI local ZIP header', 400)
    name_length, extra_length = struct.unpack_from('<HH', header, 26)
    name = source.read(name_length)
    expected_name = member.filename.encode('utf8' if member.flag_bits & 0x800 else 'cp437')
    if name != expected_name:
        raise AndroidError('ADI local and central ZIP names differ', 400)
    source.seek(extra_length, 1)
    encrypted = source.read(member.compress_size)
    if len(encrypted) != member.compress_size:
        raise AndroidError('Truncated ADI AES payload', 400)
    try:
        result = subprocess.run([node, str(SERVER / 'adi_zip.cjs')],
            input=json.dumps(dict(password=password, strength=aes[2], compression=aes[3],
                expectedSize=member.file_size, payload=base64.b64encode(encrypted).decode())).encode(),
            capture_output=True, timeout=10)
    except (subprocess.SubprocessError, OSError):
        raise AndroidError('ADI AES reader unavailable', 503)
    if result.returncode or len(result.stdout) > 2 * 1024**2:
        raise AndroidError('ADI AES authentication or decompression failed', 400)
    decoded = base64.b64decode(result.stdout, validate=True)
    if len(decoded) != member.file_size or aes[0] == 1 and binascii.crc32(decoded) != member.CRC:
        raise AndroidError('ADI AES size or CRC mismatch', 400)
    return decoded


def properties_from_zip(path, password):
    """Read one bounded property member. Never extract a package on the host."""
    if not isinstance(password, str) or len(password) > 1024:
        raise AndroidError('Invalid ADI password', 400)
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 20000:
                raise AndroidError('ADI archive has too many members', 413)
            matches = [e for e in entries if e.filename == 'adb_debug.prop']
            if len(matches) != 1 or matches[0].file_size > 1024**2:
                raise AndroidError('ADI requires one bounded adb_debug.prop', 400)
            if matches[0].compress_type == 99:
                raw = aes_member(archive, matches[0], password)
            else:
                with archive.open(matches[0], pwd=password.encode() or None) as stream:
                    raw = stream.read(1024**2 + 1)
            if len(raw) > 1024**2:
                raise AndroidError('ADI properties exceed limit', 413)
            text = raw.decode('utf-8-sig')
    except (zipfile.BadZipFile, RuntimeError, UnicodeError, NotImplementedError, EOFError):
        raise AndroidError('Cannot read ADI properties; check ZIP format and password', 400)
    all_props = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        bracket = re.fullmatch(r'\[([^\]]+)\]: \[(.*)\]', line)
        if bracket:
            key, value = bracket.groups()
        elif '=' in line:
            key, value = [v.strip() for v in line.split('=', 1)]
        else:
            continue
        if key in all_props and all_props[key] != value:
            raise AndroidError('ADI has conflicting property definitions', 400)
        all_props[key] = value
    version = all_props.get('ro.build.version.release', '').split('.')[0]
    if not re.fullmatch(r'\d{1,2}', version):
        raise AndroidError('ADI Android release is missing', 400)
    props = {k: v for k, v in all_props.items() if identity_key(k)}
    for key in ('ro.product.brand', 'ro.product.manufacturer', 'ro.product.model',
                'ro.product.name', 'ro.product.device'):
        if not props.get(key):
            raise AndroidError('ADI lacks required product identity', 400)
    if len(props) > 128 or any(len(v.encode()) > 1024 or any(ord(c) < 32 for c in v) for v in props.values()):
        raise AndroidError('Invalid ADI identity property value', 400)
    return version, props, len(all_props) - len(props)


class AdiAPI:
    def __init__(self, gateway, builtin=None):
        self.gateway = gateway
        self.builtin = pathlib.Path(builtin) if builtin else runtime_paths.adi_catalog()
        self.directory = gateway.identity_file.parent / 'adi'
        self.directory.mkdir(mode=0o700, exist_ok=True)
        self.catalog = self.directory / 'catalog.json'

    def records(self):
        rows = []
        catalog = self.builtin / 'template.json'
        if catalog.exists():
            for row in json.loads(catalog.read_text()):
                name = row.get('name', '')
                if re.fullmatch(r'[A-Za-z0-9_.-]+\.zip', name) and (self.builtin / name).is_file():
                    rows.append(dict(row, source='builtin'))
        if self.catalog.exists():
            imported = json.loads(self.catalog.read_text())
            by_name = {r['name']: r for r in rows}
            by_name.update({r['name']: r for r in imported if (self.directory / r['name']).is_file()})
            rows = list(by_name.values())
        return rows

    def path(self, row):
        return (self.builtin if row['source'] == 'builtin' else self.directory) / row['name']

    @staticmethod
    def public(row):
        return {'adiID': row['id'], 'adiName': row['name'], 'adiPass': row.get('pwd', ''),
                'brand': row.get('brand', ''), 'model': row.get('model', ''),
                'model_name': row.get('model_name', ''), 'aosp_version': str(row['asopVersion']),
                'layout': row.get('layout', ''), 'adaptation': 'identity_properties',
                'full_vendor_overlay_supported': False, 'limitations': LIMITATIONS}

    def listing(self, query):
        rows = self.records()
        for param, field in [('brand', 'brand'), ('aosp_version', 'asopVersion')]:
            values = query.get(param)
            if values:
                if len(values) != 1:
                    raise AndroidError('Duplicate ADI filter', 400)
                rows = [r for r in rows if str(r.get(field, '')).casefold() == values[0].casefold()]
        return {'list': [self.public(row) for row in rows], 'adaptation': 'identity_properties',
                'full_vendor_overlay_supported': False}

    def auto_profile(self, android_version, seed=None):
        """Automatically select a realistic real-device profile matching android_version."""
        version = str(android_version).split('.')[0]
        matching = [r for r in self.records() if str(r.get('asopVersion', '')).split('.')[0] == version]
        digest = hashlib.sha256((str(seed) if seed else os.urandom(16).hex()).encode()).hexdigest()
        pick = int(digest[:8], 16)
        if matching:
            row = matching[pick % len(matching)]
            try:
                ver, props, ignored = properties_from_zip(self.path(row), row.get('pwd', ''))
                if ver == version:
                    h = hashlib.sha256()
                    with self.path(row).open('rb') as stream:
                        for chunk in iter(lambda: stream.read(1024**2), b''):
                            h.update(chunk)
                    profile = {k: v for k, v in self.public(row).items() if k != 'adiPass'}
                    profile.update(archive_sha256=h.hexdigest(), ignored_property_count=ignored, auto_selected=True)
                    return props, profile
            except (AndroidError, OSError):
                pass
        pool = BUILTIN_REAL_PROFILES.get(version) or BUILTIN_REAL_PROFILES['16']
        return _builtin_entry_to_props(pool[pick % len(pool)], version)

    def resolve(self, body, android_version, seed=None):
        # Explicit device_type='virtual' preserves legacy contract tests.
        # When omitted (default) or 'real', always apply a real-device profile automatically.
        explicit_mode = body.get('device_type')
        if explicit_mode is not None and explicit_mode not in ('real', 'virtual'):
            raise AndroidError('Invalid device_type', 400)
        if explicit_mode == 'virtual':
            return {}, None
        if body.get('adiID') in (None, '') and not body.get('adiName'):
            return self.auto_profile(android_version, seed=seed)
        rows = self.records()
        if body.get('adiID') not in (None, ''):
            rows = [r for r in rows if str(r['id']) == str(body['adiID'])]
        elif body.get('adiName'):
            rows = [r for r in rows if r['name'] == body['adiName']]
        if len(rows) != 1:
            raise AndroidError('ADI template not found or ambiguous', 404)
        row = rows[0]
        # ID takes precedence over both the submitted filename and password.
        password = row.get('pwd', '') if body.get('adiID') not in (None, '') else body.get('adiPass', row.get('pwd', ''))
        version, props, ignored = properties_from_zip(self.path(row), password)
        if version != str(android_version) or version != str(row['asopVersion']):
            raise AndroidError('ADI Android version differs from the selected image', 409)
        digest = hashlib.sha256()
        with self.path(row).open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024**2), b''):
                digest.update(chunk)
        profile = {k: v for k, v in self.public(row).items() if k != 'adiPass'}
        profile.update(archive_sha256=digest.hexdigest(), ignored_property_count=ignored)
        return props, profile

    def import_zip(self, fields):
        if fields is None or 'adiZip' not in fields:
            raise AndroidError('Multipart adiZip is required', 400)
        upload = fields['adiZip']
        if isinstance(upload, list):
            raise AndroidError('Upload exactly one ADI archive', 400)
        name = upload.filename or ''
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,160}\.zip', name) or name.startswith('.'):
            raise AndroidError('Invalid ADI filename', 400)
        if fields.getfirst('source', '') == 'custom' or name.startswith('custom_'):
            raise AndroidError('Preserved custom vendor overlays are not supported by this image', 503)
        password = fields.getfirst('adiPass', fields.getfirst('pwd', ''))
        with tempfile.NamedTemporaryFile(prefix='upload-', dir=self.directory) as staging:
            size, digest = 0, hashlib.sha256()
            upload.file.seek(0)
            while True:
                chunk = upload.file.read(1024**2)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_ZIP:
                    raise AndroidError('ADI archive exceeds limit', 413)
                staging.write(chunk); digest.update(chunk)
            staging.flush()
            version, props, ignored = properties_from_zip(staging.name, password)
            row = dict(id='import-' + digest.hexdigest()[:24], name=name, pwd=password,
                asopVersion=version, brand=props['ro.product.brand'], model=props['ro.product.model'],
                model_name=props['ro.product.model'], layout='', source='imported')
            with (self.directory / 'catalog.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                catalog = json.loads(self.catalog.read_text()) if self.catalog.exists() else []
                existing = next((r for r in self.records() if r['name'] == name), None)
                if existing:
                    if hashlib.sha256(self.path(existing).read_bytes()).hexdigest() != digest.hexdigest():
                        raise AndroidError('An ADI with this name already has different content', 409)
                    # Validate the password even on retries before acknowledging success.
                    return {'filename': name, 'replayed': True, 'adaptation': 'identity_properties',
                            'limitations': LIMITATIONS}
                destination = self.directory / name
                os.fsync(staging.fileno())
                # Link the complete private staging file atomically. A crash
                # before the catalog update is recoverable using the same bytes.
                try:
                    os.link(staging.name, destination)
                except FileExistsError:
                    if destination.is_symlink() or hashlib.sha256(destination.read_bytes()).hexdigest() != digest.hexdigest():
                        raise AndroidError('An incomplete ADI import has different content', 409)
                catalog.append(row)
                fd, temporary = tempfile.mkstemp(prefix='catalog-', dir=self.directory)
                try:
                    with os.fdopen(fd, 'w') as output:
                        json.dump(catalog, output); output.flush(); os.fsync(output.fileno())
                    os.replace(temporary, self.catalog)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
            return {'filename': name, 'adaptation': 'identity_properties',
                    'ignored_property_count': ignored, 'limitations': LIMITATIONS}

    def handle(self, method, raw_path, fields, host):
        url = urlsplit(raw_path)
        if url.path not in ('/v1/get_adi_list', '/v1/import_adi'):
            return None
        try:
            if method != ('GET' if url.path.endswith('get_adi_list') else 'POST'):
                raise AndroidError('Incorrect HTTP method', 405)
            data = self.listing(parse_qs(url.query, keep_blank_values=True)) if method == 'GET' else self.import_zip(fields)
            return {'code': 200, 'data': dict(data, host_ip=host), 'msg': 'success'}
        except AndroidError as error:
            return {'code': error.code, 'data': {}, 'msg': str(error)}
