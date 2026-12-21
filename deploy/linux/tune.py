#!/usr/bin/env python3
"""Host memory density tuning (ZRAM zstd + KSM + hardware encoder probe) for Linux.

Designed to be idempotent, observable, and fully reversible:
    sudo kiloray tune status
    sudo kiloray tune apply [--zram-percent 50] [--no-ksm] [--dry-run]
    sudo kiloray tune reset [--dry-run]
"""
import argparse
import errno
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import time

DEFAULT_STATE = Path('/var/lib/kiloray/tune-state.json')
KSM_DIR = Path('/sys/kernel/mm/ksm')
SYS_BLOCK = Path('/sys/block')
PROC_MEMINFO = Path('/proc/meminfo')
PROC_SWAPS = Path('/proc/swaps')
DEV_DRI = Path('/dev/dri')


def _read_text(path, default=None):
    try:
        return Path(path).read_text(encoding='utf-8').strip()
    except OSError:
        return default


def _write_text(path, value, dry_run=False):
    if dry_run:
        return
    Path(path).write_text(str(value), encoding='utf-8')


def _read_int(path):
    raw = _read_text(path)
    if raw is None:
        return None
    try:
        return int(raw.split()[0])
    except (ValueError, IndexError):
        return None


def parse_meminfo_kib(text):
    out = {}
    for line in (text or '').splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(':'):
            try:
                out[parts[0][:-1]] = int(parts[1])
            except ValueError:
                pass
    return out


def parse_zram_mm_stat(text):
    """Parse /sys/block/zramN/mm_stat: orig_data_size compr_data_size mem_used_total ..."""
    parts = (text or '').split()
    if len(parts) < 3:
        return None
    try:
        orig, compr, used = int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        return None
    ratio = round(orig / compr, 2) if compr > 0 else None
    return {
        'orig_mib': round(orig / (1024 * 1024), 1),
        'compr_mib': round(compr / (1024 * 1024), 1),
        'mem_used_mib': round(used / (1024 * 1024), 1),
        'ratio': ratio,
    }


def collect_status(sys_block=SYS_BLOCK, ksm_dir=KSM_DIR, proc_meminfo=PROC_MEMINFO,
                   proc_swaps=PROC_SWAPS, dev_dri=DEV_DRI, state_file=DEFAULT_STATE):
    mem = parse_meminfo_kib(_read_text(proc_meminfo, ''))
    mem_total_mib = round(mem['MemTotal'] / 1024, 1) if 'MemTotal' in mem else None
    mem_avail_mib = round(mem['MemAvailable'] / 1024, 1) if 'MemAvailable' in mem else None

    swaps_text = _read_text(proc_swaps, '')
    active_swaps = {line.split()[0] for line in swaps_text.splitlines()[1:] if line.strip()}

    zram_devices = []
    if sys_block.exists():
        for entry in sorted(sys_block.glob('zram*')):
            disksize = _read_int(entry / 'disksize') or 0
            if disksize <= 0 and f'/dev/{entry.name}' not in active_swaps:
                continue
            item = {
                'device': f'/dev/{entry.name}',
                'active_swap': f'/dev/{entry.name}' in active_swaps,
                'disksize_mib': round(disksize / (1024 * 1024), 1),
                'algorithm': _read_text(entry / 'comp_algorithm'),
            }
            stats = parse_zram_mm_stat(_read_text(entry / 'mm_stat', ''))
            if stats:
                item.update(stats)
            zram_devices.append(item)

    page_size = resource.getpagesize()
    ksm_supported = ksm_dir.is_dir()
    ksm_run = _read_int(ksm_dir / 'run') if ksm_supported else None
    pages_sharing = _read_int(ksm_dir / 'pages_sharing') if ksm_supported else None
    pages_shared = _read_int(ksm_dir / 'pages_shared') if ksm_supported else None
    ksm_saved_mib = round((pages_sharing or 0) * page_size / (1024 * 1024), 1) if ksm_supported else None

    render_nodes = sorted(str(p) for p in dev_dri.glob('renderD*')) if dev_dri.exists() else []
    saved = None
    if state_file.exists():
        try:
            saved = json.loads(state_file.read_text(encoding='utf-8'))
        except Exception:
            saved = None

    return {
        'mem_total_mib': mem_total_mib,
        'mem_available_mib': mem_avail_mib,
        'swappiness': _read_int('/proc/sys/vm/swappiness'),
        'page_cluster': _read_int('/proc/sys/vm/page-cluster'),
        'zram': zram_devices,
        'ksm': {
            'supported': ksm_supported,
            'enabled': ksm_run == 1,
            'pages_shared': pages_shared,
            'pages_sharing': pages_sharing,
            'saved_mib': ksm_saved_mib,
        },
        'hardware_render_nodes': render_nodes,
        'managed_state': saved,
    }


def plan_zram_bytes(mem_total_kib, percent):
    if not 10 <= percent <= 100:
        raise ValueError('zram_percent must be 10..100')
    size = int(mem_total_kib * 1024 * (percent / 100.0))
    # Align to 4 MiB boundary
    return max(256 * 1024 * 1024, (size // (4 * 1024 * 1024)) * (4 * 1024 * 1024))


def choose_algorithm(available_text):
    tokens = [tok.strip('[]') for tok in (available_text or '').split()]
    for preferred in ('zstd', 'lz4', 'lzo-rle', 'lzo'):
        if preferred in tokens:
            return preferred
    return tokens[0] if tokens else 'zstd'


def _active_swaps():
    return {line.split()[0] for line in _read_text(PROC_SWAPS, '').splitlines()[1:] if line.strip()}


def _initialize_zram(zram_sys, algo, target_bytes, newly_loaded, dry_run):
    # A zero-sized device is already uninitialized. Resetting it races
    # udev's first open, and resetting a populated device would destroy data.
    if dry_run and newly_loaded:
        return
    attempts = 8 if newly_loaded else 1
    for attempt in range(attempts):
        if _read_int(zram_sys / 'disksize') != 0:
            raise RuntimeError('Cannot confirm /dev/zram0 is empty; refusing to reconfigure it')
        if dry_run:
            return
        try:
            _write_text(zram_sys / 'comp_algorithm', algo)
            _write_text(zram_sys / 'disksize', str(target_bytes))
            return
        except OSError as exc:
            if exc.errno != errno.EBUSY or attempt + 1 == attempts:
                raise
            time.sleep(0.1)


def apply_tuning(*, zram_percent=50, enable_ksm=True, dry_run=False, state_file=DEFAULT_STATE):
    if not dry_run and os.geteuid() != 0:
        raise PermissionError('Applying host tuning requires root (sudo kiloray tune apply)')
    mem = parse_meminfo_kib(_read_text(PROC_MEMINFO, ''))
    if 'MemTotal' not in mem:
        raise RuntimeError('Unable to read /proc/meminfo')
    target_bytes = plan_zram_bytes(mem['MemTotal'], zram_percent)

    actions = []
    prior = {
        'swappiness': _read_int('/proc/sys/vm/swappiness'),
        'page_cluster': _read_int('/proc/sys/vm/page-cluster'),
        'ksm_run': _read_int(KSM_DIR / 'run') if KSM_DIR.is_dir() else None,
        'zram_device': None,
    }

    zram_sys = SYS_BLOCK / 'zram0'
    zram_dev = '/dev/zram0'
    newly_loaded = not zram_sys.exists()
    if newly_loaded and not dry_run:
        subprocess.run(['modprobe', 'zram'], check=True, capture_output=True)
        try:
            subprocess.run(['udevadm', 'settle', '--timeout=3'], timeout=4,
                           check=False, capture_output=True)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass  # Minimal hosts may lack udev. Still verify disksize before any write.
    if zram_dev not in _active_swaps():
        algo = choose_algorithm(_read_text(zram_sys / 'comp_algorithm', 'zstd lz4'))
        actions.append(f'configure {zram_dev} ({round(target_bytes / (1024 * 1024))} MiB, {algo}, prio=100)')
        _initialize_zram(zram_sys, algo, target_bytes, newly_loaded, dry_run)
        if not dry_run:
            subprocess.run(['mkswap', zram_dev], check=True, capture_output=True)
            subprocess.run(['swapon', '-p', '100', zram_dev], check=True, capture_output=True)
        prior['zram_device'] = zram_dev
    else:
        actions.append(f'{zram_dev} already active as swap; keeping existing configuration')

    actions.append('set vm.swappiness=100, vm.page-cluster=0')
    _write_text('/proc/sys/vm/swappiness', '100', dry_run=dry_run)
    _write_text('/proc/sys/vm/page-cluster', '0', dry_run=dry_run)

    if enable_ksm and KSM_DIR.is_dir():
        actions.append('enable KSM (pages_to_scan=200, sleep_millisecs=20, run=1)')
        _write_text(KSM_DIR / 'pages_to_scan', '200', dry_run=dry_run)
        _write_text(KSM_DIR / 'sleep_millisecs', '20', dry_run=dry_run)
        _write_text(KSM_DIR / 'run', '1', dry_run=dry_run)
    elif enable_ksm:
        actions.append('KSM not supported by current kernel; skipped')

    if not dry_run:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        if not state_file.exists():
            state_file.write_text(json.dumps(prior, indent=2) + '\n', encoding='utf-8')

    return {'applied': not dry_run, 'dry_run': dry_run, 'actions': actions,
            'target_zram_mib': round(target_bytes / (1024 * 1024), 1)}


def reset_tuning(*, dry_run=False, state_file=DEFAULT_STATE):
    if not dry_run and os.geteuid() != 0:
        raise PermissionError('Resetting host tuning requires root (sudo kiloray tune reset)')
    saved = json.loads(state_file.read_text(encoding='utf-8')) if state_file.exists() else {}
    actions = []
    if KSM_DIR.is_dir():
        target_ksm = saved.get('ksm_run')
        target_ksm = 0 if target_ksm is None else int(target_ksm)
        actions.append(f'restore KSM run={target_ksm}')
        _write_text(KSM_DIR / 'run', str(target_ksm), dry_run=dry_run)
    zram_dev = saved.get('zram_device')
    if zram_dev and zram_dev in _active_swaps():
        actions.append(f'swapoff and reset {zram_dev}')
        if not dry_run:
            subprocess.run(['swapoff', zram_dev], check=True, capture_output=True)
            name = Path(zram_dev).name
            _write_text(SYS_BLOCK / name / 'reset', '1')
    elif zram_dev:
        actions.append(f'{zram_dev} is no longer active swap; leaving device untouched')
    if saved.get('swappiness') is not None:
        actions.append(f"restore vm.swappiness={saved['swappiness']}")
        _write_text('/proc/sys/vm/swappiness', str(saved['swappiness']), dry_run=dry_run)
    if saved.get('page_cluster') is not None:
        actions.append(f"restore vm.page-cluster={saved['page_cluster']}")
        _write_text('/proc/sys/vm/page-cluster', str(saved['page_cluster']), dry_run=dry_run)
    if not dry_run and state_file.exists():
        state_file.unlink()
    return {'reset': not dry_run, 'dry_run': dry_run, 'actions': actions}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('status', help='Show ZRAM, KSM, sysctl, and hardware render node status')
    p_apply = sub.add_parser('apply', help='Enable ZRAM (zstd) and KSM for higher Android density')
    p_apply.add_argument('--zram-percent', type=int, default=50, help='ZRAM size as % of host RAM (default: 50)')
    p_apply.add_argument('--no-ksm', action='store_true', help='Skip enabling KSM')
    p_apply.add_argument('--dry-run', action='store_true', help='Print planned actions without modifying host')
    p_reset = sub.add_parser('reset', help='Revert KILORAY ZRAM/KSM tuning back to saved defaults')
    p_reset.add_argument('--dry-run', action='store_true', help='Print planned revert actions without modifying host')
    args = parser.parse_args()

    try:
        if args.cmd == 'status':
            out = collect_status()
        elif args.cmd == 'apply':
            out = apply_tuning(zram_percent=args.zram_percent, enable_ksm=not args.no_ksm, dry_run=args.dry_run)
        else:
            out = reset_tuning(dry_run=args.dry_run)
    except Exception as exc:
        print(json.dumps({'error': str(exc)}, indent=2, ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
