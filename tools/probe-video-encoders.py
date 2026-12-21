#!/usr/bin/env python3
"""Host H.264 diagnostics. Guest XML inspection requires an explicit --android ID."""
import argparse
import http.client
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import time
import xml.etree.ElementTree as ET

# A tiny in-memory NV12 source avoids opening cameras, displays, files or lavfi.
FRAME = (bytes([16]) * (320 * 240) + bytes([128]) * (320 * 240 // 2)) * 3
TOOLS = ('ffmpeg', 'ffprobe', 'vainfo', 'nvidia-smi', 'intel_gpu_top')
LABELS = {
    'ok': '成功', 'not_tested': '未试编码', 'no_ffmpeg': '缺少 FFmpeg',
    'not_compiled': '未编译', 'no_device': '无对应设备', 'no_access': '设备不可读写',
    'unmapped': '未确认 CUDA 设备映射', 'timeout': '执行超时', 'budget': '已达总时限',
    'launch_failed': '启动失败', 'failed': '执行失败', 'invalid_stream': '未得到有效 H.264 码流',
    'driver': '驱动或运行库不可用', 'bad_listing': '无法读取编码器列表',
    'not_running': '云机未运行', 'not_found': '未找到云机或接口', 'denied': '没有读取权限',
    'unavailable': '本机管理服务或 Android 通道不可用', 'conflict': '云机忙碌或实例状态有变化',
    'bad_response': '管理接口返回异常', 'too_large': '结果超出读取上限', 'no_output': '未读到配置内容',
    'invalid_xml': '未读到可解析的编解码配置', 'partial': '仅解析了部分配置',
    'no_entries': '已读取的配置中未找到明确的 AVC 编码声明', 'declared': '读取到 AVC 编码声明',
}

# Only a fixed command is ever sent. No guest paths or commands come from CLI
# arguments. Bound the output in the guest as well as on the HTTP client.
ANDROID_QUERY = r'''
for f in /odm/etc/media_codecs*.xml /vendor/etc/media_codecs*.xml \
         /product/etc/media_codecs*.xml /system/etc/media_codecs*.xml \
         /system_ext/etc/media_codecs*.xml /apex/com.android.media.swcodec/etc/media_codecs*.xml; do
    case "$f" in */media_codecs_performance*.xml) continue ;; esac
    [ -f "$f" ] || continue
    printf '\n__KILO_XML__\n'
    if [ -r "$f" ]; then
        /system/bin/cat "$f" || printf '\n__KILO_READ_ERROR__\n'
    else
        printf '\n__KILO_UNREADABLE__\n'
    fi
done | /system/bin/head -c 524289
'''


def android_id(value):
    if not re.fullmatch(r'KILO[A-F0-9]{20}', value):
        raise argparse.ArgumentTypeError('请指定单台 Android 云机的完整 ID（KILO 加 20 位大写十六进制字符）')
    return value


def xml_entries(output):
    """Report declarations only. Overlay precedence and runtime registration are unknown."""
    names = set()
    valid = invalid = denied = 0
    for raw in output.split('__KILO_XML__'):
        xml = raw.strip()
        if not xml:
            continue
        if '__KILO_UNREADABLE__' in xml:
            denied += 1
            continue
        if '<!DOCTYPE' in xml or '<!ENTITY' in xml:
            invalid += 1
            continue
        try:
            root = ET.fromstring(xml)
        except (ET.ParseError, ValueError):
            invalid += 1
            continue
        if root.tag not in ('MediaCodecs', 'Included', 'Encoders'):
            invalid += 1
            continue
        valid += 1
        for section in root.iter('Encoders'):
            for codec in section.findall('MediaCodec'):
                name = codec.get('name', '')
                if (not re.fullmatch(r'(?:c2|OMX)\.[A-Za-z0-9_.-]{1,112}', name)
                        or codec.get('update', '').lower() in ('true', '1')
                        or codec.get('enabled', '').lower() in ('false', '0')
                        or codec.get('disabled', '').lower() in ('true', '1')):
                    continue
                if codec.get('type') == 'video/avc' or codec.find("Type[@name='video/avc']") is not None:
                    names.add(name)
    if not valid:
        return ('denied' if denied else 'invalid_xml' if invalid else 'no_output'), []
    status = 'partial' if invalid or denied else 'declared' if names else 'no_entries'
    software = {'c2.android.avc.encoder', 'OMX.google.h264.encoder'}
    return status, [{'name': n, 'kind': 'known_software' if n in software else 'unverified'} for n in sorted(names)]


def android_declarations(identity, timeout):
    # AndroidAPI.execute checks the running, owned instance before and after
    # executing the query. The loopback client never uses proxies or redirects.
    identity = android_id(identity)
    conn = http.client.HTTPConnection('127.0.0.1', 18182, timeout=timeout)
    try:
        conn.request('POST', '/android_api/v2/' + identity + '/system/shell',
                     json.dumps({'command': ANDROID_QUERY}), {'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status != 200:
            return ('denied' if response.status in (401, 403) else 'unavailable'), []
        raw = response.read(1048577)
        if len(raw) > 1048576:
            return 'too_large', []
        result = json.loads(raw)
        if not isinstance(result, dict) or type(result.get('code')) is not int:
            return 'bad_response', []
        if result['code'] != 200:
            return {201: 'not_running', 401: 'denied', 403: 'denied', 404: 'not_found',
                    409: 'conflict', 413: 'too_large', 503: 'unavailable', 504: 'timeout'}.get(result['code'], 'failed'), []
        data = result.get('data')
        if (not isinstance(data, dict) or type(data.get('exit_code')) is not int
                or not isinstance(data.get('stdout'), str) or not isinstance(data.get('stderr', ''), str)):
            return 'bad_response', []
        if data.get('truncated') or len(data['stdout'].encode()) > 524288:
            return 'too_large', []
        if data['exit_code']:
            return ('denied' if 'permission denied' in data.get('stderr', '').lower() else 'failed'), []
        return xml_entries(data['stdout'])
    except (TimeoutError, socket.timeout):
        return 'timeout', []
    except (OSError, http.client.HTTPException):
        return 'unavailable', []
    except (ValueError, RecursionError):
        return 'bad_response', []
    finally:
        conn.close()


def gpu_nodes(dev=Path('/dev'), drm=Path('/sys/class/drm')):
    """Only real device nodes, never a user-supplied FFmpeg path."""
    nodes = []
    for parent, prefix in ((dev / 'dri', 'renderD'), (dev, 'nvidia')):
        for node in sorted(parent.glob(prefix + '*')):
            if not re.fullmatch(prefix + r'[0-9]{1,5}', node.name):
                continue
            try:
                if node.is_symlink() or not node.is_char_device():
                    continue
            except OSError:
                continue
            vendor = 'NVIDIA' if prefix == 'nvidia' else 'unknown'
            if prefix == 'renderD':
                try:
                    pci = (drm / node.name / 'device/vendor').read_text().strip().lower()
                    vendor = {'0x8086': 'Intel', '0x1002': 'AMD', '0x10de': 'NVIDIA'}.get(pci, 'unknown')
                except (OSError, UnicodeError):
                    pass
            nodes.append({'path': str(node), 'vendor': vendor, 'kind': 'cuda' if prefix == 'nvidia' else 'drm',
                          'accessible': os.access(node, os.R_OK | os.W_OK)})
    return nodes


def nvidia_uuids(root=Path('/proc/driver/nvidia/gpus')):
    # Linux minor numbers do not necessarily match CUDA ordinals. Use the
    # matching UUID only in the child environment. Preserve any user mask.
    if 'CUDA_VISIBLE_DEVICES' in os.environ:
        return {}
    result = {}
    for p in root.glob('*/information'):
        try:
            data = p.read_text()
        except (OSError, UnicodeError):
            continue
        minor = re.search(r'^Device Minor:\s*([0-9]{1,5})\s*$', data, re.M)
        uuid = re.search(r'^GPU UUID:\s*(GPU-[a-fA-F0-9-]{36})\s*$', data, re.M)
        if minor and uuid:
            result['/dev/nvidia' + minor[1]] = uuid[1]
    return result


def run(args, timeout, frames=None, uuid=None):
    env = {k: v for k, v in os.environ.items() if k != 'FFREPORT' and not k.startswith('LIBVA_TRACE')}
    env.update(LC_ALL='C', MESA_SHADER_CACHE_DISABLE='true', CUDA_CACHE_DISABLE='1', __GL_SHADER_DISK_CACHE='0')
    if uuid:
        env['CUDA_VISIBLE_DEVICES'] = uuid
    try:
        p = subprocess.run(args, input=frames, stdin=subprocess.DEVNULL if frames is None else None,
                           capture_output=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return 'timeout', b''
    except OSError:
        return 'launch_failed', b''
    if not p.returncode:
        return 'ok', p.stdout
    # Never echo commands, device identifiers, local paths, logs or raw stderr.
    error = p.stderr.lower()
    if b'permission denied' in error or b'operation not permitted' in error:
        return 'no_access', b''
    if any(msg in error for msg in (b'cannot load', b'driver', b'libcuda', b'libmfx', b'libva')):
        return 'driver', b''
    return 'failed', b''


def encode_args(ffmpeg, codec, path):
    device, filters, options = [], [], []
    if codec == 'h264_vaapi':
        device = ['-vaapi_device', path]
        filters = ['-vf', 'hwupload']
    elif codec == 'h264_qsv':
        device = ['-init_hw_device', 'qsv=hw:hw,child_device=' + path, '-filter_hw_device', 'hw']
        filters = ['-vf', 'hwupload=extra_hw_frames=16']
    elif codec == 'h264_videotoolbox':
        options = ['-allow_sw', '0']
    elif codec == 'libx264':
        options = ['-threads', '1']
    return [ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', *device,
            '-f', 'rawvideo', '-pixel_format', 'nv12', '-video_size', '320x240',
            '-framerate', '15', '-i', 'pipe:0', '-an', '-frames:v', '3', *filters,
            '-c:v', codec, *options, '-f', 'h264', 'pipe:1']


def probe(test=False, timeout=6):
    deadline = time.monotonic() + 30
    nodes = gpu_nodes()
    tools = {tool: shutil.which(tool) for tool in TOOLS}
    ffmpeg = tools['ffmpeg']
    listing, raw = run([ffmpeg, '-hide_banner', '-encoders'], timeout) if ffmpeg else ('no_ffmpeg', b'')
    compiled = {c.decode('ascii') for c in re.findall(rb'^\s*V\S{5}\s+(\w+)', raw, re.M)}
    if listing == 'ok' and not compiled:
        listing = 'bad_listing'
    drm = [n for n in nodes if n['kind'] == 'drm']
    cuda = [n for n in nodes if n['kind'] == 'cuda']
    candidates = {'h264_vaapi': drm, 'h264_qsv': [n for n in drm if n['vendor'] in ('Intel', 'unknown')],
                  'h264_nvenc': cuda}
    if platform.system() == 'Darwin' or 'h264_videotoolbox' in compiled:
        candidates['h264_videotoolbox'] = [None]
    candidates['libx264'] = [None]
    uuid_map = nvidia_uuids() if test and cuda and 'h264_nvenc' in compiled else {}
    results = []
    for codec, targets in candidates.items():
        for node in targets or [None]:
            path = node['path'] if node else None
            status = listing
            if listing == 'ok':
                if codec not in compiled:
                    status = 'not_compiled'
                elif not targets:
                    status = 'no_device'
                elif node and not node['accessible']:
                    status = 'no_access'
                elif not test:
                    status = 'not_tested'
                elif codec == 'h264_nvenc' and path not in uuid_map:
                    status = 'unmapped'
                elif (remaining := deadline - time.monotonic()) <= 0:
                    status = 'budget'
                else:
                    status, output = run(encode_args(ffmpeg, codec, path), min(remaining, timeout),
                                         FRAME, uuid_map.get(path))
                    if status == 'ok':
                        # H.264 Annex B SPS, PPS and IDR are all required.
                        nals = {b[0] & 31 for b in re.findall(rb'\x00\x00\x01(.)', output, re.S)}
                        if not {7, 8, 5} <= nals:
                            status = 'invalid_stream'
            results.append({'encoder': codec, 'device': path, 'software': codec == 'libx264',
                            'compiled': codec in compiled if listing == 'ok' else None, 'status': status})
    return {'scope': 'host_ffmpeg', 'android_encoder_in_use': None, 'test_requested': test,
            'tools': {k: bool(v) for k, v in tools.items()}, 'devices': nodes,
            'encoder_listing': listing, 'results': results}


def live_stream(identity, timeout):
    """Only report a current, generation-checked relay after its first packet."""
    identity = android_id(identity)
    conn = http.client.HTTPConnection('127.0.0.1', 18182, timeout=timeout)
    try:
        conn.request('GET', '/container_api/v1/get_android_detail/' + identity)
        response = conn.getresponse()
        raw = response.read(1048577)
        if response.status != 200 or len(raw) > 1048576:
            return {'status': 'unavailable'}
        result = json.loads(raw)
        row = result.get('data') if isinstance(result, dict) and result.get('code') == 200 else None
        if not isinstance(row, dict) or row.get('db_id') != identity:
            return {'status': 'unavailable'}
        if row.get('state') != 'running' or row.get('main_active') is not True:
            return {'status': 'idle'}
        if row.get('stream_ready') is not True:
            return {'status': 'starting'}
        name = row.get('stream_encoder')
        if name not in ('h264_vaapi', 'android'):
            return {'status': 'unknown'}
        result = {'status': 'active', 'encoder': name, 'fallback': row.get('stream_fallback') is True}
        if row.get('stream_transport') in ('adb', 'local', 'android'):
            result['transport'] = row['stream_transport']
        if row.get('stream_policy') in ('local', 'low_memory', 'pixel_budget', 'no_mount', 'cooldown'):
            result['policy'] = row['stream_policy']
        return result
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        return {'status': 'unavailable'}
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description='检查宿主机 H.264 编码能力，默认不连接云机。')
    parser.add_argument('--test', action='store_true', help='用三帧 320×240 合成画面逐设备试编码，最多 30 秒')
    parser.add_argument('--android', type=android_id, metavar='KILO…', help='通过本机管理接口读取指定运行中云机的 AVC 配置声明')
    parser.add_argument('--live', type=android_id, metavar='KILO…', help='只读核对正在投屏的编码路径，不唤醒设备')
    parser.add_argument('--json', action='store_true', help='输出 JSON')
    parser.add_argument('--timeout', type=int, choices=range(1, 31), default=6,
                        metavar='1-30', help='单次 FFmpeg 或管理请求超时秒数，默认 6 秒')
    args = parser.parse_args()
    report = probe(args.test, args.timeout)
    if args.android:
        status, entries = android_declarations(args.android, args.timeout)
        report['android'] = {'scope': 'media_codecs_xml', 'status': status,
                             'declared_avc_encoders': entries, 'hardware_verified': None}
    if args.live:
        report['live_stream'] = live_stream(args.live, args.timeout)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    print('宿主机 H.264 编码检测 · 未检查 Android 端的实际编码器')
    print('已找到工具  ' + ('、'.join(k for k, v in report['tools'].items() if v) or '无'))
    for node in report['devices']:
        print(node['path'], node['vendor'], '可读写' if node['accessible'] else '无读写权限')
    for row in report['results']:
        print(f'{row["encoder"]:20} {row["device"] or "—":24} {LABELS[row["status"]]}')
    if not args.test and report['encoder_listing'] == 'ok':
        print('添加 --test 可试编码三帧合成画面。')
    if args.live:
        live = report['live_stream']
        description = {'idle': '没有活动的前台投屏', 'starting': '正在等首帧', 'unknown': '中继未上报编码器',
                       'unavailable': '无法核对投屏状态', 'h264_vaapi': '宿主机 FFmpeg · H.264 VAAPI',
                       'android': 'Android MediaCodec'}.get(live.get('encoder', live['status']))
        description += {'local': ' · 本机套接字直传', 'adb': ' · ADB 传输'}.get(live.get('transport'), '')
        description += {'low_memory': ' · 可用内存偏低', 'pixel_budget': ' · 超出原始画面带宽预算',
                        'no_mount': ' · 无直传目录', 'cooldown': ' · 暂缓重试硬编'}.get(live.get('policy'), '')
        print('当前投屏 · ' + description + ('（硬编启动失败后回退）' if live.get('fallback') else ''))
    if args.android:
        print('Android 编码配置 · ' + LABELS[status])
        for entry in entries:
            print(entry['name'], '已知软件组件' if entry['kind'] == 'known_software' else '实现类型未确认')
        print('仅检查 XML 声明，未验证组件注册、硬件加速或实际投屏使用情况。')


if __name__ == '__main__':
    main()
