"""Install a matching base image. Never replace a user's image catalog on upgrade."""
import argparse
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT if (ROOT / 'KILORAY-RELEASE').is_file() else ROOT / 'server'))
from runtime_paths import android_mounts
from android_images import ANDROID_SDK, VERSIONS, architecture, ensure_stock, ensure_translation, preset
from engine import Docker, Fault, ImageCatalog

DOCKER = ['docker', '--host', 'unix:///var/run/docker.sock']
SUPPORTED_GPU_DRIVERS = {'i915', 'amdgpu', 'xe', 'panfrost', 'panthor', 'mali'}


def detect_host_gpu_node():
    """Return a compatible Intel/AMD/ARM DRI render node, skipping nouveau."""
    drm = Path('/sys/class/drm')
    if not drm.is_dir():
        return None
    for entry in sorted(drm.glob('renderD*')):
        if not re.fullmatch(r'renderD\d+', entry.name):
            continue
        driver_link = entry / 'device' / 'driver'
        try:
            driver = driver_link.resolve().name
        except OSError:
            continue
        if driver in SUPPORTED_GPU_DRIVERS:
            node = '/dev/dri/' + entry.name
            if Path(node).exists():
                return node
    return None


def _apply_detected_gpu(store, key):
    node = detect_host_gpu_node()
    if not node or not key:
        return
    profiles = store.profiles()
    profile = profiles.get(key)
    if not profile or profile.get('gpu') == 'host':
        return
    print(f'检测到宿主机 GPU ({node})，正在复验 host 硬件渲染开机…', flush=True)
    try:
        boot_check(
            profile['reference'],
            profile['architecture'],
            str(profile.get('android') or '16'),
            gpu_mode='host',
            gpu_node=node,
        )
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as error:
        print(f'宿主机硬件 GPU ({node}) 核验未通过（{error}），已保留 guest 软件渲染模式。', flush=True)
        return
    profiles[key]['gpu'] = 'host'
    profiles[key]['gpu_node'] = node
    store._write_profiles(profiles)
    print(f'已验证并启用宿主机硬件 GPU 加速 ({node})', flush=True)


def docker(*args, timeout=30):
    return subprocess.check_output([*DOCKER, *args], text=True, timeout=timeout).strip()


def boot_check(image, architecture, android='16', gpu_mode='guest', gpu_node=None):
    # Disposable /data, no published ports, never touch a pre-existing guest.
    name = 'kiloray-boot-test-' + secrets.token_hex(10)
    abi = {'amd64': 'x86_64', 'arm64': 'arm64-v8a'}[architecture]
    print(f'正在检查 Android {android} {abi} ({gpu_mode}) 开机与桌面服务…', flush=True)
    device_args = ['--device', f'{gpu_node}:{gpu_node}'] if (gpu_mode == 'host' and gpu_node) else []
    cid = docker('run', '--name', name, '--rm', '--detach', '--pull=never', '--platform', 'linux/' + architecture,
                 '--memory', '1536m' if architecture == 'amd64' else '1280m', '--privileged',
                 '--network', 'bridge', *device_args, *android_mounts(image), image, 'androidboot.use_memfd=1',
                 f'androidboot.redroid_gpu_mode={gpu_mode}',
                 'androidboot.redroid_width=480', 'androidboot.redroid_height=848', 'androidboot.redroid_fps=20')
    if not re.fullmatch('[0-9a-f]{64}', cid):
        raise RuntimeError('无法核对测试实例')
    try:
        start = time.monotonic()
        until = start + 240
        while time.monotonic() < until:
            time.sleep(2)
            try:
                if not Path('/dev/ashmem').exists() and time.monotonic() - start >= 12:
                    error = docker('exec', cid, '/system/bin/sh', '-c',
                                   'logcat -b all -t 1000 -d | grep -F "Unable to open ashmem device" | head -1',
                                   timeout=10)
                    if error:
                        raise RuntimeError('镜像需要 /dev/ashmem。可用 --with-ashmem 安装固定版本的 DKMS 兼容模块。')
                state = docker('exec', cid, '/system/bin/sh', '-c',
                               'if [ "$(getprop sys.boot_completed)" = 1 ] && pidof com.android.launcher3 >/dev/null; '
                               'then echo ready; abi=$(getprop ro.product.cpu.abilist); '
                               '[ -n "$abi" ] || abi=$(getprop ro.product.cpu.abi); '
                               'echo "${abi%%,*}"; getprop ro.build.version.sdk; fi',
                               timeout=10).split()
                if state and state[0] == 'ready':
                    if len(state) != 3 or state[1] != abi or state[2] not in ANDROID_SDK[android]:
                        raise RuntimeError(f'云机实际 CPU 架构或系统版本与 Android {android} {abi} 不符')
                    return abi
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                if not subprocess.run([*DOCKER, 'inspect', cid], capture_output=True).returncode == 0:
                    break
        raise RuntimeError(f'Android {android} 未完成开机，请检查主机内存、Binder 和 /dev/ashmem 兼容性')
    finally:
        subprocess.run([*DOCKER, 'stop', '--timeout', '5', cid], capture_output=True, timeout=20)


def prepare(root, no_pull=False, android=None, mode='auto'):
    store = ImageCatalog(root, Docker())
    with store.image_operation():
        # A regular service upgrade never selects a new Android version on an existing host.
        if android is None and mode != 'required' and store.profiles_file.exists() and store.profiles():
            print('保留既有镜像目录')
            return
        version = android or '16'
        target = architecture(store.docker)
        ref, translate = preset(version, target, mode)
        print('准备 ' + ref + ' · linux/' + target, flush=True)
        base = ensure_stock(store, target, ref, version, no_pull=no_pull, boot=boot_check)
        if translate:
            print('正在构建 Digitalis 镜像并核验 ARM64 测试应用…', flush=True)
            try:
                key = ensure_translation(store, base)
            except (Fault, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                if mode == 'required':
                    raise
                print(f'ARM64 转译未启用。{error}。已保留原生镜像。重试请用 sudo kiloray x86 setup', flush=True)
            else:
                _apply_detected_gpu(store, key)
                print(f'ARM64 应用转译已验证 · {key}', flush=True)
                return key
        _apply_detected_gpu(store, base)
        return base


if __name__ == '__main__':
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--no-pull', action='store_true')
    parser.add_argument('--android', choices=(*VERSIONS, '8.1'))
    parser.add_argument('--arm-translation', choices=('auto', 'off', 'required'), default='auto')
    args = parser.parse_args()
    try:
        prepare(ROOT / 'state/linux-runtime', args.no_pull, '8' if args.android == '8.1' else args.android,
                args.arm_translation)
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, Fault) as e:
        raise SystemExit(str(e))
