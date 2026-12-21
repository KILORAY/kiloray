"""Owned-guest Mihomo TUN proxy running in global mode."""
import hashlib
import fcntl
import gzip
import http.client
import io
import ipaddress
import json
import os
import pathlib
import re
import secrets
import threading
import subprocess
import runtime_paths
import time
from types import SimpleNamespace
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit
from android_api import AndroidError

CORE = '/data/local/tmp/kiloray-proxy-core'
BINARY = '/data/local/tmp/kiloray-proxy-runtime/clash'


@dataclass(frozen=True)
class ProxyRuntime:
    architecture: str
    archive: str
    archive_sha256: str
    binary_sha256: str


ARM64 = ProxyRuntime('arm64', 'mihomo-android-arm64-v8-v1.19.30.gz',
                     '19afeb40fca190fc2e3906a4e3b87c74a0c2120626fd3cb3ae0cf4092cb780ad',
                     '94344144936968f25e7089bbeac2d87f3caf67574ba433511424724ad7435dad')
X86_64 = ProxyRuntime('x86_64', 'mihomo-android-amd64-v1.19.30.gz',
                      '33aa898cb17b442531abbb9f7567e0e4a8e0542ee2f72f042b1a805f0b6ab1fe',
                      '07f38978fae8067d110acdd78a02af6d37ef8b8719ef67d4f9c0d6c22b9e7781')


def _check_hash(stream, expected):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
        digest.update(chunk)
    if digest.hexdigest() != expected:
        raise AndroidError('Mihomo runtime hash mismatch', 503)
    stream.seek(0)


class ProxyAPI:
    def __init__(self, gateway):
        self.android = gateway.android
        self.state = gateway.identity_file.parent / 'proxies'
        self.state.mkdir(mode=0o700, exist_ok=True)
        self.binary = runtime_paths.proxy_binary()
        self.locks, self.lock = {}, threading.Lock()

    def runtime(self, identity):
        # ARM app translation can add ARM ABIs to an x86 guest's properties.
        # Select per request from the guest kernel, never from the desktop CPU.
        machine = self.android.text(identity, 'uname -m').strip().lower()
        runtime = {'arm64': ARM64, 'aarch64': ARM64, 'x86_64': X86_64, 'amd64': X86_64}.get(machine)
        if runtime is None:
            raise AndroidError('Unsupported Android architecture for Mihomo', 503)
        return runtime

    @contextmanager
    def open_runtime(self, runtime):
        archive = self.android.resources / 'proxy' / runtime.archive
        with ExitStack() as stack:
            if archive.is_file():
                source = stack.enter_context(archive.open('rb'))
                _check_hash(source, runtime.archive_sha256)
                stream = stack.enter_context(gzip.GzipFile(fileobj=source, mode='rb'))
            elif runtime == ARM64 and self.binary.is_file():
                # Existing ARM64 installations may have the raw executable.
                stream = stack.enter_context(self.binary.open('rb'))
            else:
                raise AndroidError('Verified Mihomo runtime is unavailable for ' + runtime.architecture, 503)
            _check_hash(stream, runtime.binary_sha256)
            yield stream

    @contextmanager
    def device_lock(self, identity, nonblocking=False):
        if not re.fullmatch(r'KILO[A-F0-9]{20}', identity):
            raise AndroidError('Invalid instance ID', 400)
        with (self.state / (identity + '.lock')).open('a') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    @staticmethod
    def translate(body):
        if not isinstance(body, dict) or body.get('engineType', 0) != 0:
            raise AndroidError('Only the independently implemented ordinary proxy engine is available', 503)
        if body.get('proxyType', 'proxy') != 'proxy':
            raise AndroidError('Only proxy forwarding mode is supported', 400)
        if body.get('routingRules') or body.get('chainUdpOverTcp') or body.get('bypassPackageList'):
            raise AndroidError('Requested routing extension has not been implemented', 503)
        if body.get('dnsOverProxyDisabled'):
            raise AndroidError('Direct DNS mode is not implemented by this proxy adapter', 503)
        nodes = body.get('nodes') or [body]
        if not isinstance(nodes, list) or not 1 <= len(nodes) <= 8:
            raise AndroidError('Proxy nodes must contain 1..8 entries', 400)
        proxies = []
        for index, node in enumerate(nodes):
            if not isinstance(node, dict):
                raise AndroidError('Invalid proxy node', 400)
            protocol = node.get('proxyName', body.get('proxyName', ''))
            protocol = {'ss': 'shadowsocks', 'socks': 'socks5'}.get(protocol, protocol)
            server = node.get('ip', node.get('server'))
            port = node.get('port')
            if not isinstance(server, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,253}', server):
                raise AndroidError('Invalid proxy server', 400)
            if isinstance(port, str) and port.isdigit():
                port = int(port)
            if type(port) is not int or not 1 <= port <= 65535:
                raise AndroidError('Invalid proxy port', 400)
            name = 'kiloray-node-' + str(index)
            item = {'name': name, 'type': protocol, 'server': server, 'port': port,
                    'udp': not body.get('udpDisabled', False)}
            if protocol in ('http', 'https', 'socks5'):
                item['type'] = 'http' if protocol == 'https' else protocol
                if protocol == 'https':
                    item['tls'] = True
                if node.get('account', node.get('username')):
                    item['username'] = node.get('account', node.get('username'))
                if node.get('password'):
                    item['password'] = node['password']
                if protocol in ('http', 'https'):
                    item.pop('udp', None)
            elif protocol in ('shadowsocks', 'shadowsocksr'):
                item['type'] = 'ss' if protocol == 'shadowsocks' else 'ssr'
                for key in ('cipher', 'password', 'obfs', 'obfs-param', 'protocol', 'protocol-param'):
                    if key in node:
                        item[key] = node[key]
                if not item.get('password') or not item.get('cipher'):
                    raise AndroidError('Cipher and password are required', 400)
            elif protocol in ('vmess', 'vless'):
                if not isinstance(node.get('uuid'), str) or not re.fullmatch(r'[a-fA-F0-9-]{36}', node['uuid']):
                    raise AndroidError('Valid UUID is required', 400)
                item['uuid'] = node['uuid']
                for key in ('alterId', 'cipher', 'network', 'tls', 'servername', 'flow', 'client-fingerprint',
                            'reality-opts', 'ws-opts', 'grpc-opts', 'h2-opts', 'http-opts', 'alpn'):
                    if key in node:
                        item[key] = node[key]
            else:
                raise AndroidError('Unsupported proxy protocol: ' + str(protocol), 503)
            if node.get('skip-cert-verify') is True:
                raise AndroidError('Certificate verification must remain enabled', 400)
            if node.get('servername'):
                item['servername'] = node['servername']
            if index:
                item['dialer-proxy'] = proxies[-1]['name']
            proxies.append(item)
        # No remote rule sets or GeoIP downloads are required for global mode.
        return {'mode': 'global', 'ipv6': False, 'allow-lan': False, 'mixed-port': 17890,
            'external-controller': '127.0.0.1:19090', 'secret': secrets.token_hex(32),
            'log-level': 'warning', 'geo-auto-update': False,
            'profile': {'store-selected': True, 'store-fake-ip': True},
            'proxies': proxies,
            'proxy-groups': [{'name': 'auto', 'type': 'select', 'proxies': [proxies[-1]['name']]},
                             {'name': 'GLOBAL', 'type': 'select', 'proxies': ['auto']}],
            'rules': [],
            'dns': {'enable': True, 'listen': '127.0.0.1:1053', 'ipv6': False,
                    'enhanced-mode': 'fake-ip', 'fake-ip-range': '198.18.0.1/16',
                    'fake-ip-filter-mode': 'blacklist', 'fake-ip-filter': ['*.lan', 'localhost'],
                    'default-nameserver': ['8.8.8.8', '1.1.1.1'],
                    'proxy-server-nameserver': ['8.8.8.8', '1.1.1.1'],
                    'nameserver': ['https://1.1.1.1/dns-query#auto', 'https://8.8.8.8/dns-query#auto']},
            'tun': {'enable': True, 'device': 'kilorayproxy0', 'stack': 'gvisor', 'auto-route': True,
                    'auto-detect-interface': True, 'strict-route': True, 'mtu': 1500,
                    'include-uid-range': ['0:99999'],
                    'dns-hijack': ['any:53', 'tcp://any:53'],
                    'route-exclude-address': ['127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16']}}

    def root(self, identity, command, checked=True):
        return self.android.shell(identity, 'su 0 /system/bin/sh -c ' + self.android.quote('set -e\n' + command), checked=checked, timeout=20)

    def record(self, identity, row):
        file = self.state / (identity + '.json')
        if not file.exists():
            return None
        record = json.loads(file.read_text())
        if record.get('db_id') != identity or record.get('created') != row.get('created'):
            raise AndroidError('Stored proxy belongs to another guest generation', 409)
        return record

    def save(self, identity, record):
        file = self.state / (identity + '.json')
        temporary = file.with_suffix('.tmp')
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as stream:
            json.dump(record, stream)
        temporary.replace(file)

    def running(self, identity):
        q = self.android.quote
        command = ('test -f ' + q(CORE + '/pid') + ' || exit 1; p=$(cat ' + q(CORE + '/pid') + '); '
            'case "$p" in ""|*[!0-9]*) exit 1;; esac; '
            'test "$(tr "\\000" " " < /proc/$p/cmdline)" = ' +
            q(BINARY + ' -d ' + CORE + ' -f ' + CORE + '/config.json ') + ' && kill -0 "$p"')
        return self.root(identity, command, checked=False)['exit_code'] == 0

    def controller(self, identity, record, method='GET', path='/configs'):
        q = self.android.quote
        # Stock Redroid has toybox nc but no curl. Query the real local HTTP
        # controller without depending on an uninstalled network client.
        request = (method + ' ' + path + ' HTTP/1.1\r\nHost: 127.0.0.1:19090\r\n'
                   'Authorization: Bearer ' + record['secret'] + '\r\nConnection: close\r\n\r\n')
        command = 'printf %s ' + q(request) + ' | nc -q 3 -W 3 -w 3 127.0.0.1 19090'
        try:
            raw = self.root(identity, command)['stdout'].encode()
            class Socket:
                def makefile(self, *_):
                    return io.BytesIO(raw)
            response = http.client.HTTPResponse(Socket())
            response.begin()
            if response.status != 200:
                raise AndroidError('Proxy controller rejected readback', 502)
            return json.loads(response.read())
        except (ValueError, KeyError, http.client.HTTPException):
            raise AndroidError('Proxy controller readback is invalid', 502)

    def get(self, identity):
        row = self.android.target(identity)
        record = self.record(identity, row)
        if record is None:
            return {'db_id': identity, 'engineType': 0, 'state': row['state'], 'proxy_config': None}
        enabled = self.running(identity)
        mode = None
        if enabled:
            live = self.controller(identity, record)
            enabled = live.get('tun', {}).get('enable') is True
            mode = live.get('mode')
        config = dict(record['parameters'], enabled=enabled, proxyMode='direct' if mode == 'direct' else 'proxy',
                      forwardingMode=mode, dnsServers=['8.8.8.8', '1.1.1.1'])
        return {'db_id': identity, 'engineType': 0, 'state': row['state'], 'proxy_config': config}

    def stop(self, identity):
        row = self.android.target(identity)
        record = self.record(identity, row)
        if record is None:
            return {'db_id': identity, 'proxy_config': None}
        if self.running(identity):
            self.root(identity, 'kill -TERM "$(cat ' + self.android.quote(CORE + '/pid') + ')"')
            deadline = time.monotonic() + 8
            while self.running(identity):
                if time.monotonic() > deadline:
                    raise AndroidError('Proxy has not stopped; no other process was killed', 504)
                time.sleep(.1)
        record['enabled'] = False
        self.save(identity, record)
        return {'db_id': identity, 'enabled': False}

    def start_existing(self, identity, record):
        """Restart the saved native engine without regenerating its credentials/config."""
        q = self.android.quote
        row = self.android.target(identity)
        if row['created'] != record['created'] or record.get('enabled') is not True:
            raise AndroidError('Proxy restart intent or guest generation changed', 409)
        runtime = self.runtime(identity)
        if record.get('architecture', runtime.architecture) != runtime.architecture:
            raise AndroidError('Persisted proxy architecture changed', 409)
        if self.root(identity, 'sha256sum ' + q(BINARY))['stdout'].split()[:1] != [runtime.binary_sha256]:
            raise AndroidError('Persisted proxy runtime hash mismatch', 502)
        native = json.loads(self.root(identity, 'cat ' + q(CORE + '/config.json'))['stdout'])
        if native.get('secret') != record['secret'] or native.get('external-controller') != '127.0.0.1:19090':
            raise AndroidError('Persisted proxy controller identity changed', 409)
        if self.running(identity):
            return self.get(identity)
        if self.root(identity, 'getprop sys.boot_completed')['stdout'].strip() != '1':
            raise AndroidError('Android has not completed boot for proxy restart', 409)
        self.root(identity, 'test -e /dev/tun || ln -s /dev/net/tun /dev/tun; '
                  'nohup ' + q(BINARY) + ' -d ' + q(CORE) + ' -f ' + q(CORE + '/config.json') +
                  ' >' + q(CORE + '/service.log') + ' 2>&1 </dev/null & echo $! >' + q(CORE + '/pid'))
        deadline = time.monotonic() + 12
        while True:
            if not self.running(identity):
                raise AndroidError('Saved proxy exited during restart', 502)
            try:
                state = self.get(identity)
                if (state['proxy_config']['enabled'] and
                        state['proxy_config']['forwardingMode'] == native.get('mode', 'rule')):
                    return state
            except AndroidError:
                pass
            if time.monotonic() > deadline:
                raise AndroidError('Proxy restart readback timed out', 504)
            time.sleep(.2)

    def reconcile(self, identity):
        """Called by an owned keeper after a guest reboot or native-engine exit."""
        with self.device_lock(identity, nonblocking=True) as acquired:
            if not acquired:
                return 'busy'
            row = self.android.target(identity)
            record = self.record(identity, row)
            if record is None or record.get('enabled') is not True:
                return 'disabled'
            if self.running(identity):
                return 'running'
            self.start_existing(identity, record)
            return 'restored'

    def set(self, identity, body):
        config = self.translate(body)  # Validate every requested field before any network change.
        row = self.android.target(identity)
        runtime = self.runtime(identity)
        q = self.android.quote
        # Stage files as the ADB user, then move them into root-private storage.
        binary_upload = '/data/local/tmp/kiloray-proxy-runtime-' + secrets.token_hex(12)
        with self.open_runtime(runtime) as stream:
            self.root(identity, 'mkdir -p ' + q(str(pathlib.PurePosixPath(BINARY).parent)) + ' ' + q(CORE) +
                      '; chmod 700 ' + q(CORE))
            self.android.push(identity, SimpleNamespace(file=stream), binary_upload)
        self.root(identity, 'mv ' + q(binary_upload) + ' ' + q(BINARY + '.new') + '; chmod 755 ' + q(BINARY + '.new'))
        actual_hash = self.root(identity, 'sha256sum ' + q(BINARY + '.new'))['stdout'].split()[:1]
        if actual_hash != [runtime.binary_sha256]:
            raise AndroidError('Guest proxy runtime hash mismatch', 502)
        payload = json.dumps(config).encode()
        temporary = '/data/local/tmp/kiloray-proxy-config-' + secrets.token_hex(12)
        previous, record, transitioned = None, None, False
        backup = CORE + '/config.previous-' + secrets.token_hex(12)
        retain_backup = False
        try:
            self.android.push(identity, SimpleNamespace(file=io.BytesIO(payload)), temporary)
            self.root(identity, 'chmod 600 ' + q(temporary) + '; ' + q(BINARY + '.new') + ' -t -d ' + q(CORE) + ' -f ' + q(temporary))
            previous = self.record(identity, row)
            if previous:
                self.root(identity, 'cp ' + q(CORE + '/config.json') + ' ' + q(backup) + '; chmod 600 ' + q(backup))
                transitioned = True
                self.stop(identity)
            else:
                if self.running(identity):
                    raise AndroidError('An unrecorded proxy is running; replacement refused', 409)
                transitioned = True
            self.root(identity, 'mv ' + q(BINARY + '.new') + ' ' + q(BINARY) + '; mv ' + q(temporary) + ' ' + q(CORE + '/config.json') +
                      '; test -e /dev/tun || ln -s /dev/net/tun /dev/tun; '
                      'nohup ' + q(BINARY) + ' -d ' + q(CORE) + ' -f ' + q(CORE + '/config.json') +
                      ' >' + q(CORE + '/service.log') + ' 2>&1 </dev/null & echo $! >' + q(CORE + '/pid'))
            record = {'db_id': identity, 'created': row['created'], 'enabled': True,
                      'architecture': runtime.architecture,
                      'secret': config['secret'], 'parameters': dict(body), 'version': 'mihomo-1.19.30'}
            self.save(identity, record)
            deadline = time.monotonic() + 12
            while True:
                if not self.running(identity):
                    raise AndroidError('Proxy exited during startup; inspect the private guest service log', 502)
                try:
                    state = self.get(identity)
                    if state['proxy_config']['enabled'] and state['proxy_config']['forwardingMode'] == 'global':
                        return state
                except AndroidError:
                    pass
                if time.monotonic() > deadline:
                    raise AndroidError('Proxy startup readback timed out', 504)
                time.sleep(.2)
        except Exception as original:
            if transitioned:
                try:
                    # Only stop the exact recorded native command, then restore
                    # the unchanged configuration, secret and enabled intent.
                    if self.running(identity):
                        self.root(identity, 'kill -TERM "$(cat ' + q(CORE + '/pid') + ')"')
                        end = time.monotonic() + 8
                        while self.running(identity):
                            if time.monotonic() > end:
                                raise AndroidError('Replacement proxy has not stopped', 504)
                            time.sleep(.1)
                    if previous:
                        self.root(identity, 'mv ' + q(backup) + ' ' + q(CORE + '/config.json'))
                        self.save(identity, previous)
                        if previous.get('enabled') is True:
                            self.start_existing(identity, previous)
                    else:
                        (self.state / (identity + '.json')).unlink(missing_ok=True)
                        self.root(identity, 'rm -f ' + q(CORE + '/config.json'))
                except Exception:
                    retain_backup = True
                    recovery = dict(previous or record or {'db_id': identity, 'created': row['created'],
                                    'parameters': dict(body), 'secret': config['secret']},
                                    enabled=False, recovery_required=True)
                    recovery['recovery_previous_enabled'] = bool(previous and previous.get('enabled'))
                    self.save(identity, recovery)
                    raise AndroidError('Proxy replacement failed and rollback was not confirmed; private recovery files were retained', 503) from original
            raise
        finally:
            try:
                self.root(identity, 'rm -f ' + q(temporary) + ('' if retain_backup else ' ' + q(backup)), checked=False)
            except (AndroidError, OSError, subprocess.SubprocessError):
                pass

    def handle(self, method, raw_path, body, host):
        match = re.fullmatch(r'/android_api/v1/(?:cbs_)?proxy_(get|set|stop)/(KILO[A-F0-9]{20})', urlsplit(raw_path).path)
        if not match:
            return None
        operation, identity = match.groups()
        if method != ('POST' if operation == 'set' else 'GET'):
            return {'code': 405, 'data': {}, 'msg': 'Incorrect HTTP method'}
        with self.lock:
            lock = self.locks.setdefault(identity, threading.RLock())
        try:
            with lock, self.device_lock(identity):
                data = self.set(identity, body) if operation == 'set' else self.get(identity) if operation == 'get' else self.stop(identity)
            data['host_ip'] = host
            return {'code': 200, 'data': data, 'msg': 'success'}
        except AndroidError as error:
            return {'code': error.code, 'data': {'db_id': identity, 'host_ip': host}, 'msg': str(error)}
        except (OSError, subprocess.SubprocessError):
            return {'code': 503, 'data': {'db_id': identity, 'host_ip': host}, 'msg': 'Proxy transport unavailable'}
