#!/usr/bin/env python3
"""Resume one exact guest's durable initialization after host-service restarts."""
import argparse
import re
import signal
import time
from android_api import AndroidError
from kiloray_gateway import Gateway
from project_layout import PROJECT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--instance', required=True)
    parser.add_argument('--created', required=True)
    parser.add_argument('--upstream', default='http://127.0.0.1:18194')
    parser.add_argument('--kind', choices=['initialization', 'sim'], default='initialization')
    args = parser.parse_args()
    if not re.fullmatch(r'KILO[A-F0-9]{20}', args.instance):
        parser.error('Invalid instance ID')
    gateway = Gateway(args.upstream, PROJECT / 'state/compat-host-id')
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping:
        delay = 3
        try:
            result = gateway.call('/container_api/v1/get_android_detail/' + args.instance)
            if result.get('code') == 404:
                break
            if result.get('code') != 200:
                raise OSError('Host metadata unavailable')
            row = result['data']
            if row.get('db_id') != args.instance or row.get('created') != args.created:
                break
            if row.get('state') == 'running':
                status = (gateway.sim.reconcile(args.instance) if args.kind == 'sim' else
                          gateway.initialization.apply(args.instance))
                if status in ('ready', 'failed', 'staged', 'not_requested'):
                    print('Initialization status: ' + status, flush=True)
                    break
        except (OSError, ValueError, KeyError, AndroidError) as error:
            # Structured diagnostics contain stages/codes only, never commands,
            # requested values, proxy credentials or exception strings.
            try:
                status = gateway.initialization.status(args.instance, row) if args.kind == 'initialization' else {}
                print('Initialization retry: stage=%s code=%s' % (
                    status.get('failed_stage', 'transport'), getattr(error, 'code', 503)), flush=True)
            except (OSError, ValueError, KeyError, AndroidError, UnboundLocalError):
                print('Initialization retry: stage=transport', flush=True)
            delay = 15
        until = time.monotonic() + delay
        while not stopping and time.monotonic() < until:
            time.sleep(.2)


if __name__ == '__main__':
    main()
