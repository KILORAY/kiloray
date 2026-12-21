#!/usr/bin/env python3
"""Exercise the original delete endpoint on one newly created disposable guest."""
import argparse
import json
import os
import pathlib
import tempfile
import time
import uuid
import urllib.request
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'server'))
from engine import Docker
from runtime_identity import capture_runtime

ROOT = pathlib.Path(__file__).resolve().parents[1]
STATE = ROOT / 'state'


def request(port, path, body=None, key=None):
    headers = {'Content-Type': 'application/json'}
    if key:
        headers['Idempotency-Key'] = key
    req = urllib.request.Request('http://127.0.0.1:' + str(port) + path,
        data=None if body is None else json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=45) as response:
        return json.load(response)


def save(file, record):
    fd, temporary = tempfile.mkstemp(prefix=file.name + '-', dir=file.parent)
    with os.fdopen(fd, 'w') as stream:
        json.dump(record, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, file)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--socket', default=str(ROOT / 'outputs/kiloray-vm/a/sock/docker.sock'))
    args = parser.parse_args()
    version = request(18182, '/replica/version')['data']
    for field, component in [('runtime', 'gateway'), ('upstream_runtime', 'control')]:
        if (version.get(field) or {}).get('source_sha256') != capture_runtime(component)['source_sha256']:
            raise RuntimeError('Actual service source version does not match; no cloud created')
    intent_file = STATE / 'delete-validation-intent.json'
    if intent_file.exists():
        previous = json.loads(intent_file.read_text())
        if previous.get('state') != 'complete':
            raise RuntimeError('Previous validation creation or deletion is unconfirmed; inspect its original request')
    profiles = request(18194, '/v1/get_img_list')['data']['list']
    profile = next((p for p in profiles if p.get('validated') and not p.get('disabled')), None)
    if profile is None:
        raise RuntimeError('A boot-validated image is required; no cloud created')
    before = request(18194, '/container_api/v1/get_db', {})
    original = {row['db_id']: row['created'] for row in before['data']['list']}
    key = 'delete-verification-' + uuid.uuid4().hex
    name = key
    report = {'test_double': False, 'state': 'creating', 'request_id': key, 'success': False,
              'runtime': version, 'original_clouds': len(original), 'checks': []}
    save(intent_file, report)

    def check(label, ok):
        report['checks'].append({'name': label, 'passed': bool(ok)})
        print(label + ': ' + ('PASS' if ok else 'FAIL'), flush=True)
        if not ok:
            raise RuntimeError('Delete acceptance failed: ' + label)

    try:
        created = request(18194, '/container_api/v1/create', {
            'image': profile['name'], 'name': name, 'memory': 512,
            'width': 480, 'height': 854, 'fps': 15, 'bool_start': True}, key)
        row = created['data']['list'][0]
        identity = row['db_id']
        report.update(device_id=identity, created=row['created'], state='created')
        save(intent_file, report)
        check('new_disposable_guest_only', created['code'] == 200 and identity not in original and
              not created['data'].get('replayed') and row['name'] == name and row['state'] == 'running')
        docker = Docker(args.socket)
        actual = docker.inspect('kiloray-' + identity)
        labels = actual.get('Config', {}).get('Labels', {})
        check('exact_container_identity', actual['State']['Running'] and labels.get('kiloray.id') == identity)
        volume = 'kiloray-data-' + identity
        check('dedicated_original_data_volume', any(m.get('Destination') == '/data' and
              m.get('Type') == 'volume' and m.get('Name') == volume for m in actual['Mounts']))
        started = time.monotonic()
        deleted = request(18182, '/container_api/v1/delete', {'db_ids': [identity]})
        report['delete_seconds'] = time.monotonic() - started
        check('running_guest_deleted_within_client_deadline', deleted['code'] == 200 and
              report['delete_seconds'] < 15 and len(deleted['data']['list']) == 1 and
              deleted['data']['list'][0]['db_id'] == identity and
              deleted['data']['list'][0]['state'] == 'deleted')
        again = request(18182, '/container_api/v1/delete', {'db_ids': [identity]})
        check('repeated_delete_is_idempotent', again['code'] == 200 and again['data']['list'][0]['db_id'] == identity)
        after = request(18182, '/container_api/v1/get_db', {})
        current = {item['db_id']: item['created'] for item in after['data']['list']}
        check('deleted_guest_absent_and_original_guests_preserved', identity not in current and
              all(current.get(i) == generation for i, generation in original.items()))
        retained = json.loads(docker.run(['volume', 'inspect', volume]))
        check('data_volume_actually_retained', len(retained) == 1 and retained[0]['Name'] == volume)
        report.update(state='complete', success=True, finished_at=time.time())
    except Exception as error:
        report['error_type'] = type(error).__name__
        raise
    finally:
        save(intent_file, report)
        print('Delete acceptance receipt: ' + str(intent_file), flush=True)


if __name__ == '__main__':
    main()
