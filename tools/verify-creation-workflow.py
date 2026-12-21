#!/usr/bin/env python3
"""Verify the desktop client's creation/preparation APIs on ONE new empty guest.

Requires the exact current services and a cold-boot-validated native image.
No signup, account restore, existing-guest mutation or deletion is performed.
"""
import argparse
import fcntl
import json
import pathlib
import time
import uuid
import urllib.error
import urllib.request
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'server'))
from creation import atomic_json
from runtime_identity import capture_runtime

STATE = pathlib.Path(__file__).resolve().parents[1] / 'state'


def request(path, body=None, key=None):
    headers = {'Content-Type': 'application/json'}
    if key:
        headers['Idempotency-Key'] = key
    req = urllib.request.Request('http://127.0.0.1:18182' + path,
        data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        return json.load(error)


def checked(path, body=None, key=None):
    result = request(path, body, key)
    if result.get('code') != 200:
        raise RuntimeError('Creation acceptance request failed: ' + path.split('?')[0])
    return result['data']


def require_fresh(row, original, name, expected=None):
    if (row.get('db_id') in original or row.get('user_name') != name or not row.get('created')
            or expected and (row.get('db_id'), row.get('created')) != expected):
        raise RuntimeError('New empty guest identity did not match; no guest will be modified')


def validate(allow_basic=False):
    runtime = checked('/replica/version')
    for field, component in [('runtime', 'gateway'), ('upstream_runtime', 'control')]:
        if (runtime.get(field) or {}).get('source_sha256') != capture_runtime(component)['source_sha256']:
            raise RuntimeError('Service source version differs; no cloud created')
    intent = STATE / 'creation-validation-intent.json'
    if intent.exists() and not json.loads(intent.read_text()).get('success'):
        raise RuntimeError('Previous creation validation is unconfirmed; inspect that original request')
    profiles = checked('/v1/get_img_list')
    profile = next((p for p in profiles if p.get('native_runtime') and p.get('validated')
                    and str(p['android']) == '16'), None)
    if profile is None and allow_basic:
        profile = next((p for p in profiles if p.get('validated') and not p.get('disabled')
                        and str(p['android']) == '16'), None)
    if profile is None:
        raise RuntimeError('A fresh-boot-validated native Android16 image is required; no cloud created')
    templates = checked('/v1/get_adi_list?aosp_version=16')['list']
    if not templates:
        raise RuntimeError('An Android16 template is required; no cloud created')
    template = templates[0]
    original = {r['db_id']: r['created'] for r in checked('/container_api/v1/get_db', {})['list']}
    name = 'creation-validation-' + uuid.uuid4().hex
    record = dict(test_double=False, success=False, complete_replica=False, request_id=name,
        original_guests_mutated=False, checks=[], scope='new-guest-creation-and-preparation-only',
        basic_image_allowed=allow_basic, native_image_used=bool(profile.get('native_runtime')))
    atomic_json(intent, record)

    def check(label, passed):
        record['checks'].append({'name': label, 'passed': bool(passed)})
        atomic_json(intent, record)
        print(label + ': ' + ('PASS' if passed else 'FAIL'), flush=True)
        if not passed:
            raise RuntimeError('Creation acceptance failed: ' + label)

    try:
        params = dict(image_repository=profile['repository'], user_name=name, device_type='real',
            adiID=template['adiID'], bool_start=True, memory=1024,
            resolution=dict(width=480, height=854, dpi=240, fps=15),
            bool_gms_disabled=False, bool_language_country_timezone=True,
            locale='de-DE', country='DE', timezone='Europe/Berlin',
            bool_custom_properties=True, userProp=json.dumps({'persist.kiloray.validation': name}))
        result = checked('/container_api/v1/create', params, name)
        rows = result.get('list', [])
        check('exactly_one_new_guest_receipt', len(rows) == 1 and not result.get('replayed'))
        row = rows[0]
        require_fresh(row, original, name)
        identity, generation = row['db_id'], row['created']
        record.update(db_id=identity, created=generation, guest_retained=True)
        atomic_json(intent, record)

        def owner():
            current = checked('/container_api/v1/get_android_detail/' + identity)
            require_fresh(current, original, name, (identity, generation))
            return current

        check('initialization_is_recorded_before_ready', row.get('initialization', {}).get('status') != 'not_requested')
        deadline = time.monotonic() + 180
        while True:
            owner()
            record['last_initialization'] = checked('/container_api/v1/initialization_status/' + identity)
            atomic_json(intent, record)
            status = request('/container_api/v1/rom_status/' + identity)
            if status.get('code') == 200:
                check('rom_ready_after_real_initialization', status['data'].get('ready'))
                break
            if status.get('code') not in (409, 503) or time.monotonic() > deadline:
                check('rom_ready_after_real_initialization', False)
            time.sleep(2)
        root = '/android_api/v2/' + identity + '/'
        actual = checked(root + 'system/get_prop?key=ro.product.model')
        check('actual_template_model_readback', bool(row.get('model')) and actual.get('value') == row['model'])
        check('actual_persistent_property_readback', checked(root + 'system/get_prop?key=persist.kiloray.validation')['value'] == name)
        actual = checked('/android_api/v1/get_timezone_locale/' + identity)
        check('framework_locale_and_timezone', actual['language'] == 'de' and actual['country'] == 'DE'
              and actual['timezone'] == 'Europe/Berlin')
        state = checked('/container_api/v1/initialization_status/' + identity)
        check('durable_ready_status', state['status'] == 'ready')
        capabilities = checked(root + 'base/version_info')
        # The desktop client skips undeclared battery writes and records why.
        # This is not acceptance of the missing complete battery HAL contract.
        if not profile.get('native_runtime'):
            check('partial_battery_contract_is_not_advertised_as_complete',
                  'battery/set' not in capabilities['supported_list'])
            record['full_battery_randomization_supported'] = False
        check('actual_battery_read', isinstance(checked(root + 'battery/get'), dict))
        replay = checked('/container_api/v1/create', params, name)
        check('same_request_returns_same_guest', replay.get('replayed') and replay['db_ids'] == [identity])
        current = {r['db_id']: r['created'] for r in checked('/container_api/v1/get_db', {})['list']}
        check('all_original_guest_generations_preserved', all(current.get(i) == born for i, born in original.items()))
        check('only_one_new_guest', set(current) - set(original) == {identity})
        record['success'] = True
    except Exception as error:
        record['error_type'] = type(error).__name__
        raise
    finally:
        record['finished_at'] = time.time()
        atomic_json(intent, record)
        print('Acceptance receipt: ' + str(intent), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--basic-image', action='store_true',
        help='Allow a validated base image; does not claim native HAL or full workflow acceptance')
    args = parser.parse_args()
    with (STATE / 'creation-validation.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another creation validation owns this acceptance run')
        validate(allow_basic=args.basic_image)


if __name__ == '__main__':
    main()
