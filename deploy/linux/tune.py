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
import stat
import subprocess
import sys
import time

DEFAULT_STATE = Path('/var/lib/kiloray/tune-state.json')
DEFAULT_SWAPFILE = Path('/var/lib/kiloray/swapfile')
KSM_DIR = Path('/sys/kernel/mm/ksm')
SYS_BLOCK = Path('/sys/block')
PROC_MEMINFO = Path('/proc/meminfo')
PROC_SWAPS = Path('/proc/swaps')
DEV_DRI = Path('/dev/dri')
DEV_ROOT = Path('/dev')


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
                   proc_swaps=PROC_SWAPS, dev_dri=DEV_DRI, dev_root=DEV_ROOT, state_file=DEFAULT_STATE):
    mem = parse_meminfo_kib(_read_text(proc_meminfo, ''))
    mem_total_mib = round(mem['MemTotal'] / 1024, 1) if 'MemTotal' in mem else None
    mem_avail_mib = round(mem['MemAvailable'] / 1024, 1) if 'MemAvailable' in mem else None

    swaps_text = _read_text(proc_swaps, '')
    swap_entries = []
    for line in swaps_text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 5:
            swap_entries.append({
                'path': parts[0],
                'type': parts[1],
                'size_mib': round(int(parts[2]) / 1024, 1) if parts[2].isdigit() else None,
                'used_mib': round(int(parts[3]) / 1024, 1) if parts[3].isdigit() else None,
                'priority': int(parts[4]) if parts[4].lstrip('-').isdigit() else None,
            })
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
        'overcommit_memory': _read_int('/proc/sys/vm/overcommit_memory'),
        'swaps': swap_entries,
        'zram': zram_devices,
        'ksm': {
            'supported': ksm_supported,
            'enabled': ksm_run == 1,
            'pages_shared': pages_shared,
            'pages_sharing': pages_sharing,
            'saved_mib': ksm_saved_mib,
        },
        'hardware_render_nodes': render_nodes,
        'rk3588_devices': {
            'mali': (dev_root / 'mali0').exists(),
            'mpp': (dev_root / 'mpp_service').exists(),
            'rga': (dev_root / 'rga').exists(),
        },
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


def _create_swapfile(path, size_gb, dry_run=False):
    size_bytes = int(size_gb) * 1024 * 1024 * 1024
    path = Path(path)
    if os.path.lexists(path):
        raise FileExistsError(f'Refusing to overwrite existing path {path}; remove it manually or choose another --swapfile-path')
    if dry_run:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(str(path), flags, 0o600)
    os.close(fd)
    try:
        try:
            subprocess.run(['fallocate', '-l', str(size_bytes), str(path)], check=True, capture_output=True)
        except (FileNotFoundError, subprocess.CalledProcessError):
            subprocess.run(['dd', 'if=/dev/zero', f'of={path}', 'bs=1M', f'count={int(size_gb) * 1024}'],
                           check=True, capture_output=True)
        os.chmod(path, 0o600)
        subprocess.run(['mkswap', str(path)], check=True, capture_output=True)
        subprocess.run(['swapon', '-p', '10', str(path)], check=True, capture_output=True)
        st = os.lstat(path)
        return {'dev': st.st_dev, 'ino': st.st_ino}
    except BaseException:
        try:
            path.unlink()
        except OSError:
            pass
        raise


def _swapfile_matches_inode(path, saved_inode):
    """Return True only if path is a regular non-symlink file matching the recorded (dev, ino)."""
    if not isinstance(saved_inode, dict) or 'dev' not in saved_inode or 'ino' not in saved_inode:
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_dev == saved_inode['dev'] and st.st_ino == saved_inode['ino']


def _persist_tune_state(state_file, prior, new_swapfile=None):
    """Persist or merge managed tuning state without overwriting original pre-KILORAY values."""
    state_file.parent.mkdir(parents=True, exist_ok=True)
    if not state_file.exists():
        data = dict(prior)
        if new_swapfile is not None:
            data['swapfiles'] = [new_swapfile]
        tmp = state_file.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
        tmp.replace(state_file)
        return
    try:
        existing = json.loads(state_file.read_text(encoding='utf-8'))
    except Exception:
        existing = {}
    changed = False
    if prior.get('zram_device') and not existing.get('zram_device'):
        existing['zram_device'] = prior['zram_device']
        changed = True
    if new_swapfile is not None:
        sf_list = list(existing.get('swapfiles') or [])
        if existing.get('swapfile_path') and not any(item.get('path') == existing['swapfile_path'] for item in sf_list):
            sf_list.append({'path': existing['swapfile_path'], 'inode': existing.get('swapfile_inode')})
        if not any(item.get('path') == new_swapfile['path'] for item in sf_list):
            sf_list.append(new_swapfile)
        existing['swapfiles'] = sf_list
        if not existing.get('swapfile_path'):
            existing['swapfile_path'] = new_swapfile['path']
            if new_swapfile.get('inode') is not None:
                existing['swapfile_inode'] = new_swapfile['inode']
        changed = True
    for key in ('overcommit_memory', 'ksm_pages_to_scan', 'ksm_sleep_millisecs'):
        if key in prior and key not in existing:
            existing[key] = prior[key]
            changed = True
    if changed:
        tmp = state_file.with_suffix('.tmp')
        tmp.write_text(json.dumps(existing, indent=2) + '\n', encoding='utf-8')
        tmp.replace(state_file)


def apply_tuning(*, zram_percent=50, enable_ksm=True, ksm_pages_to_scan=500, ksm_sleep_ms=40,
                 swapfile_gb=0, swapfile_path=DEFAULT_SWAPFILE, overcommit=False,
                 dry_run=False, state_file=DEFAULT_STATE):
    if not dry_run and os.geteuid() != 0:
        raise PermissionError('Applying host tuning requires root (sudo kiloray tune apply)')
    if swapfile_gb < 0 or swapfile_gb > 128:
        raise ValueError('swapfile_gb must be 0..128')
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
    mutated = False
    new_swapfile = None

    try:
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
                mutated = True
            prior['zram_device'] = zram_dev
        else:
            actions.append(f'{zram_dev} already active as swap; keeping existing configuration')

        if swapfile_gb > 0:
            sf = Path(swapfile_path)
            sf_str = str(sf)
            if sf_str not in _active_swaps():
                actions.append(f'configure secondary swapfile {sf_str} ({int(swapfile_gb)} GiB, prio=10)')
                inode_meta = _create_swapfile(sf, swapfile_gb, dry_run=dry_run)
                prior['swapfile_path'] = sf_str
                if inode_meta is not None:
                    prior['swapfile_inode'] = inode_meta
                new_swapfile = {'path': sf_str, 'inode': inode_meta}
                if not dry_run:
                    mutated = True
            else:
                actions.append(f'{sf_str} already active as swap; keeping existing configuration')

        target_swappiness = 60 if (swapfile_gb and swapfile_gb > 0) else 100
        actions.append(f'set vm.swappiness={target_swappiness}, vm.page-cluster=0')
        _write_text('/proc/sys/vm/swappiness', str(target_swappiness), dry_run=dry_run)
        _write_text('/proc/sys/vm/page-cluster', '0', dry_run=dry_run)
        if not dry_run:
            mutated = True

        if overcommit:
            prior['overcommit_memory'] = _read_int('/proc/sys/vm/overcommit_memory')
            actions.append('set vm.overcommit_memory=1')
            _write_text('/proc/sys/vm/overcommit_memory', '1', dry_run=dry_run)

        if enable_ksm and KSM_DIR.is_dir():
            prior['ksm_pages_to_scan'] = _read_int(KSM_DIR / 'pages_to_scan')
            prior['ksm_sleep_millisecs'] = _read_int(KSM_DIR / 'sleep_millisecs')
            actions.append(f'enable KSM (pages_to_scan={int(ksm_pages_to_scan)}, sleep_millisecs={int(ksm_sleep_ms)}, run=1)')
            _write_text(KSM_DIR / 'pages_to_scan', str(int(ksm_pages_to_scan)), dry_run=dry_run)
            _write_text(KSM_DIR / 'sleep_millisecs', str(int(ksm_sleep_ms)), dry_run=dry_run)
            _write_text(KSM_DIR / 'run', '1', dry_run=dry_run)
        elif enable_ksm:
            actions.append('KSM not supported by current kernel; skipped')
    finally:
        # Always persist any host mutations already performed (e.g. ZRAM enabled before
        # a later swapfile conflict) so `kiloray tune reset` can cleanly roll them back.
        if not dry_run and mutated:
            _persist_tune_state(state_file, prior, new_swapfile=new_swapfile)

    return {'applied': not dry_run, 'dry_run': dry_run, 'actions': actions,
            'target_zram_mib': round(target_bytes / (1024 * 1024), 1),
            'target_swapfile_gib': int(swapfile_gb)}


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
        if saved.get('ksm_pages_to_scan') is not None:
            actions.append(f"restore KSM pages_to_scan={saved['ksm_pages_to_scan']}")
            _write_text(KSM_DIR / 'pages_to_scan', str(saved['ksm_pages_to_scan']), dry_run=dry_run)
        if saved.get('ksm_sleep_millisecs') is not None:
            actions.append(f"restore KSM sleep_millisecs={saved['ksm_sleep_millisecs']}")
            _write_text(KSM_DIR / 'sleep_millisecs', str(saved['ksm_sleep_millisecs']), dry_run=dry_run)
    zram_dev = saved.get('zram_device')
    if zram_dev and zram_dev in _active_swaps():
        actions.append(f'swapoff and reset {zram_dev}')
        if not dry_run:
            subprocess.run(['swapoff', zram_dev], check=True, capture_output=True)
            name = Path(zram_dev).name
            _write_text(SYS_BLOCK / name / 'reset', '1')
    elif zram_dev:
        actions.append(f'{zram_dev} is no longer active swap; leaving device untouched')
    managed_swapfiles = []
    if isinstance(saved.get('swapfiles'), list):
        managed_swapfiles.extend(saved['swapfiles'])
    if saved.get('swapfile_path') and not any(item.get('path') == saved['swapfile_path'] for item in managed_swapfiles):
        managed_swapfiles.append({'path': saved['swapfile_path'], 'inode': saved.get('swapfile_inode')})
    for entry in managed_swapfiles:
        sf_path = entry.get('path') if isinstance(entry, dict) else None
        sf_inode = entry.get('inode') if isinstance(entry, dict) else None
        if not sf_path:
            continue
        if not os.path.lexists(sf_path):
            actions.append(f'managed swapfile {sf_path} already absent; skipped')
        elif not _swapfile_matches_inode(sf_path, sf_inode):
            actions.append(f'refusing to remove {sf_path}: file was replaced or is not KILORAY-owned')
        elif sf_path in _active_swaps():
            actions.append(f'swapoff and remove {sf_path}')
            if not dry_run:
                subprocess.run(['swapoff', sf_path], check=True, capture_output=True)
                Path(sf_path).unlink(missing_ok=True)
        else:
            actions.append(f'remove inactive managed swapfile {sf_path}')
            if not dry_run:
                Path(sf_path).unlink(missing_ok=True)
    if saved.get('swappiness') is not None:
        actions.append(f"restore vm.swappiness={saved['swappiness']}")
        _write_text('/proc/sys/vm/swappiness', str(saved['swappiness']), dry_run=dry_run)
    if saved.get('page_cluster') is not None:
        actions.append(f"restore vm.page-cluster={saved['page_cluster']}")
        _write_text('/proc/sys/vm/page-cluster', str(saved['page_cluster']), dry_run=dry_run)
    if saved.get('overcommit_memory') is not None:
        actions.append(f"restore vm.overcommit_memory={saved['overcommit_memory']}")
        _write_text('/proc/sys/vm/overcommit_memory', str(saved['overcommit_memory']), dry_run=dry_run)
    if not dry_run and state_file.exists():
        state_file.unlink()
    return {'reset': not dry_run, 'dry_run': dry_run, 'actions': actions}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('status', help='Show ZRAM, KSM, swapfile, sysctl, and hardware render node status')
    p_apply = sub.add_parser('apply', help='Enable ZRAM (zstd), optional secondary swapfile, and KSM for higher Android density')
    p_apply.add_argument('--zram-percent', type=int, default=50, help='ZRAM size as %% of host RAM (default: 50)')
    p_apply.add_argument('--swapfile-gb', type=int, default=0, help='Optional secondary disk swapfile size in GiB at prio=10 (default: 0)')
    p_apply.add_argument('--swapfile-path', default=str(DEFAULT_SWAPFILE), help='Path for secondary swapfile')
    p_apply.add_argument('--overcommit', action='store_true', help='Set vm.overcommit_memory=1 for high-density container workloads')
    p_apply.add_argument('--ksm-pages-to-scan', type=int, default=500, help='KSM pages_to_scan (default: 500)')
    p_apply.add_argument('--ksm-sleep-ms', type=int, default=40, help='KSM sleep_millisecs (default: 40)')
    p_apply.add_argument('--no-ksm', action='store_true', help='Skip enabling KSM')
    p_apply.add_argument('--dry-run', action='store_true', help='Print planned actions without modifying host')
    p_reset = sub.add_parser('reset', help='Revert KILORAY ZRAM/swapfile/KSM tuning back to saved defaults')
    p_reset.add_argument('--dry-run', action='store_true', help='Print planned revert actions without modifying host')
    args = parser.parse_args()

    try:
        if args.cmd == 'status':
            out = collect_status()
        elif args.cmd == 'apply':
            out = apply_tuning(
                zram_percent=args.zram_percent,
                enable_ksm=not args.no_ksm,
                ksm_pages_to_scan=args.ksm_pages_to_scan,
                ksm_sleep_ms=args.ksm_sleep_ms,
                swapfile_gb=args.swapfile_gb,
                swapfile_path=args.swapfile_path,
                overcommit=args.overcommit,
                dry_run=args.dry_run,
            )
        else:
            out = reset_tuning(dry_run=args.dry_run)
    except Exception as exc:
        print(json.dumps({'error': str(exc)}, indent=2, ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
