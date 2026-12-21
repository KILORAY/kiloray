#!/usr/bin/env python3
"""Create one isolated acceptance guest; verify fresh-image hardware and apps.

Existing guests are inventoried read-only. The new acceptance guest is retained.
No account restore, account login, or deletion is performed here.
"""
import argparse
import fcntl
import hashlib
import json
import os
import pathlib
import tempfile
import time
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'server'))
from android_api import AndroidError
from kiloray_gateway import Gateway

ROOT = pathlib.Path(__file__).resolve().parents[1]
STATE = ROOT / 'state'
OUTPUT = ROOT / 'outputs/native-images'


def require_new_guest(row, original, name, image):
    if (row.get('db_id') in original or row.get('user_name', row.get('name')) != name
            or row.get('image') != image or not row.get('created')):
        raise RuntimeError('Fresh acceptance guest identity was not confirmed')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--create', action='store_true', help='Create and retain one new acceptance guest')
    parser.add_argument('--attempt', type=int, default=1)
    args = parser.parse_args()
    if not args.create or not 1 <= args.attempt <= 100:
        parser.error('--create is required; --attempt must be 1..100')
    latest = json.loads((OUTPUT / 'latest.json').read_text())
    digest = latest['manifest_sha256']
    manifest = json.loads((pathlib.Path(latest['context']) / 'manifest.json').read_text())
    if hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest() != digest:
        raise RuntimeError('Image manifest changed')
    built = json.loads((OUTPUT / ('built-' + digest[:16] + '.json')).read_text())
    profile = 'kiloray16-native-' + digest[:8]
    image = 'kiloray/android16-native:' + digest[:16]
    if built.get('image') != image or built.get('manifest_sha256') != digest:
        raise RuntimeError('Built-image receipt mismatch')
    name = 'native-image-validation-' + digest[:8] + '-' + str(args.attempt)
    report_file = OUTPUT / ('acceptance-' + digest[:16] + '-' + str(args.attempt) + '.json')
    report = {'test_double': False, 'image': image, 'checks': [], 'success': False,
              'complete_replica': False, 'existing_guests_mutated': False}
    with tempfile.TemporaryDirectory(prefix='kiloray-native-image-acceptance-') as temporary:
        gateway = Gateway('http://127.0.0.1:18194', pathlib.Path(temporary) / 'id')
        api = gateway.android
        before = gateway.call('/container_api/v1/get_db', {})
        if before.get('code') != 200:
            raise RuntimeError('Original inventory unavailable')
        original = {row['db_id']: row['created'] for row in before['data']['list']}
        created = gateway.call('/container_api/v1/create', {
            'image': profile, 'name': name, 'memory': 1536, 'width': 480, 'height': 854,
            'fps': 15, 'bool_start': True}, 'native-image-' + digest[:32] + '-' + str(args.attempt))
        if created.get('code') != 200 or created.get('data', {}).get('replayed'):
            raise RuntimeError('Creation not confirmed as new; inspect original request before another attempt')
        row = created['data']['list'][0]
        require_new_guest(row, original, name, image)
        identity, generation = row['db_id'], row['created']
        report.update(device_id=identity, created=generation, guest_retained=True)

        def owner():
            current = api.target(identity)
            require_new_guest(current, original, name, image)
            if current['created'] != generation:
                raise RuntimeError('Acceptance guest generation changed')

        def check(label, ok):
            report['checks'].append({'name': label, 'passed': bool(ok)})
            print(label + ': ' + ('PASS' if ok else 'FAIL'), flush=True)
            if not ok:
                raise RuntimeError('Acceptance check failed: ' + label)

        def ready(previous_boot=None):
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                try:
                    owner()
                    if api.text(identity, 'getprop sys.boot_completed') == '1':
                        boot = gateway.sim.boot(identity)
                        if previous_boot is None or boot != previous_boot:
                            api.framework(identity, 'locale.get')
                            return boot
                except (AndroidError, OSError, ValueError, KeyError):
                    pass
                time.sleep(2)
            raise RuntimeError('Fresh Android boot did not become ready within three minutes')

        def applications():
            for application in manifest['apps']:
                package = application['package_name']
                owner()
                paths = api.text(identity, 'pm path ' + api.quote(package)).splitlines()
                info = api.v2(identity, 'package/info', {'package_name': package}, {})
                check('preinstalled_' + package, bool(paths) and
                      all(path.startswith('package:/system/app/') for path in paths) and
                      str(info['version_code']) == str(application['version_code']))

        expected = {1: [1.25, -2.5, 9.8], 5: [321.0]}
        def sensors():
            for kind, values in expected.items():
                actual = api.framework(identity, 'sensor.get', {'type': kind, 'timeout': 2000})
                check('sensor_readback_' + str(kind), actual.get('available') and
                      len(actual.get('values', [])) == len(values) and
                      all(abs(left - right) < .001 for left, right in zip(actual['values'], values)))

        try:
            first_boot = ready()
            check('fresh_image_boot_completed', True)
            applications()
            capabilities = api.framework(identity, 'sensor.capabilities')
            check('native_sensor_HAL_available', capabilities.get('can_inject') and capabilities['sensor_count'] >= 18)
            subscription = api.framework(identity, 'sim.get')
            check('actual_virtual_SIM_subscription_ready', subscription.get('sim_ready') and
                  subscription.get('subId', -1) >= 0 and bool(subscription.get('number')))
            check('actual_CA_verified_TLS', api.text(identity,
                'curl --connect-timeout 10 --max-time 20 -sS -o /dev/null -w "%{http_code} %{ssl_verify_result}" https://example.com') == '200 0')
            owner()
            api.framework(identity, 'sensor.set', {'sensors': [{'type': k, 'values': v} for k, v in expected.items()]})
            sensors()
            owner()
            try:
                reboot = gateway.call('/container_api/v1/reboot', {'db_ids': [identity]})
                report['restart_receipt_uncertain'] = reboot.get('code') != 200
            except (OSError, ValueError):
                report['restart_receipt_uncertain'] = True
            check('actual_guest_reboot_confirmed', ready(first_boot) != first_boot)
            applications()
            sensors()
            after_sim = api.framework(identity, 'sim.get')
            check('virtual_SIM_survives_guest_reboot', after_sim.get('sim_ready') and
                  after_sim.get('number') == subscription.get('number'))
            inventory = gateway.call('/container_api/v1/get_db', {})
            current = {r['db_id']: r['created'] for r in inventory['data']['list']}
            check('all_original_guests_preserved', inventory.get('code') == 200 and
                  all(current.get(i) == born for i, born in original.items()))
            with (STATE / 'linux-runtime/images.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                path = STATE / 'linux-runtime/images.json'
                profiles = json.loads(path.read_text())
                if (profiles[profile]['reference'] != image or
                        profiles[profile].get('native_manifest_sha256') != digest):
                    raise RuntimeError('Image profile changed during acceptance')
                profiles[profile].update(validated=True, fresh_image_boot_verified=True)
                fd, pending = tempfile.mkstemp(prefix='images-verified-', suffix='.json', dir=path.parent)
                with os.fdopen(fd, 'w') as stream:
                    json.dump(profiles, stream, indent=2)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(pending, path)
            report['success'] = True
        except Exception as error:
            report['error_type'] = type(error).__name__
            raise
        finally:
            report['finished_at'] = time.time()
            report_file.write_text(json.dumps(report, indent=2))
            print('Acceptance receipt: ' + str(report_file), flush=True)


if __name__ == '__main__':
    main()
