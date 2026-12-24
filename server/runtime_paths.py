"""Paths shared by a self-contained Linux release and the macOS source checkout."""
from contextlib import ExitStack
from pathlib import Path
import json
import os
import platform
import re
import shutil
import stat
from project_layout import PROJECT


RESOURCES = PROJECT / 'resources'


def adb_binary():
    if platform.system() == 'Darwin':
        sdk = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT') or Path.home() / 'Library/Android/sdk'
        adb = Path(sdk) / 'platform-tools/adb'
        if adb.is_file():
            return adb
    return Path(shutil.which('adb') or '/usr/bin/adb')


def adi_catalog():
    return RESOURCES / 'adi'


def proxy_binary():
    return RESOURCES / 'proxy/mihomo'


def _stream_dir(stack, parent, name, *, create=None):
    """Walk one trusted path component, without following a link or fixing existing permissions."""
    created = False
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
            created = True
        except FileExistsError:
            pass
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    stack.callback(os.close, fd)
    if created:
        # The controller runs with UMask=0077. Grant only shell search access,
        # and only after opening the newly created directory underneath root.
        gid, mode = create
        os.fchown(fd, 0, gid)
        os.fchmod(fd, mode)
    info = os.fstat(fd)
    if info.st_uid or info.st_mode & 0o022 or (create and (info.st_gid, stat.S_IMODE(info.st_mode)) != create):
        raise PermissionError('Unsafe capture directory')
    # With an extended ACL the group bits are a mask, not necessarily the
    # shell group's actual permissions. Never expose this directory to extra users.
    if create and hasattr(os, 'listxattr') and any(x.startswith('system.posix_acl_') for x in os.listxattr(fd)):
        raise PermissionError('Unexpected capture directory ACL')
    return fd


def _capture_available(device):
    if not isinstance(device, str) or not re.fullmatch(r'/dev/dri/renderD(?:12[89]|1[3-8][0-9]|19[01])', device):
        return False
    node, encoder = Path(device), Path('/usr/bin/ffmpeg')
    return (node.resolve(strict=True) == node and stat.S_ISCHR(node.lstat().st_mode)
            and os.access(node, os.R_OK | os.W_OK) and encoder.resolve(strict=True) == encoder
            and encoder.is_file() and os.access(encoder, os.X_OK))


def android_stream_mount(identity):
    """Optional host-only VAAPI transport. No paths or settings come from the guest request."""
    if (platform.system() != 'Linux' or os.geteuid() != 0 or not isinstance(identity, str)
            or not re.fullmatch(r'KILO[A-F0-9]{20}', identity)):
        return []
    try:
        with ExitStack() as stack:
            etc = _stream_dir(stack, None, '/etc')
            config = _stream_dir(stack, etc, 'kiloray')
            fd = os.open('vaapi.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=config)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o022 or info.st_size > 1024:
                return []
            raw = os.read(fd, 1025)
            if len(raw) != info.st_size:
                return []
            def reject_constant(_):
                raise ValueError('Invalid JSON number')

            settings = json.loads(raw.decode('utf-8'), parse_constant=reject_constant)
            if (not isinstance(settings, dict) or settings.get('transport') not in ('local', 'auto')
                    or not _capture_available(settings.get('device'))):
                return []

            var = _stream_dir(stack, None, '/var')
            lib = _stream_dir(stack, var, 'lib')
            state = _stream_dir(stack, lib, 'kiloray')
            ipc = _stream_dir(stack, state, 'stream-ipc', create=(0, 0o700))
            guest = _stream_dir(stack, ipc, identity, create=(2000, 0o710))
            # A previous relay for the same guest may still be closing during
            # an explicit rebuild. Never expose files, links or nested mounts.
            for entry in os.listdir(guest):
                item = os.stat(entry, dir_fd=guest, follow_symlinks=False)
                if not stat.S_ISSOCK(item.st_mode) or item.st_uid or item.st_nlink != 1:
                    return []
            return ['--mount', f'type=bind,source=/var/lib/kiloray/stream-ipc/{identity},target=/dev/kiloray-stream,readonly']
    except (OSError, ValueError, RuntimeError):
        # Missing hardware, malformed config or an SELinux denial must leave
        # ordinary Android creation and the existing ADB transport available.
        return []


EL9_DIR = Path('/opt/kiloray/el9-v1')
EL9_KERNEL = '5.14.0-775.el9.x86_64'
X86_HAL = {
    'hal-x86_64/kiloray-sensors-service': 'bin/hw/kiloray-sensors-service',
    'hal-x86_64/kiloray-sensors.rc': 'etc/init/kiloray-sensors.rc',
    'hal-x86_64/kiloray-sensors.xml': 'etc/vintf/manifest/kiloray-sensors.xml',
    'hal-x86_64/kiloray-sensor-features.xml': 'etc/permissions/kiloray-sensor-features.xml',
    'radio-aidl-x86_64/kiloray-radio-aidl-service': 'bin/hw/kiloray-radio-aidl-service',
    'radio-aidl-x86_64/kiloray-radio-aidl.rc': 'etc/init/kiloray-radio-aidl.rc',
    'radio-aidl-x86_64/kiloray-radio-aidl.xml': 'etc/vintf/manifest/kiloray-radio-aidl.xml',
    'radio/kiloray-telephony-features.xml': 'etc/permissions/kiloray-telephony-features.xml',
    'camera-x86_64/kiloray-camera-service': 'bin/hw/kiloray-camera-service',
    'camera-x86_64/kiloray-camera.rc': 'etc/init/kiloray-camera.rc',
    'camera-x86_64/kiloray-camera.xml': 'etc/vintf/manifest/kiloray-camera.xml',
    'camera-x86_64/kiloray-camera-features.xml': 'etc/permissions/kiloray-camera-features.xml',
    'camera-x86_64/media_profiles_V1_0.xml': 'etc/media_profiles_V1_0.xml',
    'health-x86_64/kiloray-health-service': 'bin/hw/android.hardware.health-service.example',
    'wifi-x86_64/kiloray-supplicant-service': 'bin/hw/kiloray-supplicant-service',
    'wifi-x86_64/kiloray-supplicant.rc': 'etc/init/kiloray-supplicant.rc',
    'wifi-x86_64/kiloray-supplicant.xml': 'etc/vintf/manifest/kiloray-supplicant.xml',
    'realism-x86_64/proc-version': 'etc/proc-version',
    'realism-x86_64/proc-cpuinfo': 'etc/proc-cpuinfo',
}
ARM64_HAL = {
    'hal/kiloray-sensors-service': 'bin/hw/kiloray-sensors-service',
    'hal-x86_64/kiloray-sensors.rc': 'etc/init/kiloray-sensors.rc',
    'hal-x86_64/kiloray-sensors.xml': 'etc/vintf/manifest/kiloray-sensors.xml',
    'hal-x86_64/kiloray-sensor-features.xml': 'etc/permissions/kiloray-sensor-features.xml',
    'radio-aidl/kiloray-radio-aidl-service': 'bin/hw/kiloray-radio-aidl-service',
    'radio-aidl-x86_64/kiloray-radio-aidl.rc': 'etc/init/kiloray-radio-aidl.rc',
    'radio-aidl-x86_64/kiloray-radio-aidl.xml': 'etc/vintf/manifest/kiloray-radio-aidl.xml',
    'radio/kiloray-telephony-features.xml': 'etc/permissions/kiloray-telephony-features.xml',
    'camera-arm64/kiloray-camera-service': 'bin/hw/kiloray-camera-service',
    'camera-x86_64/kiloray-camera.rc': 'etc/init/kiloray-camera.rc',
    'camera-x86_64/kiloray-camera.xml': 'etc/vintf/manifest/kiloray-camera.xml',
    'camera-x86_64/kiloray-camera-features.xml': 'etc/permissions/kiloray-camera-features.xml',
    'camera-x86_64/media_profiles_V1_0.xml': 'etc/media_profiles_V1_0.xml',
    'health-arm64/kiloray-health-service': 'bin/hw/android.hardware.health-service.example',
    'wifi-arm64/kiloray-supplicant-service': 'bin/hw/kiloray-supplicant-service',
    'wifi-x86_64/kiloray-supplicant.rc': 'etc/init/kiloray-supplicant.rc',
    'wifi-x86_64/kiloray-supplicant.xml': 'etc/vintf/manifest/kiloray-supplicant.xml',
}


def _mount_vendor_files(files):
    args = []
    for source, target in files.items():
        path = RESOURCES / source
        if not path.is_file() or path.resolve() != path or path.stat().st_uid or path.stat().st_mode & 0o022:
            raise RuntimeError('Android HAL 文件缺失或权限异常 ' + source)
        if target.startswith('bin/hw/') and path.stat().st_mode & 0o111 != 0o111:
            raise RuntimeError('Android HAL 服务缺少执行权限 ' + source)
        args.extend(['--mount', f'type=bind,source={path},target=/vendor/{target},readonly'])
    return args


def android_mounts(image_id, profile=None):
    """Mount native HALs on EL9 x86_64 and standard Linux ARM64 hosts."""
    if not EL9_DIR.is_dir():
        if platform.system() == 'Linux' and platform.machine().lower() in ('aarch64', 'arm64'):
            return _mount_vendor_files(ARM64_HAL)
        return []
    if platform.release() != EL9_KERNEL:
        raise RuntimeError('当前内核未经 KILORAY EL9 验证')
    import digitalis
    lock = json.loads((RESOURCES / 'redroid-images.json').read_text())['16.0.0_64only-latest']
    stock = image_id in (digitalis.BASE_ID, lock['amd64'], lock['index'])
    is_digitalis = (
            image_id and profile and profile.get('image_id') == image_id
            and profile.get('arm_translation') == 'digitalis'
            and profile.get('overlay_sha256') == digitalis.OVERLAY_SHA256)
    is_custom_bridge = (
            image_id and profile and profile.get('image_id') == image_id
            and profile.get('arm_translation') in ('ndk', 'houdini')
            and str(profile.get('android')) == '16')
    if not stock and not is_digitalis and not is_custom_bridge:
        return []
    args = []
    for name, target in [('kiloray-init.rc', 'etc/init/hw/init.rc'),
                         ('kiloray-zygote.rc', 'etc/init/hw/init.zygote64.rc'),
                         ('libkiloray_filecon.so', 'lib64/libkiloray_filecon.so')]:
        path = EL9_DIR / name
        for item in (EL9_DIR.parent, EL9_DIR, path):
            if item.is_symlink() or item.stat().st_uid or item.stat().st_mode & 0o022:
                raise RuntimeError('EL9 兼容文件权限异常')
        if not path.is_file():
            raise RuntimeError('EL9 兼容文件缺失')
        args.extend(['--mount', f'type=bind,source={path},target=/system/{target},readonly'])
    files = dict(X86_HAL)
    if stock or is_digitalis:
        kind = 'stock' if stock else 'digitalis'
        files[f'radio-aidl-x86_64/{kind}-build.prop'] = 'build.prop'
    # Only this pinned 64-bit Android 16 stack with the Intel i915 driver was verified.
    if profile and profile.get('gpu') == 'host' and intel_legacy_gpu(profile.get('gpu_node')):
        files['graphics/gralloc.kiloray.so'] = 'lib64/hw/gralloc.kiloray.so'
    args.extend(_mount_vendor_files(files))
    return args


def intel_legacy_gpu(node):
    if not isinstance(node, str) or not re.fullmatch(r'/dev/dri/renderD[0-9]+',node):
        return False
    try:
        driver = Path('/sys/class/drm') / Path(node).name / 'device/driver'
        return driver.resolve(strict=True).name == 'i915'
    except (OSError,RuntimeError):
        return False
