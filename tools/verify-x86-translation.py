#!/usr/bin/env python3
"""Verify ARM64 JNI execution in a disposable, offline x86_64 ReDroid guest."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

# Linux runs this entry point under python -I from a flat release directory.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE if (HERE / 'KILORAY-RELEASE').is_file() else HERE.parent / 'server'))
from project_layout import PROJECT as ROOT
from runtime_paths import android_mounts
from engine import Docker, Fault, ImageCatalog, Platform
from android_images import ANDROID_SDK
from image_profiles import ARM64_PROBE_SHA256, translation_supported

PROBE = ROOT / 'resources/translation-probe/Arm64Probe.apk'
PROBE_SHA256 = ARM64_PROBE_SHA256
PACKAGE = 'app.kiloray.armprobe'
MEMORY_MIB = 2048
MEMINFO = Path('/proc/meminfo')


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def resolve(docker, profile):
    host = docker.info()
    check(host.get('OSType') == 'linux' and host.get('Architecture') in ('x86_64', 'amd64'),
          '转译实测需要 Linux x86_64 Docker 主机')
    check(profile and not profile.get('disabled') and profile.get('architecture') in ('x86_64', 'amd64')
          and profile.get('arm_translation') in Platform.ARM_TRANSLATION_PROPS
          and translation_supported(profile['arm_translation'], profile.get('android')),
          '请选择与转译组件兼容的 x86_64 镜像')
    check(re.fullmatch(r'sha256:[a-f0-9]{64}', str(profile.get('image_id'))),
          '需要已登记镜像 ID 的配置，请重新构建或导入镜像')
    images = json.loads(docker.run(['image', 'inspect', profile['reference']]))
    check(isinstance(images, list) and len(images) == 1 and isinstance(images[0], dict)
          and images[0].get('Os') == 'linux' and images[0].get('Architecture') == 'amd64'
          and images[0].get('Id') == profile['image_id'], '镜像 ID 或架构已变更，请重新核验镜像')
    return profile['image_id']


def install(docker, cid, apk):
    # PackageInstaller reads the APK via stdin. No shared paths, ADB or user data.
    cmd = [docker.executable, '--host', 'unix://' + docker.socket, 'exec', '-i', cid,
           '/system/bin/pm', 'install', '-S', str(len(apk))]
    result = subprocess.run(cmd, input=apk, capture_output=True, timeout=90)
    if b'NO_MATCHING_ABIS' in result.stdout + result.stderr:
        raise RuntimeError('Android 不接受仅含 ARM64 的 APK，请检查转译组件和 ABI')
    check(result.returncode == 0 and b'Success' in result.stdout.splitlines(), 'ARM64 测试应用安装失败')


def exercise(docker, cid, apk, bridge, android):
    def guest(command, *args):
        return docker.run(['exec', cid, '/system/bin/' + command, *args], timeout=20).strip()

    until = time.monotonic() + 240
    while time.monotonic() < until:
        try:
            if guest('getprop', 'sys.boot_completed') == '1' and guest(
                    'sh', '-c', 'pidof com.android.launcher3 || true'):
                break
        except (Fault, subprocess.TimeoutExpired):
            check(docker.inspect(cid).get('State', {}).get('Running') is True, '转译测试容器已退出')
        time.sleep(2)
    else:
        raise RuntimeError('Android 启动或桌面服务超时')
    abis = guest('getprop', 'ro.product.cpu.abilist') or guest('getprop', 'ro.product.cpu.abi')
    check(guest('uname', '-m') == 'x86_64' and guest('getprop', 'ro.build.version.sdk') in ANDROID_SDK[android]
          and abis.split(',')[0] == 'x86_64' and 'arm64-v8a' in abis.split(','), 'Android 版本或基础架构不符')
    if bridge == 'digitalis':
        check(guest('getprop', 'ro.enable.native.bridge.exec') == '0'
              and guest('getprop', 'ro.dalvik.vm.native.bridge') == 'libberberis_arm64.so'
              and abis == 'x86_64,arm64-v8a', 'Digitalis 启动参数未生效')
    install(docker, cid, apk)
    check(re.search(r'\bprimaryCpuAbi=arm64-v8a\b', guest('dumpsys', 'package', PACKAGE)),
          'Android 未以 ARM64 ABI 安装测试应用')
    challenge = secrets.randbelow(0x7fffffff)
    value = ((challenge ^ 0x5a171958) * 1664525 + 1013904223) & 0x7fffffff
    status = guest('am', 'start', '-W', '--user', '0', '-n', PACKAGE + '/.MainActivity',
                   '--ei', 'challenge', str(challenge))
    check('Status: ok' in status, 'ARM64 测试应用未能启动')
    library = Platform.ARM_TRANSLATION_PROPS[bridge]['ro.dalvik.vm.native.bridge']
    until = time.monotonic() + 20
    while time.monotonic() < until:
        pid = guest('sh', '-c', 'pidof ' + PACKAGE + ' || true')
        if re.fullmatch('[1-9][0-9]*', pid):
            log = guest('logcat', '-d', '--pid=' + pid, '-v', 'raw', 'KilorayArm64:I', '*:S')
            if f'jni {challenge} {value}' in log.splitlines():
                maps = guest('cat', '/proc/' + pid + '/maps')
                check(any(line.endswith('/' + library) for line in maps.splitlines()),
                      '未在应用进程中核实指定转译库')
                check(guest('pidof', PACKAGE) == pid, '测试进程在核验过程中退出')
                return {'bridge': bridge, 'bridge_library': library, 'guest_abi': 'x86_64',
                        'apk_abi': 'arm64-v8a', 'apk_sha256': PROBE_SHA256,
                        'jni_result_verified': True, 'checked_at': int(time.time())}
        time.sleep(1)
    raise RuntimeError('未收到正确的 ARM64 JNI 计算结果，转译尚未通过验证')


def run_guest(docker, profile, image_id, apk):
    bridge = profile['arm_translation']
    if bridge == 'ndk' and profile.get('abi64_only'):
        props = {
            'ro.product.cpu.abilist': 'x86_64,arm64-v8a',
            'ro.product.cpu.abilist64': 'x86_64,arm64-v8a',
            'ro.dalvik.vm.isa.arm64': 'x86_64',
            'ro.enable.native.bridge.exec': '0',
            'ro.enable.native.bridge.exec64': '0',
            'ro.dalvik.vm.native.bridge': Platform.ARM_TRANSLATION_PROPS['ndk']['ro.dalvik.vm.native.bridge'],
        }
    else:
        props = Platform.ARM_TRANSLATION_PROPS[bridge]
    label = 'kiloray-arm-probe-' + secrets.token_hex(12)
    cid = docker.run(['create', '--name', label, '--platform', 'linux/amd64', '--pull=never', '--privileged',
                      '--network=none', '--memory', str(MEMORY_MIB) + 'm', '--restart=no', *android_mounts(image_id, profile), image_id,
                      'androidboot.use_memfd=1', 'androidboot.redroid_gpu_mode=guest',
                      'androidboot.redroid_width=480', 'androidboot.redroid_height=848', 'androidboot.redroid_fps=20',
                      *(k + '=' + v for k, v in sorted(props.items()))], 60).strip()
    check(re.fullmatch('[0-9a-f]{64}', cid), '未取得临时云机 ID，未执行测试')
    try:
        docker.run(['start', cid], 60)
        return exercise(docker, cid, apk, bridge, str(profile['android']))
    finally:
        docker.run(['rm', '--force', '--volumes', cid], 60)


def verify_locked(store, key, reference=None):
    apk = PROBE.read_bytes()
    check(hashlib.sha256(apk).hexdigest() == PROBE_SHA256, 'ARM64 测试应用校验失败')
    profiles = store.profiles()
    profile = profiles.get(key)
    check(profile and (reference is None or profile.get('reference') == reference), '镜像记录已变更')
    image_id = resolve(store.docker, profile)
    free = re.search(r'^MemAvailable:\s+(\d+) kB', MEMINFO.read_text(), re.M)
    check(free and int(free[1]) >= (MEMORY_MIB + 512) * 1024, '临时云机需要主机至少有 2.5 GiB 可用内存')
    try:
        receipt = run_guest(store.docker, profile, image_id, apk)
        resolve(store.docker, profile)
    except (RuntimeError, OSError, Fault, subprocess.SubprocessError):
        if profile.get('arm_translation_check') and store.profiles() == profiles:
            profile.pop('arm_translation_check')
            profile['validated'] = False
            store._write_profiles(profiles)
        raise
    check(store.profiles() == profiles, '测试期间镜像目录已变化，未写入结果')
    receipt.update(image_id=image_id, android=str(profile['android']))
    profile.update(validated=True, arm_translation_check=receipt)
    store._write_profiles(profiles)
    return receipt


def verify(docker, root, key):
    store = ImageCatalog(root, docker)
    with store.image_operation():
        return verify_locked(store, key)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', required=True)
    parser.add_argument('--state', type=Path, default=ROOT / 'state/linux-runtime')
    args = parser.parse_args()
    try:
        print(json.dumps(verify(Docker(), args.state, args.profile), indent=2))
    except BlockingIOError:
        raise SystemExit('主机正在执行其他镜像任务')
    except (OSError, ValueError, RuntimeError, Fault, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc))
