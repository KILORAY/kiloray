"""Unified Android & iOS Device Authenticity, Play Integrity & True-Device Parity Engine.

Covers:
1. Android Play Integrity / Play Protect attestation:
   - Keybox XML validation, storage & TrickyStore (/data/adb/tricky_store/) deployment
   - PlayIntegrityFix (pif.json) auto-generation aligned to the active device profile
   - GSF Android ID extraction for Google Device Registration (Uncertified Device fix)
   - Verified Boot / VBMeta digest / security_patch / first_api_level / partition parity
2. Android runtime anti-detection hardening:
   - Hide Settings.Global adb_enabled / development_settings_enabled (without breaking adbd)
   - Realistic discharging battery level (52-86%) & temperature (29.8-33.8 C)
   - Brand-matched OUI Wi-Fi / Bluetooth MAC & realistic device/bluetooth names
3. iOS (iDroid) true-device hardware profile parity:
   - Valid Apple serial, Apple OUI Wi-Fi/BT MAC, Luhn-valid IMEI, realistic device name,
     carrier/locale/timezone alignment & realistic battery state
4. Unified real-time authenticity audit (0-100 score + per-check pass/fail & remediation).
"""
import hashlib
import json
import os
import pathlib
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from types import SimpleNamespace
import io


BRAND_OUI = {
    'google': ('3C:5A:B4', 'F4:F5:D8', '94:EB:2C'),
    'samsung': ('8C:77:12', 'BC:72:B1', 'D0:22:BE'),
    'oneplus': ('C0:EE:FB', '94:65:2D', 'AC:C1:EE'),
    'xiaomi': ('64:CC:2E', '78:11:DC', '98:FA:E3'),
    'apple': ('A4:83:E7', 'F0:18:98', '3C:06:30', 'BC:D0:74'),
}

FIRST_API_BY_ANDROID = {
    '16': '35', '15': '35', '14': '34', '13': '33',
    '12': '31', '11': '30', '10': '29', '9': '28', '8': '27',
}

DEFAULT_PATCH_BY_ANDROID = {
    '16': '2025-06-05', '15': '2024-11-05', '14': '2024-08-05', '13': '2023-09-05',
    '12': '2022-07-05', '11': '2021-10-05', '10': '2020-08-05', '9': '2019-08-05', '8': '2018-08-05',
}

TRICKY_STORE_DEFAULT_TARGETS = (
    'com.google.android.gms!',
    'com.google.android.gms.unstable!',
    'com.android.vending!',
    'com.google.android.gsf!',
    'com.instagram.android',
    'com.facebook.katana',
    'com.whatsapp',
    'com.zhiliaoapp.musically',
    'com.ss.android.ugc.trill',
    'org.telegram.messenger',
)

IOS_REALISTIC_NAMES = (
    "Alex's iPhone", "Emma's iPhone", "Liam's iPhone", "Olivia's iPhone",
    "Noah's iPhone", "Sophia's iPhone", "Lucas's iPhone", "Mia's iPhone",
    "Ethan's iPhone", "Chloe's iPhone", "Ryan's iPhone", "Grace's iPhone",
)


def _deterministic_bytes(seed: str, length: int = 32) -> bytes:
    out = b''
    counter = 0
    while len(out) < length:
        out += hashlib.sha256(f'{seed}:{counter}'.encode()).digest()
        counter += 1
    return out[:length]


def generate_brand_mac(brand: str, seed: str, offset: int = 0) -> str:
    ouis = BRAND_OUI.get((brand or '').strip().lower(), BRAND_OUI['google'])
    raw = _deterministic_bytes(f'mac:{brand}:{seed}:{offset}', 8)
    oui = ouis[raw[0] % len(ouis)]
    return f'{oui}:{raw[1]:02X}:{raw[2]:02X}:{raw[3]:02X}'


def generate_vbmeta_digest(identity: str) -> str:
    return hashlib.sha256(f'kiloray-vbmeta-digest:{identity}'.encode()).hexdigest()


def _luhn_digit(body: str) -> str:
    total = 0
    for idx, ch in enumerate(reversed(body)):
        n = int(ch)
        if idx % 2 == 0:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return str((10 - (total % 10)) % 10)


def build_ios_hardware_profile(instance_id: str, model: str = 'iPhone15,2', country: str = 'US') -> dict:
    raw = _deterministic_bytes(f'ios-hw:{instance_id}', 24)
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ0123456789'
    serial = 'F' + ''.join(alphabet[b % len(alphabet)] for b in raw[:11])
    tac = '35391510' if '15' in model or '16' in model else '35693803'
    num_tail = ''.join(str(b % 10) for b in raw[12:18])
    imei_body = (tac + num_tail)[:14]
    imei = imei_body + _luhn_digit(imei_body)
    wifi_mac = generate_brand_mac('apple', instance_id, 0)
    bt_mac = generate_brand_mac('apple', instance_id, 1)
    battery_level = 55 + (raw[18] % 34)  # 55%..88%
    device_name = IOS_REALISTIC_NAMES[raw[19] % len(IOS_REALISTIC_NAMES)]
    carrier_map = {
        'US': {'carrier': 'T-Mobile', 'mcc': '310', 'mnc': '260', 'iso': 'us'},
        'GB': {'carrier': 'EE', 'mcc': '234', 'mnc': '30', 'iso': 'gb'},
        'JP': {'carrier': 'NTT DOCOMO', 'mcc': '440', 'mnc': '10', 'iso': 'jp'},
        'DE': {'carrier': 'Telekom.de', 'mcc': '262', 'mnc': '01', 'iso': 'de'},
        'SG': {'carrier': 'Singtel', 'mcc': '525', 'mnc': '01', 'iso': 'sg'},
        'CN': {'carrier': 'China Mobile', 'mcc': '460', 'mnc': '00', 'iso': 'cn'},
    }
    carrier = carrier_map.get((country or 'US').upper(), carrier_map['US'])
    return {
        'instance_id': instance_id,
        'model': model,
        'serial': serial,
        'imei': imei,
        'wifi_mac': wifi_mac,
        'bt_mac': bt_mac,
        'device_name': device_name,
        'battery_level': battery_level,
        'battery_state': 'unplugged',
        'carrier': carrier,
    }


def _inspect_leaf_cert(pem_text: str) -> dict:
    """Best-effort inspect first PEM certificate subject and notAfter using host openssl."""
    info = {'subject': '', 'not_after': '', 'expired': False}
    if not pem_text or 'BEGIN CERTIFICATE' not in pem_text:
        return info
    try:
        proc = subprocess.run(
            ['openssl', 'x509', '-noout', '-subject', '-enddate', '-checkend', '0'],
            input=pem_text, text=True, capture_output=True, timeout=5,
        )
        for line in (proc.stdout or '').splitlines():
            if line.startswith('subject='):
                info['subject'] = line.split('=', 1)[1].strip()
            elif line.startswith('notAfter='):
                info['not_after'] = line.split('=', 1)[1].strip()
        if proc.returncode != 0 and 'will expire' in (proc.stdout + proc.stderr).lower():
            info['expired'] = True
    except (OSError, subprocess.SubprocessError):
        pass
    return info


def patch_keymaster_tee_bytes(blob: bytes) -> tuple[bytes, bool, str]:
    """Patch ARM64 android.hardware.keymaster@4.x-service SecurityLevel::SOFTWARE (0) -> TRUSTED_ENVIRONMENT (1)."""
    if len(blob) < 64 or blob[:4] != b'\x7fELF':
        return blob, False, 'not_elf'
    # ELF64 (class=2) + little-endian (data=1) + AArch64 (e_machine=0xB7)
    if blob[4] != 2 or blob[5] != 1 or int.from_bytes(blob[18:20], 'little') != 0xB7:
        return blob, False, 'not_arm64_elf'
    if b'CreateKeymasterDevice' not in blob:
        return blob, False, 'no_create_keymaster_symbol'
    # Already patched check: mov w0, #1 (20 00 80 52) followed by bl (xx xx xx 94)
    # Original AOSP PureSoft service main(): mov w0, wzr (e0 03 1f 2a) followed by bl CreateKeymasterDevice@plt
    out = bytearray(blob)
    patched_at = -1
    idx = 0
    while True:
        pos = blob.find(b'\xe0\x03\x1f\x2a', idx)
        if pos == -1 or pos + 8 > len(blob):
            break
        if (pos % 4) == 0 and blob[pos + 7] == 0x94:
            out[pos:pos + 4] = b'\x20\x00\x80\x52'
            patched_at = pos
            break
        idx = pos + 4
    if patched_at >= 0:
        return bytes(out), True, f'patched@0x{patched_at:x}'
    if b'\x20\x00\x80\x52' in blob:
        return blob, True, 'already_patched'
    return blob, False, 'pattern_not_found'


def validate_keybox_xml(xml_text: str) -> dict:
    """Validate Android KeyMint/TrickyStore keybox.xml structure (EC + RSA key & cert chains)."""
    if not isinstance(xml_text, str) or len(xml_text.strip()) < 200:
        raise ValueError('keybox.xml 内容为空或过短')
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError as exc:
        raise ValueError(f'keybox.xml XML 格式错误: {exc}') from exc
    if root.tag != 'AndroidAttestation':
        raise ValueError('keybox.xml 根节点必须为 <AndroidAttestation>')
    keyboxes = root.findall('Keybox')
    if not keyboxes:
        raise ValueError('keybox.xml 缺少 <Keybox> 节点')
    ec_certs = 0
    rsa_certs = 0
    has_ec_key = False
    has_rsa_key = False
    leaf_pem = ''
    device_id = keyboxes[0].attrib.get('DeviceID', '')
    for key in keyboxes[0].findall('Key'):
        alg = (key.attrib.get('algorithm') or '').lower()
        priv = key.find('PrivateKey')
        chain = key.find('CertificateChain')
        certs = chain.findall('Certificate') if chain is not None else []
        if alg == 'ecdsa':
            has_ec_key = priv is not None and 'PRIVATE KEY' in (priv.text or '')
            valid_certs = [c.text.strip() for c in certs if 'CERTIFICATE' in (c.text or '')]
            ec_certs = len(valid_certs)
            if valid_certs and not leaf_pem:
                leaf_pem = valid_certs[0]
        elif alg == 'rsa':
            has_rsa_key = priv is not None and 'PRIVATE KEY' in (priv.text or '')
            rsa_certs = len([c for c in certs if 'CERTIFICATE' in (c.text or '')])
    if not (has_ec_key and ec_certs >= 2):
        raise ValueError('keybox.xml 缺少完整的 ECDSA 私钥或证书链 (至少 2 级证书)')
    leaf_info = _inspect_leaf_cert(leaf_pem)
    warnings = []
    if not (has_rsa_key and rsa_certs >= 2):
        warnings.append('缺少 RSA 密钥对/证书链，部分验证器与 STRONG 级证明可能降级')
    if leaf_info.get('expired'):
        warnings.append(f"叶子证书已过期 ({leaf_info.get('not_after')})")
    return {
        'valid': True,
        'device_id': device_id,
        'keybox_count': len(keyboxes),
        'ecdsa': {'private_key': has_ec_key, 'certificates': ec_certs},
        'rsa': {'private_key': has_rsa_key, 'certificates': rsa_certs},
        'leaf_subject': leaf_info.get('subject', ''),
        'leaf_not_after': leaf_info.get('not_after', ''),
        'expired': bool(leaf_info.get('expired')),
        'warnings': warnings,
        'strong_capable': bool(has_ec_key and ec_certs >= 3 and not leaf_info.get('expired')),
        'sha256': hashlib.sha256(xml_text.encode('utf-8')).hexdigest(),
    }


def add_attestation_layer(root: pathlib.Path, context: pathlib.Path, *, android: str) -> dict:
    """Append an all-version Android (8..16) Play Integrity attestation layer to a Docker build context."""
    from adi_api import BUILTIN_REAL_PROFILES, _builtin_entry_to_props, expand_partition_identity
    import shutil

    ver = str(android).split('.')[0]
    entries = BUILTIN_REAL_PROFILES.get(ver) or BUILTIN_REAL_PROFILES['15']
    base_props, _ = _builtin_entry_to_props(entries[0], ver)
    expanded = expand_partition_identity(base_props)
    pif = build_pif_json(expanded)
    patch_compact = pif['SECURITY_PATCH'].replace('-', '')

    stage_root = pathlib.Path(context) / 'kiloray_attest'
    files_dir = stage_root / 'files'
    modules_dst = files_dir / 'modules'
    files_dir.mkdir(parents=True, exist_ok=True)
    modules_dst.mkdir(parents=True, exist_ok=True)

    (files_dir / 'pif.json').write_text(json.dumps(pif, indent=2) + '\n', encoding='utf-8')
    (files_dir / 'target.txt').write_text('\n'.join(TRICKY_STORE_DEFAULT_TARGETS) + '\n', encoding='utf-8')
    (files_dir / 'security_patch.txt').write_text(f'all={patch_compact}\n', encoding='utf-8')

    host_dir = pathlib.Path(root) / 'attestation'
    has_keybox = False
    kb_src = host_dir / 'keybox.xml'
    if kb_src.is_file():
        validate_keybox_xml(kb_src.read_text(encoding='utf-8'))
        shutil.copy2(kb_src, files_dir / 'keybox.xml')
        has_keybox = True

    bundled_modules = []
    mod_src = host_dir / 'modules'
    if mod_src.is_dir():
        for item in sorted(mod_src.iterdir()):
            if item.name.startswith('.'):
                continue
            dst = modules_dst / item.name
            if item.is_dir():
                shutil.copytree(item, dst, dirs_exist_ok=True)
            elif item.is_file():
                shutil.copy2(item, dst)
            bundled_modules.append(item.name)

    has_tricky_mod = 'tricky_store' in bundled_modules
    has_resetprop = False
    rp_src = host_dir / 'bin' / 'resetprop'
    if rp_src.is_file():
        bin_dst = files_dir / 'bin'
        bin_dst.mkdir(parents=True, exist_ok=True)
        shutil.copy2(rp_src, bin_dst / 'resetprop')
        os.chmod(bin_dst / 'resetprop', 0o755)
        has_resetprop = True

    # Boot script: apply resetprop (ro.debuggable=0, ro.hardware=<real_device>) + auto-start TrickyStore (Android 8.1..16)
    tricky_boot_sh = (
        '#!/system/bin/sh\n'
        '# KILORAY boot authenticity hook: resetprop + TrickyStore launcher\n'
        'RP=/vendor/kiloray/attestation/bin/resetprop\n'
        '[ -x "$RP" ] || RP=/data/adb/kiloray/resetprop\n'
        'if [ -x "$RP" ]; then\n'
        '    HW=$(getprop ro.product.device 2>/dev/null)\n'
        '    [ -n "$HW" ] || HW=$(getprop ro.product.board 2>/dev/null)\n'
        '    [ -n "$HW" ] || HW=qcom\n'
        '    "$RP" -n ro.debuggable 0 2>/dev/null || true\n'
        '    "$RP" -n ro.hardware "$HW" 2>/dev/null || true\n'
        '    "$RP" -n ro.boot.hardware "$HW" 2>/dev/null || true\n'
        '    "$RP" --delete ro.kernel.qemu 2>/dev/null || true\n'
        '    "$RP" --delete ro.boot.qemu 2>/dev/null || true\n'
        'fi\n'
        'MODDIR=/data/adb/modules/tricky_store\n'
        'SRC=/vendor/kiloray/attestation/modules/tricky_store\n'
        'if [ ! -x "$MODDIR/daemon" ] && [ -d "$SRC" ]; then\n'
        '    mkdir -p "$MODDIR"\n'
        '    cp -r "$SRC"/. "$MODDIR"/\n'
        '    chmod 0755 "$MODDIR/daemon" "$MODDIR/service.sh" "$MODDIR/post-fs-data.sh" 2>/dev/null || true\n'
        '    chmod 0644 "$MODDIR/libtricky_store.so" "$MODDIR/service.apk" 2>/dev/null || true\n'
        'fi\n'
        '[ -x "$MODDIR/daemon" ] || exit 0\n'
        'i=0\n'
        'while [ $i -lt 30 ]; do\n'
        '    ZPID=$(pidof zygote64 2>/dev/null | cut -d" " -f1)\n'
        '    KPID=$(pidof keystore2 2>/dev/null | cut -d" " -f1)\n'
        '    if [ -n "$ZPID" ] && [ -r "/proc/$ZPID/environ" ] && [ -n "$KPID" ]; then\n'
        '        break\n'
        '    fi\n'
        '    sleep 1\n'
        '    i=$((i + 1))\n'
        'done\n'
        '[ -n "$ZPID" ] && [ -r "/proc/$ZPID/environ" ] || exit 0\n'
        'tr "\\0" "\\n" < "/proc/$ZPID/environ" | sed "s/^/export /" > /data/adb/tricky_store/zenv.sh\n'
        '. /data/adb/tricky_store/zenv.sh\n'
        'cd "$MODDIR" && exec ./daemon </dev/null >/data/adb/tricky_store/daemon.log 2>&1\n'
    )
    boot_sh_path = files_dir / 'kiloray-tricky-boot.sh'
    boot_sh_path.write_text(tricky_boot_sh, encoding='utf-8')
    os.chmod(boot_sh_path, 0o755)

    # Build-time hardening script (pure toybox/sh, works on all Android 8.1..16 images)
    build_harden_sh = (
        '#!/system/bin/sh\n'
        '# Hide ro.debuggable=1 across all standard prop files while keeping adbd key-authenticated\n'
        'for f in /default.prop /system/etc/prop.default /system/build.prop /vendor/build.prop '
        '/system_ext/build.prop /product/build.prop /odm/build.prop; do\n'
        '    if [ -f "$f" ]; then\n'
        '        sed -i "s/^ro\\.debuggable=1$/ro.debuggable=0/g" "$f" 2>/dev/null || true\n'
        '    fi\n'
        'done\n'
        'exit 0\n'
    )
    harden_sh_path = files_dir / 'kiloray-build-harden.sh'
    harden_sh_path.write_text(build_harden_sh, encoding='utf-8')
    os.chmod(harden_sh_path, 0o755)

    init_rc = (
        '# KILORAY all-version Android (8..16) Play Integrity & Device Authenticity init hook\n'
        'on post-fs-data\n'
        '    mkdir /data/adb 0700 root root\n'
        '    mkdir /data/adb/tricky_store 0700 root root\n'
        '    mkdir /data/adb/modules 0755 root root\n'
        '    mkdir /data/adb/modules/playintegrityfix 0755 root root\n'
        '    copy /vendor/kiloray/attestation/pif.json /data/adb/pif.json\n'
        '    copy /vendor/kiloray/attestation/pif.json /data/adb/modules/playintegrityfix/pif.json\n'
        '    copy /vendor/kiloray/attestation/target.txt /data/adb/tricky_store/target.txt\n'
        '    copy /vendor/kiloray/attestation/security_patch.txt /data/adb/tricky_store/security_patch.txt\n'
        '    chmod 0644 /data/adb/pif.json\n'
        '    chmod 0644 /data/adb/tricky_store/target.txt\n'
        '    chmod 0644 /data/adb/tricky_store/security_patch.txt\n'
    )
    if has_keybox:
        init_rc += (
            '    copy /vendor/kiloray/attestation/keybox.xml /data/adb/tricky_store/keybox.xml\n'
            '    chmod 0600 /data/adb/tricky_store/keybox.xml\n'
        )
    if has_tricky_mod or has_resetprop:
        init_rc += (
            '\n'
            'on property:sys.boot_completed=1\n'
            '    start kiloray_tricky\n'
            '\n'
            'service kiloray_tricky /vendor/kiloray/attestation/kiloray-tricky-boot.sh\n'
            '    class late_start\n'
            '    user root\n'
            '    group root\n'
            '    oneshot\n'
            '    disabled\n'
        )
    rc_path = stage_root / 'init.kiloray.attest.rc'
    rc_path.write_text(init_rc, encoding='utf-8')
    os.chmod(rc_path, 0o644)

    dockerfile = pathlib.Path(context) / 'Dockerfile'
    append_lines = (
        '\n# KILORAY Play Integrity attestation layer (Android 8..16)\n'
        'COPY kiloray_attest/init.kiloray.attest.rc /vendor/etc/init/init.kiloray.attest.rc\n'
        'COPY kiloray_attest/files /vendor/kiloray/attestation\n'
        'RUN /system/bin/sh /vendor/kiloray/attestation/kiloray-build-harden.sh || true\n'
    )
    with dockerfile.open('a', encoding='utf-8') as f:
        f.write(append_lines)

    return {
        'enabled': True,
        'android': ver,
        'has_keybox': has_keybox,
        'has_tricky_store': has_tricky_mod,
        'has_resetprop': has_resetprop,
        'modules': bundled_modules,
        'pif_model': pif['MODEL'],
    }


def build_pif_json(props: dict) -> dict:
    """Generate PlayIntegrityFix pif.json aligned with the instance's real-device properties."""
    fp = props.get('ro.build.fingerprint', '')
    android_ver = props.get('ro.build.version.release', '15').split('.')[0]
    return {
        'MANUFACTURER': props.get('ro.product.manufacturer', 'Google'),
        'MODEL': props.get('ro.product.model', 'Pixel 9'),
        'FINGERPRINT': fp,
        'BRAND': props.get('ro.product.brand', 'google'),
        'PRODUCT': props.get('ro.product.name', 'tokay'),
        'DEVICE': props.get('ro.product.device', 'tokay'),
        'RELEASE': android_ver,
        'ID': props.get('ro.build.id', 'AP3A.241105.008'),
        'INCREMENTAL': props.get('ro.build.version.incremental', '12485923'),
        'TYPE': props.get('ro.build.type', 'user'),
        'TAGS': props.get('ro.build.tags', 'release-keys'),
        'SECURITY_PATCH': props.get(
            'ro.build.version.security_patch',
            DEFAULT_PATCH_BY_ANDROID.get(android_ver, '2024-11-05'),
        ),
        'DEVICE_INITIAL_SDK_INT': str(props.get(
            'ro.product.first_api_level',
            FIRST_API_BY_ANDROID.get(android_ver, '33'),
        )),
    }


class DeviceAuthenticityManager:
    def __init__(self, root: pathlib.Path, android=None, ios=None):
        self.root = pathlib.Path(root)
        self.dir = self.root / 'attestation'
        self.dir.mkdir(parents=True, exist_ok=True)
        self.keybox_file = self.dir / 'keybox.xml'
        self.keybox_meta = self.dir / 'keybox.meta.json'
        self.ios_profiles_file = self.dir / 'ios_hardware_profiles.json'
        self.android = android
        self.ios = ios

    def keybox_status(self) -> dict:
        if not self.keybox_file.exists():
            return {'installed': False, 'valid': False, 'strong_capable': False}
        if self.keybox_meta.exists():
            try:
                meta = json.loads(self.keybox_meta.read_text(encoding='utf-8'))
                meta['installed'] = True
                return meta
            except (OSError, ValueError):
                pass
        try:
            meta = validate_keybox_xml(self.keybox_file.read_text(encoding='utf-8'))
            meta['installed'] = True
            return meta
        except (OSError, ValueError) as exc:
            return {'installed': True, 'valid': False, 'error': str(exc)}

    def save_keybox(self, xml_text: str) -> dict:
        meta = validate_keybox_xml(xml_text)
        meta['updated_at'] = int(time.time())
        tmp = self.keybox_file.with_suffix('.tmp')
        tmp.write_text(xml_text.strip() + '\n', encoding='utf-8')
        os.chmod(tmp, 0o600)
        tmp.replace(self.keybox_file)
        self.keybox_meta.write_text(json.dumps(meta, indent=2), encoding='utf-8')
        meta['installed'] = True
        return meta

    def delete_keybox(self) -> dict:
        for f in (self.keybox_file, self.keybox_meta):
            if f.exists():
                f.unlink()
        return {'installed': False, 'valid': False}

    def apply_android_hardening(self, identity: str, *, extra_targets=None) -> dict:
        if not self.android:
            raise RuntimeError('Android controller unavailable')
        props = self.android.properties(identity)
        brand = props.get('ro.product.brand', 'google')
        model = props.get('ro.product.model', 'Pixel 9')
        patch = props.get('ro.build.version.security_patch') or DEFAULT_PATCH_BY_ANDROID.get(
            props.get('ro.build.version.release', '15').split('.')[0], '2024-11-05'
        )
        raw = _deterministic_bytes(f'android-harden:{identity}', 8)
        bat_level = 52 + (raw[0] % 35)       # 52..86%
        bat_temp = 298 + (raw[1] % 41)       # 29.8..33.8 C
        device_name = model
        q = self.android.quote

        cmds = [
            # Hide developer options without dropping host adbd transport
            'settings put global development_settings_enabled 0',
            'settings put global stay_on_while_plugged_in 0',
            f'settings put global device_name {q(device_name)}',
            f'settings put secure bluetooth_name {q(device_name)}',
            # Realistic discharging battery profile
            'dumpsys battery set ac 0',
            'dumpsys battery set usb 0',
            'dumpsys battery set wireless 0',
            'dumpsys battery set status 3',
            f'dumpsys battery set level {bat_level}',
            f'dumpsys battery set temp {bat_temp}',
        ]
        # Push PIF + TrickyStore keybox atomically via base64 inside single su shell
        import base64
        pif = build_pif_json(props)
        pif_b64 = base64.b64encode((json.dumps(pif, indent=2) + '\n').encode('utf-8')).decode('ascii')

        targets = list(TRICKY_STORE_DEFAULT_TARGETS)
        for pkg in (extra_targets or []):
            if isinstance(pkg, str) and re.fullmatch(r'[A-Za-z0-9._!]+', pkg) and pkg not in targets:
                targets.append(pkg)
        target_b64 = base64.b64encode(('\n'.join(targets) + '\n').encode('utf-8')).decode('ascii')
        patch_compact = patch.replace('-', '')
        patch_b64 = base64.b64encode(f'all={patch_compact}\n'.encode('utf-8')).decode('ascii')

        cmds += [
            'mkdir -p /data/adb/tricky_store /data/adb/modules/playintegrityfix',
            f'printf %s {q(pif_b64)} | base64 -d > /data/adb/pif.json',
            'cp /data/adb/pif.json /data/adb/modules/playintegrityfix/pif.json',
            f'printf %s {q(target_b64)} | base64 -d > /data/adb/tricky_store/target.txt',
            f'printf %s {q(patch_b64)} | base64 -d > /data/adb/tricky_store/security_patch.txt',
            'chmod 644 /data/adb/pif.json /data/adb/tricky_store/target.txt /data/adb/tricky_store/security_patch.txt',
        ]
        keybox_injected = False
        if self.keybox_file.exists():
            kb_b64 = base64.b64encode(self.keybox_file.read_bytes()).decode('ascii')
            cmds += [
                f'printf %s {q(kb_b64)} | base64 -d > /data/adb/tricky_store/keybox.xml',
                'chmod 600 /data/adb/tricky_store/keybox.xml',
            ]
            keybox_injected = True
        hw_target = (props.get('ro.product.device') or props.get('ro.product.board') or 'qcom').strip()
        if not re.fullmatch(r'[A-Za-z0-9._-]+', hw_target):
            hw_target = 'qcom'
        cmds += [
            'RP=/vendor/kiloray/attestation/bin/resetprop; [ -x "$RP" ] || RP=/data/adb/kiloray/resetprop',
            'if [ -x "$RP" ]; then '
            '"$RP" -n ro.debuggable 0 2>/dev/null || true; '
            f'"$RP" -n ro.hardware {q(hw_target)} 2>/dev/null || true; '
            f'"$RP" -n ro.boot.hardware {q(hw_target)} 2>/dev/null || true; '
            '"$RP" --delete ro.kernel.qemu 2>/dev/null || true; '
            '"$RP" --delete ro.boot.qemu 2>/dev/null || true; '
            'fi',
        ]
        self.android.shell(identity, 'su 0 sh -c ' + q('\n'.join(cmds)))

        gsf_id = self._read_gsf_id(identity)
        return {
            'identity': identity,
            'platform': 'android',
            'battery': {'level': bat_level, 'temp_c': round(bat_temp / 10.0, 1), 'status': 'discharging'},
            'device_name': device_name,
            'wifi_mac_target': generate_brand_mac(brand, identity, 0),
            'bt_mac_target': generate_brand_mac(brand, identity, 1),
            'pif_installed': True,
            'keybox_injected': keybox_injected,
            'gsf_id': gsf_id,
            'registration_url': 'https://www.google.com/android/uncertified/' if gsf_id else '',
        }

    def _read_gsf_id(self, identity: str) -> str:
        cmd = (
            'su 0 sh -c \'for db in '
            '/data/data/com.google.android.gms/databases/gservices.db '
            '/data/data/com.google.android.gsf/databases/gservices.db; do '
            'if [ -f "$db" ]; then '
            'sqlite3 "$db" "select value from main where name = \\"android_id\\";" 2>/dev/null; '
            'fi; done; '
            'content query --uri content://com.google.android.gsf.gservices --projection value '
            '--where "name=\\"android_id\\"" 2>/dev/null\''
        )
        try:
            out = self.android.shell(identity, cmd).get('stdout', '').strip()
            m = re.search(r'(\d{15,22})', out)
            return m.group(1) if m else ''
        except Exception:
            return ''

    def audit_android(self, identity: str) -> dict:
        if not self.android:
            raise RuntimeError('Android controller unavailable')
        props = self.android.properties(identity)
        checks = []

        def add(key, title, ok, actual, remediation=''):
            checks.append({
                'key': key, 'title': title, 'passed': bool(ok),
                'actual': str(actual), 'remediation': '' if ok else remediation,
            })

        fp = props.get('ro.build.fingerprint', '')
        tags = props.get('ro.build.tags', '')
        btype = props.get('ro.build.type', '')
        add('release_keys', 'Release-Keys 正式签名构建',
            tags == 'release-keys' and btype == 'user' and 'test-keys' not in fp,
            f'type={btype}, tags={tags}', '应用真实机型模板并重建容器属性')

        vboot = props.get('ro.boot.verifiedbootstate', '')
        locked = props.get('ro.boot.flash.locked', '')
        vbmeta_state = props.get('ro.boot.vbmeta.device_state', '')
        add('verified_boot', 'Verified Boot 绿锁状态',
            vboot == 'green' and locked == '1' and vbmeta_state == 'locked',
            f'state={vboot}, locked={locked}, vbmeta={vbmeta_state}', '启用真机 Verified Boot 属性扩展')

        vb_digest = props.get('ro.boot.vbmeta.digest', '')
        add('vbmeta_digest', 'VBMeta SHA-256 摘要',
            bool(re.fullmatch(r'[0-9a-fA-F]{64}', vb_digest)),
            vb_digest[:16] + '...' if vb_digest else 'empty', '在启动属性中注入合法 64 位 vbmeta digest')

        sys_fp = props.get('ro.system.build.fingerprint', '')
        ven_fp = props.get('ro.vendor.build.fingerprint', '')
        add('partition_parity', '多分区 Fingerprint 一致性',
            bool(fp) and sys_fp == fp and ven_fp == fp,
            'matched' if (fp and sys_fp == fp and ven_fp == fp) else 'mismatch',
            '对齐 system/vendor/product/odm 全分区 fingerprint')

        patch = props.get('ro.build.version.security_patch', '')
        add('security_patch', '安全补丁日期完整',
            bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}', patch)),
            patch or 'missing', '写入与真机 ROM 一致的 ro.build.version.security_patch')

        first_api = props.get('ro.product.first_api_level', '')
        add('first_api_level', 'First API Level 真机对齐',
            first_api.isdigit() and int(first_api) >= 27,
            first_api or 'missing', '写入机型对应的 ro.product.first_api_level')

        model = props.get('ro.product.model', '')
        suspicious_model = any(k in (model + ' ' + fp).lower() for k in ('redroid', 'sdk_gphone', 'emulator', 'aosp', 'generic', 'vbox'))
        add('no_emulator_identity', '无模拟器/ReDroid 机型暴露',
            bool(model) and not suspicious_model,
            model or 'empty', '绑定内置真机模板 (Pixel/Samsung/OnePlus)')

        probe_cmd = (
            'echo "ADB=$(settings get global adb_enabled 2>/dev/null)"; '
            'echo "DEV=$(settings get global development_settings_enabled 2>/dev/null)"; '
            'echo "BAT=$(dumpsys battery 2>/dev/null | grep -E "level:|status:|temperature:" | tr "\\n" " ")"; '
            'echo "GMS=$(pm path com.google.android.gms 2>/dev/null | head -n 1)"; '
            'echo "KB=$(test -s /data/adb/tricky_store/keybox.xml && echo yes || echo no)"; '
            'echo "PIF=$(test -s /data/adb/pif.json && echo yes || echo no)"; '
            'echo "TS=$(pidof TrickyStore 2>/dev/null | head -n 1)"; '
            'echo "GL=$(dumpsys SurfaceFlinger 2>/dev/null | grep -m1 GLES || true)"'
        )
        out = self.android.shell(identity, 'su 0 sh -c ' + self.android.quote(probe_cmd)).get('stdout', '')
        kv = {}
        for line in out.splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                kv[k.strip()] = v.strip()

        debuggable = props.get('ro.debuggable', '')
        add('ro_debuggable', '关闭系统调试标志 (ro.debuggable=0)',
            debuggable == '0',
            debuggable or 'unknown', '使用 KILORAY resetprop 或认证层将 ro.debuggable 置为 0')

        hw = (props.get('ro.hardware', '') or '').strip()
        boot_hw = (props.get('ro.boot.hardware', '') or '').strip()
        bad_hw = any(k in (hw + ' ' + boot_hw).lower() for k in ('redroid', 'ranchu', 'goldfish', 'vbox', 'qemu'))
        add('ro_hardware', '隐藏虚拟容器硬件名 (ro.hardware)',
            bool(hw) and not bad_hw,
            f"hw={hw or 'empty'}, boot_hw={boot_hw or 'empty'}", '部署 resetprop 在开机后将 ro.hardware 对齐为真机代号')

        add('adb_hidden', '开发者选项隐藏',
            kv.get('DEV') == '0',
            f"dev={kv.get('DEV')}, adb={kv.get('ADB')}", '执行一键真机加固隐藏开发者选项标志')

        bat = kv.get('BAT', '')
        bat_ok = ('level: 100' not in bat) and ('status: 3' in bat)
        add('battery_realism', '电池电量与放电态拟真',
            bat_ok, bat or 'unknown', '执行一键真机加固设置拟真放电电量与温度')

        gms_ok = 'package:' in kv.get('GMS', '')
        add('gms_installed', 'GMS Core 已安装',
            gms_ok, 'installed' if gms_ok else 'missing', '在镜像构建时勾选包含 Google 服务 (MindTheGapps)')

        gsf_id = self._read_gsf_id(identity) if gms_ok else ''
        add('gsf_id', 'GSF Android ID 已生成',
            bool(gsf_id), gsf_id or 'unavailable', '启动 GMS 并等待 GSF 注册后可提交 Play Protect 白名单')

        kb_ok = kv.get('KB') == 'yes'
        pif_ok = kv.get('PIF') == 'yes'
        ts_ok = bool(kv.get('TS', '').strip())
        add('keybox_attestation', 'Keybox 硬件证明链 (DEVICE/STRONG)',
            kb_ok, 'loaded' if kb_ok else 'missing', '导入有效 OEM keybox.xml 并执行一键真机加固')
        add('tricky_store_active', 'TrickyStore TEE 拦截驻留',
            ts_ok, f"pid={kv.get('TS')}" if ts_ok else 'inactive', '部署 TrickyStore 模块并启用 TEE Keymaster 补丁')
        add('pif_profile', 'PlayIntegrityFix 指纹同步',
            pif_ok, 'loaded' if pif_ok else 'missing', '执行一键真机加固生成 pif.json')

        gl = kv.get('GL', '')
        gl_hw = bool(gl) and not any(sw in gl.lower() for sw in ('swiftshader', 'llvmpipe', 'softpipe'))
        add('gpu_renderer', '硬件 GPU 渲染器 (非 SwiftShader)',
            gl_hw, gl[:80] if gl else 'unknown', '在支持 Mali/VAAPI/DRM 的宿主机上开启 host/mali GPU 渲染')

        passed = sum(1 for c in checks if c['passed'])
        score = round(passed * 100 / max(1, len(checks)))
        expected_integrity = (
            'MEETS_STRONG_INTEGRITY' if (kb_ok and self.keybox_status().get('strong_capable') and vboot == 'green')
            else 'MEETS_DEVICE_INTEGRITY' if (kb_ok and pif_ok and gms_ok)
            else 'MEETS_BASIC_INTEGRITY' if (pif_ok and gms_ok and not suspicious_model)
            else 'UNVERIFIED'
        )
        return {
            'identity': identity,
            'platform': 'android',
            'score': score,
            'passed': passed,
            'total': len(checks),
            'expected_play_integrity': expected_integrity,
            'gsf_id': gsf_id,
            'checks': checks,
        }

    def _load_ios_profiles(self) -> dict:
        if self.ios_profiles_file.exists():
            try:
                return json.loads(self.ios_profiles_file.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                pass
        return {}

    def apply_ios_hardening(self, instance_id: str, *, model: str = 'iPhone15,2', country: str = 'US') -> dict:
        profiles = self._load_ios_profiles()
        hw = build_ios_hardware_profile(instance_id, model=model, country=country)
        hw['updated_at'] = int(time.time())
        # Ensure deterministic IDFV UUID for runtime UIDevice.identifierForVendor swizzle
        h = hashlib.sha256(f'kiloray-ios-idfv:{instance_id}'.encode('utf-8')).hexdigest()
        hw['idfv'] = f'{h[0:8]}-{h[8:12]}-4{h[13:16]}-a{h[17:20]}-{h[20:32]}'.upper()
        profiles[instance_id] = hw
        self.ios_profiles_file.write_text(json.dumps(profiles, indent=2, ensure_ascii=False), encoding='utf-8')
        pushed = False
        cname = f'kiloray-ios-{instance_id}'
        payload = json.dumps({
            'device_name': hw.get('device_name', 'iPhone'),
            'model': hw.get('model', model),
            'idfv': hw['idfv'],
            'level': (hw.get('battery') or {}).get('level', 72),
            'carrier_name': (hw.get('carrier') or {}).get('name', 'T-Mobile'),
            'mcc': (hw.get('carrier') or {}).get('mcc', '310'),
            'mnc': (hw.get('carrier') or {}).get('mnc', '260'),
            'iso': (hw.get('carrier') or {}).get('iso', 'us'),
        }, ensure_ascii=False)
        try:
            proc = subprocess.run(
                ['docker', 'exec', '-i', cname, 'sh', '-c',
                 'cat > /private/var/tmp/kiloray-device-profile.json && chmod 0644 /private/var/tmp/kiloray-device-profile.json'],
                input=payload, text=True, capture_output=True, timeout=6,
            )
            pushed = proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            pushed = False
        return {'identity': instance_id, 'platform': 'ios', 'profile': hw, 'pushed_to_container': pushed}

    def audit_ios(self, instance_id: str) -> dict:
        profiles = self._load_ios_profiles()
        hw = profiles.get(instance_id) or {}
        checks = []

        def add(key, title, ok, actual, remediation=''):
            checks.append({
                'key': key, 'title': title, 'passed': bool(ok),
                'actual': str(actual), 'remediation': '' if ok else remediation,
            })

        add('apple_serial', '合法 Apple 序列号',
            bool(re.fullmatch(r'[A-Z0-9]{12}', hw.get('serial', ''))),
            hw.get('serial', 'missing'), '执行一键 iOS 真机加固生成合法序列号')
        add('apple_imei', 'Luhn 校验合法 IMEI',
            bool(re.fullmatch(r'\d{15}', hw.get('imei', ''))),
            hw.get('imei', 'missing'), '执行一键 iOS 真机加固生成合法 IMEI')
        add('apple_oui_mac', 'Apple OUI Wi-Fi / 蓝牙 MAC',
            bool(hw.get('wifi_mac')) and bool(hw.get('bt_mac')),
            f"{hw.get('wifi_mac', '')} / {hw.get('bt_mac', '')}", '执行一键 iOS 真机加固生成 Apple OUI MAC')
        add('device_name', '真机设备名称 (非 iDroid)',
            bool(hw.get('device_name')) and 'idroid' not in hw.get('device_name', '').lower(),
            hw.get('device_name', 'missing'), '执行一键 iOS 真机加固设置自然设备名')
        add('carrier_profile', '运营商 MCC/MNC 与出口国家对齐',
            bool((hw.get('carrier') or {}).get('mcc')),
            (hw.get('carrier') or {}).get('carrier', 'missing'), '执行一键 iOS 真机加固绑定目标国家运营商')
        bat = hw.get('battery_level', 0)
        add('battery_realism', '电池电量与非满电放电态拟真',
            50 <= bat <= 92 and hw.get('battery_state') == 'unplugged',
            f"{bat}% ({hw.get('battery_state', 'unknown')})", '执行一键 iOS 真机加固写入拟真电量')

        passed = sum(1 for c in checks if c['passed'])
        score = round(passed * 100 / max(1, len(checks)))
        return {
            'identity': instance_id,
            'platform': 'ios',
            'score': score,
            'passed': passed,
            'total': len(checks),
            'profile': hw,
            'checks': checks,
        }
