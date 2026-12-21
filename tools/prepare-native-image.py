#!/usr/bin/env python3
"""Assemble a hash-verified Android overlay with ordinary preinstalled apps.

No user data, account state, vendor libc, platform keys or extra app privileges.
The resulting context can be built by the user-owned Docker runtime.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import zipfile
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'server'))
from apk_signing import verified_signer

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVICE = ROOT
BUILD = ROOT / 'outputs/native-images'
TOOLS = pathlib.Path(os.environ.get('ANDROID_HOME', pathlib.Path.home() / 'Library/Android/sdk')) / 'build-tools' / os.environ.get('ANDROID_BUILD_TOOLS', '37.0.0')
ENV = dict(os.environ, JAVA_HOME='/Library/Java/JavaVirtualMachines/zulu-8.jdk/Contents/Home')


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def copy(source, destination, executable=False):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    destination.chmod(0o755 if executable else 0o644)


def apps(context, specification):
    receipts, packages = [], set()
    for entry in specification['apps']:
        package = entry['package_name']
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+', package) or package in packages:
            raise RuntimeError('Invalid or duplicate preinstalled package')
        packages.add(package)
        source = (ROOT / entry['source']).resolve()
        source.relative_to(ROOT)
        if sha(source) != entry['sha256']:
            raise RuntimeError('Preinstalled app source hash mismatch: ' + package)
        app = context / 'system/app' / ('Kiloray_' + package)
        app.mkdir(parents=True)
        if source.suffix.lower() == '.apk':
            copy(source, app / 'base.apk')
        else:
            with zipfile.ZipFile(source) as archive:
                members = [m for m in archive.infolist() if m.filename.lower().endswith('.apk')]
                if (not 1 <= len(members) <= 32 or any(m.flag_bits & 1 or m.file_size <= 0 for m in members) or
                        sum(m.file_size for m in members) > 512 * 1024 * 1024 or
                        any(m.filename.lower().endswith('.obb') for m in archive.infolist())):
                    raise RuntimeError('Unsupported preinstallation archive')
                for index, member in enumerate(members):
                    destination = app / ('part-' + str(index) + '.apk')
                    with archive.open(member) as stream, destination.open('wb') as output:
                        shutil.copyfileobj(stream, output)
                    destination.chmod(0o644)
        signers, splits, base = set(), set(), None
        for apk in sorted(app.glob('*.apk')):
            badging = subprocess.check_output([str(TOOLS / 'aapt'), 'dump', 'badging', str(apk)], text=True)
            header = badging.splitlines()[0]
            metadata = dict(re.findall(r"([A-Za-z]+)='([^']*)'", header))
            if metadata.get('name') != package or metadata.get('versionCode') != str(entry['version_code']):
                raise RuntimeError('Preinstalled APK package/version mismatch')
            split = metadata.get('split', '')
            if split in splits:
                raise RuntimeError('Duplicate APK split')
            splits.add(split)
            if not split:
                base = apk
            verified = subprocess.check_output([str(TOOLS / 'apksigner'), 'verify', '--min-sdk-version', '36',
                                               '--max-sdk-version', '36', '--print-certs', str(apk)],
                                               env=ENV, text=True)
            signers.add(verified_signer(verified, 36))
            with zipfile.ZipFile(apk) as archive:
                libraries = [m for m in archive.infolist() if m.filename.startswith('lib/') and m.filename.endswith('.so')]
                arm64 = [m for m in libraries if m.filename.startswith('lib/arm64-v8a/')]
                if libraries and not arm64:
                    raise RuntimeError('APK has native libraries without ARM64 support')
                for member in arm64:
                    if len(pathlib.PurePosixPath(member.filename).parts) != 3 or member.file_size > 256 * 1024 * 1024:
                        raise RuntimeError('Invalid APK native library')
                    target = app / 'lib/arm64' / pathlib.PurePosixPath(member.filename).name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    data = archive.read(member)
                    if target.exists() and target.read_bytes() != data:
                        raise RuntimeError('Conflicting native libraries across splits')
                    target.write_bytes(data)
                    target.chmod(0o644)
        if base is None or len(signers) != 1:
            raise RuntimeError('Missing base APK or mismatched split signatures')
        base.rename(app / 'base.apk') if base.name != 'base.apk' else None
        receipts.append({'package_name': package, 'version_code': str(entry['version_code']),
                         'source_sha256': entry['sha256'], 'signer_sha256': next(iter(signers)),
                         'split_count': len(splits), 'privileged': False})
    return receipts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apps', default=str(SERVICE / 'deploy/images/preinstalled-apps.json'))
    options = parser.parse_args()
    BUILD.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='prepare-', dir=BUILD) as temporary:
        context = pathlib.Path(temporary)
        for folder, binary, target in [
                ('hal', 'kiloray-sensors-service', 'vendor/bin/hw/kiloray-sensors-service'),
                ('radio-aidl', 'kiloray-radio-aidl-service', 'vendor/bin/hw/kiloray-radio-aidl-service'),
                ('net', 'curl', 'system/bin/kiloray-curl')]:
            resource = SERVICE / 'resources' / folder
            manifest = json.loads((resource / 'manifest.json').read_text())
            if sha(resource / binary) != manifest['sha256']:
                raise RuntimeError('Native runtime hash mismatch: ' + folder)
            copy(resource / binary, context / target, True)
        for folder, name, target in [
                ('hal', 'kiloray-sensors.rc', 'vendor/etc/init/kiloray-sensors.rc'),
                ('hal', 'kiloray-sensors.xml', 'vendor/etc/vintf/manifest/kiloray-sensors.xml'),
                ('hal', 'vendor-build.prop', 'vendor/build.prop'),
                ('radio-aidl', 'kiloray-radio-aidl.rc', 'vendor/etc/init/kiloray-radio-aidl.rc'),
                ('radio-aidl', 'kiloray-radio-aidl.xml', 'vendor/etc/vintf/manifest/kiloray-radio-aidl.xml'),
                ('radio', 'kiloray-telephony-features.xml', 'vendor/etc/permissions/kiloray-telephony-features.xml'),
                ('net', 'cacert.pem', 'system/etc/kiloray/cacert.pem')]:
            copy(SERVICE / 'resources' / folder / name, context / target)
        wrapper = context / 'system/bin/curl'
        wrapper.write_text('#!/system/bin/sh\nexport CURL_CA_BUNDLE=/system/etc/kiloray/cacert.pem\nexec /system/bin/kiloray-curl "$@"\n')
        wrapper.chmod(0o755)
        (context / 'system/app').mkdir(parents=True, exist_ok=True)
        applications = apps(context, json.loads(pathlib.Path(options.apps).read_text()))
        copy(SERVICE / 'deploy/images/native-runtime.Dockerfile', context / 'Dockerfile')
        files = [{'path': str(p.relative_to(context)), 'sha256': sha(p), 'mode': oct(p.stat().st_mode & 0o777)}
                 for p in sorted(context.rglob('*')) if p.is_file()]
        report = {'version': 1, 'base_reference': 'redroid/redroid:16.0.0_64only-latest',
                  'apps': applications, 'files': files, 'contains_account_data': False,
                  'image_built': False, 'fresh_image_boot_verified': False}
        digest = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()
        destination = BUILD / digest[:16]
        (context / 'manifest.json').write_text(json.dumps(report, indent=2))
        if destination.exists():
            if json.loads((destination / 'manifest.json').read_text()) != report:
                raise RuntimeError('Existing build context does not match its manifest')
        else:
            shutil.copytree(context, destination)
        (BUILD / 'latest.json').write_text(json.dumps({'context': str(destination), 'manifest_sha256': digest}, indent=2))
        print(json.dumps({'context': str(destination), 'apps': applications, 'files': len(files)}), flush=True)


if __name__ == '__main__':
    main()
