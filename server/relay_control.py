"""A single optional, administrator-provisioned FRP route to KILORAY HTTPS."""
import fcntl
import hmac
import http.client
import json
from pathlib import Path
import socket
import ssl
import subprocess
import time

CONFIG = Path('/etc/kiloray')
PUBLIC = CONFIG / 'public.json'
RELAY = CONFIG / 'relay.json'
UNIT = 'kiloray-relay.service'
SERVICE_FILE = Path('/etc/systemd/system') / UNIT
LOCK = Path('/var/lib/kiloray/relay.lock')
ACTIONS = ('/tunnel/enable', '/tunnel/disable')


def authorized(path, proof):
    """The public gateway signs just this operation after checking the pairing code."""
    if path not in (*ACTIONS, '/v1/automation') or not proof:
        return False
    try:
        stamp, sig = proof.split('.', 1)
        if not stamp.isdigit() or abs(time.time() - int(stamp)) > 30:
            return False
        token = json.loads(PUBLIC.read_text())['token']
        expected = hmac.digest(token.encode(), (stamp + ':' + path).encode(), 'sha256').hex()
        return hmac.compare_digest(sig, expected)
    except (OSError, KeyError, TypeError, ValueError):
        return False


def settings():
    if not RELAY.is_file():
        return None
    meta = json.loads(RELAY.read_text())
    public = json.loads(PUBLIC.read_text())
    if (public['host'], public['port']) != (meta['host'], meta['local_port']):
        raise ValueError('The paired endpoint has changed')
    return dict(host=public['host'], port=meta['remote_port'], cert=public['cert'])


def verify_endpoint(config):
    # No bearer token goes to the relay probe. An unpaired caller must get 401.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_verify_locations(cadata=config['cert'])
    with socket.create_connection((config['host'], config['port']), timeout=2) as raw:
        with ctx.wrap_socket(raw, server_hostname=config['host']) as sock:
            if sock.getpeercert(binary_form=True) != ssl.PEM_cert_to_DER_cert(config['cert']):
                return False
            sock.sendall(b'GET /replica/version HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
            with http.client.HTTPResponse(sock) as response:
                response.begin()
                return response.status == 401


def systemctl(*args):
    return subprocess.run(['/usr/bin/systemctl', '--no-ask-password', *args, UNIT],
        check=True, timeout=8, capture_output=True, text=True).stdout


def unit_state():
    info = systemctl('show', '-p', 'UnitFileState,ActiveState,MainPID')
    return dict(line.split('=', 1) for line in info.splitlines() if '=' in line)


def api_ready():
    conn = http.client.HTTPConnection('127.0.0.1', 18182, timeout=2)
    try:
        conn.request('GET', '/replica/version')
        with conn.getresponse() as response:
            result = json.load(response)
            return response.status == 200 and result.get('code') == 200 and bool(result['data'].get('upstream_runtime'))
    finally:
        conn.close()


def state():
    status = dict(kind='frp', configured=False, enabled=False, running=False,
                  connected=False, endpoint='', error='')
    try:
        if not SERVICE_FILE.is_file():
            return status
        fields = unit_state()
        status['enabled'] = fields['UnitFileState'] == 'enabled'
        status['running'] = fields['ActiveState'] == 'active' and int(fields['MainPID']) > 0
        # An existing process retains its credentials even if its config was removed.
        status['configured'] = status['running'] or status['enabled']
        config = settings()
        if not config:
            if status['configured']:
                status['error'] = 'FRP 配置缺失，请停止连接后重新配置'
            return status
        status.update(configured=True, endpoint='https://{host}:{port}'.format(**config))
        if status['running'] and status['enabled']:
            try:
                status['connected'] = verify_endpoint(config) and api_ready()
            except (OSError, http.client.HTTPException, ValueError):
                pass
            if not status['connected']:
                status['error'] = '公网入口或本机服务尚未通过验证'
        elif fields['ActiveState'] == 'failed':
            status['error'] = 'FRP 服务启动失败，请在主机查看日志'
    except (OSError, TypeError, ValueError, KeyError, subprocess.SubprocessError):
        status['error'] = '无法读取 FRP 服务，请核对主机配置'
    return status


def change(action):
    if action not in ('enable', 'disable'):
        raise ValueError('Unknown relay action')
    if not SERVICE_FILE.is_file():
        return False
    with LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if action == 'enable' and not settings():
            return False
        systemctl(action, '--now')
    return True


def handle(path, body, host):
    if host not in ('127.0.0.1', 'localhost') or body:
        return {'code': 400, 'data': {}, 'msg': '连接目标仅可由主机管理员配置'}
    if path in ACTIONS:
        try:
            if not change(path.split('/')[-1]):
                return {'code': 409, 'data': state(), 'msg': '主机管理员尚未配置 FRP'}
        except (OSError, TypeError, ValueError, KeyError, subprocess.SubprocessError):
            return {'code': 503, 'data': {}, 'msg': 'FRP 操作未确认，请检查主机服务'}
    return {'code': 200, 'data': state(), 'msg': 'success'}
