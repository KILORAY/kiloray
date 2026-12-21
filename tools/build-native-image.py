#!/usr/bin/env python3
"""Build a prepared local Android image and register it without replacing guests."""
import argparse
import fcntl
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVICE = ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--socket', default=str(ROOT / 'outputs/kiloray-vm/a/sock/docker.sock'))
    args = parser.parse_args()
    latest = json.loads((ROOT / 'outputs/native-images/latest.json').read_text())
    context = pathlib.Path(latest['context']).resolve()
    context.relative_to(ROOT / 'outputs/native-images')
    manifest = json.loads((context / 'manifest.json').read_text())
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    if digest != latest['manifest_sha256']:
        raise RuntimeError('Prepared image manifest changed')
    for entry in manifest['files']:
        relative = pathlib.PurePosixPath(entry['path'])
        if relative.is_absolute() or '..' in relative.parts:
            raise RuntimeError('Invalid build input path')
        path = context / relative
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != entry['sha256']:
            raise RuntimeError('Prepared image file hash mismatch')
        if oct(path.stat().st_mode & 0o777) != entry['mode']:
            raise RuntimeError('Prepared image file mode changed')
    docker = shutil.which('docker') or '/Applications/Docker.app/Contents/Resources/bin/docker'
    command = [docker, '--host', 'unix://' + str(pathlib.Path(args.socket).resolve())]
    # Resolve the already-installed base to its immutable local digest.
    base = json.loads(subprocess.check_output(command + ['image', 'inspect', manifest['base_reference']], text=True))[0]
    if base.get('Architecture') != 'arm64' or not re.fullmatch(r'sha256:[a-f0-9]{64}', base.get('Id', '')):
        raise RuntimeError('Expected the validated local Android ARM64 base image')
    base_ref = (base.get('RepoDigests') or [manifest['base_reference']])[0]
    tag = 'kiloray/android16-native:' + digest[:16]
    subprocess.run(command + ['build', '--network=none', '--pull=false', '--build-arg', 'BASE=' + base_ref,
                   '--tag', tag, str(context)], check=True)
    image = json.loads(subprocess.check_output(command + ['image', 'inspect', tag], text=True))[0]
    if image.get('Architecture') != 'arm64' or image.get('Config', {}).get('Labels', {}).get('kiloray.native-runtime') != '1':
        raise RuntimeError('Built image metadata mismatch')
    state = SERVICE / 'state/linux-runtime'
    profile_file = state / 'images.json'
    with (state / 'images.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        profiles = json.loads(profile_file.read_text())
        profiles['kiloray16-native-' + digest[:8]] = dict(reference=tag, architecture='arm64', android='16',
            gpu='guest', validated=False, native_runtime=True, native_manifest_sha256=digest,
            preinstalled_apps=manifest['apps'])
        fd, temporary = tempfile.mkstemp(prefix='images-', suffix='.json', dir=state)
        with os.fdopen(fd, 'w') as stream:
            json.dump(profiles, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, profile_file)
    receipt = {'image': tag, 'profile': 'kiloray16-native-' + digest[:8], 'manifest_sha256': digest,
               'image_id': image['Id'], 'base_id': base['Id'],
               'image_built': True, 'fresh_image_boot_verified': False, 'preinstalled_apps': manifest['apps']}
    (context.parent / ('built-' + digest[:16] + '.json')).write_text(json.dumps(receipt, indent=2))
    print(json.dumps(receipt), flush=True)


if __name__ == '__main__':
    main()
