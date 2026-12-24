#!/usr/bin/env python3
"""Supervise only our gateway and owned Android stream relays; no host shell."""
import argparse
import fcntl
import ipaddress
import json
import os
import pathlib
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urlsplit
from runtime_identity import capture_runtime
from project_layout import PROJECT, SERVER

ROOT = PROJECT
STATE = ROOT / 'state'
MANAGER_RUNTIME = capture_runtime('manager')


class PortRegistry:
    def __init__(self, file):
        self.db = sqlite3.connect(str(file))
        self.db.execute('CREATE TABLE IF NOT EXISTS stream_ports(id TEXT PRIMARY KEY,slot INTEGER UNIQUE NOT NULL)')

    def ports(self, identity):
        if not re.fullmatch(r'KILO[A-F0-9]{20}', identity):
            raise ValueError('Invalid instance ID')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            row = self.db.execute('SELECT slot FROM stream_ports WHERE id=?', (identity,)).fetchone()
            if row:
                slot = row[0]
            else:
                slot = self.db.execute('SELECT COALESCE(MAX(slot),-1)+1 FROM stream_ports').fetchone()[0]
                # Reserve iOS web, WS and panel ranges, even on Android-only
                # installations. Do not change any previously issued port.
                for first in (18400, 19400, 20400):
                    base = 18200 + slot * 3
                    if base <= first + 599 and base + 2 >= first:
                        slot = (first + 600 - 18200 + 2) // 3
                if 18200 + slot * 3 + 2 > 49999:
                    raise RuntimeError('Stream port registry exhausted')
                self.db.execute('INSERT INTO stream_ports VALUES(?,?)', (identity, slot))
        # Never recycle a deleted instance's ports into an unrelated device.
        return [18200 + slot * 3 + i for i in range(3)]


def ios_relay_binary():
    if os.environ.get('KILORAY_RELAY_ENGINE', '').strip().lower() == 'node':
        return None
    candidates = [
        os.environ.get('KILORAY_RUST_RELAY_BIN', '').strip(),
        str(SERVER / 'bin' / 'kiloray-relay'),
        '/opt/kiloray-rust/bin/kiloray-relay',
        shutil.which('kiloray-relay') or '',
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def android_relay_binary():
    """Return path to compiled Rust kiloray-android-relay binary unless forced back to Node.js."""
    engine = (os.environ.get('KILORAY_ANDROID_RELAY_ENGINE') or os.environ.get('KILORAY_RELAY_ENGINE') or 'auto').strip().lower()
    if engine == 'node':
        return None
    candidates = [
        os.environ.get('KILORAY_ANDROID_RELAY_BIN') or '',
        '/opt/kiloray-rust/bin/kiloray-android-relay',
        str(ROOT / 'server-rust/target/release/kiloray-android-relay'),
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def ios_relays(upstream):
    with urllib.request.urlopen(upstream + '/ios_api/v1/list?probe=0', timeout=5) as response:
        result = json.load(response)
    data = result.get('data') or {}
    rows = data.get('list')
    if result.get('code') != 200 or not isinstance(rows, list) or data.get('count') != len(rows):
        raise ValueError('Incomplete iOS inventory')
    targets = {}
    for row in rows:
        iid = row.get('id', '')
        if not re.fullmatch(r'IOS[A-F0-9]{20}', iid):
            raise ValueError('Invalid iOS instance')
        if row.get('state') == 'running' and row.get('panel_port') and row.get('ws_port'):
            targets['ios-' + iid] = row
    return targets


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--upstream', default='http://127.0.0.1:18194')
    p.add_argument('--lan-cidr')
    p.add_argument('--auto-lan', action='store_true')
    p.add_argument('--daemon', action='store_true')
    args = p.parse_args()
    if urlsplit(args.upstream).hostname != '127.0.0.1' or urlsplit(args.upstream).scheme != 'http':
        p.error('Only the independent loopback backend is supported')
    if args.auto_lan and not args.lan_cidr:
        node = shutil.which('node')
        if node:
            script = ('for(const a of Object.values(require("os").networkInterfaces()).flat())'
                      'if(a.family==="IPv4"&&!a.internal){console.log(JSON.stringify(a));break}')
            try:
                interface = json.loads(subprocess.check_output([node, '-e', script], timeout=5))
                address = ipaddress.ip_interface(interface['address'] + '/' + interface['netmask'])
                if address.ip.is_private:
                    args.lan_cidr = str(address)
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                pass
    if args.lan_cidr:
        interface = ipaddress.ip_interface(args.lan_cidr)
        if interface.version != 4 or not interface.ip.is_private or interface.ip.is_loopback:
            p.error('A private LAN IPv4 interface is required')
    STATE.mkdir(parents=True, exist_ok=True)
    logs = STATE / 'logs'
    logs.mkdir(exist_ok=True)
    if args.daemon:
        # Detach from the tool session; the manager owns a separate lifetime.
        with (logs / 'host-services.log').open('ab', buffering=0) as log:
            command = [sys.executable, str(pathlib.Path(__file__).resolve()), '--upstream', args.upstream]
            if args.lan_cidr:
                command += ['--lan-cidr', args.lan_cidr]
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                       start_new_session=True, close_fds=True)
        print('Host service manager launched: %s' % process.pid)
        return
    lock = (STATE / 'host-services.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print('An existing host service manager already owns the service lock', flush=True)
        return
    node = shutil.which('node')
    if not node:
        raise RuntimeError('Node.js is required for the original SDK stream transport')
    ports = PortRegistry(STATE / 'stream-ports.sqlite')
    children, attempts, revisions = {}, {}, {}
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    env = dict(os.environ, PYTHONPYCACHEPREFIX='/tmp/kiloray-pycache')

    def launch(key, command):
        with (logs / (key + '.log')).open('ab', buffering=0) as log:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                       env=env, close_fds=True)
        children[key] = process
        print('Started %s pid=%s' % (key, process.pid), flush=True)

    gateway = [sys.executable, str(SERVER / 'kiloray_gateway.py'), '--upstream', args.upstream]
    if args.lan_cidr:
        gateway += ['--lan-cidr', args.lan_cidr]
    try:
        while not stopping:
            now = time.monotonic()
            if ('gateway' not in children or children['gateway'].poll() is not None) and now >= attempts.get('gateway', 0):
                launch('gateway', gateway)
                attempts['gateway'] = now + 10
            try:
                q = urllib.request.Request(args.upstream + '/container_api/v1/get_db', data=b'{}',
                                           headers={'Content-Type': 'application/json'})
                with urllib.request.urlopen(q, timeout=8) as response:
                    result = json.load(response)
                data = result['data']
                rows = data['list']
                if result['code'] != 200 or data['count'] != len(rows):
                    raise ValueError('Inventory is not authoritative')
                if any(not re.fullmatch(r'KILO[A-F0-9]{20}', row.get('db_id', '')) for row in rows):
                    raise ValueError('Invalid runtime identity')
                running = {row['db_id']: row for row in rows if row.get('state') == 'running'}
                try:
                    ios_targets = ios_relays(args.upstream)
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    ios_targets = None
                proxy_targets = {}
                init_targets = {}
                sim_targets = {}
                for row in rows:
                    sim_file = STATE / 'sim-jobs' / (row['db_id'] + '.json')
                    if sim_file.exists() and row.get('state') == 'running':
                        record = json.loads(sim_file.read_text())
                        if (record.get('db_id') == row['db_id'] and record.get('created') == row.get('created')
                                and record.get('status') in ('pending', 'awaiting_boot')):
                            sim_targets['sim-' + row['db_id']] = row
                    init_file = STATE / 'initialization' / (row['db_id'] + '.json')
                    if init_file.exists() and row.get('state') == 'running':
                        record = json.loads(init_file.read_text())
                        if (record.get('db_id') == row['db_id'] and record.get('created') == row.get('created')
                                and record.get('status') in ('pending', 'applying')):
                            init_targets['init-' + row['db_id']] = row
                    file = STATE / 'proxies' / (row['db_id'] + '.json')
                    if file.exists():
                        record = json.loads(file.read_text())
                        if (record.get('db_id') == row['db_id'] and record.get('created') == row.get('created')
                                and record.get('enabled') is True):
                            proxy_targets['proxy-' + row['db_id']] = row
                for identity in list(children):
                    if ios_targets is None and identity.startswith('ios-'):
                        continue
                    if (identity != 'gateway' and identity not in running and identity not in proxy_targets
                            and identity not in init_targets and identity not in sim_targets
                            and identity not in (ios_targets or {})):
                        process = children.pop(identity)
                        if process.poll() is None:
                            process.terminate()
                        attempts.pop(identity, None)
                        revisions.pop(identity, None)
                rust_ios_relay = ios_relay_binary()
                for key, irow in (ios_targets or {}).items():
                    if key in children and children[key].poll() is None:
                        continue
                    if now < attempts.get(key, 0):
                        continue
                    relay_args = ['--instance-id', irow['id'],
                                  '--panel-host', '127.0.0.1', '--panel-port', str(irow['panel_port']),
                                  '--ws-host', '127.0.0.1', '--ws-port', str(irow['ws_port'])]
                    cmd = ([rust_ios_relay] + relay_args) if rust_ios_relay else ([node, str(SERVER / 'ios-stream-relay.cjs')] + relay_args)
                    launch(key, cmd)
                    attempts[key] = now + 10
                for key, row in sim_targets.items():
                    if key in children and children[key].poll() is None:
                        continue
                    if now < attempts.get(key, 0):
                        continue
                    launch(key, [sys.executable, str(SERVER / 'initialization_keeper.py'), '--kind', 'sim',
                                 '--instance', row['db_id'], '--created', row['created'], '--upstream', args.upstream])
                    attempts[key] = now + 15
                for key, row in init_targets.items():
                    if key in children and children[key].poll() is None:
                        continue
                    if now < attempts.get(key, 0):
                        continue
                    launch(key, [sys.executable, str(SERVER / 'initialization_keeper.py'), '--instance', row['db_id'],
                                 '--created', row['created'], '--upstream', args.upstream])
                    attempts[key] = now + 15
                for key, row in proxy_targets.items():
                    if key in children and children[key].poll() is None:
                        continue
                    if now < attempts.get(key, 0):
                        continue
                    launch(key, [sys.executable, str(SERVER / 'proxy_keeper.py'), '--instance', row['db_id'],
                                 '--created', row['created'], '--upstream', args.upstream])
                    attempts[key] = now + 15
                rust_android_relay = android_relay_binary()
                for identity in sorted(running):
                    row = running[identity]
                    config_file = STATE / 'scd' / (identity + '.json')
                    revision = 0
                    if config_file.exists():
                        config = json.loads(config_file.read_text())
                        if config.get('db_id') == identity and config.get('created') == row.get('created'):
                            revision = config.get('revision', 0)
                    binding = (row['created'], row['adb_port'], revision)
                    if identity in children and children[identity].poll() is None:
                        if revisions.get(identity) != binding:
                            children[identity].terminate()
                            attempts.pop(identity, None)
                        continue
                    if now < attempts.get(identity, 0):
                        continue
                    video, audio, touch = ports.ports(identity)
                    relay_args = ['--instance', identity,
                                  '--url', args.upstream, '--video-port', str(video),
                                  '--audio-port', str(audio), '--touch-port', str(touch)]
                    if args.lan_cidr:
                        relay_args += ['--lan-cidr', args.lan_cidr]
                    command = ([rust_android_relay] + relay_args) if rust_android_relay else ([node, str(SERVER / 'stream-relay.cjs')] + relay_args)
                    launch(identity, command)
                    attempts[identity] = now + (15 if revisions.get(identity) == binding else 3)
                    revisions[identity] = binding
            except (OSError, ValueError, KeyError, TypeError):
                # Missing API/receipts must never be treated as an empty inventory.
                pass
            status = {'pid': os.getpid(), 'updated_at': time.time(), 'upstream': args.upstream,
                      'runtime': MANAGER_RUNTIME,
                      'children': {key: {'pid': child.pid, 'running': child.poll() is None}
                                   for key, child in children.items()}}
            temp = STATE / 'host-services.json.tmp'
            temp.write_text(json.dumps(status, indent=2))
            temp.replace(STATE / 'host-services.json')
            for _ in range(15):
                if stopping:
                    break
                time.sleep(.2)
    finally:
        for process in children.values():
            if process.poll() is None:
                process.terminate()
        for process in children.values():
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        ports.db.close()
        lock.close()


if __name__ == '__main__':
    main()
