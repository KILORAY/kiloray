#!/usr/bin/env python3
"""Issue a host-bound TLS trust anchor and a revocable KILORAY controller credential."""
import argparse
import base64
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile

CONFIG = Path('/etc/kiloray/public.json')
DEFAULT_PORT = 17443
LAN_RANGES = tuple(map(ipaddress.IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def lan_network(host, relay_only):
    """Only advertise a private IPv4 actually assigned to a broadcast interface."""
    if relay_only or not re.fullmatch(r'[0-9.]+', host):
        return None
    ip = ipaddress.IPv4Address(host)
    if not any(ip in block for block in LAN_RANGES):
        return None
    interfaces = json.loads(subprocess.check_output(
        ['ip', '-j', '-4', 'address', 'show', 'to', host], timeout=8, text=True))
    for interface in interfaces:
        if 'BROADCAST' not in interface.get('flags', []):
            continue
        for addr in interface.get('addr_info', []):
            if addr.get('local') == host:
                network = ipaddress.IPv4Network((host, addr['prefixlen']), strict=False)
                if network.prefixlen <= 30 and any(network.subnet_of(block) for block in LAN_RANGES):
                    return str(network)
    return None


def hostname(value):
    value = value.lower().rstrip('.')
    if re.fullmatch(r'[0-9.]+', value):
        ip = ipaddress.IPv4Address(value)
        if ip.is_unspecified or ip.is_multicast or ip.is_reserved:
            raise ValueError('Invalid controller address')
        return str(ip)
    if len(value) > 253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                                    for label in value.split('.')):
        raise ValueError('Expected a DNS name or IPv4 address')
    return value


def generate(host, port):
    host = hostname(host)
    if not 1024 <= port <= 65535 or port in (5037, 5038, 18182, 18194) or 18200 <= port <= 49999:
        raise ValueError('Use a dedicated public port, e.g. 17443')
    alt = ('IP:' if re.fullmatch(r'[0-9.]+', host) else 'DNS:') + host
    with tempfile.TemporaryDirectory() as tmp:
        cert, key = Path(tmp) / 'cert.pem', Path(tmp) / 'key.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256',
                        '-nodes', '-sha256', '-days', '825', '-subj', '/CN=KILORAY',
                        '-addext', 'subjectAltName=' + alt, '-addext', 'basicConstraints=critical,CA:FALSE',
                        '-addext', 'extendedKeyUsage=serverAuth', '-out', str(cert), '-keyout', str(key)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return dict(host=host, port=port, cert=cert.read_text(), key=key.read_text(), token=secrets.token_urlsafe(32))


def save(data, path):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as out:
        json.dump(data, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)


def code(data):
    public = {k: data[k] for k in ('host', 'port', 'token', 'cert')}
    return 'kiloray1.' + base64.urlsafe_b64encode(json.dumps(public, separators=(',', ':')).encode()).decode().rstrip('=')


def configure(action, host=None, port=DEFAULT_PORT, path=CONFIG, relay_only=None):
    previous = json.loads(path.read_text()) if path.exists() else None
    if action == 'init':
        host = hostname(host)
        if relay_only is None:
            relay_only = bool(previous and previous.get('relay_only'))
        network = lan_network(host, relay_only)
        if previous and previous['host'] == host and previous['port'] == port:
            valid = subprocess.run(['openssl', 'x509', '-checkend', '2592000', '-noout'],
                                   input=previous['cert'], text=True, capture_output=True)
            if valid.returncode == 0:
                if bool(previous.get('relay_only')) != relay_only or previous.get('lan_network') != network:
                    save(dict(previous, relay_only=relay_only, lan_network=network), path)
                return
        save(dict(generate(host, port), relay_only=relay_only, lan_network=network), path)
    elif not previous:
        raise ValueError('Public access has not been configured')
    elif action == 'rotate':
        relay = bool(previous.get('relay_only'))
        save(dict(generate(previous['host'], previous['port']), relay_only=relay,
                  lan_network=lan_network(previous['host'], relay)), path)
    elif action == 'show':
        if previous.get('relay_only'):
            print('仅本机监听 HTTPS。启动 FRP 后请运行 sudo kiloray relay pair 获取配对码。')
        else:
            print(code(previous))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['init', 'show', 'rotate'])
    parser.add_argument('--host')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--relay-only', dest='relay_only', action='store_true', default=None)
    mode.add_argument('--direct', dest='relay_only', action='store_false')
    args = parser.parse_args()
    if args.action == 'init' and not args.host:
        parser.error('--host is required')
    configure(args.action, args.host, args.port, relay_only=args.relay_only)
