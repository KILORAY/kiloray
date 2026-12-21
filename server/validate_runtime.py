#!/usr/bin/env python3
"""Real runtime acceptance via the running control API. No Docker test double."""
import argparse
import datetime
import json
import pathlib
import time
import urllib.error
import urllib.request


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--url', default='http://127.0.0.1:18193')
    p.add_argument('--request-id', required=True)
    p.add_argument('--image', default='redroid16')
    p.add_argument('--report', required=True)
    args = p.parse_args()
    report = {'started_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'test_double': False, 'android_boot_verified': False, 'observations': []}
    target = pathlib.Path(args.report)
    target.parent.mkdir(parents=True, exist_ok=True)

    def save():
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2))

    def request(path, body=None, key=None, timeout=15):
        headers = {'Content-Type': 'application/json'}
        if key:
            headers['Idempotency-Key'] = key
        req = urllib.request.Request(args.url + path,
            data=None if body is None else json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                result = json.load(r)
        except urllib.error.HTTPError as e:
            result = json.load(e)
        report['observations'].append({'path': path, 'result': result})
        save()
        if result.get('code') != 200:
            raise RuntimeError(result.get('msg', 'API request failed'))
        return result['data']

    try:
        doctor = request('/api/diagnostics')
        if not doctor['docker']['available']:
            raise RuntimeError('Docker engine unavailable')
        created = request('/container_api/v1/create', {
            'image': args.image, 'name': 'replica-runtime-validation', 'bool_start': True,
            'width': 480, 'height': 854, 'fps': 15, 'memory': 2048
        }, args.request_id, 75)
        identity = created['db_id']
        report['device_id'] = identity
        print('Created test instance: ' + identity, flush=True)
        for attempt in range(12):
            detail = request('/container_api/v1/get_android_detail/' + identity)
            print('Runtime state: ' + detail['status'], flush=True)
            if detail['status'] in ['exited', 'dead']:
                raise RuntimeError('Android container exited before boot completion')
            state = request('/android_api/v1/shell/' + identity,
                            {'cmd': 'getprop sys.boot_completed; getprop ro.build.version.release; getprop ro.product.cpu.abilist'}, timeout=35)
            if state['exit_code'] == 0 and state['stdout'].splitlines()[0:1] == ['1']:
                # Basic framework and Binder transactions, without inspecting app data.
                services = request('/android_api/v1/shell/' + identity,
                    {'cmd': 'service check activity; service check package; service check SurfaceFlinger; cat /proc/filesystems | grep binder'}, timeout=35)
                report['android_boot_verified'] = all('Service ' + s + ': found' in services['stdout']
                    for s in ['activity', 'package', 'SurfaceFlinger'])
                if not report['android_boot_verified']:
                    raise RuntimeError('Boot property set but required framework services unavailable')
                print('Android boot and framework services verified', flush=True)
                break
            time.sleep(5)
        if not report['android_boot_verified']:
            raise RuntimeError('Android did not complete boot within the acceptance window')
    except Exception as e:
        report['error'] = str(e)
        print('Acceptance incomplete: ' + str(e), flush=True)
    finally:
        report['finished_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        save()
    return 0 if report['android_boot_verified'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
