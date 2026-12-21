#!/usr/bin/env python3
"""Host administrator commands for signed KILORAY plugins. No remote trust changes."""
import argparse
import base64
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
import time

PUBLIC = Path('/etc/kiloray/public.json')
TRUST = Path('/var/lib/kiloray/plugin-trust')
ENDPOINT = '/v1/automation'


def fingerprint(value):
    if not re.fullmatch(r'[0-9a-f]{64}', value):
        raise argparse.ArgumentTypeError('请使用 64 位小写十六进制 SHA-256')
    return value


def read_bounded(path, limit):
    if not path.is_file():
        raise ValueError('请指定普通文件')
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError(f'输入文件应为 1 至 {limit} 字节')
    return data


def trust_dir(create):
    for directory in (TRUST.parent, TRUST):
        if directory == TRUST and create:
            directory.mkdir(mode=0o700, exist_ok=True)
        info = directory.lstat()
        forbidden = 0o077 if directory == TRUST else 0o022
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & forbidden:
            raise ValueError('插件信任目录的属主或权限异常')


def trust(path, publisher):
    data = read_bounded(path, 1024)
    if hashlib.sha256(data).hexdigest() != publisher:
        raise ValueError('公钥指纹不符，请通过独立可信渠道核对原始 PEM 文件的 SHA-256')
    # Single Ed25519 SPKI as emitted by the SDK. Never copy a private key into the trust store.
    key = re.fullmatch(rb'-----BEGIN PUBLIC KEY-----\r?\n([A-Za-z0-9+/]{59}=)\r?\n'
                       rb'-----END PUBLIC KEY-----(?:\r?\n)?', data)
    if not key or not base64.b64decode(key[1], validate=True).startswith(bytes.fromhex('302a300506032b6570032100')):
        raise ValueError('需要由 SDK 生成的 Ed25519 公钥 PEM 文件')
    trust_dir(True)
    with tempfile.NamedTemporaryFile(dir=TRUST, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, TRUST / (publisher + '.pem'))
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return {'publisher': publisher, 'trusted': True}


def untrust(publisher):
    try:
        trust_dir(False)
        (TRUST / (publisher + '.pem')).unlink()
    except FileNotFoundError:
        pass
    return {'publisher': publisher, 'trusted': False}


def proof():
    # Same short-lived proof as public-gateway.cjs. The controller token stays on the host.
    try:
        token = json.loads(PUBLIC.read_bytes())['token']
        if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
            raise ValueError()
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ValueError('主机管理凭据不可用，请先配置配对服务') from exc
    stamp = str(int(time.time()))
    signature = hmac.digest(token.encode(), (stamp + ':' + ENDPOINT).encode(), 'sha256').hex()
    return stamp + '.' + signature


def post(payload):
    conn = http.client.HTTPConnection('127.0.0.1', 18182, timeout=30)
    try:
        conn.request('POST', ENDPOINT, json.dumps(payload, allow_nan=False).encode(),
                     {'Content-Type': 'application/json', 'X-Kiloray-Relay': proof()})
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError(f'主机网关 HTTP {response.status}')
            result = json.load(response)
        if not isinstance(result, dict) or 'code' not in result or 'data' not in result:
            raise ValueError('主机网关响应异常')
        if result['code'] != 200:
            raise ValueError(str(result.get('msg') or '主机拒绝请求')[:240])
        return result['data']
    finally:
        conn.close()


def parse_args(argv):
    parser = argparse.ArgumentParser(prog='kiloray plugin', description='管理本机插件及发布者信任。请使用 sudo。')
    commands = parser.add_subparsers(dest='cmd', required=True)
    add = commands.add_parser('trust', help='核对原始 PEM 文件指纹并信任发布者')
    add.add_argument('pem', type=Path)
    add.add_argument('--sha256', type=fingerprint, required=True, help='从可信渠道取得的公钥 PEM 文件 SHA-256')
    revoke = commands.add_parser('untrust', help='按公钥文件指纹撤销信任')
    revoke.add_argument('publisher', type=fingerprint)
    install = commands.add_parser('install', help='验签并安装本地 .kplug 插件')
    install.add_argument('file', type=Path)
    install.add_argument('--publisher', type=fingerprint, required=True, help='已信任公钥的 PEM 文件指纹')
    commands.add_parser('list', help='查看已安装插件和版本摘要')
    remove = commands.add_parser('remove', help='按摘要移除指定插件版本')
    remove.add_argument('digest', type=fingerprint)
    run = commands.add_parser('run', help='对指定设备提交插件批次')
    run.add_argument('digest', type=fingerprint, help='安装或 list 返回的版本摘要')
    run.add_argument('--device', action='append', required=True, help='目标设备 ID，可重复指定，最多 32 台')
    run.add_argument('--grant', action='append', default=[], help='本批次授予的权限，可重复指定，默认不授权')
    run.add_argument('--params', default='{}', help='JSON 对象，请勿传入密码等敏感数据')
    run.add_argument('--limit', type=int, choices=(1, 2, 3), default=2, help='并发上限，默认 2')
    run.add_argument('--id', help='幂等批次 ID，再次提交相同任务请沿用原 ID')
    status = commands.add_parser('status', help='按批次 ID 查询各设备的状态')
    status.add_argument('id')
    args = parser.parse_args(argv)
    if args.cmd == 'run' and args.id is None:
        args.id = secrets.token_hex(16)
    if args.cmd in ('run', 'status') and not re.fullmatch(r'[a-zA-Z0-9_-]{12,80}', args.id):
        parser.error('批次 ID 需要 12 至 80 个英文字母、数字、下划线或连字符')
    return args


def dispatch(args):
    if args.cmd == 'trust':
        return trust(args.pem, args.sha256)
    if args.cmd == 'untrust':
        return untrust(args.publisher)
    if args.cmd == 'install':
        bundle = base64.b64encode(read_bounded(args.file, 65536)).decode('ascii')
        return post(dict(op='plugin.install', publisher=args.publisher, bundle=bundle))
    if args.cmd == 'list':
        return post(dict(op='plugin.list'))
    if args.cmd == 'remove':
        return post(dict(op='plugin.remove', digest=args.digest))
    if args.cmd == 'status':
        return post(dict(op='status', id=args.id))
    params = json.loads(args.params)
    if not isinstance(params, dict):
        raise ValueError('--params 必须为 JSON 对象')
    return post(dict(op='plugin.run', id=args.id, digest=args.digest, grants=args.grant,
                     devices=args.device, params=params, limit=args.limit))


def main(argv=None):
    args = parse_args(argv)
    try:
        if os.geteuid() != 0:
            raise ValueError('请使用 sudo kiloray plugin')
        print(json.dumps(dispatch(args), ensure_ascii=False))
        return 0
    except (ValueError, OSError, http.client.HTTPException, RecursionError) as exc:
        error = {'error': str(exc) if isinstance(exc, ValueError) else '本机文件或网关不可用，请核对服务与文件'}
        if args.cmd == 'run':
            error['id'] = args.id
        print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
