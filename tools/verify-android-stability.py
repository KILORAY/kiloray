#!/usr/bin/env python3
"""Read-only KILORAY soak check. Pipe a pairing code on stdin. Emits redacted JSON lines."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import datetime
import http.client
import json
import math
import re
import ssl
import sys
import time

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from android_probe import PROBE

PREFIX = '/container_api/v1/'
READ_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException)


def client(code, host):
    if not re.fullmatch(r'kiloray1\.[A-Za-z0-9_-]+', code):
        raise ValueError('Expected a KILORAY pairing code on stdin')
    cfg = json.loads(base64.urlsafe_b64decode(code[9:] + '==='))
    if cfg['host'] != host:
        raise ValueError('Pairing host mismatch')
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=cfg['cert'])
    certificate = ssl.PEM_cert_to_DER_cert(cfg['cert'])

    def read(path, payload=None):
        conn = http.client.HTTPSConnection(host, cfg['port'], context=context, timeout=12)
        try:
            conn.connect()
            if conn.sock.getpeercert(binary_form=True) != certificate:
                raise ValueError('Certificate mismatch')
            conn.request('GET' if payload is None else 'POST', path,
                         None if payload is None else json.dumps(payload),
                         {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + cfg['token']})
            response = conn.getresponse()
            result = json.loads(response.read(2**21))
            if response.status != 200 or result.get('code') != 200:
                raise ValueError('Unavailable API')
            return result['data']
        finally:
            conn.close()
    return read


def observe(read, identity):
    status = read(PREFIX + 'rom_status/' + identity)
    result = read('/android_api/v2/' + identity + '/system/shell', {'command': PROBE})
    values = result['stdout'].strip().splitlines()
    if (status.get('ready') is not True or status.get('db_id') != identity or result['exit_code'] != 0
            or len(values) != 4 or values[0] != '1' or not all(re.fullmatch(r'\d+-\d+', s) for s in values[1:])):
        raise ValueError('Guest process check failed')
    return dict(zip(('system_server', 'surfaceflinger', 'radio'), values[1:]))


def run(read, targets, seconds, interval, *, passive=False):
    generations, baseline = {}, {}
    series = {k: [] for k in ('cpu_percent', 'mem_available', 'swap_free', 'throttled_instances',
                              'main_streams', 'preview_sessions', 'running')}
    failures, samples = 0, 0
    oom = None
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=min(4, len(targets))) as pool:
        while True:
            elapsed = time.monotonic() - start
            item = dict(seconds=round(elapsed, 2), utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        errors=[], guests={})
            try:
                metrics = read('/v1/systeminfo')
                for k in ('mem_available', 'cpu_percent', 'swap_free', 'oom_kill', 'booting', 'launch_queue',
                          'throttled_instances', 'active_instances', 'recommended_capacity'):
                    item[k] = metrics.get(k)
                if oom is None:
                    oom = item['oom_kill']
                if oom is None or item['oom_kill'] != oom or item['mem_available'] is None:
                    item['errors'].append('memory_or_oom')
                rows = {r['db_id']: r for r in read(PREFIX + 'get_db', {})['list']}
                running = [r for r in rows.values() if r.get('state') == 'running']
                item['running'] = len(running)
                for field, metric in [('stream_ready', 'main_streams'), ('preview_active', 'preview_sessions')]:
                    if all(type(r.get(field)) is bool for r in running):
                        item[metric] = sum(r[field] for r in running)
                pending = {}
                for pos, identity in enumerate(targets, 1):
                    key = 'guest' + str(pos)
                    row = rows.get(identity, {})
                    generation = row.get('created')
                    if not generation or generation != generations.setdefault(key, generation) or row.get('state') != 'running':
                        item['errors'].append(key + '_generation_or_state')
                        continue
                    if row.get('stream_ready') is not True and not (
                            row.get('relay_ready') is True and row.get('main_active') is False):
                        item['errors'].append(key + '_stream')
                    elif row.get('stream_ready') is not True:
                        item.setdefault('idle_relays', []).append(key)
                    if not passive:
                        pending[key] = pool.submit(observe, read, identity)
                for key, job in pending.items():
                    try:
                        values = job.result()
                        item['guests'][key] = values
                        original = baseline.setdefault(key, values)
                        item['errors'].extend(key + '_' + name + '_restarted' for name in values if values[name] != original[name])
                    except READ_ERRORS:
                        item['errors'].append(key + '_unavailable')
            except READ_ERRORS:
                item['errors'].append('host_unavailable')
            for k, values in series.items():
                if type(item.get(k)) in (int, float) and math.isfinite(item[k]):
                    values.append(item[k])
            samples += 1
            failures += int(bool(item['errors']))
            print(json.dumps(item), flush=True)
            if elapsed >= seconds:
                break
            time.sleep(max(0, min(seconds, elapsed + interval) - (time.monotonic() - start)))
    summary = {}
    for k, values in series.items():
        if values:
            values.sort()
            summary[k] = dict(n=len(values), min=values[0], p95=values[math.ceil(len(values) * .95) - 1],
                              max=values[-1])
    print(json.dumps(dict(samples=samples, failed_samples=failures, duration=round(time.monotonic() - start, 2),
                          scope='inventory_only' if passive else 'guest_processes', host_metrics=summary,
                          passed=not failures)), flush=True)
    return int(bool(failures))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True)
    parser.add_argument('--seconds', type=int, default=3600)
    parser.add_argument('--interval', type=int, default=15)
    parser.add_argument('--passive', action='store_true', help='Sample host and inventory only. No shell or guest probes.')
    parser.add_argument('targets', nargs='+')
    args = parser.parse_args()
    if (args.seconds < 1 or args.interval < 5 or len(set(args.targets)) != len(args.targets)
            or not all(re.fullmatch(r'KILO[A-F0-9]{20}', i) for i in args.targets) or sys.stdin.isatty()):
        parser.error('Specify distinct guest IDs, interval >= 5, positive duration and pipe pairing code via stdin')
    sys.exit(run(client(sys.stdin.readline(4097).strip(), args.host), args.targets, args.seconds, args.interval,
                 passive=args.passive))
