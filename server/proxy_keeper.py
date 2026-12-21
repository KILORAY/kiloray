#!/usr/bin/env python3
"""Keep one explicitly enabled proxy on its exact owned Android generation."""
import argparse
import json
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
        delay = 5
        try:
            result = gateway.call('/container_api/v1/get_android_detail/' + args.instance)
            if result.get('code') == 404:
                break
            if result.get('code') != 200:
                raise OSError('Host metadata is not available')
            row = result['data']
            if row.get('db_id') != args.instance or row.get('created') != args.created:
                break
            if row.get('state') == 'running':
                state = gateway.proxy.reconcile(args.instance)
                if state == 'disabled':
                    break
                if state == 'restored':
                    print('Original proxy engine restored on the same guest generation', flush=True)
        except (OSError, ValueError, KeyError, AndroidError):
            # Never invent an empty config, assign another proxy, or print credentials.
            delay = 15
        until = time.monotonic() + delay
        while not stopping and time.monotonic() < until:
            time.sleep(.2)
    # A host service restart must not disable the operator's persistent proxy intent.


if __name__ == '__main__':
    main()
