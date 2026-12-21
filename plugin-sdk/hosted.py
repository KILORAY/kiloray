#!/usr/bin/env python3
"""One attended hosted workflow on a local KILORAY Linux host."""
import argparse
import getpass
import hashlib
import http.client
import json
from pathlib import Path
import re
import sys
import time

HOST = 'o0o0o0o0o0o0.xyz'
ROOT = Path('/opt/kiloray/current')
ACTIONS = {
    'battery': 0, 'screenshot_hash': 0, 'wait_change': 2, 'page': 0,
    'wait': 2, 'tap_point': 2, 'swipe': 0, 'swipe_points': 5, 'tap': 1,
    'press_key': 1, 'home': 0, 'back': 0, 'input': 1, 'open': 1,
}
TOKEN = re.compile('[0-9a-f]{64}')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def post(action, **payload):
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    require(len(raw) <= 108 * 1024, '设备回执过大，已停止')
    conn = http.client.HTTPSConnection(HOST, timeout=130)
    try:
        conn.request('POST', '/api/hosted/' + action, raw,
                     {'Content-Type':'application/json', 'Origin':'https://' + HOST})
        response = conn.getresponse()
        require(response.status == 200, f'托管请求失败，状态码 {response.status}。请检查授权和运行码')
        require(response.headers.get_content_type() == 'application/json', '返回格式异常')
        value = json.loads(response.read(128 * 1024))
        require(type(value) is dict, '回执错误')
        return value
    finally:
        conn.close()


def control(path):
    require(re.fullmatch(r'/container_api/v1/get_android_detail/KILO[A-F0-9]{20}|'
                         r'/ios_api/v1/list\?id=IOS[A-F0-9]{20}&probe=0',path), '云机路径错误')
    conn = http.client.HTTPConnection('127.0.0.1', 18194, timeout=8)
    try:
        conn.request('GET',path)
        reply = conn.getresponse()
        require(reply.status == 200, '请检查本机云机服务')
        return json.loads(reply.read(1024 * 1024))
    finally:
        conn.close()


def local_device(platform, identity, check):
    # Use only the installed host runtime, including its normal device ownership checks.
    sys.path.insert(0, str(ROOT))
    from android_api import AndroidAPI
    from automation_device import Device, IosDevice
    api = AndroidAPI(control, ROOT / 'state')
    if platform == 'android':
        row = api.target(identity)
        cls = Device
    else:
        result = control('/ios_api/v1/list?id=' + identity + '&probe=0')
        rows = (result.get('data') or {}).get('list') or []
        require(len(rows) == 1 and rows[0].get('db_id') == identity, '未找到此 iOS 云机')
        row, cls = rows[0], IosDevice
    require(row.get('created'), '无法核对设备代次')
    device = cls(api, identity, row['created'], check)
    device.target()
    return device


def execute(ticket, identity, manifest, device, check):
    from plugin_format import authorize
    job = None
    run = None
    seq = 0
    try:
        fingerprint = hashlib.sha256((identity + '/' + str(device.created)).encode()).hexdigest()
        job = post('start', ticket=ticket, deviceId=fingerprint)
        while 'result' not in job:
            check()
            seq += 1
            require(set(job) == {'op','args','seq','run'} and type(job['seq']) is int and
                    seq == job['seq'] and seq <= manifest['limits']['maxCalls'], '操作序号异常')
            require(type(job['run']) is str and TOKEN.fullmatch(job['run'])
                    and run in (None,job['run']), '任务已变更')
            run = job['run']
            op, args = job['op'], job['args']
            authorize(manifest,op)
            require(op in ACTIONS and type(args) is list and len(args) == ACTIONS[op], '操作不受支持')
            device.target()
            if op == 'open':
                args = [device.resolve_app(args[0])]
            result = device.action(op,args)
            check()
            job = post('next',run=run,seq=seq,value=result)
        require(set(job) == {'result'}, '结果格式异常')
        return job['result']
    except BaseException:
        if run:
            try:
                post('abort',run=run,seq=seq)
            except Exception:
                pass
        raise
    finally:
        device.close()


def main():
    parser = argparse.ArgumentParser(description='在这台 Linux 主机的一台云机上运行一次托管插件')
    parser.add_argument('--device',help='云机 ID，缺省时交互输入')
    args = parser.parse_args()
    require(sys.stdin.isatty(), '请在交互式终端中运行')
    require((ROOT/'android_api.py').is_file(), '请在已安装 KILORAY 的 Linux 主机上运行')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
    from plugin_format import validate_manifest
    code = getpass.getpass('一次性运行码（输入时不显示） ').strip()
    require(TOKEN.fullmatch(code), '运行码格式不正确')
    info = post('inspect',ticket=code)
    manifest = validate_manifest(info['manifest'])
    platform = info['platform']
    require(platform in manifest['platforms'] and manifest['permissions'], '平台或权限不符')
    identity = (args.device or input('目标云机 ID ')).strip()
    prefix = 'KILO' if platform == 'android' else 'IOS'
    require(re.fullmatch(prefix+'[A-F0-9]{20}', identity), '平台和云机 ID 不匹配')
    print('插件',manifest['name'],manifest['version'],manifest['id'])
    require(TOKEN.fullmatch(info['publisher']), '发布者信息不符')
    print('发布者公钥 SHA-256',info['publisher'])
    print('云机',identity,'申请权限',', '.join(manifest['permissions']))
    print('动作结果将发至',HOST,'。读取控件可能包含屏幕文字。请核对发布者并关闭敏感页面。')
    print('开始后按次授权将消耗一次。中断后先核对设备状态，避免重复操作。')
    require(input('允许本次执行请输入 YES ').strip() == 'YES', '已取消')
    end = time.monotonic() + manifest['limits']['timeoutMs']/1000 + 10

    def check():
        require(time.monotonic() < end,'运行超时')

    device = local_device(platform,identity,check)
    result = execute(code,identity,manifest,device,check)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('已中止，请核对设备状态')
    except ValueError as error:
        sys.exit(str(error))
    except Exception:
        sys.exit('执行中断，请核对网络、授权与云机实际状态')
