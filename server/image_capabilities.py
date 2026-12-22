"""Automatic Android image capability probing and runtime adaptation."""
import os
import pathlib
import re

PROBE_SCRIPT = r"""
echo "ANDROID_VERSION=$(getprop ro.build.version.release)"
echo "API_LEVEL=$(getprop ro.build.version.sdk)"
echo "KERNEL_ARCH=$(uname -m)"
echo "ABI_LIST=$(getprop ro.product.cpu.abilist)"
echo "ABI_LIST_32=$(getprop ro.product.cpu.abilist32)"
echo "ABI_LIST_64=$(getprop ro.product.cpu.abilist64)"
bridge=$(getprop ro.dalvik.vm.native.bridge)
echo "NATIVE_BRIDGE=$bridge"
present=""
case "$bridge" in
    ''|0|*[!A-Za-z0-9_.-]*) ;;
    *)
        for lib in lib64 lib; do
            for root in /system /system_ext /product /vendor /apex/com.android.art; do
                if [ -f "$root/$lib/$bridge" ]; then
                    present="${present:+$present,}$lib"
                    break
                fi
            done
        done
        ;;
esac
echo "BRIDGE_PRESENT=$present"
echo "GLES_VERSION=$(getprop ro.opengles.version)"
echo "EGL_HARDWARE=$(getprop ro.hardware.egl)"
echo "GRALLOC_HARDWARE=$(getprop ro.hardware.gralloc)"
if [ -n "$(getprop ro.hardware.vulkan)" ] || [ -f /vendor/lib64/hw/vulkan.default.so ]; then
    echo "VULKAN_SUPPORTED=1"
else
    echo "VULKAN_SUPPORTED=0"
fi
if [ -c /dev/binder ] || [ -c /dev/binderfs/binder ]; then
    echo "BINDER_PRESENT=1"
else
    echo "BINDER_PRESENT=0"
fi
echo "MEMFD_BOOT=$(getprop ro.boot.use_memfd)"
pm_help=$(pm help 2>&1 || true)
case "$pm_help" in
    *"-S"*) echo "PM_STREAM_INSTALL=1" ;;
    *) echo "PM_STREAM_INSTALL=0" ;;
esac
case "$pm_help" in
    *"--dexopt-compiler-filter"*"'skip'"*) echo "PM_DEXOPT_SKIP=1" ;;
    *) echo "PM_DEXOPT_SKIP=0" ;;
esac
sw_codecs=$(dumpsys media.player 2>/dev/null | grep -cE 'c2\.android\.|OMX\.google\.' || true)
hw_codecs=$(dumpsys media.player 2>/dev/null | grep -E 'c2\.|OMX\.' | grep -cvE 'c2\.android\.|OMX\.google\.' || true)
rk_codecs=$(dumpsys media.player 2>/dev/null | grep -cE 'c2\.rk\.|OMX\.rk\.' || true)
rk_encoders=$(dumpsys media.player 2>/dev/null | grep -iE 'c2\.rk\.|OMX\.rk\.' | grep -ciE 'enc|encoder' || true)
hw_encoders=$(dumpsys media.player 2>/dev/null | grep -E 'c2\.|OMX\.' | grep -vE 'c2\.android\.|OMX\.google\.' | grep -ciE 'enc|encoder' || true)
gles_line=$(dumpsys SurfaceFlinger 2>/dev/null | grep -iE 'GLES:' | head -n 1 || true)
echo "SW_CODECS=${sw_codecs:-0}"
echo "HW_CODECS=${hw_codecs:-0}"
echo "RK_HW_CODECS=${rk_codecs:-0}"
echo "RK_HW_ENCODERS=${rk_encoders:-0}"
echo "HW_ENCODERS=${hw_encoders:-0}"
echo "GLES_RENDERER=$gles_line"
[ -c /dev/mali0 ] && echo "HW_MALI=1" || echo "HW_MALI=0"
[ -c /dev/mpp_service ] && echo "HW_MPP=1" || echo "HW_MPP=0"
[ -c /dev/rga ] && echo "HW_RGA=1" || echo "HW_RGA=0"
if [ -f /vendor/lib64/librga.so ] || [ -f /system/lib64/librga.so ] || [ -f /vendor/lib/librga.so ]; then
    echo "RK_RGA_LIB=1"
else
    echo "RK_RGA_LIB=0"
fi
"""


RK3588_DEVICE_PATHS = ('/dev/mali0', '/dev/mpp_service', '/dev/rga')


def detect_host_hw_accel(dev_root='/dev'):
    """Detect host-side hardware GPU/VPU/2D acceleration nodes (including RK3588 Mali/MPP/RGA)."""
    root = pathlib.Path(dev_root)
    mali = (root / 'mali0').exists()
    mpp = (root / 'mpp_service').exists()
    rga = (root / 'rga').exists()
    dma_heap = (root / 'dma_heap' / 'system').exists() or (root / 'dma_heap').is_dir()
    dri_dir = root / 'dri'
    dri_render_nodes = sorted(str(p) for p in dri_dir.glob('renderD*')) if dri_dir.is_dir() else []

    passthrough_devices = []
    for name in ('mali0', 'mpp_service', 'rga'):
        candidate = root / name
        if candidate.exists():
            passthrough_devices.append(str(candidate))
    if dma_heap and (root / 'dma_heap' / 'system').exists():
        passthrough_devices.append(str(root / 'dma_heap' / 'system'))

    if mali and mpp:
        hw_platform = 'rk3588'
    elif mpp or rga:
        hw_platform = 'rockchip'
    elif dri_render_nodes:
        hw_platform = 'dri'
    else:
        hw_platform = 'software'

    return {
        'platform': hw_platform,
        'mali': mali,
        'mpp': mpp,
        'rga': rga,
        'dma_heap': dma_heap,
        'dri_render_nodes': dri_render_nodes,
        'passthrough_devices': passthrough_devices,
    }


def _detect_bridge_mode(library):
    lib = (library or '').strip()
    if not lib or lib == '0':
        return 'none'
    low = lib.lower()
    if 'berberis' in low:
        return 'digitalis'
    if 'ndk_translation' in low:
        return 'ndk'
    if 'houdini' in low:
        return 'houdini'
    return 'custom'


def _format_gles_version(raw):
    text = (raw or '').strip()
    if not text:
        return 'unknown'
    try:
        val = int(text, 0)
        if val >= 0x10000:
            return f'{val >> 16}.{val & 0xFFFF}'
    except ValueError:
        pass
    return text


def host_supports_cgroup_v2_freeze():
    """Check whether the current Linux host exposes cgroup v2 freezer."""
    return pathlib.Path('/sys/fs/cgroup/cgroup.controllers').is_file()


def parse_capabilities(raw_output, *, host_cgroup_v2=None):
    """Parse key=value probe output into a structured capability manifest."""
    kv = {}
    for line in (raw_output or '').splitlines():
        if '=' not in line:
            continue
        key, value = line.split('=', 1)
        kv[key.strip()] = value.strip()

    abi_list = [a for a in kv.get('ABI_LIST', '').split(',') if a]
    abi32 = [a for a in kv.get('ABI_LIST_32', '').split(',') if a]
    abi64 = [a for a in kv.get('ABI_LIST_64', '').split(',') if a]
    if not abi32:
        abi32 = [a for a in abi_list if a in ('armeabi-v7a', 'armeabi', 'x86')]
    if not abi64:
        abi64 = [a for a in abi_list if a in ('arm64-v8a', 'x86_64', 'riscv64')]

    arch = kv.get('KERNEL_ARCH') or ('arm64' if 'arm64-v8a' in abi64 and 'x86_64' not in abi64 else 'x86_64')
    if arch in ('aarch64', 'arm64'):
        arch = 'arm64'
    elif arch in ('x86_64', 'amd64'):
        arch = 'x86_64'

    try:
        api_level = int(kv.get('API_LEVEL') or 0)
    except ValueError:
        api_level = 0

    bridge_lib = kv.get('NATIVE_BRIDGE', '')
    bridge_mode = _detect_bridge_mode(bridge_lib)
    bridge_present = [x for x in kv.get('BRIDGE_PRESENT', '').split(',') if x]
    bridge_verified = bridge_mode != 'none' and bool(bridge_present)

    egl = kv.get('EGL_HARDWARE', '') or 'unknown'
    gralloc = kv.get('GRALLOC_HARDWARE', '') or 'default'
    vulkan = kv.get('VULKAN_SUPPORTED') == '1'
    binder = kv.get('BINDER_PRESENT') == '1'
    memfd = kv.get('MEMFD_BOOT') in ('1', 'true', 'yes', '')

    try:
        sw_codecs = int(kv.get('SW_CODECS') or 0)
    except ValueError:
        sw_codecs = 0
    try:
        hw_codecs = int(kv.get('HW_CODECS') or 0)
    except ValueError:
        hw_codecs = 0
    try:
        rk_hw_codecs = int(kv.get('RK_HW_CODECS') or 0)
    except ValueError:
        rk_hw_codecs = 0
    try:
        rk_hw_encoders = int(kv.get('RK_HW_ENCODERS') or 0)
    except ValueError:
        rk_hw_encoders = 0
    try:
        hw_encoders = int(kv.get('HW_ENCODERS') or 0)
    except ValueError:
        hw_encoders = 0

    cgroup_v2 = host_supports_cgroup_v2_freeze() if host_cgroup_v2 is None else bool(host_cgroup_v2)
    stream_install = kv.get('PM_STREAM_INSTALL') == '1'
    dexopt_skip = kv.get('PM_DEXOPT_SKIP') == '1'
    snapshot_supported = api_level >= 28 and binder
    hw_mali = kv.get('HW_MALI') == '1'
    hw_mpp = kv.get('HW_MPP') == '1'
    hw_rga = kv.get('HW_RGA') == '1'
    rk_rga_lib = kv.get('RK_RGA_LIB') == '1'
    gles_renderer = kv.get('GLES_RENDERER', '')
    renderer_low = gles_renderer.lower()
    sw_renderer = any(tok in renderer_low for tok in ('swiftshader', 'llvmpipe', 'softpipe', 'subzero'))
    if renderer_low:
        mali_active = ('mali' in renderer_low) and not sw_renderer
    else:
        mali_active = 'mali' in egl.lower()
    rk3588_verified = hw_mali and hw_mpp and mali_active and rk_hw_encoders > 0

    caps = {
        'android_version': kv.get('ANDROID_VERSION') or 'unknown',
        'api_level': api_level,
        'architecture': arch,
        'abi_list': abi_list,
        'supports_32bit': bool(abi32),
        'supports_64bit': bool(abi64),
        'arm_translation': {
            'mode': 'native' if arch == 'arm64' else bridge_mode,
            'library': '' if arch == 'arm64' else bridge_lib,
            'verified': True if arch == 'arm64' else bridge_verified,
            'bitness': bridge_present,
        },
        'graphics': {
            'gles_version': _format_gles_version(kv.get('GLES_VERSION', '')),
            'gles_renderer': gles_renderer,
            'egl': egl,
            'gralloc': gralloc,
            'vulkan': vulkan,
            'mali': hw_mali,
            'mali_active': mali_active,
            'rga': hw_rga,
            'rga_userspace': rk_rga_lib,
        },
        'media': {
            'hw_codec_count': hw_codecs,
            'hw_encoder_count': hw_encoders,
            'rk_mpp_codec_count': rk_hw_codecs,
            'rk_mpp_encoder_count': rk_hw_encoders,
            'sw_codec_count': sw_codecs,
            'mpp': hw_mpp,
        },
        'kernel': {
            'binder': binder,
            'memfd': memfd,
            'cgroup_v2_freeze': cgroup_v2,
        },
        'features': {
            'stream_install': stream_install,
            'dexopt_skip': dexopt_skip,
            'snapshot_supported': snapshot_supported,
            'freeze_supported': cgroup_v2,
            'rk3588_accel': hw_mali and hw_mpp,
            'rk3588_verified': rk3588_verified,
        },
    }
    caps['recommended'] = recommend_runtime_config(caps)
    return caps


def recommend_runtime_config(caps):
    """Derive safe, image-agnostic runtime defaults from probed capabilities."""
    graphics = caps.get('graphics') or {}
    media = caps.get('media') or {}
    arch = caps.get('architecture', '')
    egl = graphics.get('egl', '').lower()
    renderer_low = (graphics.get('gles_renderer') or '').lower()
    sw_renderer = any(tok in renderer_low for tok in ('swiftshader', 'llvmpipe', 'softpipe', 'subzero'))
    mali_active = bool(graphics.get('mali_active')) and not sw_renderer
    if mali_active:
        gpu_mode = 'host'
    elif sw_renderer or 'swiftshader' in egl or 'angle' in egl or egl in ('', 'unknown'):
        gpu_mode = 'guest'
    else:
        gpu_mode = 'host'
    rk_mpp_encoders = int(media.get('rk_mpp_encoder_count') or 0)
    hw_encoders = int(media.get('hw_encoder_count') or 0)
    hw_codec = rk_mpp_encoders > 0 or hw_encoders > 0
    if hw_codec:
        stream_encoder = 'android_hw'
    elif arch == 'x86_64':
        stream_encoder = 'vaapi'
    else:
        stream_encoder = 'android_sw'
    return {
        'power_mode': 'balanced',
        'stream_transport': 'unix_socket',
        'stream_encoder': stream_encoder,
        'gpu_mode': gpu_mode,
        'hw_codec': hw_codec,
        'stream_install': bool((caps.get('features') or {}).get('stream_install')),
        'dexopt_skip': bool((caps.get('features') or {}).get('dexopt_skip')),
        'snapshot_supported': bool((caps.get('features') or {}).get('snapshot_supported')),
        'freeze_supported': bool((caps.get('features') or {}).get('freeze_supported')),
    }


def probe_container_capabilities(docker, cid, *, host_cgroup_v2=None, timeout=12):
    """Run the capability probe inside an already-running container."""
    output = docker.run(['exec', cid, '/system/bin/sh', '-c', PROBE_SCRIPT], timeout=timeout)
    return parse_capabilities(output, host_cgroup_v2=host_cgroup_v2)
