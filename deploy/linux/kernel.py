"""Prepare Android devices each boot. Use only modules supplied by this kernel."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys

NAMES = ('binder', 'hwbinder', 'vndbinder')
DEV = Path('/dev')


def load(module, *args):
    return subprocess.run(['modprobe', module, *args], stderr=subprocess.DEVNULL).returncode == 0


def prepare():
    compat = Path('/opt/kiloray/el9-v1').is_dir()
    el9 = Path(__file__).resolve().parent / 'el9'
    if compat:
        subprocess.run(['/bin/bash', str(el9 / 'setup.sh'), 'boot'], check=True)
    if not all((DEV / n).is_char_device() for n in NAMES):
        load('binder_linux', 'devices=' + ','.join(NAMES))
        # On binderfs-only kernels a fresh mount may contain just binder-control.
        if not all((DEV / n).is_char_device() for n in NAMES):
            fs = DEV / 'binderfs'
            if fs.is_symlink():
                raise RuntimeError('拒绝使用符号链接作为 binderfs 挂载点')
            if not os.path.ismount(fs):
                if fs.exists() and any(fs.iterdir()):
                    raise RuntimeError('/dev/binderfs 已被占用')
                fs.mkdir(exist_ok=True)
                subprocess.run(['mount', '-t', 'binder', 'binder', str(fs)], check=True)
            for name in NAMES:
                device = DEV / name
                if device.is_char_device():
                    continue
                target = fs / name
                if not target.is_char_device():
                    # Linux uapi/linux/android/binderfs.h, BINDER_CTL_ADD on arm64 and x86_64
                    # _IOWR('b', 1, struct binderfs_device), char[256] + two u32 fields.
                    with (fs / 'binder-control').open('rb+', buffering=0) as handle:
                        fcntl.ioctl(handle, 0xC1086201, bytearray(name.encode().ljust(264, b'\0')))
                if not target.is_char_device():
                    raise RuntimeError('Binder 字符设备创建失败')
                if not device.is_char_device():
                    device.symlink_to(target)  # Never replace an existing device or link.
    if not all((DEV / n).is_char_device() for n in NAMES):
        raise RuntimeError('Android Binder 设备不可用')
    if not (DEV / 'ashmem').is_char_device():
        load('ashmem_linux')
    if not (DEV / 'ashmem').is_char_device():
        print('未检测到 ashmem，使用 memfd。部分 Android 镜像仍需兼容 ashmem 的内核。')
    if compat:
        subprocess.run([sys.executable, '-IB', str(el9 / 'verify-mapping.py')], check=True)
        if not (DEV / 'ashmem').is_char_device():
            raise RuntimeError('EL9 ashmem 驱动不可用')
    for module in ('iptable_raw', 'ip6table_raw'):
        if not load(module):
            print('未加载 ' + module + '，请检查内核是否已内置此功能。')


if __name__ == '__main__':
    if sys.platform != 'linux' or os.geteuid() != 0:
        sys.exit('需要在目标 Linux 主机上以 root 运行')
    try:
        prepare()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f'Binder 准备失败，请安装当前内核的 Android Binder 支持或更换内核。{exc}')
