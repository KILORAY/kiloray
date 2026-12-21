"""Independent ARM64 Linux iOS container controller backed by tiann/iDroid (ikernel)."""
from concurrent.futures import ThreadPoolExecutor
import datetime
import hashlib
import json
import os
import pathlib
import random
import re
import shutil
import sqlite3
import subprocess
import threading
import uuid
from urllib.request import urlopen

from engine import Fault
from host_resources import container_resource_flags

IOS_IMAGE_DEFAULT = 'ghcr.io/tiann/idroid:latest'
IOS_FIRMWARE_VOLUME_DEFAULT = 'kiloray-ios-firmware'
_FFMPEG_H264_CACHE = None
IOS_DEVICES = (
    'iPhone14,7',  # iPhone 14
    'iPhone14,8',  # iPhone 14 Plus
    'iPhone15,2',  # iPhone 14 Pro
    'iPhone15,3',  # iPhone 14 Pro Max
    'iPhone15,4',  # iPhone 15
    'iPhone16,1',  # iPhone 15 Pro
    'iPhone16,2',  # iPhone 15 Pro Max
)
IOS_ID_RE = re.compile(r'^IOS[A-F0-9]{20}$')
IOS_PORT_MIN = 18400
IOS_PORT_MAX = 18999


class IosPlatform:
    """Manages isolated iOS containers (ikernel) on ARM64 Linux hosts."""

    def __init__(self, root, docker, boots=None, privileged=False):
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.docker = docker
        self.boots = boots
        self.privileged = privileged
        self.lock = threading.RLock()
        self._inventory_slots = threading.BoundedSemaphore(4)
        # Lazy workers, shared across all callers. Limit concurrent panel/log probes
        # even when several desktops refresh the same host simultaneously.
        self._probes = ThreadPoolExecutor(max_workers=4, thread_name_prefix='ios-phase')
        self.db = sqlite3.connect(str(self.root / 'ios.sqlite'), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
          PRAGMA journal_mode=WAL;
          CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS ios_instances(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, device TEXT NOT NULL,
            image TEXT NOT NULL, created TEXT NOT NULL,
            web_port INTEGER UNIQUE NOT NULL, spec TEXT NOT NULL, state TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS ios_snapshots(
            id TEXT PRIMARY KEY, source_id TEXT NOT NULL, name TEXT NOT NULL,
            device TEXT NOT NULL, created TEXT NOT NULL,
            size_bytes INTEGER NOT NULL, file_path TEXT NOT NULL);
        ''')
        self.snapshots_dir = self.root / 'ios-snapshots'
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self.db.execute('INSERT OR IGNORE INTO settings VALUES(?,?)', ('owner', str(uuid.uuid4())))
        self.db.execute("DELETE FROM ios_instances WHERE state='deleted'")
        self.db.commit()
        self.owner = self.db.execute("SELECT value FROM settings WHERE key='owner'").fetchone()[0]

    @staticmethod
    def _kernel_ok(version_text):
        match = re.match(r'^(\d+)\.(\d+)', str(version_text or '').strip())
        if not match:
            return None
        major, minor = int(match.group(1)), int(match.group(2))
        return (major, minor) >= (5, 13)

    @staticmethod
    def _cpu_has_lse():
        cpuinfo = pathlib.Path('/proc/cpuinfo')
        if not cpuinfo.exists():
            return None
        try:
            text = cpuinfo.read_text(errors='ignore').lower()
        except OSError:
            return None
        if 'features' not in text:
            return None
        return 'atomics' in text

    @staticmethod
    def _ffmpeg_h264_ready():
        global _FFMPEG_H264_CACHE
        if _FFMPEG_H264_CACHE is not None:
            return _FFMPEG_H264_CACHE
        ffmpeg_bin = shutil.which('ffmpeg')
        if not ffmpeg_bin:
            _FFMPEG_H264_CACHE = False
            return False
        try:
            out = subprocess.run([ffmpeg_bin, '-hide_banner', '-encoders'],
                                 capture_output=True, text=True, timeout=5)
            _FFMPEG_H264_CACHE = out.returncode == 0 and 'libx264' in out.stdout
        except (OSError, subprocess.SubprocessError):
            _FFMPEG_H264_CACHE = False
        return _FFMPEG_H264_CACHE

    def capabilities(self):
        try:
            info = self.docker.info()
            arch = str(info.get('Architecture', '')).lower()
            ostype = str(info.get('OSType', '')).lower()
            arm64_linux = ostype == 'linux' and arch in ('aarch64', 'arm64')
            kernel_version = str(info.get('KernelVersion') or '')
            if not kernel_version and hasattr(os, 'uname') and os.uname().sysname.lower() == 'linux':
                kernel_version = os.uname().release
            kernel_ok = self._kernel_ok(kernel_version) if kernel_version else None
            lse_ok = self._cpu_has_lse() if arm64_linux else None
            image_ready = False
            firmware_ready = False
            if arm64_linux:
                try:
                    self.docker.run(['image', 'inspect', IOS_IMAGE_DEFAULT], 10)
                    image_ready = True
                except Fault:
                    image_ready = False
                try:
                    self.docker.run(['volume', 'inspect', IOS_FIRMWARE_VOLUME_DEFAULT], 5)
                    firmware_ready = True
                except Fault:
                    firmware_ready = False
            ffmpeg_h264 = self._ffmpeg_h264_ready()
            supported = arm64_linux and (kernel_ok is not False) and (lse_ok is not False)
            reason = None
            if not arm64_linux:
                reason = 'iOS 容器需要 ARM64 Linux 宿主机（内核 >= 5.13，支持 LSE）'
            elif kernel_ok is False:
                reason = f'Linux 内核版本过低 ({kernel_version})，需要 >= 5.13'
            elif lse_ok is False:
                reason = '当前 ARM64 CPU 缺少 LSE (atomics) 指令支持'
            return {
                'supported': supported,
                'architecture': arch,
                'os_type': ostype,
                'kernel_version': kernel_version or None,
                'default_image': IOS_IMAGE_DEFAULT,
                'default_firmware_volume': IOS_FIRMWARE_VOLUME_DEFAULT,
                'image_ready': image_ready,
                'firmware_ready': firmware_ready,
                'ffmpeg_h264': ffmpeg_h264,
                'checks': {
                    'arm64_linux': arm64_linux,
                    'kernel_ok': kernel_ok,
                    'lse': lse_ok,
                    'image_ready': image_ready,
                    'firmware_ready': firmware_ready,
                    'ffmpeg_h264': ffmpeg_h264,
                },
                'devices': list(IOS_DEVICES),
                'reason': reason,
            }
        except (Fault, OSError) as exc:
            return {'supported': False, 'reason': str(exc), 'default_image': IOS_IMAGE_DEFAULT, 'image_ready': False}

    def _require_arm64(self):
        cap = self.capabilities()
        if not cap.get('supported'):
            raise Fault(cap.get('reason') or '当前宿主机不支持原生 ARM64 iOS 容器', 409)
        return cap

    def _host_cpus(self):
        try:
            info = self.docker.info()
            ncpu = info.get('NCPU') if isinstance(info, dict) else None
            return ncpu if isinstance(ncpu, int) and ncpu > 0 else None
        except Exception:
            return None

    def _row(self, identity):
        if not isinstance(identity, str) or not IOS_ID_RE.fullmatch(identity):
            raise Fault('Invalid iOS instance ID', 400)
        row = self.db.execute('SELECT * FROM ios_instances WHERE id=?', (identity,)).fetchone()
        if row is None or row['state'] == 'deleted':
            raise Fault('iOS instance not found', 404)
        return row

    def _owned(self, row):
        detail = self.docker.inspect('kiloray-ios-' + row['id'])
        labels = (detail.get('Config') or {}).get('Labels') or {}
        if labels.get('kiloray.ios.owner') != self.owner or labels.get('kiloray.ios.id') != row['id']:
            raise Fault('iOS container ownership does not match; operation refused', 409)
        return detail

    def _allocate_port(self):
        used = {r[0] for r in self.db.execute("SELECT web_port FROM ios_instances WHERE state!='deleted'")}
        for port in range(IOS_PORT_MIN, IOS_PORT_MAX + 1):
            if port not in used:
                return port
        raise Fault('No available iOS web panel ports', 503)

    def _probe_phase(self, row, state, detail=None):
        if state == 'deleted':
            return 'deleted', False
        if state != 'running':
            return 'stopped', False
        ws_port = row['web_port'] + 1000
        try:
            with urlopen(f'http://127.0.0.1:{ws_port}/', timeout=0.35) as resp:
                status = json.load(resp)
            if (status.get('id', row['id']) == row['id']
                    and status.get('ready', status.get('connected')) is True
                    and int(status.get('width') or 0) > 0 and int(status.get('height') or 0) > 0):
                return 'ready', True
        except Exception:
            pass
        if detail and detail.get('Id'):
            try:
                tail = self.docker.run(['logs', '--tail', '12', detail['Id']], 2).lower()
                if any(tok in tail for tok in ('fwprep', 'download', 'extract', 'cryptex', 'ipsw', 'firmware')):
                    return 'preparing_firmware', False
            except Exception:
                pass
        return 'booting', False

    def _describe(self, row, detail=None, probe=False):
        spec = json.loads(row['spec'])
        state = row['state']
        if detail:
            raw_state = 'running' if detail.get('State', {}).get('Running') else detail.get('State', {}).get('Status', state)
            state = 'stopped' if raw_state == 'exited' else raw_state
        if probe:
            phase, ready = self._probe_phase(row, state, detail)
        else:
            phase = 'booting' if state == 'running' else ('deleted' if state == 'deleted' else 'stopped')
            ready = False
        return {
            'id': row['id'],
            'db_id': row['id'],
            'kind': 'ios',
            'name': row['name'],
            'device': row['device'],
            'image': row['image'],
            'created': row['created'],
            'web_port': row['web_port'],
            'ws_port': row['web_port'] + 1000,
            'panel_port': row['web_port'] + 2000,
            'web_url': f"http://127.0.0.1:{row['web_port']}",
            'memory': spec['memory'],
            'cpus': spec.get('cpus'),
            'refresh': spec['refresh'],
            'firmware_volume': spec.get('firmware_volume'),
            'state': state,
            'phase': phase,
            'ready': ready,
        }

    def _inventory_details(self, rows):
        """One Docker call per fleet. Names, owner and ID must agree with SQLite."""
        if not rows:
            return {}
        # Request only the fields needed here. Full inspect output for a fleet
        # can exceed the bounded Docker command buffer, including unrelated data.
        template = ('{{.Names}}|{{.ID}}|{{.State}}|{{.Label "kiloray.ios.owner"}}|'
                    '{{.Label "kiloray.ios.id"}}|{{.Ports}}')
        args = ['ps', '-a', '--no-trunc', '--filter', 'label=kiloray.ios.owner=' + self.owner]
        if len(rows) == 1:
            args += ['--filter', 'name=kiloray-ios-' + rows[0]['id']]
        output = self.docker.run([*args, '--format', template])
        by_id = {row['id']: row for row in rows}
        details = {}
        for line in output.splitlines():
            if not line:
                continue
            fields = line.split('|')
            if len(fields) != 6:
                raise Fault('Incomplete iOS inventory from Docker', 502)
            name, cid, state, owner, identity, published = fields
            row = by_id.get(identity)
            if row is None or owner != self.owner or name != 'kiloray-ios-' + identity or not cid:
                continue
            if state == 'running':
                ports = {item.strip() for item in published.split(',')}
                base = row['web_port']
                if (f'127.0.0.1:{base}->8080/tcp' not in ports or
                        f'127.0.0.1:{base + 2000}->27042/tcp' not in ports):
                    continue
            details[identity] = {'Id': cid, 'State': {'Status': state, 'Running': state == 'running'}}
        return details

    def inventory(self, identity=None, probe=True):
        # Keep the database lock out of Docker I/O. A wall refresh may fan out
        # to many simultaneous panel requests; cap CLI processes per host.
        with self._inventory_slots:
            with self.lock:
                if identity is not None:
                    rows = [self._row(identity)]
                else:
                    rows = self.db.execute("SELECT * FROM ios_instances WHERE state!='deleted' ORDER BY created DESC").fetchall()
            details = self._inventory_details(rows)

        def describe(row):
            detail = details.get(row['id'])
            if detail is None:
                # Never trust a persisted 'running' state when Docker cannot
                # confirm this instance. Its old port may belong to a new guest.
                return dict(self._describe(row), state='missing', phase='missing', ready=False,
                            web_port=None, ws_port=None, panel_port=None, web_url=None)
            return self._describe(row, detail, probe=probe)

        if probe and rows:
            items = list(self._probes.map(describe, rows))
        else:
            items = [describe(row) for row in rows]
        return {'count': len(items), 'list': items}

    def create(self, body):
        self._require_arm64()
        if not isinstance(body, dict):
            raise Fault('JSON object required', 400)
        name = str(body.get('name') or 'iOS').strip()
        if not 1 <= len(name) <= 128 or any(ord(c) < 32 for c in name):
            raise Fault('Invalid iOS instance name', 400)
        device = str(body.get('device') or '').strip()
        if not device:
            seed = int(hashlib.sha256(os.urandom(16)).hexdigest()[:8], 16)
            device = IOS_DEVICES[seed % len(IOS_DEVICES)]
        elif not re.fullmatch(r'iPhone\d{1,2},\d{1,2}', device):
            raise Fault('Invalid iOS device identifier', 400)
        image = str(body.get('image') or IOS_IMAGE_DEFAULT).strip()
        if not re.fullmatch(r'[A-Za-z0-9_.:/@-]{1,255}', image):
            raise Fault('Invalid iOS container image reference', 400)
        memory = body.get('memory', 8192)
        if isinstance(memory, bool) or not isinstance(memory, int) or not 4096 <= memory <= 65536:
            raise Fault('iOS memory must be 4096..65536 MiB', 400)
        refresh = body.get('refresh', 30)
        if isinstance(refresh, bool) or not isinstance(refresh, int) or not 15 <= refresh <= 120:
            raise Fault('iOS refresh rate must be 15..120 Hz', 400)
        cpus = body.get('cpus')
        if cpus is not None:
            if isinstance(cpus, bool) or not isinstance(cpus, (int, float)) or not 1.0 <= float(cpus) <= 16.0:
                raise Fault('iOS cpus must be 1.0..16.0', 400)
            cpus = round(float(cpus), 2)
        start = body.get('bool_start', True)
        if type(start) is not bool:
            raise Fault('bool_start must be boolean', 400)
        raw_fw = body.get('firmware_volume', IOS_FIRMWARE_VOLUME_DEFAULT)
        shared_fw = str(raw_fw or '').strip()
        if shared_fw and not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', shared_fw):
            raise Fault('Invalid firmware_volume name', 400)

        identity = 'IOS' + uuid.uuid4().hex[:20].upper()
        created = datetime.datetime.now(datetime.timezone.utc).isoformat()
        spec = {'memory': memory, 'cpus': cpus, 'refresh': refresh, 'device': device}
        if shared_fw:
            spec['firmware_volume'] = shared_fw

        container_name = 'kiloray-ios-' + identity
        with self.lock:
            port = self._allocate_port()
            args = [
                'create', '--name', container_name,
                '--platform', 'linux/arm64',
                '--label', 'kiloray.ios.owner=' + self.owner,
                '--label', 'kiloray.ios.id=' + identity,
                '--security-opt', 'seccomp=unconfined',
                '--restart', 'no',
                '--memory', f'{memory}m',
                *container_resource_flags(memory, cpus, self._host_cpus(), pids_limit=4096),
                '--publish', f'127.0.0.1:{port}:8080',
                '--publish', f'127.0.0.1:{port + 2000}:27042',
                '--mount', f'type=volume,source=kiloray-ios-data-{identity},target=/data',
                '-e', 'IDROID_DATA=/data',
                '-e', f'IDROID_DEVICE={device}',
                '-e', 'IDROID_WEB_PORT=8080',
                '-e', f'IDROID_REFRESH={refresh}',
                '-e', 'IDROID_ARGS=--phone-display 780x1688@2 --no-frame-pace',
            ]
            if shared_fw:
                args += ['--mount', f'type=volume,source={shared_fw},target=/data/firmware']
            args.append(image)
            self.docker.run(args, 60)
            try:
                self.db.execute(
                    'INSERT INTO ios_instances VALUES(?,?,?,?,?,?,?,?)',
                    (identity, name, device, image, created, port, json.dumps(spec), 'created'),
                )
                self.db.commit()
            except Exception:
                self.db.rollback()
                try:
                    self.docker.run(['rm', '-f', container_name], 15)
                except Exception:
                    pass
                raise
        if start:
            return self.action('run', [identity])['list'][0]
        row = self._row(identity)
        return self._describe(row, self._owned(row))

    def action(self, action, identities):
        if action not in ('run', 'stop', 'reboot', 'delete'):
            raise Fault('Unsupported iOS lifecycle action', 400)
        if not isinstance(identities, list) or not 1 <= len(identities) <= 16:
            raise Fault('ids must contain 1..16 iOS instance IDs', 400)
        results = []
        for identity in identities:
            with self.lock:
                row = self._row(identity)
                detail = self._owned(row)
                cid = detail['Id']
                if action == 'run':
                    if not detail['State']['Running']:
                        self.docker.run(['start', cid], 30)
                    state = 'running'
                elif action == 'stop':
                    if detail['State']['Running']:
                        self.docker.run(['stop', '--timeout', '5', cid], 30)
                    state = 'stopped'
                elif action == 'reboot':
                    self.docker.run(['restart', '--time', '5', cid], 40)
                    state = 'running'
                else:
                    if detail['State']['Running']:
                        self.docker.run(['stop', '--timeout', '5', cid], 30)
                    self.docker.run(['rm', cid], 30)
                    try:
                        self.docker.run(['volume', 'rm', '-f', 'kiloray-ios-data-' + identity], 15)
                    except Fault:
                        pass
                    self.db.execute('DELETE FROM ios_instances WHERE id=?', (identity,))
                    self.db.commit()
                    results.append(dict(self._describe(row), state='deleted', phase='deleted', ready=False))
                    continue
                self.db.execute('UPDATE ios_instances SET state=? WHERE id=?', (state, identity))
                self.db.commit()
                results.append(self._describe(self._row(identity), self._owned(self._row(identity)), probe=(state == 'running')))
        return {'count': len(results), 'list': results}

    def logs(self, identity, tail=40):
        row = self._row(identity)
        detail = self._owned(row)
        tail = max(1, min(200, int(tail)))
        output = self.docker.run(['logs', '--tail', str(tail), detail['Id']], 10)
        return {'id': identity, 'state': 'running' if detail['State']['Running'] else 'stopped',
                'lines': output.splitlines()[-tail:]}

    def _require_stopped(self, identity):
        row = self._row(identity)
        detail = self._owned(row)
        if detail.get('State', {}).get('Running'):
            raise Fault('请先关闭 iOS 云机后再执行快照、恢复或克隆', 409)
        return row, detail

    def list_snapshots(self, source_id=None):
        with self.lock:
            if source_id:
                rows = self.db.execute(
                    'SELECT * FROM ios_snapshots WHERE source_id=? ORDER BY created DESC', (source_id,)
                ).fetchall()
            else:
                rows = self.db.execute('SELECT * FROM ios_snapshots ORDER BY created DESC').fetchall()
        items = [dict(r) for r in rows]
        return {'count': len(items), 'list': items}

    def create_snapshot(self, body):
        if not isinstance(body, dict):
            raise Fault('JSON object required', 400)
        identity = body.get('id') or body.get('db_id')
        name = str(body.get('name') or '').strip()
        with self.lock:
            row, _ = self._require_stopped(identity)
            snap_id = 'ISNP' + uuid.uuid4().hex[:16].upper()
            snap_name = name or f"{row['name']}-{datetime.datetime.now().strftime('%m%d-%H%M')}"
            if not 1 <= len(snap_name) <= 128:
                raise Fault('Invalid snapshot name', 400)
            archive_name = snap_id + '.tar.gz'
            archive_path = self.snapshots_dir / archive_name
            self.docker.run([
                'run', '--rm', '--platform', 'linux/arm64',
                '--entrypoint', '/bin/sh',
                '--mount', f"type=volume,source=kiloray-ios-data-{row['id']},target=/src,readonly",
                '--mount', f'type=bind,source={self.snapshots_dir},target=/out',
                row['image'], '-c', f'tar -C /src -czf /out/{archive_name} .',
            ], 300)
            size_bytes = archive_path.stat().st_size if archive_path.exists() else 0
            created = datetime.datetime.now(datetime.timezone.utc).isoformat()
            self.db.execute(
                'INSERT INTO ios_snapshots VALUES(?,?,?,?,?,?,?)',
                (snap_id, row['id'], snap_name, row['device'], created, size_bytes, str(archive_path)),
            )
            self.db.commit()
        return {
            'id': snap_id, 'source_id': row['id'], 'name': snap_name,
            'device': row['device'], 'created': created, 'size_bytes': size_bytes,
        }

    def restore_snapshot(self, body):
        if not isinstance(body, dict):
            raise Fault('JSON object required', 400)
        identity = body.get('id') or body.get('db_id')
        snap_id = str(body.get('snapshot_id') or '').strip()
        if not re.fullmatch(r'ISNP[A-F0-9]{16}', snap_id):
            raise Fault('Invalid snapshot ID', 400)
        with self.lock:
            row, _ = self._require_stopped(identity)
            snap = self.db.execute('SELECT * FROM ios_snapshots WHERE id=?', (snap_id,)).fetchone()
            if snap is None:
                raise Fault('Snapshot not found', 404)
            archive_name = snap_id + '.tar.gz'
            archive_path = self.snapshots_dir / archive_name
            if not archive_path.exists():
                raise Fault('Snapshot archive missing on host', 404)
            self.docker.run([
                'run', '--rm', '--platform', 'linux/arm64',
                '--entrypoint', '/bin/sh',
                '--mount', f"type=volume,source=kiloray-ios-data-{row['id']},target=/dst",
                '--mount', f'type=bind,source={self.snapshots_dir},target=/in,readonly',
                row['image'], '-c',
                f'rm -rf /dst/* /dst/.[!.]* /dst/..?* 2>/dev/null || true; tar -C /dst -xzf /in/{archive_name}',
            ], 300)
        return {'id': row['id'], 'snapshot_id': snap_id, 'restored': True}

    def delete_snapshot(self, body):
        if not isinstance(body, dict):
            raise Fault('JSON object required', 400)
        snap_id = str(body.get('snapshot_id') or '').strip()
        if not re.fullmatch(r'ISNP[A-F0-9]{16}', snap_id):
            raise Fault('Invalid snapshot ID', 400)
        with self.lock:
            snap = self.db.execute('SELECT * FROM ios_snapshots WHERE id=?', (snap_id,)).fetchone()
            if snap is None:
                raise Fault('Snapshot not found', 404)
            archive_path = self.snapshots_dir / (snap_id + '.tar.gz')
            if archive_path.exists():
                archive_path.unlink()
            self.db.execute('DELETE FROM ios_snapshots WHERE id=?', (snap_id,))
            self.db.commit()
        return {'snapshot_id': snap_id, 'deleted': True}

    def clone(self, body):
        if not isinstance(body, dict):
            raise Fault('JSON object required', 400)
        source_id = body.get('id') or body.get('db_id')
        start = body.get('bool_start', False)
        if type(start) is not bool:
            raise Fault('bool_start must be boolean', 400)
        with self.lock:
            row, _ = self._require_stopped(source_id)
            spec = json.loads(row['spec'])
        new_name = str(body.get('name') or f"{row['name']}-clone").strip()
        cloned = self.create({
            'name': new_name,
            'device': row['device'],
            'image': row['image'],
            'memory': spec['memory'],
            'cpus': spec.get('cpus'),
            'refresh': spec['refresh'],
            'firmware_volume': spec.get('firmware_volume', IOS_FIRMWARE_VOLUME_DEFAULT),
            'bool_start': False,
        })
        try:
            self.docker.run([
                'run', '--rm', '--platform', 'linux/arm64',
                '--entrypoint', '/bin/sh',
                '--mount', f"type=volume,source=kiloray-ios-data-{row['id']},target=/src,readonly",
                '--mount', f"type=volume,source=kiloray-ios-data-{cloned['id']},target=/dst",
                row['image'], '-c', 'cp -a /src/. /dst/',
            ], 300)
        except Exception:
            try:
                self.action('delete', [cloned['id']])
            except Exception:
                pass
            raise
        if start:
            return self.action('run', [cloned['id']])['list'][0]
        fresh = self._row(cloned['id'])
        return self._describe(fresh, self._owned(fresh))
