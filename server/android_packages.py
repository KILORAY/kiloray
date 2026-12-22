"""Select compatible APKs and interpret the package manager's install receipt."""
from contextlib import contextmanager
import re
import zipfile

from android_errors import AndroidError


# Read only the properties used in this decision. On some x86 images the
# advertised list includes ARM even though the native bridge isn't installed.
ABI_QUERY = r"""
uname -m
getprop ro.product.cpu.abilist
bridge=$(getprop ro.dalvik.vm.native.bridge)
case "$bridge" in
    ''|0|*[!A-Za-z0-9_.-]*) exit 0 ;;
esac
for lib in lib lib64; do
    for root in /system /system_ext /product /vendor /apex/com.android.art; do
        if [ -f "$root/$lib/$bridge" ]; then echo "$lib"; break; fi
    done
done
"""
_BRIDGE = {'arm64-v8a': 'lib64', 'armeabi-v7a': 'lib', 'armeabi': 'lib'}
_ABIS = {*_BRIDGE, 'x86', 'x86_64', 'riscv64', 'mips', 'mips64'}
_LIMIT = 512 * 1024 * 1024

_HINTS = {
    'INSTALL_FAILED_UPDATE_INCOMPATIBLE': 'The installed app has a different signature. Use an update from the same publisher.',
    'INSTALL_FAILED_VERSION_DOWNGRADE': 'A newer version is already installed.',
    'INSTALL_FAILED_INSUFFICIENT_STORAGE': 'Free up Android storage and try again.',
    'INSTALL_FAILED_MISSING_SPLIT': 'Install the complete APK set including all required splits.',
    'INSTALL_FAILED_OLDER_SDK': 'This app requires a newer Android version.',
    'INSTALL_FAILED_DEPRECATED_SDK_VERSION': 'This app targets an obsolete Android version. Use a newer build.',
    'INSTALL_FAILED_NO_MATCHING_ABIS': 'No compatible native libraries. Check the APK and Android image architectures.',
    'INSTALL_FAILED_INVALID_APK': 'Use one complete APK set from the same version.',
    'INSTALL_PARSE_FAILED_NO_CERTIFICATES': 'The APK signature is missing or invalid.',
}


def parse_install_receipt(result, command):
    # The package manager can report failures on either stream, sometimes
    # with a zero exit status. Never return paths, commands or exception text.
    out = result.get('stdout', '').strip()
    last_line = out.splitlines()[-1].strip() if out else ''
    diagnostic = out + '\n' + result.get('stderr', '')
    failure = re.search(r'\bINSTALL_(?:FAILED|PARSE_FAILED)_[A-Z0-9_]{1,80}\b', diagnostic)
    if failure:
        code = failure.group()
        raise AndroidError(code + ' · ' + _HINTS.get(code, 'Android rejected the installation.'), 422)
    if re.search(r'\bKilled\b', diagnostic) or result.get('exit_code') == 137:
        raise AndroidError('INSTALL_FAILED_INSUFFICIENT_MEMORY · Package installation was killed (OOM). Increase container RAM and retry.', 422)
    expected = r'Success'
    if command.startswith('pm install-create '):
        expected = r'Success: created install session \[[0-9]+\]'
    elif command.startswith('pm install-write '):
        size = command.split()[3]
        expected = rf'Success(?:: streamed {size} bytes)?'
    if (result['exit_code'] or result.get('truncated')
            or re.search(r'(?im)^\s*(?:Failure|Error|Exception)\b', diagnostic)
            or not re.fullmatch(expected, last_line)):
        raise AndroidError('Android did not confirm package installation', 502)
    return last_line


def install_receipt(api, identity, command):
    timeout = 300 if command.startswith(('pm install ', 'pm install-commit ')) else 120
    try:
        result = api.shell(identity, command, checked=False, timeout=timeout)
    except TypeError:
        result = api.shell(identity, command, checked=False)
    return parse_install_receipt(result, command)


def _libraries(stream):
    with zipfile.ZipFile(stream) as apk:
        if 'AndroidManifest.xml' not in apk.NameToInfo:
            raise AndroidError('Missing AndroidManifest.xml in APK', 415)
        return {path.split('/')[1] for path in apk.NameToInfo
                if re.fullmatch(r'lib/[^/]+/[^/]+\.so', path)}


def _available(report):
    fields = report.splitlines()
    if len(fields) < 2:
        raise AndroidError('Cannot read Android CPU architectures', 503)
    advertised = [abi for abi in fields[1].split(',') if abi in _ABIS]
    if not advertised:
        raise AndroidError('Cannot read Android CPU architectures', 503)
    usable = advertised
    if fields[0] in ('x86_64', 'i386', 'i686', 'x86', 'amd64'):
        usable = [abi for abi in advertised if abi not in _BRIDGE or _BRIDGE[abi] in fields[2:]]
    return advertised, usable


def _choose(api, identity, requirements):
    if not requirements:
        return ''
    advertised, usable = _available(api.text(identity, ABI_QUERY))
    common = set.intersection(*requirements)
    choice = next((abi for abi in usable if abi in common), None)
    if not choice:
        if not common:
            reason = 'The APK modules have no common ABI. Use a complete set from one build.'
        elif common <= {'armeabi', 'armeabi-v7a', 'x86'} and not set(usable) & {'armeabi', 'armeabi-v7a', 'x86'}:
            reason = '32-bit APK on a 64-bit-only image. Use a 64-bit build or a 32-bit capable image.'
        elif 'arm64-v8a' in common and 'x86_64' in advertised:
            reason = 'Use an x86_64 APK, an image with verified ARM64 translation or a native ARM64 host.'
        else:
            reason = 'Check the app and image architectures.'
        raise AndroidError('INSTALL_FAILED_NO_MATCHING_ABIS · ' + reason, 422)
    return choice


# Recognize bundletool and common XAPK/APKM configuration names. Avoid
# interpreting an arbitrary app name ending in an architecture as a split.
_CONFIG = re.compile(r'(?:(?:split_)?config\.|(.+?)(?:\.config\.|-))'
                     r'(arm64[-_]v8a|armeabi[-_]v7a|armeabi|x86_64|x86|riscv64)\.apk', re.I)


def _split_plan(api, identity, archive):
    entries = archive.infolist()
    members = [m for m in entries if m.filename.lower().endswith('.apk')]
    if (not 1 <= len(members) <= 128 or sum(m.file_size for m in members) > _LIMIT
            or len({m.filename for m in members}) != len(members)
            or any(m.flag_bits & 1 or m.file_size <= 0 for m in members)
            or any(e.filename.lower().endswith('.obb') for e in entries)):
        raise AndroidError('Invalid split APK archive or unsupported OBB payload', 415)
    paths = {m.filename.lower(): m for m in members}
    if 'splits/base-master.apk' in paths:
        members = [m for m in members if m.filename.lower().startswith('splits/')]
    elif 'universal.apk' in paths:
        members = [paths['universal.apk']]
    elif len(members) > 1 and any(path.startswith('standalones/') for path in paths):
        raise AndroidError('Multiple standalone variants. Select one APK for this device.', 415)
    groups = {}
    alternatives = {}
    fixed = []
    for member in members:
        name = member.filename.rsplit('/', 1)[-1]
        config = _CONFIG.fullmatch(name) if len(members) > 1 else None
        with archive.open(member) as stream:
            libs = _libraries(stream)
        if config:
            abi = config[2].lower().replace('arm64_v8a', 'arm64-v8a').replace('armeabi_v7a', 'armeabi-v7a')
            if libs and libs != {abi}:
                raise AndroidError('Split APK architecture does not match its native libraries', 415)
            groups.setdefault(config[1] or 'base', set()).add(abi)
            alternatives[member] = abi
        elif libs:
            fixed.append(libs)
    chosen = _choose(api, identity, [*fixed, *groups.values()])
    selected = [m for m in members if m not in alternatives or alternatives[m] == chosen]
    return selected, chosen


def install_flags(api, identity, size, abi=''):
    # Large apps can exhaust a constrained guest during install-time dex2oat.
    # Let ART optimize later. Older package managers lack this per-install flag.
    flags = ''
    if abi:
        flags += ' --abi ' + abi
    if size >= 128 * 1024 * 1024:
        help_text = api.text(identity, 'pm help')
        if '--dexopt-compiler-filter' in help_text and "'skip'" in help_text:
            flags += ' --dexopt-compiler-filter skip'
    return flags


@contextmanager
def install_plan(api, identity, upload):
    name = (upload.filename or '').lower()
    source = upload.file
    try:
        size = source.seek(0, 2)
        source.seek(0)
        if size > _LIMIT:
            raise AndroidError('Android upload exceeds 512MiB', 413)
        if name.endswith('.apk'):
            libs = _libraries(source)
            source.seek(0)
            abi = _choose(api, identity, [libs] if libs else [])
            yield None, [], size, install_flags(api, identity, size, abi if len(libs) > 1 else '')
        elif name.endswith(('.xapk', '.apks', '.apkm', '.zip')):
            with zipfile.ZipFile(source) as archive:
                members, abi = _split_plan(api, identity, archive)
                total = sum(m.file_size for m in members)
                yield archive, members, total, install_flags(api, identity, total, abi)
        else:
            raise AndroidError('APK or split APK archive is required', 415)
    except (zipfile.BadZipFile, NotImplementedError, EOFError) as exc:
        raise AndroidError('Invalid or unsupported APK archive', 415) from exc
