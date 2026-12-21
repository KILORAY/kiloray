#!/usr/bin/env python3
"""Real full-data backup acceptance on two NEW, stopped, empty test clouds.

Run in the ordinary terminal after upgrading. Existing clouds are read-only.
No account data, restore to existing guests, or guest boot is used here.
"""
import argparse
import hashlib
import http.client
import io
import json
import pathlib
import tarfile
import tempfile
import time
import urllib.request
import uuid
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'server'))
from engine import Docker
from runtime_identity import capture_runtime

ROOT = pathlib.Path(__file__).resolve().parents[1]
STATE = ROOT / 'state'


def request(path, body=None, key=None):
    headers = {'Content-Type': 'application/json'}
    if key:
        headers['Idempotency-Key'] = key
    req = urllib.request.Request('http://127.0.0.1:18182' + path,
        data=None if body is None else json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=60) as response:
        result = json.load(response)
    if result.get('code') != 200:
        raise RuntimeError('API acceptance request was not successful: ' + path.split('?')[0])
    return result['data']


def upload(file):
    boundary = 'kiloray-verification-' + uuid.uuid4().hex
    prefix = ('--' + boundary + '\r\nContent-Disposition: form-data; name="file"; filename="backup.tar"\r\n'
              'Content-Type: application/octet-stream\r\n\r\n').encode()
    suffix = ('\r\n--' + boundary + '--\r\n').encode()
    connection = http.client.HTTPConnection('127.0.0.1', 18182, timeout=900)
    try:
        connection.putrequest('POST', '/backup/import')
        connection.putheader('Content-Type', 'multipart/form-data; boundary=' + boundary)
        connection.putheader('Content-Length', str(len(prefix) + file.stat().st_size + len(suffix)))
        connection.endheaders()
        connection.send(prefix)
        with file.open('rb') as stream:
            for chunk in iter(lambda: stream.read(256 * 1024), b''):
                connection.send(chunk)
        connection.send(suffix)
        result = json.loads(connection.getresponse().read(1024**2))
        if result.get('code') != 200:
            raise RuntimeError('Restore did not return a verified success receipt')
        return result['data']
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--socket', default=str(ROOT / 'outputs/kiloray-vm/a/sock/docker.sock'))
    args = parser.parse_args()
    runtime = request('/replica/version')
    for field, component in [('runtime', 'gateway'), ('upstream_runtime', 'control')]:
        if (runtime.get(field) or {}).get('source_sha256') != capture_runtime(component)['source_sha256']:
            raise RuntimeError('Current services must load the backup implementation before testing')
    intent = STATE / 'backup-validation-intent.json'
    if intent.exists() and json.loads(intent.read_text()).get('success') is not True:
        raise RuntimeError('Previous backup validation is unconfirmed; inspect that original attempt')
    original = {row['db_id']: row['created'] for row in request('/container_api/v1/get_db', {})['list']}
    # Client image listings publish a repository; use the raw control list for exact profile identity.
    with urllib.request.urlopen('http://127.0.0.1:18194/v1/get_img_list') as response:
        profiles = json.load(response)['data']['list']
    profile = next(p for p in profiles if p.get('validated') and not p.get('disabled'))
    key = 'backup-validation-' + uuid.uuid4().hex
    record = {'test_double': False, 'success': False, 'request_id': key, 'checks': [],
              'existing_guests_mutated': False, 'complete_replica': False, 'guests_left_stopped': True}

    def save():
        temporary = intent.with_suffix('.tmp')
        with temporary.open('w') as stream:
            json.dump(record, stream, indent=2)
        temporary.chmod(0o600)
        temporary.replace(intent)

    def check(label, passed):
        record['checks'].append({'name': label, 'passed': bool(passed)})
        save()
        print(label + ': ' + ('PASS' if passed else 'FAIL'), flush=True)
        if not passed:
            raise RuntimeError('Backup acceptance failed: ' + label)

    save()  # An uncertain create cannot silently generate another test cloud on retry.
    try:
        created = request('/container_api/v1/create', {'image': profile['name'], 'name': key,
                          'bool_start': False, 'memory': 512}, key)
        row = created['list'][0]
        identity = row['db_id']
        record.update(source_id=identity, source_created=row['created'])
        check('unique_new_empty_stopped_source', identity not in original and row['name'] == key and
              row['state'] == 'stopped' and not created.get('replayed'))
        docker = Docker(args.socket)
        actual = docker.inspect('kiloray-' + identity)
        check('exact_source_owned_container', not actual['State']['Running'] and
              actual['Config']['Labels'].get('kiloray.id') == identity)
        # Only this exact newly created container receives harmless synthetic data.
        payload = b'kiloray-full-backup-validation\x00\xff' * 4096
        with tempfile.TemporaryDirectory(prefix='kiloray-backup-real-') as directory:
            directory = pathlib.Path(directory)
            seed = directory / 'seed.tar'
            with tarfile.open(seed, 'w') as archive:
                parent = tarfile.TarInfo('kiloray-backup-validation')
                parent.type, parent.uid, parent.gid, parent.mode = tarfile.DIRTYPE, 1000, 1000, 0o700
                archive.addfile(parent)
                entry = tarfile.TarInfo('kiloray-backup-validation/binary.dat')
                entry.size, entry.uid, entry.gid, entry.mode = len(payload), 1000, 1000, 0o600
                archive.addfile(entry, io.BytesIO(payload))
                link = tarfile.TarInfo('kiloray-backup-validation/current')
                link.type, link.linkname = tarfile.SYMTYPE, 'binary.dat'
                archive.addfile(link)
            with seed.open('rb') as source:
                docker.transfer(['cp', '-a', '-', actual['Id'] + ':/data/'], source=source)
            bundle = directory / 'backup.tar'
            with urllib.request.urlopen('http://127.0.0.1:18182/backup/export?db_id=' + identity, timeout=900) as response:
                check('binary_download_contract', response.headers.get_content_type() == 'application/octet-stream')
                with bundle.open('wb') as output:
                    for chunk in iter(lambda: response.read(256 * 1024), b''):
                        output.write(chunk)
                check('complete_download', bundle.stat().st_size == int(response.headers['Content-Length']))
            restored = upload(bundle)
            target = restored['db_id']
            record['restored_id'] = target
            check('restore_new_guest_with_verified_content', target not in original and target != identity and
                  restored.get('data_verified') and restored['list'][0]['state'] == 'stopped')
            replayed = upload(bundle)
            check('same_upload_retry_does_not_create_again', replayed.get('replayed') and replayed['list'][0]['db_id'] == target)
            current = request('/container_api/v1/get_android_detail/' + target)
            destination = docker.inspect('kiloray-' + target)
            check('exact_restore_owned_container', not destination['State']['Running'] and
                  destination['Config']['Labels'].get('kiloray.id') == target and
                  current['created'] == restored['list'][0]['created'])
            readback = directory / 'readback.tar'
            with readback.open('wb') as output:
                docker.transfer(['cp', '-a', destination['Id'] + ':/data/kiloray-backup-validation/.', '-'], output=output)
            with tarfile.open(readback) as archive:
                entries = {entry.name.lstrip('./'): entry for entry in archive}
                file = entries['binary.dat']
                check('actual_binary_uid_gid_permissions_restored', archive.extractfile(file).read() == payload and
                      file.uid == 1000 and file.gid == 1000 and file.mode & 0o777 == 0o600)
                check('actual_symlink_restored', entries['current'].issym() and entries['current'].linkname == 'binary.dat')
        capacity = request('/v1/systeminfo')
        check('client_import_space_preflight_has_actual_capacity', capacity['ssd_total'] > 0 and 0 <= capacity['ssd_percent'] <= 100)
        check('inactive_cancel_contract', request('/backup/cancel', {'db_id': identity})['cancel_requested'] is False)
        after = {row['db_id']: row['created'] for row in request('/container_api/v1/get_db', {})['list']}
        check('all_preexisting_guests_preserved', all(after.get(i) == born for i, born in original.items()))
        record['success'] = True
    except Exception as error:
        record['error_type'] = type(error).__name__
        raise
    finally:
        record['finished_at'] = time.time()
        save()
        print('Real backup acceptance receipt: ' + str(intent), flush=True)


if __name__ == '__main__':
    main()
