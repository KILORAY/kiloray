"""Root-only provisioning for a single FRP mapping to this installation's HTTPS listener."""
import argparse
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import ssl
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT if (ROOT / 'KILORAY-RELEASE').is_file() else ROOT / 'server')]
import pair
import relay_control as relay

VERSION = '0.72.1'
ARCHIVES = {
    'aarch64': ('arm64', '3e871c34999cc25a20078fe3ccd3e58c6bdd339abe7a07320c5431cb08f0ce2d'),
    'x86_64': ('amd64', '2cd1ea94ad059d457d52a74a5346fa7807ed196187405e834f5547df20ee4394')
}
BIN = Path('/opt/kiloray/relay')
LIMIT = 32 * 1024 ** 2


def client(archive):
    arch, digest = ARCHIVES[platform.machine()]
    name = f'frp_{VERSION}_linux_{arch}'
    url = f'https://github.com/fatedier/frp/releases/download/v{VERSION}/{name}.tar.gz'
    with (archive.open('rb') if archive else urllib.request.urlopen(url, timeout=90)) as source:
        raw = source.read(LIMIT + 1)
    if len(raw) > LIMIT or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('archive')
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as tgz:
        files = {}
        for filename in ('frpc', 'LICENSE'):
            member = tgz.getmember(name + '/' + filename)
            if not member.isfile() or not 0 < member.size <= LIMIT * 2:
                raise ValueError('archive member')
            files[filename] = tgz.extractfile(member).read()
        return files


def render(public, server_port, remote_port, token):
    host = pair.hostname(public['host'])
    ports = [server_port, remote_port, public['port']]
    if (len(set(ports)) != 3 or any(not 1024 <= n <= 65535 or n in (5037, 5038, 18182, 18194)
                                    for n in ports)):
        raise ValueError('port')
    # frpc expands Go templates before parsing TOML.
    if not re.fullmatch(r'[A-Za-z0-9_.+/=-]{24,256}', token):
        raise ValueError('token')
    return f'''serverAddr = "{host}"
serverPort = {server_port}
loginFailExit = false
auth.method = "token"
auth.token = {json.dumps(token)}
transport.tls.enable = true
transport.tls.trustedCaFile = "/run/credentials/kiloray-relay.service/ca.pem"
transport.tls.serverName = "{host}"
[[proxies]]
name = "kiloray-https-{remote_port}"
type = "tcp"
localIP = "127.0.0.1"
localPort = {public['port']}
remotePort = {remote_port}
'''


def publish(files):
    # Stage next to each destination for atomic moves, including separate /etc and /opt.
    # Withdraw the readiness marker first. Only restore it after all other files.
    from contextlib import ExitStack
    with ExitStack() as cleanup:
        staged, old = {}, {}
        for name, data in files.items():
            root = BIN if name in ('frpc', 'LICENSE') else relay.CONFIG
            dest = root / name
            if dest.is_symlink():
                raise ValueError('symlink')
            temp = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=root)))
            staged[dest] = temp / name
            staged[dest].write_bytes(data)
            staged[dest].chmod(0o755 if name == 'frpc' else 0o600)
            if dest.exists():
                old[dest] = temp / 'previous'
                os.link(dest, old[dest])
        relay.RELAY.unlink(missing_ok=True)
        try:
            for dest, src in staged.items():
                if dest != relay.RELAY:
                    os.replace(src, dest)
            os.replace(staged[relay.RELAY], relay.RELAY)
        except BaseException:
            for dest in staged:
                if dest in old:
                    os.replace(old[dest], dest)
                else:
                    dest.unlink(missing_ok=True)
            raise


def provision(args):
    public = json.loads(relay.PUBLIC.read_text())
    with args.token_file.open() as token_file:
        if os.fstat(token_file.fileno()).st_mode & 0o077:
            raise SystemExit('令牌文件仅限所有者读取，请将权限设为 600。')
        token = token_file.read(512).rstrip('\r\n')
    ca = args.ca_file.read_bytes()
    if b'PRIVATE KEY' in ca:
        raise ValueError('CA only')
    ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(cadata=ca.decode('ascii'))
    config = render(public, args.server_port, args.remote_port, token)
    files = client(args.archive)
    with relay.LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        unit = relay.unit_state()
        if unit['UnitFileState'] != 'disabled' or unit['ActiveState'] not in ('inactive', 'failed'):
            raise SystemExit('请先运行 sudo kiloray relay disable 关闭旧连接。')
        BIN.mkdir(mode=0o755, exist_ok=True)
        if BIN.is_symlink() or BIN.stat().st_uid != 0 or BIN.stat().st_mode & 0o022:
            raise ValueError('unsafe path')
        BIN.chmod(0o755)
        # Verify the pinned client and generated config before touching a previous setup.
        with tempfile.TemporaryDirectory(dir=BIN) as tmp:
            staging = Path(tmp)
            files.update({'frpc.toml': config.encode(), 'relay-ca.pem': ca,
                          'relay.json': json.dumps(dict(host=public['host'], local_port=public['port'],
                                                       remote_port=args.remote_port)).encode()})
            for name, data in files.items():
                path = staging / name
                path.write_bytes(data)
                path.chmod(0o755 if name == 'frpc' else 0o600)
            subprocess.run([staging / 'frpc', 'verify', '-c', staging / 'frpc.toml'],
                           capture_output=True, timeout=10, check=True)
            publish(files)
    print('已配置。运行 sudo kiloray relay enable 启动连接。')


def main():
    parser = argparse.ArgumentParser(prog='kiloray relay')
    commands = parser.add_subparsers(dest='action', required=True)
    cfg = commands.add_parser('configure')
    cfg.add_argument('--server-port', type=int, default=7000)
    cfg.add_argument('--remote-port', type=int, default=17444)
    cfg.add_argument('--token-file', type=Path, required=True)
    cfg.add_argument('--ca-file', type=Path, required=True)
    cfg.add_argument('--archive', type=Path)
    for sub in ('enable', 'disable', 'status', 'pair'):
        commands.add_parser(sub)
    args = parser.parse_args()
    if os.geteuid():
        parser.error('请使用 sudo kiloray relay')
    if args.action == 'configure':
        provision(args)
        return
    if args.action in ('enable', 'disable') and not relay.change(args.action):
        parser.error('请先配置 FRP 连接')
    status = relay.state()
    if args.action == 'pair':
        if not status['connected']:
            parser.error('公网入口未通过验证，暂不生成配对码')
        print(pair.code(dict(json.loads(relay.PUBLIC.read_text()), port=relay.settings()['port'])))
    else:
        print(json.dumps(status, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, tarfile.TarError):
        sys.exit('FRP 操作未完成。请核对配对主机、端口、CA、令牌权限、安装包和服务状态。')
