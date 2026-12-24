"""Independent Android container controller. No vendor CBS binary is used."""
import datetime
from contextlib import contextmanager, nullcontext, suppress
import fcntl
import hashlib
import json
import ipaddress
import os
import pathlib
import platform
import random
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid

from runtime_paths import android_mounts, android_stream_mount
from host_resources import (BootQueue, HostSampler, ResourceScheduler, IDLE_CPU_SHARES,
                            DEEP_IDLE_CPU_SHARES, FREEZE_TIMEOUT_SECONDS, UNIVERSAL_BOOT_OPTIMIZE_SCRIPT,
                            POWER_MODES, DEFAULT_POWER_MODE, RESERVE_MIB,
                            android_resource_props, container_resource_flags)
from image_profiles import (ARM_TRANSLATION_LIBRARIES, selectable_profile, translation_supported,
                            verified_gms_id, verified_translation_id)


WIFI_RADIOS = pathlib.Path('/run/kiloray-wifi/radios')
IEEE80211 = pathlib.Path('/sys/class/ieee80211')
HWSIM_ROOT = pathlib.Path('/sys/devices/virtual/mac80211_hwsim')


def _guest_radios():
    """Return only this boot's dedicated radios. hwsim0 belongs to the AP."""
    for line in WIFI_RADIOS.read_text().splitlines():
        if not re.fullmatch(r'phy[0-9]+ hwsim(?:[1-9]|1[0-5])', line):
            continue
        phy, radio = line.split()
        device = HWSIM_ROOT / radio
        if ((IEEE80211 / phy / 'device').resolve() != device
                or (device / 'driver').resolve().name != 'mac80211_hwsim'):
            continue
        net_dir = device / 'net'
        if not net_dir.is_dir():
            continue
        ports = list(net_dir.iterdir())
        if len(ports) == 1 and (ports[0] / 'phy80211').resolve() == device / 'ieee80211' / phy:
            yield phy, ports[0].name


class Fault(Exception):
    def __init__(self, message, code=409):
        super().__init__(message)
        self.code = code


class Docker:
    def __init__(self, socket='/var/run/docker.sock', executable='docker'):
        desktop = '/Applications/Docker.app/Contents/Resources/bin/docker'
        if executable == 'docker':
            executable = shutil.which('docker') or (desktop if os.path.isfile(desktop) else 'docker')
        desktop_socket = str(pathlib.Path.home() / '.docker/run/docker.sock')
        if socket == '/var/run/docker.sock' and not os.path.exists(socket) and os.path.exists(desktop_socket):
            socket = desktop_socket
        self.socket = socket
        self.executable = executable

    def run(self, args, timeout=25):
        # Never invoke a host shell or accept remote Docker endpoints.
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as error:
            p = subprocess.Popen([self.executable, '--host', 'unix://' + self.socket] + args,
                                 stdout=output, stderr=error, start_new_session=True)
            deadline = time.monotonic() + timeout
            while p.poll() is None:
                if time.monotonic() >= deadline or output.tell() + error.tell() > 2 * 1024**2:
                    p.kill()
                    p.wait()
                    raise Fault('Docker result unknown: reconcile inventory before retrying', 504)
                # Wake as soon as short inspect/ps commands finish, while still
                # bounding output for commands which run for several seconds.
                try:
                    p.wait(timeout=.03)
                except subprocess.TimeoutExpired:
                    pass
            if output.tell() + error.tell() > 2 * 1024**2:
                raise Fault('Docker output exceeded limit', 502)
            output.seek(0)
            error.seek(0)
            stdout, stderr = output.read(2 * 1024**2), error.read(2 * 1024**2)
            if p.returncode:
                raise Fault('Docker: ' + stderr.decode(errors='replace')[:1200], 502)
            return stdout.decode(errors='replace')

    def inspect(self, identity):
        return json.loads(self.run(['inspect', identity]))[0]

    def inspect_states(self, names):
        """One bounded CLI process for up to 32 containers, omitting mounts and env."""
        fmt = ('{"Name":{{json .Name}},"Id":{{json .Id}},'
               '"State":{"Running":{{json .State.Running}},"Status":{{json .State.Status}},'
               '"StartedAt":{{json .State.StartedAt}}},'
               '"HostConfig":{"CpuShares":{{json .HostConfig.CpuShares}}},'
               '"Config":{"Labels":{{json .Config.Labels}}}}')
        raw = self.run(['inspect', '--type', 'container', '--format', fmt, *names])
        details = {}
        try:
            for line in raw.splitlines():
                d = json.loads(line)
                name = d['Name'].removeprefix('/')
                if (name in details or not re.fullmatch(r'[0-9a-f]{64}', d['Id'])
                        or type(d['State']['Running']) is not bool or not isinstance(d['State']['Status'], str)):
                    raise ValueError
                details[name] = d
            if set(details) != set(names):
                raise ValueError
        except (AttributeError, ValueError, TypeError, KeyError) as error:
            raise Fault('Incomplete Docker inspect response', 502) from error
        return details

    def transfer(self, args, source=None, output=None, cancel=None, limit=64 * 1024**3, timeout=900,
                 missing_path=False):
        """Stream a Docker archive without buffering it in memory or invoking a shell."""
        with tempfile.TemporaryFile() as errors, tempfile.TemporaryFile() as discarded:
            target = output if output is not None else discarded
            process = subprocess.Popen([self.executable, '--host', 'unix://' + self.socket] + args,
                stdin=source if source is not None else subprocess.DEVNULL, stdout=target, stderr=errors)
            deadline = time.monotonic() + timeout
            try:
                while process.poll() is None:
                    if cancel is not None and cancel.is_set():
                        raise Fault('Backup cancelled', 409)
                    if time.monotonic() >= deadline:
                        raise Fault('Data transfer result uncertain; inspect the original operation', 504)
                    if os.fstat(target.fileno()).st_size > limit or os.fstat(errors.fileno()).st_size > 1024**2:
                        raise Fault('Archive transfer exceeds limit', 413)
                    if output is not None and shutil.disk_usage(pathlib.Path(output.name).parent).free < 128 * 1024**2:
                        raise Fault('Insufficient archive staging space', 507)
                    time.sleep(.05)
                if process.returncode:
                    # Only Docker's explicit missing-path receipt for this exact
                    # cp source can be skipped when scanning optional partitions.
                    if missing_path and len(args) == 3 and args[0] == 'cp' and args[2] == '-':
                        container, _, path = args[1].partition(':')
                        errors.seek(0)
                        message = errors.read(4096).decode(errors='replace').strip()
                        if (re.fullmatch('[0-9a-f]{64}', container) and path.startswith('/')
                                and message.endswith('Could not find the file ' + path + ' in container ' + container)):
                            raise Fault('Image directory does not exist', 404)
                    # Archive paths and app data are never included in transport errors.
                    raise Fault('Docker archive transfer failed', 502)
                if os.fstat(target.fileno()).st_size > limit:
                    raise Fault('Archive transfer exceeds limit', 413)
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()

    def info(self):
        return json.loads(self.run(['info', '--format', '{{json .}}'], 5))


class ImageCatalog:
    """Image-only tools must not open or reset the live task database."""
    def __init__(self, root, docker):
        self.root = pathlib.Path(root).resolve()
        self.profiles_file = self.root / 'images.json'
        self.docker = docker

    def profiles(self):
        return json.loads(self.profiles_file.read_text())

    def _write_profiles(self, profiles):
        """Publish a complete catalog while holding images.lock."""
        fd, pending = tempfile.mkstemp(prefix='images-', suffix='.json', dir=self.root)
        try:
            with os.fdopen(fd, 'w') as output:
                json.dump(profiles, output, indent=2)
                output.flush()
                os.fsync(output.fileno())
            os.replace(pending, self.profiles_file)
        finally:
            pathlib.Path(pending).unlink(missing_ok=True)

    @contextmanager
    def image_operation(self):
        """Serialize catalog writers across processes without blocking the inventory."""
        with (self.root / 'images.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise Fault('Another image operation is in progress', 409) from error
            yield


class Platform(ImageCatalog):
    ID = re.compile(r'^KILO[A-F0-9]{20}$')

    def __init__(self, root, docker=None, privileged=False):
        super().__init__(root, docker or Docker())
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        self.templates_file = self.root / 'data_templates.json'
        self.db = sqlite3.connect(str(self.root / 'state.sqlite'), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
          PRAGMA journal_mode=WAL;
          CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS instances(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, image TEXT NOT NULL,
            created TEXT NOT NULL, port INTEGER UNIQUE NOT NULL,
            request_id TEXT UNIQUE, spec TEXT NOT NULL, state TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS events(
            at REAL NOT NULL,id TEXT,action TEXT NOT NULL,result TEXT NOT NULL);
          CREATE INDEX IF NOT EXISTS events_instance_time ON events(id,at);
          CREATE TABLE IF NOT EXISTS backup_imports(
            digest TEXT PRIMARY KEY, instance_id TEXT, status TEXT NOT NULL, request_id TEXT);
          CREATE TABLE IF NOT EXISTS tasks(
            task_id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL,
            created REAL NOT NULL, updated REAL NOT NULL, instance_ids TEXT NOT NULL,
            params TEXT NOT NULL, result TEXT, error TEXT, error_code INTEGER,
            request_id TEXT UNIQUE);
        ''')
        # A service restart can never leave a task pretending to still run.
        self.db.execute("UPDATE tasks SET status='interrupted', error='Service restarted before the task finished',"
                        " updated=? WHERE status IN ('pending','running')", (time.time(),))
        self.db.commit()
        if 'request_id' not in {row[1] for row in self.db.execute('PRAGMA table_info(backup_imports)')}:
            self.db.execute('ALTER TABLE backup_imports ADD COLUMN request_id TEXT')
            self.db.commit()
        self.lock = threading.RLock()
        self.busy_instances = set()
        self.stream_start_at = 0.0
        self.storage_lock, self.storage_cache = threading.Lock(), None
        self.info_lock = threading.Lock()
        self.info_at, self.info_fields = 0, None
        self.stream_dir = (self.root.parent if self.root.name == 'linux-runtime' else self.root) / 'streams'
        self.db.execute('INSERT OR IGNORE INTO settings VALUES(?,?)', ('owner', str(uuid.uuid4())))
        self.db.commit()
        self.owner = self.db.execute("SELECT value FROM settings WHERE key='owner'").fetchone()[0]
        self.framework_checks = {}
        self.framework_anomaly_kind = {}
        self.boots = BootQueue(
            self.docker,
            HostSampler(self.docker.socket) if isinstance(self.docker, Docker) else None,
            on_boot_complete=self._optimize_booted_guest,
        )
        self.scheduler = ResourceScheduler(
            self.docker,
            freeze_timeout=FREEZE_TIMEOUT_SECONDS,
            on_deep_idle=self._deep_idle_guest,
            on_wake=self._wake_guest,
            on_freeze=self._freeze_guest,
            on_thaw=self._thaw_guest,
        )
        from ios_engine import IosPlatform
        from watchdog import SelfHealingWatchdog
        self.watchdog = SelfHealingWatchdog(log_path=self.root / 'watchdog-events.jsonl')
        self.ios = IosPlatform(self.root, self.docker, self.boots, privileged)
        try:
            from ios_workflow_api import IosWorkflowAPI
            self.ios_workflow = IosWorkflowAPI(self.ios)
        except ImportError:
            self.ios_workflow = None
        try:
            from engagement_pool_api import EngagementPoolAPI
            self.engagement_pool = EngagementPoolAPI(self.ios_workflow) if self.ios_workflow else None
        except ImportError:
            self.engagement_pool = None
        self.privileged = privileged
        if not self.profiles_file.exists():
            with (self.root / 'images.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if not self.profiles_file.exists():
                    linux_x86 = (isinstance(self.docker, Docker) and platform.system() == 'Linux'
                                 and platform.machine() in ('x86_64', 'amd64'))
                    self._write_profiles({'redroid16': {
                        'reference': 'redroid/redroid:16.0.0-latest', 'architecture': 'x86_64' if linux_x86 else 'arm64',
                        'android': '16', 'gpu': 'guest', 'validated': False}})

    def event(self, identity, action, result):
        self.db.execute('INSERT INTO events VALUES(?,?,?,?)', (time.time(), identity, action, result))
        self.db.commit()

    def row(self, identity):
        if not self.ID.fullmatch(identity):
            raise Fault('Invalid instance id', 400)
        row = self.db.execute('SELECT * FROM instances WHERE id=?', (identity,)).fetchone()
        if row is None or row['state'] == 'deleted':
            raise Fault('Instance not found', 404)
        return row

    def owned(self, row):
        d = self.docker.inspect('kiloray-' + row['id'])
        return self._check_owner(row, d)

    def _check_owner(self, row, d):
        config = d.get('Config')
        labels = config.get('Labels') if isinstance(config, dict) else None
        if (not isinstance(labels, dict) or labels.get('kiloray.owner') != self.owner
                or labels.get('kiloray.id') != row['id']):
            raise Fault('Container ownership does not match; operation refused')
        return d

    def _owned_states(self, rows):
        """Read-only state projections. Never reuse them for launch or as post-action receipts."""
        if not rows:
            return []
        if len(rows) == 1 or not callable(getattr(type(self.docker), 'inspect_states', None)):
            return [(row, self.owned(row)) for row in rows]
        names = ['kiloray-' + row['id'] for row in rows]
        details = self.docker.inspect_states(names)
        return [(row, self._check_owner(row, details[name])) for row, name in zip(rows, names)]

    ARM_TRANSLATION_PROPS = {
        'digitalis': {
            # The ARM64 app bridge does not implement ARM32 or binfmt_misc.
            'ro.product.cpu.abilist': 'x86_64,arm64-v8a',
            'ro.product.cpu.abilist64': 'x86_64,arm64-v8a',
            'ro.dalvik.vm.isa.arm64': 'x86_64',
            'ro.enable.native.bridge.exec': '0',
            'ro.enable.native.bridge.exec64': '0',
            'ro.dalvik.vm.native.bridge': ARM_TRANSLATION_LIBRARIES['digitalis'],
        },
        'ndk': {
            'ro.product.cpu.abilist': 'x86_64,arm64-v8a,x86,armeabi-v7a,armeabi',
            'ro.product.cpu.abilist64': 'x86_64,arm64-v8a',
            'ro.product.cpu.abilist32': 'x86,armeabi-v7a,armeabi',
            'ro.dalvik.vm.isa.arm': 'x86',
            'ro.dalvik.vm.isa.arm64': 'x86_64',
            'ro.enable.native.bridge.exec': '1',
            'ro.enable.native.bridge.exec64': '1',
            'ro.dalvik.vm.native.bridge': ARM_TRANSLATION_LIBRARIES['ndk'],
        },
        'houdini': {
            'ro.product.cpu.abilist': 'x86_64,arm64-v8a,x86,armeabi-v7a,armeabi',
            'ro.product.cpu.abilist64': 'x86_64,arm64-v8a',
            'ro.product.cpu.abilist32': 'x86,armeabi-v7a,armeabi',
            'ro.dalvik.vm.isa.arm': 'x86',
            'ro.dalvik.vm.isa.arm64': 'x86_64',
            'ro.enable.native.bridge.exec': '1',
            'ro.enable.native.bridge.exec64': '1',
            'ro.dalvik.vm.native.bridge': ARM_TRANSLATION_LIBRARIES['houdini'],
        },
    }

    @staticmethod
    def _arch_matches(host_arch, profile_arch):
        return any(host_arch in aliases and profile_arch in aliases
                   for aliases in (('arm64', 'aarch64'), ('x86_64', 'amd64')))

    def _check_image_platform(self, architecture, translation=None):
        if translation and (not isinstance(translation, str) or translation not in self.ARM_TRANSLATION_PROPS or
                            architecture not in ('amd64', 'x86_64')):
            raise Fault('ARM 转译仅适用于带对应转译组件的 x86_64 镜像', 409)
        host = self._host_info(fresh=True)
        if host.get('OSType') != 'linux' or not self._arch_matches(host.get('Architecture'), architecture):
            raise Fault('Docker host OS/architecture does not match image profile', 409)

    def describe(self, row, detail=None):
        spec = json.loads(row['spec'])
        state = detail['State']['Status'] if detail else row['state']
        if state in ('exited', 'created') and row['state'] == 'stopped':
            state = 'stopped'
        template = spec.get('template') or {}
        return dict(db_id=row['id'], id=row['id'], name=row['name'], user_name=row['name'],
                    created=row['created'], status=state, state=state, image=row['image'],
                    adb_port=row['port'], memory=spec['memory'], cpus=spec.get('cpus'),
                    power_mode=spec.get('power_mode', DEFAULT_POWER_MODE), cpuset=spec['cpuset'],
                    width=str(spec['width']), height=str(spec['height']), fps=str(spec['fps']),
                    aosp_version=spec['android'], dns=spec.get('dns', []), host_ip='', engineType=0,
                    device_type='real' if template else 'virtual', adiID=template.get('adiID'),
                    adiName=template.get('adiName', ''), brand=template.get('brand', ''),
                    model=spec.get('properties', {}).get('ro.product.model', template.get('model', '')),
                    initialization_required=spec.get('initialization_required', False),
                    auto_recover=spec.get('auto_recover') is True,
                    framework_recover=spec.get('framework_recover') is True,
                    arm_translation=spec.get('arm_translation'),
                    template_adaptation=template.get('adaptation'),
                    template_limitations=template.get('limitations', []), remark=spec.get('remark', ''))

    def inventory(self):
        with self.lock:
            # A Docker failure is an unavailable inventory, never an empty inventory.
            raw = self.docker.run(['ps', '-a', '--filter', 'label=kiloray.owner=' + self.owner,
                                   '--format', '{"Names":{{json .Names}},"State":{{json .State}}}'])
            known = {item['Names']: item for item in map(json.loads, raw.splitlines())}
            rows = self.db.execute("SELECT * FROM instances WHERE state<>'deleted'").fetchall()
            result = []
            for row in rows:
                name = 'kiloray-' + row['id']
                view = self.describe(row)
                if name in known:
                    view['state'] = view['status'] = known[name]['State']
                    if known[name]['State'] in ('exited', 'created') and row['state'] == 'stopped':
                        view['state'] = view['status'] = 'stopped'
                else:
                    view['state'] = view['status'] = 'missing' if row['state'] != 'creating' else 'creating'
                result.append(view)
            return {'count': len(result), 'list': result}

    @staticmethod
    def integer(body, key, default, minimum, maximum):
        v = body.get(key, default)
        if isinstance(v, bool) or not re.fullmatch(r'\d+', str(v)):
            raise Fault('Invalid ' + key, 400)
        v = int(v)
        if not minimum <= v <= maximum:
            raise Fault('Out of range: ' + key, 400)
        return v

    def _creation_image(self, key, profile, expected_gms_id=None):
        """Validate the catalog/tag binding immediately before allocating or replacing a guest."""
        # Rebuilds also arrive here, before stopping the old guest or removing its data.
        self._check_image_platform(profile.get('architecture'), profile.get('arm_translation'))
        if ((profile.get('arm_translation') not in (None, '') or 'arm_translation_check' in profile)
                and not verified_translation_id(profile)):
            raise Fault('该镜像尚未通过 ARM64 转译实测，请先核验镜像', 409)
        reference = profile['reference']
        pinned = profile.get('image_id')
        if pinned is not None and (not isinstance(pinned, str) or not re.fullmatch(r'sha256:[a-f0-9]{64}', pinned)):
            raise Fault('镜像标识无效，请重新检查镜像', 409)
        if expected_gms_id is not None and verified_gms_id(profile) != expected_gms_id:
            raise Fault('GMS 镜像检查结果已失效，请重新检查', 409)
        raw = self.docker.run(['image', 'inspect', reference])
        try:
            images = json.loads(raw)
        except ValueError as error:
            raise Fault('无法确认本地镜像标识', 502) from error
        if (not isinstance(images, list) or len(images) != 1 or not isinstance(images[0], dict)
                or (pinned and images[0].get('Id') != pinned)):
            raise Fault('本地镜像已变更，请重新检查', 409)
        if images[0].get('Os') != 'linux' or not self._arch_matches(
                images[0].get('Architecture'), profile['architecture']):
            raise Fault('本地镜像的系统或架构与已登记配置不符', 409)
        if self.profiles().get(key) != profile:
            raise Fault('镜像配置已更换，请刷新列表', 409)
        return pinned or reference

    def create(self, body, request_id, expected_gms_image_id=None):
        if not request_id or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', request_id):
            raise Fault('An Idempotency-Key is required for creation', 400)
        profile_key = body.get('image', 'redroid16')
        profile = self.profiles().get(profile_key)
        if not profile or profile.get('disabled'):
            raise Fault('Image profile not configured', 400)
        if 'expected_gms_image_id' in body:
            provided = body['expected_gms_image_id']
            if not isinstance(provided, str) or (expected_gms_image_id is not None and provided != expected_gms_image_id):
                raise Fault('无效的 GMS 镜像标识', 400)
            expected_gms_image_id = provided
        if expected_gms_image_id is not None:
            if (not isinstance(expected_gms_image_id, str)
                    or not re.fullmatch(r'sha256:[a-f0-9]{64}', expected_gms_image_id)):
                raise Fault('无效的 GMS 镜像标识', 400)
            if verified_gms_id(profile) != expected_gms_image_id:
                raise Fault('请选择已核验三个系统组件的 GMS 镜像', 409)
        # Do not silently discard vendor parameters and pretend the workflow is ready.
        allowed = {'reserve_start', 'image', 'name', 'width', 'height', 'fps', 'dpi', 'memory', 'cpus', 'cpuset', 'bool_start', 'auto_recover', 'framework_recover',
                   'dns', 'properties', 'template', 'remark', 'initialization_required', 'expected_gms_image_id', 'power_mode'}
        unknown = set(body) - allowed
        if unknown:
            raise Fault('Unsupported creation fields: ' + ','.join(sorted(unknown)), 501)
        spec = {k: self.integer(body, k, d, lo, hi) for k, d, lo, hi in [
            ('width', 480, 128, 4096), ('height', 854, 128, 4096),
            ('fps', 30, 1, 120), ('dpi', 240, 72, 640), ('memory', 2048, 512, 65536)]}
        spec.update(android=profile['android'], cpuset=str(body.get('cpuset', '')))
        if 'cpus' in body and body['cpus'] is not None:
            raw_cpus = body['cpus']
            if isinstance(raw_cpus, bool) or not isinstance(raw_cpus, (int, float)) or not 0.25 <= float(raw_cpus) <= 16.0:
                raise Fault('cpus must be between 0.25 and 16.0', 400)
            spec['cpus'] = round(float(raw_cpus), 2)
        if type(body.get('auto_recover', False)) is not bool:
            raise Fault('auto_recover must be boolean', 400)
        if type(body.get('framework_recover',False)) is not bool:
            raise Fault('framework_recover must be boolean',400)
        if body.get('framework_recover'):
            if not body.get('auto_recover'):
                raise Fault('需先开启异常恢复',400)
            spec['framework_recover']=True
        if body.get('auto_recover'):
            spec['auto_recover'] = True
        if expected_gms_image_id is not None:
            spec['expected_gms_image_id'] = expected_gms_image_id
        dns = body.get('dns', [])
        if not isinstance(dns, list) or len(dns) > 8 or any(not isinstance(value, str) for value in dns):
            raise Fault('dns must contain at most 8 IP addresses', 400)
        try:
            spec['dns'] = [str(ipaddress.ip_address(value)) for value in dns]
        except ValueError:
            raise Fault('Invalid DNS address', 400)
        properties = body.get('properties', {})
        self._check_properties(properties)
        spec['properties'] = properties
        template = body.get('template')
        if template is not None:
            from adi_api import identity_key
            if (not isinstance(template, dict) or template.get('adaptation') != 'identity_properties'
                    or template.get('full_vendor_overlay_supported') is not False
                    or not isinstance(template.get('adiName'), str)
                    or not re.fullmatch(r'[A-Za-z0-9_.-]+\.zip', template['adiName'])
                    or str(template.get('aosp_version')) != str(profile['android'])
                    or not re.fullmatch(r'[a-f0-9]{64}', str(template.get('archive_sha256', '')))
                    or len(json.dumps(template).encode()) > 8192
                    or 'adiPass' in template or not any(identity_key(key) for key in properties)):
                raise Fault('Invalid adapted template metadata', 400)
        spec['template'] = template
        remark = body.get('remark', '')
        if not isinstance(remark, str) or len(remark) > 2048 or any(ord(c) < 32 for c in remark):
            raise Fault('Invalid remark', 400)
        spec['remark'] = remark
        if type(body.get('initialization_required', False)) is not bool:
            raise Fault('Invalid initialization_required', 400)
        spec['initialization_required'] = body.get('initialization_required', False)
        if 'power_mode' in body and body['power_mode'] is not None:
            mode = body['power_mode']
            if not isinstance(mode, str) or mode not in POWER_MODES:
                raise Fault('Unsupported power_mode: ' + str(mode), 400)
            spec['power_mode'] = mode
        if profile.get('arm_translation'):
            if (not isinstance(profile['arm_translation'], str)
                    or profile['arm_translation'] not in self.ARM_TRANSLATION_PROPS):
                raise Fault('Unsupported arm_translation mode: ' + str(profile['arm_translation']), 400)
            spec['arm_translation'] = profile['arm_translation']
        if spec['cpuset'] and not re.fullmatch(r'\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*', spec['cpuset']):
            raise Fault('Invalid cpuset', 400)
        start = body.get('bool_start', True)
        if not isinstance(start, bool):
            raise Fault('bool_start must be boolean', 400)
        name = str(body.get('name', 'Android'))
        if not 1 <= len(name) <= 128:
            raise Fault('Invalid name', 400)
        canonical = json.dumps(dict(spec, image=profile_key, name=name, bool_start=start), sort_keys=True)
        reserve = self.integer(body, 'reserve_start', 0, 0, 12)
        if reserve and start:
            raise Fault('reserve_start is only valid for a staged creation', 400)

        def replay():
            existing = self.db.execute('SELECT * FROM instances WHERE request_id=?', (request_id,)).fetchone()
            if existing:
                stored_spec = json.loads(existing['spec'])
                stored_spec.setdefault('dns', [])
                stored_spec.setdefault('properties', {})
                stored_spec.setdefault('template', None)
                stored_spec.setdefault('remark', '')
                stored_spec.setdefault('initialization_required', False)
                requested_spec = json.loads(canonical)
                # A replay of a pre-upgrade default must not change a guest's
                # frame rate. Explicit FPS always participates in comparison.
                if 'fps' not in body and stored_spec.get('fps') == 15:
                    requested_spec['fps'] = 15
                if stored_spec != requested_spec:
                    raise Fault('Idempotency key was used for another request')
                return {'db_id': existing['id'], 'list': [self.describe(existing)], 'replayed': True}
        with self.lock:
            prior = replay()
            if prior:
                return prior
            if not self.privileged:
                raise Fault('Android runtime not enabled; start with --android-runtime on an isolated Linux host', 503)
        admission = self.boots.admit(spec['memory'], count=reserve or 1) if start or reserve else nullcontext()
        with admission:
            creation_image = self._creation_image(profile_key, profile, expected_gms_image_id)
            guest_spec = self._guest_network(spec, profile)
            with self.lock:
                prior = replay()
                if prior:
                    return prior
                identity = 'KILO' + uuid.uuid4().hex[:20].upper()
                used = {r[0] for r in self.db.execute('SELECT port FROM instances')}
                port = next((p for p in range(31000, 40000) if p not in used), None)
                if port is None:
                    raise Fault('No ADB port available', 503)
                # Fail local preflight before reserving an ID or recording an uncertain Docker action.
                args = self._create_args(identity, guest_spec, creation_image,
                                         profile.get('gpu', 'guest'), port, profile)
                born = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')
                self.db.execute('INSERT INTO instances VALUES(?,?,?,?,?,?,?,?)',
                                (identity, name, profile['reference'], born, port, request_id, canonical, 'creating'))
                self.event(identity, 'create', 'intent-recorded')
                self.busy_instances.add(identity)
                row = self.row(identity)
            try:
                tpl_vol = self._template_for_image(
                    creation_image,
                    architecture=profile.get('architecture'),
                    android_version=profile.get('android'),
                )
                if tpl_vol:
                    try:
                        self._clone_volume(tpl_vol, 'kiloray-data-' + identity, creation_image, strip_identity=True)
                    except Fault:
                        self._forget_template(creation_image)
                        try:
                            self.docker.run(['volume', 'rm', '-f', 'kiloray-data-' + identity], 15)
                        except Fault as cleanup_err:
                            raise Fault('Golden 快照克隆失败且残留数据卷清理失败，已中止建机以确保数据隔离', 502) from cleanup_err
                self._create_android(identity, args)
                d = self.owned(row)
                if start:
                    d = self._launch(row, d)
                elif reserve:
                    self.boots.reserve(identity, spec['memory'])
                with self.lock:
                    self.db.execute('UPDATE instances SET state=? WHERE id=?', (d['State']['Status'] if start else 'stopped', identity))
                    self.event(identity, 'create', 'confirmed')
                    return {'db_id': identity, 'db_ids': [identity], 'list': [self.describe(self.row(identity), d)]}
            except Exception:
                with self.lock:
                    self.db.execute("UPDATE instances SET state='uncertain' WHERE id=?", (identity,))
                    self.event(identity, 'create', 'uncertain')
                raise
            finally:
                with self.lock:
                    self.busy_instances.discard(identity)

    def _attach_virtual_wifi(self, container_id):
        """Best-effort handoff of a free mac80211_hwsim phyN into the container netns as wlan0."""
        if platform.system() != 'Linux' or not hasattr(os, 'geteuid') or os.geteuid() != 0:
            return
        if not WIFI_RADIOS.is_file() or not shutil.which('iw') or not shutil.which('nsenter'):
            return
        try:
            pid_text = self.docker.run(['inspect', '--format', '{{.State.Pid}}', container_id], 10).strip()
            pid = int(pid_text)
            if pid <= 1:
                return
            has_wlan0 = subprocess.run(
                ['nsenter', '-t', str(pid), '-n', 'ip', 'link', 'show', 'wlan0'],
                capture_output=True, timeout=5,
            )
            if has_wlan0.returncode == 0:
                return
            for phy, ifname in _guest_radios():
                mv = subprocess.run(['iw', 'phy', phy, 'set', 'netns', str(pid)], capture_output=True, timeout=5)
                if mv.returncode != 0:
                    continue
                if ifname != 'wlan0':
                    subprocess.run(
                        ['nsenter', '-t', str(pid), '-n', 'ip', 'link', 'set', ifname, 'down'],
                        capture_output=True, timeout=5,
                    )
                    subprocess.run(
                        ['nsenter', '-t', str(pid), '-n', 'ip', 'link', 'set', ifname, 'name', 'wlan0'],
                        capture_output=True, timeout=5,
                    )
                subprocess.run(
                    ['nsenter', '-t', str(pid), '-n', 'ip', 'link', 'set', 'wlan0', 'up'],
                    capture_output=True, timeout=5,
                )
                return
        except Exception:
            pass

    def _launch(self, row, detail, reboot=False):
        args = ['restart', '--timeout', '3'] if reboot else ['start']
        try:
            self.docker.run(args + [detail['Id']], 40)
            self._attach_virtual_wifi(detail['Id'])
        finally:
            # Lost receipts also need reconciliation before the next launch.
            self.boots.starting(row['id'], detail['Id'])
        after = self.owned(row)
        if after['Id'] != detail['Id'] or not after['State']['Running']:
            raise Fault('启动未确认，请核对这台云机的运行状态。', 502)
        return after

    def _check_instance_translation(self, spec, detail):
        # Docker starts an existing container from its immutable image, even
        # when the catalog's tag now points at another verified image.
        mode = spec.get('arm_translation')
        if not mode:
            return
        profile = self.profiles().get(spec.get('image'))
        verified = verified_translation_id(profile)
        if (not verified or detail.get('Image') != verified or profile['arm_translation'] != mode
                or str(profile['android']) != str(spec.get('android'))):
            raise Fault('当前云机镜像与 ARM64 转译实测记录不符，请重新核验', 409)
        self._check_properties(spec.get('properties', {}))

    @staticmethod
    def _check_properties(properties):
        if not isinstance(properties, dict) or len(properties) > 256:
            raise Fault('Invalid initial property map', 400)
        for key, value in properties.items():
            if (not isinstance(key, str) or not re.fullmatch(r'ro\.[A-Za-z0-9_.-]{1,120}', key)
                    or not isinstance(value, str) or len(value) > 1024 or '"' in value
                    or any(ord(c) < 32 for c in value)):
                raise Fault('Initial properties require valid read-only Android property names and strings', 400)
            # ReDroid parses argv as a single quoted kernel command line. Keep
            # bridge and ABI declarations under control of the checked profile.
            if re.fullmatch(r'ro\.(?:(?:\w+\.)?product\.cpu\.abi(?:2|list(?:32|64)?)?|zygote|'
                            r'dalvik\.vm\.(?:isa\.arm(?:64)?|native\.bridge)|enable\.native\.bridge\.exec(?:64)?)', key):
                raise Fault('CPU 架构和转译参数由镜像配置管理', 400)

    def _guest_network(self, spec, profile):
        # Leave the creation intent unchanged so a resolver change cannot turn
        # an idempotent retry into a new guest. Explicit DNS always takes priority.
        if not spec.get('dns') and self.boots.sampler and verified_gms_id(profile):
            return dict(spec, dns=self.boots.sampler.nameservers())
        return spec

    def _host_info(self, *, fresh=False, max_age=1):
        # A desktop refresh concurrently fetches heartbeat, hardware and metrics.
        # Share only the short-lived host fields; never cache inventory, admission
        # counters, container ownership or the image verification decision.
        with self.info_lock:
            if fresh or self.info_fields is None or time.monotonic() - self.info_at >= max_age:
                self.info_fields = None
                raw = self.docker.info()
                self.info_fields = {key: raw.get(key) for key in
                                    ('Architecture', 'OSType', 'KernelVersion', 'OperatingSystem', 'NCPU', 'MemTotal')}
                self.info_at = time.monotonic()
            return self.info_fields

    def _host_cpus(self):
        try:
            # CPU count is only used to size the default quota. Refresh it on
            # explicit platform checks and telemetry, not every watchdog tick.
            info = self._host_info(max_age=60)
            ncpu = info.get('NCPU') if isinstance(info, dict) else None
            return ncpu if isinstance(ncpu, int) and ncpu > 0 else None
        except Exception:
            return None

    def _create_android(self, identity, args):
        # Only new containers (including explicit rebuilds) receive a bind.
        # Docker mounts this child below its /dev tmpfs. Do not relabel host
        # files, replace /dev, or touch the mount set on a normal restart.
        mount = android_stream_mount(identity) if self.privileged and isinstance(self.docker, Docker) else []
        if mount:
            try:
                return self.docker.run(['create', *mount, *args[1:]], 60)
            except Fault as error:
                # Only a definite pre-create rejection of our optional source
                # permits a retry. Lost receipts must remain uncertain.
                if (error.code != 502 or 'invalid mount config for type "bind"' not in str(error)
                        or '/var/lib/kiloray/stream-ipc/' + identity not in str(error)):
                    raise
        return self.docker.run(args, 60)

    def _write_boot_props(self, identity, props):
        """Write read-only boot.prop for kiloray_aosp containers (avoids 4KB kernel cmdline limits)."""
        props_dir = self.root / 'boot-props'
        props_dir.mkdir(parents=True, exist_ok=True)
        path = props_dir / (identity + '.prop')
        lines = [f'{k}={v}' for k, v in sorted(props.items())]
        tmp = path.with_suffix('.tmp')
        tmp.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        tmp.chmod(0o644)
        tmp.replace(path)
        return path

    @staticmethod
    def _write_display_ctl(identity, directive, *, ipc_root='/var/lib/kiloray/stream-ipc'):
        """Signal on-demand display mode (HEADLESS / LOW_POWER / INTERACTIVE) to kiloray_aosp HWC."""
        ipc_dir = pathlib.Path(ipc_root) / identity
        if not ipc_dir.is_dir():
            return False
        ctl = ipc_dir / 'display.ctl'
        try:
            tmp = ipc_dir / '.display.ctl.tmp'
            tmp.write_text(str(directive).strip() + '\n', encoding='utf-8')
            tmp.chmod(0o644)
            tmp.replace(ctl)
            return True
        except OSError:
            return False

    def _create_args(self, identity, spec, reference, gpu, port, profile=None):
        runtime_flavor = (profile or {}).get('runtime_flavor', 'redroid')
        args = ['create', '--name', 'kiloray-' + identity,
                '--label', 'kiloray.owner=' + self.owner, '--label', 'kiloray.id=' + identity,
                '--privileged', '--pull=never', '--restart', 'no', '--network', 'bridge',
                '--memory', str(spec['memory']) + 'm',
                *container_resource_flags(spec['memory'], spec.get('cpus'), self._host_cpus()),
                '--publish', '127.0.0.1:%d:5555' % port,
                '--mount', 'type=volume,source=kiloray-data-' + identity + ',target=/data']
        if spec['cpuset']:
            args += ['--cpuset-cpus', spec['cpuset']]
        ksm_init = pathlib.Path('/opt/kiloray/kiloray-ksm-init')
        use_ksm_init = (runtime_flavor != 'kiloray_aosp' and platform.system() == 'Linux'
                        and ksm_init.is_file() and pathlib.Path('/sys/kernel/mm/ksm/run').is_file())
        if use_ksm_init:
            args += ['--mount', f'type=bind,source={ksm_init},target=/kiloray-ksm-init,readonly',
                     '--entrypoint', '/kiloray-ksm-init']
        if platform.system() == 'Linux' and (profile or {}).get('hw_accel', 'auto') != 'off':
            from image_capabilities import detect_host_hw_accel
            accel = self._detect_hw_accel() if hasattr(self, '_detect_hw_accel') else detect_host_hw_accel()
            for dev in accel.get('passthrough_devices', ()):
                args += ['--device', f'{dev}:{dev}']
            if gpu == 'host' and accel.get('mali') and accel.get('dri_render_nodes'):
                for node in accel['dri_render_nodes']:
                    args += ['--device', f'{node}:{node}']
        try:
            args += android_mounts(reference, profile)
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            reason = str(error) if isinstance(error, RuntimeError) else '请检查镜像清单与挂载文件'
            raise Fault('Android 镜像预检失败，' + reason, 503) from error
        props = dict(spec.get('properties') or {})
        for key, value in android_resource_props(spec['memory'], spec.get('cpus')).items():
            props.setdefault(key, value)
        if spec.get('template'):
            from adi_api import expand_partition_identity
            props = expand_partition_identity(props, identity)
        if gpu == 'mali':
            # Rockchip Mali Gralloc (android.hardware.graphics.allocator-V1-bifrost.so) aborts
            # if a consumer device template overwrites ro.board.platform (e.g. to gs201).
            props['ro.board.platform'] = 'rk3588'
        if gpu == 'host' and any('target=/vendor/lib64/hw/gralloc.kiloray.so,' in arg for arg in args):
            props.setdefault('ro.hardware.gralloc', 'kiloray')
        if any('target=/vendor/bin/hw/kiloray-radio-aidl-service,' in arg for arg in args):
            props.setdefault('ro.radio.noril', 'no')
        bridge_mode = spec.get('arm_translation')
        if bridge_mode in self.ARM_TRANSLATION_PROPS:
            if bridge_mode == 'ndk' and profile.get('abi64_only'):
                props.update({
                    'ro.product.cpu.abilist': 'x86_64,arm64-v8a',
                    'ro.product.cpu.abilist64': 'x86_64,arm64-v8a',
                    'ro.dalvik.vm.isa.arm64': 'x86_64',
                    'ro.enable.native.bridge.exec': '0',
                    'ro.enable.native.bridge.exec64': '0',
                    'ro.dalvik.vm.native.bridge': ARM_TRANSLATION_LIBRARIES['ndk'],
                })
            else:
                props.update(self.ARM_TRANSLATION_PROPS[bridge_mode])
        if runtime_flavor == 'kiloray_aosp':
            # Inject unlimited properties via read-only /etc/kiloray/boot.prop (zero cmdline limit).
            props.setdefault('ro.hardware.egl', 'angle' if gpu == 'guest' else 'mali')
            props['persist.vendor.display.width'] = str(spec['width'])
            props['persist.vendor.display.height'] = str(spec['height'])
            props['persist.vendor.display.fps'] = str(spec['fps'])
            props['persist.vendor.display.dpi'] = str(spec['dpi'])
            boot_prop_file = self._write_boot_props(identity, props)
            args += ['--mount', f'type=bind,source={boot_prop_file},target=/etc/kiloray/boot.prop,readonly']
            args += [reference]
            return args
        args += [reference]
        if use_ksm_init:
            # Preserve redroid's default Entrypoint flags when wrapping /init.
            args += ['qemu=1', 'androidboot.hardware=redroid']
        args += ['androidboot.use_memfd=1', 'androidboot.redroid_gpu_mode=' + gpu]
        gpu_node = (profile or {}).get('gpu_node')
        if gpu == 'host' and isinstance(gpu_node, str) and re.fullmatch(r'/dev/dri/renderD\d+', gpu_node):
            args += ['androidboot.redroid_gpu_node=' + gpu_node]
        args += ['androidboot.redroid_%s=%s' % (k, spec[k]) for k in ['width', 'height', 'fps', 'dpi']]
        if spec.get('dns'):
            args += ['androidboot.redroid_net_ndns=' + str(len(spec['dns']))]
            args += ['androidboot.redroid_net_dns%d=%s' % (index + 1, value) for index, value in enumerate(spec['dns'])]
        # ReDroid's /init parses argv like kernel cmdline (space-delimited, supporting
        # double-quoted values); wrap values containing whitespace so properties like
        # ro.build.description are not truncated at the first space.
        args += [key + '=' + ('"' + value + '"' if any(c.isspace() for c in value) else value)
                 for key, value in sorted(props.items())]
        return args

    def rename(self, identity, name):
        if not isinstance(name, str) or not 1 <= len(name) <= 128 or any(ord(c) < 32 for c in name):
            raise Fault('Invalid instance name', 400)
        with self.lock:
            if identity in self.busy_instances:
                raise Fault('Instance has an active data operation', 409)
            row = self.row(identity)
            actual = self.owned(row)
            self.db.execute('UPDATE instances SET name=? WHERE id=?', (name, identity))
            self.event(identity, 'rename', 'confirmed')
            return self.describe(self.row(identity), actual)

    def activate_stream(self, identity, created, adb_port, *, stagger=False, preview=False):
        """Restore the interactive quota before the encoder starts, without waiting for a watchdog tick."""
        with self.lock:
            row = self.row(identity)
            detail = self.owned(row)
            view = self.describe(row, detail)
            if (view['created'] != created or view['adb_port'] != adb_port or
                    not detail['State']['Running'] or identity in self.busy_instances):
                raise Fault('Stream target changed or busy', 409)
            quota = json.loads(row['spec']).get('cpus')
        was_paused = bool(detail.get('State', {}).get('Paused')) or view.get('state') == 'paused'
        if self.privileged and preview:
            if not self.scheduler.preview(identity, quota, container=detail):
                raise Fault('容器解冻失败，无法启动预览', 503)
        elif self.privileged:
            if not self.scheduler.touch(identity, quota, container=detail):
                raise Fault('容器解冻失败，无法启动投屏', 503)
            if stagger:
                # Two immediate starts, then one every 500 ms. Only the relay
                # waits, so health checks and interactive controls never queue.
                with self.lock:
                    now = time.monotonic()
                    slot = min(now + 3, max(now - .5, self.stream_start_at))
                    self.stream_start_at = slot + .5
                    view['start_delay_ms'] = max(0, round((slot - now) * 1000))
        if was_paused:
            view['state'] = 'running'
            view['status'] = 'running'
        return view

    def _stream_activity(self, row):
        """Only fresh state for this generation can affect display power or CPU."""
        try:
            record = json.loads((self.stream_dir / (row['id'] + '.json')).read_text())
            if (record['db_id'] == row['id'] and record['created'] == row['created']
                    and record['listening'] is True and 0 <= time.time() * 1000 - record['updated_at'] < 10000):
                if record.get('control_active') is True:
                    return 'active'
                if record.get('preview_active') is True or record.get('main_active') is True:
                    return 'preview'
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _observe_owned(self, rows):
        """Background checks skip vanished or replaced targets, never an entire healthy batch."""
        for offset in range(0, len(rows), 32):
            batch = rows[offset:offset + 32]
            try:
                yield from self._owned_states(batch)
            except Fault as error:
                if len(batch) > 1 and error.code not in (503, 504):
                    for row in batch:
                        try:
                            yield row, self.owned(row)
                        except Fault:
                            continue

    def reconcile_resources(self):
        """Throttle idle running Android containers to reduce host CPU contention."""
        if not self.privileged:
            return
        with self.lock:
            busy_snapshot = set(self.busy_instances)
            rows = {r['id']: r for r in self.db.execute(
                "SELECT id,created,spec FROM instances WHERE state='running'") if r['id'] not in busy_snapshot}
        parsed_specs = {i: json.loads(row['spec']) for i, row in rows.items()}
        running = {i: s.get('cpus') for i, s in parsed_specs.items()}
        power_modes = {i: s.get('power_mode', DEFAULT_POWER_MODE) for i, s in parsed_specs.items()}
        activity = {i: self._stream_activity(row) for i, row in rows.items()}
        foreground = {i for i, kind in activity.items() if kind == 'active'}
        previews = {i for i, kind in activity.items() if kind == 'preview'}

        def resolve(ids):
            # Verify both ownership labels just before transitions, and update
            # immutable IDs only. Never operate on a replacement by name.
            states = {}
            for row, d in self._observe_owned([rows[i] for i in ids]):
                if d['State']['Running']:
                    shares = d.get('HostConfig', {}).get('CpuShares')
                    if d['State'].get('Paused'):
                        idle_state = 'frozen'
                    elif shares == DEEP_IDLE_CPU_SHARES:
                        idle_state = 'deep_idle'
                    else:
                        idle_state = shares == IDLE_CPU_SHARES
                    states[row['id']] = (d['Id'], idle_state)
            with self.lock:
                return {i: state for i, state in states.items()
                        if i not in self.busy_instances and self.db.execute(
                            "SELECT 1 FROM instances WHERE id=? AND created=? AND state='running'",
                            (i, rows[i]['created'])).fetchone()}

        self.scheduler.reconcile(running, host_cpus=self._host_cpus() if None in running.values() else None,
                                 foreground=foreground, previews=previews, power_modes=power_modes,
                                 preserve=busy_snapshot, resolve=resolve)

    def acquire_task_lease(self, identity, reason='task', ttl=600.0):
        """Register an active workload lease so the scheduler protects and wakes the instance.
        Blocks the task (503) if the instance is frozen and thawing fails."""
        with self.lock:
            row = self.row(identity)
            detail = self.owned(row)
        try:
            return self.scheduler.acquire_lease(identity, reason=reason, ttl=ttl, container=detail)
        except RuntimeError as exc:
            raise Fault('容器解冻失败，已阻止任务执行', 503) from exc

    def renew_task_lease(self, identity, lease_id, ttl=600.0):
        return self.scheduler.renew_lease(identity, lease_id, ttl=ttl)

    def release_task_lease(self, identity, lease_id):
        self.scheduler.release_lease(identity, lease_id)

    def update_resources(self, identity, *, memory=None, cpus=None, power_mode=None):
        """Live-update CPU, memory, and/or scheduling power_mode without recreating the cloud phone."""
        if memory is None and cpus is None and power_mode is None:
            raise Fault('At least one of memory, cpus, or power_mode is required', 400)
        if memory is not None:
            if type(memory) is not int or not 512 <= memory <= 65536:
                raise Fault('memory must be an integer between 512 and 65536 MiB', 400)
        if cpus is not None:
            if isinstance(cpus, bool) or not isinstance(cpus, (int, float)) or not 0.25 <= float(cpus) <= 16.0:
                raise Fault('cpus must be between 0.25 and 16.0', 400)
            cpus = round(float(cpus), 2)
        if power_mode is not None:
            if not isinstance(power_mode, str) or power_mode not in POWER_MODES:
                raise Fault('Unsupported power_mode: ' + str(power_mode), 400)
        with self.lock:
            if identity in self.busy_instances:
                raise Fault('Instance has an active data operation', 409)
            row = self.row(identity)
            detail = self.owned(row)
            spec = json.loads(row['spec'])
        is_running = bool(detail.get('State', {}).get('Running'))
        is_paused = bool(detail.get('State', {}).get('Paused')) or identity in self.scheduler.frozen
        old_memory = int(spec.get('memory', 2048))
        # Validate host memory headroom BEFORE any side effect (thaw / CPU update).
        if (memory is not None and memory > old_memory and is_running
                and self.boots.sampler is not None):
            sample = self.boots.sampler.sample(fresh=True)
            avail = sample.get('mem_available')
            delta = memory - old_memory
            if avail is not None and int(avail) < RESERVE_MIB + delta:
                raise Fault(f'主机可用内存不足，无法在线扩容 {delta} MiB（当前可用 {int(avail)} MiB）', 429)
        update_args = []
        if memory is not None:
            soft_mem = max(256, int(memory * 0.5))
            # Use --memory-swap -1 so ZRAM/host swap remains enabled when resizing memory.
            update_args += ['--memory', f'{memory}m', '--memory-swap', '-1',
                            '--memory-reservation', f'{soft_mem}m']
        if cpus is not None:
            update_args += ['--cpus', f'{cpus:.2f}']
        thawed_here = False
        prev_last_active = None
        prev_active_quota = None
        if is_running and (power_mode == 'performance' or is_paused):
            with self.scheduler.lock:
                prev_last_active = self.scheduler.last_active.get(identity)
                prev_active_quota = self.scheduler.active_quota.get(identity, spec.get('cpus'))
            # Thaw with the existing CPU quota; only promote active_quota to the new `cpus` after docker update succeeds.
            if not self.scheduler.touch(identity, spec.get('cpus'), container=detail):
                raise Fault('容器解冻失败，无法应用新资源配置', 503)
            thawed_here = is_paused
        if update_args:
            try:
                self.docker.run(['update', *update_args, detail['Id']], timeout=15)
            except Exception:
                if thawed_here:
                    self.scheduler.restore_frozen(
                        identity,
                        container=detail,
                        prev_last_active=prev_last_active,
                        prev_active_quota=prev_active_quota,
                    )
                raise
        with self.lock:
            row = self.row(identity)
            spec = json.loads(row['spec'])
            if memory is not None:
                spec['memory'] = memory
            if cpus is not None:
                spec['cpus'] = cpus
            if power_mode is not None:
                spec['power_mode'] = power_mode
            self.db.execute('UPDATE instances SET spec=? WHERE id=?', (json.dumps(spec, sort_keys=True), identity))
            self.event(identity, 'update_resources', 'confirmed')
            updated_row = self.row(identity)
        if power_mode is not None:
            self.scheduler.set_power_mode(identity, power_mode)
        if is_running and (power_mode == 'performance' or cpus is not None):
            self.scheduler.touch(identity, cpus if cpus is not None else spec.get('cpus'), container=detail)
        return self.describe(updated_row, self.owned(updated_row))

    def wake_instance(self, identity):
        """Thaw a frozen (paused) cloud phone, restore active CPU quota, and return its refreshed view."""
        with self.lock:
            if identity in self.busy_instances:
                raise Fault('Instance has an active data operation', 409)
            row = self.row(identity)
            detail = self.owned(row)
            quota = json.loads(row['spec']).get('cpus')
        if not detail.get('State', {}).get('Running'):
            raise Fault('Instance is not running; start it first', 409)
        if not self.scheduler.touch(identity, quota, container=detail):
            raise Fault('容器解冻失败，无法唤醒云机', 503)
        with self.lock:
            refreshed_row = self.row(identity)
            refreshed_detail = self.owned(refreshed_row)
            return self.describe(refreshed_row, refreshed_detail)

    def probe_capabilities(self, identity):
        """Run automatic image/runtime capability probing on an owned running instance."""
        from image_capabilities import probe_container_capabilities
        with self.lock:
            row = self.row(identity)
            detail = self.owned(row)
        if not detail.get('State', {}).get('Running'):
            raise Fault('Instance must be running to probe capabilities', 409)
        if detail.get('State', {}).get('Paused') or identity in self.scheduler.frozen:
            if not self.scheduler.touch(identity, container=detail):
                raise Fault('容器解冻失败，无法探测镜像能力', 503)
        caps = probe_container_capabilities(self.docker, detail['Id'])
        return {'db_id': identity, 'image': row['image'], 'capabilities': caps}

    def recover_exited(self):
        """Recover opted-in exits. Running guests require separate framework watchdog consent."""
        if not self.privileged:
            return
        self.boots._reap()
        self.reconcile_resources()
        with self.lock:
            candidates = {r['id']: (r['created'], json.loads(r['spec']).get('framework_recover') is True) for r in self.db.execute(
                "SELECT id,created,spec FROM instances WHERE state='running'") if
                json.loads(r['spec']).get('auto_recover') is True}
        for i in list(self.framework_checks):
            if i not in candidates:
                self.framework_checks.pop(i,None)
        if not candidates:
            return
        raw = self.docker.run(['ps', '-a', '--filter', 'label=kiloray.owner=' + self.owner,
                               '--no-trunc', '--format', '{"Names":{{json .Names}},"State":{{json .State}},"ID":{{json .ID}}}'])
        probes = {}
        for line in raw.splitlines():
            item = json.loads(line)
            identity = item['Names'].removeprefix('kiloray-')
            if identity not in candidates or not item.get('ID'):
                continue
            generation, watch = candidates[identity]
            try:
                if item['State'] == 'exited':
                    self.framework_checks.pop(identity,None)
                    self._recover_one(identity,generation,item['ID'])
                elif watch and item['State'] == 'running':
                    with self.scheduler.lock:
                        sleeping = identity in self.scheduler.frozen or identity in self.scheduler.deep_idle
                    if sleeping:
                        continue
                    prev = self.framework_checks.get(identity)
                    if not prev or time.monotonic() - prev[1] >= 25:
                        probes[identity] = item['ID']
            except (Fault, OSError, ValueError, KeyError):
                # One unhealthy container must not block the rest of the host.
                continue
        rows = [{'id': i, 'created': candidates[i][0]} for i in probes]
        for row, detail in self._observe_owned(rows):
            try:
                self._probe_framework(row['id'], row['created'], probes[row['id']], detail)
            except (Fault, OSError, ValueError, KeyError):
                continue

    def _framework_status(self, cid):
        # Do not infer a hang from an unreachable Docker API or an incomplete boot.
        probe = ('[ "$(getprop sys.boot_completed)" = 1 ] || { echo starting; exit; }; '
                 'command -v timeout >/dev/null || { echo unknown; exit; }; '
                 'if ! (timeout 4 cmd activity get-current-user 2>/dev/null | grep -Eq "^[0-9]+$" '
                 '&& dumpsys -t 3 SurfaceFlinger --list 2>/dev/null | grep -q .); then '
                 'echo unavailable; exit; fi; '
                 'adbd_state=$(getprop init.svc.adbd 2>/dev/null || true); '
                 'case "$adbd_state" in stopped|restarting) echo adbd_down; exit ;; esac; '
                 'echo healthy')
        return self.docker.run(['exec',cid,'sh','-c',probe],12).strip()

    def _probe_framework(self, identity, generation, cid, detail):
        now=time.monotonic()
        prev=self.framework_checks.get(identity)
        if prev and now-prev[1]<25:
            return
        with self.lock:
            row=self.row(identity)
            if row['state'] != 'running' or row['created']!=generation or identity in self.busy_instances:
                return
        started=detail['State'].get('StartedAt')
        if not started or detail['Id']!=cid:
            return
        token=(generation,cid,started)
        status=self._framework_status(cid)
        # Arm only after a healthy reading in this exact container boot.
        if status=='healthy':
            self.framework_checks[identity]=(token,now,0)
            self.framework_anomaly_kind.pop(identity, None)
            self.watchdog.mark_healthy(identity)
        elif status in ('unavailable', 'adbd_down') and prev and prev[0]==token:
            prev_status = self.framework_anomaly_kind.get(identity)
            # Count each fault kind independently so mixed anomalies never cross-trigger recovery.
            streak = (prev[2] + 1) if prev_status == status else 1
            self.framework_checks[identity]=(token,now,streak)
            self.framework_anomaly_kind[identity]=status
            threshold = 2 if status == 'adbd_down' else 3
            if streak >= threshold:
                anom = 'adbd_unresponsive' if status == 'adbd_down' else 'framework_hung'
                self._recover_one(identity,generation,cid,started,anomaly=anom)
        else:
            self.framework_checks.pop(identity,None)
            self.framework_anomaly_kind.pop(identity, None)

    def _soft_recover_service(self, cid, anomaly):
        """Tier-1 recovery: restart stuck Android services without restarting the container."""
        try:
            if anomaly == 'adbd_unresponsive':
                out = self.docker.run(
                    ['exec', cid, '/system/bin/sh', '-c',
                     'setprop ctl.restart adbd 2>/dev/null || start adbd 2>/dev/null || true; '
                     'sleep 1; getprop init.svc.adbd 2>/dev/null || true'],
                    timeout=10,
                ).strip()
                return out == 'running'
            if anomaly == 'framework_hung':
                self.docker.run(['exec', cid, '/system/bin/sh', '-c',
                                 'setprop ctl.restart surfaceflinger 2>/dev/null || true; sleep 2'], timeout=10)
                return self._framework_status(cid) == 'healthy'
        except Exception:
            return False
        return False

    def watchdog_status(self, limit=50):
        return self.watchdog.status(limit=limit)

    def watchdog_reset(self, identity=None):
        if identity is not None and (not isinstance(identity, str) or not self.ID.fullmatch(identity)):
            raise Fault('Invalid instance id', 400)
        return self.watchdog.reset(identity)

    def _recover_one(self, identity, generation, container, hung_since_boot=None, anomaly=None):
        anomaly = anomaly or ('framework_hung' if hung_since_boot else 'container_exited')
        if self.watchdog.is_quarantined(identity):
            return
        if self.scheduler.is_protected(identity):
            return
        with self.lock:
            row = self.row(identity)
            if (row['state'] != 'running' or row['created'] != generation or identity in self.busy_instances
                    or self.db.execute("SELECT 1 FROM backup_imports WHERE instance_id=? AND status!='complete'",
                                       (identity,)).fetchone()):
                return
            spec = json.loads(row['spec'])
            if spec.get('auto_recover') is not True:
                return
            # A stop/delete with a lost acknowledgement also overrides auto-start.
            last = self.db.execute("SELECT action FROM events WHERE id=? AND action!='rename' "
                                   "ORDER BY rowid DESC LIMIT 1",
                                   (identity,)).fetchone()
            if not last or last[0] not in ('run', 'reboot', 'create', 'recreate', 'auto-recover'):
                return
            now = time.time()
            count, recent = self.db.execute(
                "SELECT count(*),max(at) FROM events WHERE id=? AND action='auto-recover' AND result='attempt' AND at>?",
                (identity, now - 900)).fetchone()
            if count >= 3:
                self.watchdog._maybe_quarantine_after_attempt(identity, anomaly)
                return
            if count and now - recent < 30 * count:
                return
            self.busy_instances.add(identity)
        try:
            with self.boots.admit(spec['memory'], identity, background=True):
                detail = self.owned(row)
                state = detail['State']
                if hung_since_boot:
                    if (not spec.get('framework_recover') or detail['Id']!=container
                            or state.get('Status')!='running' or state.get('StartedAt')!=hung_since_boot
                            or state.get('OOMKilled') is not False or state.get('Paused')
                            or self._framework_status(container) not in ('unavailable', 'adbd_down')):
                        return
                elif (detail['Id'] != container or state.get('Status') != 'exited'
                        or state.get('Running') is not False or state.get('OOMKilled') is not False
                        or type(state.get('ExitCode')) is not int or state['ExitCode'] in (0, 143)):
                    return
                self._check_instance_translation(spec, detail)
                attempt_recorded = [False]
                def _record_attempt():
                    if not attempt_recorded[0]:
                        attempt_recorded[0] = True
                        with self.lock:
                            self.event(identity, 'auto-recover', 'attempt')
                def _tier1(_ident, _anom):
                    if not hung_since_boot:
                        return False
                    _record_attempt()
                    return self._soft_recover_service(container, _anom)
                def _tier2(_ident, _anom):
                    _record_attempt()
                    self._launch(row, detail, reboot=bool(hung_since_boot))
                    self.framework_checks.pop(identity, None)
                    with self.lock:
                        self.event(identity, 'auto-recover', 'framework-restarted' if hung_since_boot else 'confirmed')
                    return True
                res = self.watchdog.handle_anomaly(
                    identity,
                    anomaly,
                    is_protected=self.scheduler.is_protected(identity),
                    is_frozen=bool(state.get('Paused')),
                    is_busy=False,
                    bypass_backoff=True,
                    on_tier1=_tier1 if hung_since_boot else None,
                    on_tier2=_tier2,
                )
                if res.get('tier') == 1 and res.get('outcome') == 'recovered':
                    self.framework_checks.pop(identity, None)
                    with self.lock:
                        self.event(identity, 'auto-recover', 'tier1-service-recovered')
        finally:
            with self.lock:
                self.busy_instances.discard(identity)

    def action(self, action, identities):
        if action not in ('run', 'stop', 'reboot', 'delete'):
            raise Fault('Unsupported lifecycle action', 400)
        if not isinstance(identities, list) or not 1 <= len(identities) <= 32 or len(set(identities)) != len(identities):
            raise Fault('db_ids must contain 1..32 unique IDs', 400)
        with self.lock:
            # Validate all ownership before performing any operation.
            rows, deleted = [], []
            for identity in identities:
                if not isinstance(identity, str) or not self.ID.fullmatch(identity):
                    raise Fault('Invalid instance ID', 400)
                if identity in self.busy_instances:
                    raise Fault('Instance has an active data operation', 409)
                restore = self.db.execute('SELECT status FROM backup_imports WHERE instance_id=?', (identity,)).fetchone()
                if action in ('run', 'reboot') and restore and restore['status'] != 'complete':
                    raise Fault('Restore is incomplete; starting this instance is refused', 409)
                stored = self.db.execute('SELECT * FROM instances WHERE id=?', (identity,)).fetchone()
                if action == 'delete' and stored and stored['state'] == 'deleted':
                    deleted.append(dict(self.describe(stored), state='deleted', status='deleted'))
                else:
                    rows.append(self.row(identity))
            targets = self._owned_states(rows)
            if action in ('run', 'reboot'):
                self.busy_instances.update(identities)
            else:
                return self._stop_or_delete(action, targets, deleted)

        result = []
        try:
            for row, original in targets:
                identity = row['id']
                if action == 'run' and original['State']['Running']:
                    result.append(self.describe(row, original))
                    continue
                with self.boots.admit(json.loads(row['spec'])['memory'], identity):
                    with self.lock:
                        current = self.row(identity)
                        if current['created'] != row['created']:
                            raise Fault('启动前云机已被替换', 409)
                        self.event(identity, action, 'intent-recorded')
                    detail = self.owned(current)
                    if detail['Id'] != original['Id']:
                        raise Fault('启动前容器已被替换', 409)
                    self._check_instance_translation(json.loads(current['spec']), detail)
                    after = self._launch(current, detail, reboot=action == 'reboot')
                    self.scheduler.touch(identity, json.loads(current['spec']).get('cpus'), container=after)
                    with self.lock:
                        self.db.execute('UPDATE instances SET state=? WHERE id=?', (after['State']['Status'], identity))
                        self.event(identity, action, 'confirmed')
                        result.append(self.describe(current, after))
            return {'count': len(result), 'list': result}
        except Fault as error:
            if result:
                raise Fault(f'已确认 {len(result)}/{len(targets)} 台。{error}', error.code) from error
            raise
        finally:
            with self.lock:
                self.busy_instances.difference_update(identities)

    def _stop_or_delete(self, action, targets, deleted):
        result = []
        if action == 'delete':
            running = [(row, d) for row, d in targets if d['State']['Running']]
            if running:
                for row, _ in running:
                    self.event(row['id'], 'delete-stop', 'intent-recorded')
                try:
                    self.docker.run(['stop', '--timeout', '3'] + [d['Id'] for _, d in running], 15)
                except Fault as error:
                    if error.code != 504:
                        raise
                    # The CLI can time out after the daemon finished stopping.
                    # Reconcile below. Never repeat stop or remove an unknown ID.
            confirmed = self._owned_states([row for row, _ in targets])
            for (_, original), (_, actual) in zip(targets, confirmed):
                if actual['Id'] != original['Id'] or actual['State']['Running'] is not False:
                    raise Fault('Original instance did not stop; deletion not confirmed')
        for row, d in targets:
            self.event(row['id'], action, 'intent-recorded')
            args = ['rm', d['Id']] if action == 'delete' else ['stop', '--timeout', '3', d['Id']]
            self.docker.run(args, 40)
            self.boots.stopped(row['id'])
            self.scheduler.forget(row['id'])
            if action == 'delete':
                self.db.execute("UPDATE instances SET state='deleted' WHERE id=?", (row['id'],))
                view = dict(self.describe(row), state='deleted', status='deleted')
                # Named /data volume is retained; no --volumes or host path deletion.
            else:
                after = self.owned(row)
                state = 'stopped' if action == 'stop' else after['State']['Status']
                self.db.execute('UPDATE instances SET state=? WHERE id=?', (state, row['id']))
                view = self.describe(self.row(row['id']), after)
            self.event(row['id'], action, 'confirmed')
            result.append(view)
        result += deleted
        return {'count': len(result), 'list': result}

    def reclaim_disk(self):
        """Reclaim Docker volumes belonging to confirmed-deleted Android instances and stale capacity probes."""
        with self.lock:
            deleted_ids = [
                r['id'] for r in self.db.execute("SELECT id FROM instances WHERE state='deleted'").fetchall()
            ]
            active_ids = {
                r['id'] for r in self.db.execute("SELECT id FROM instances WHERE state!='deleted'").fetchall()
            }
        existing_vols = set()
        try:
            out = self.docker.run(['volume', 'ls', '--format', '{{.Name}}'], 15)
            existing_vols = {line.strip() for line in out.splitlines() if line.strip()}
        except Fault:
            return {'removed_volumes': [], 'failed_volumes': [], 'reclaimed_count': 0}

        candidates = []
        for identity in deleted_ids:
            vol = 'kiloray-data-' + identity
            if vol in existing_vols and identity not in active_ids:
                candidates.append(vol)
        for vol in sorted(existing_vols):
            if vol.startswith('kiloray-capacity-'):
                candidates.append(vol)

        removed, failed = [], []
        for vol in candidates:
            try:
                self.docker.run(['volume', 'rm', '-f', vol], 20)
                removed.append(vol)
            except Fault:
                failed.append(vol)
        return {'removed_volumes': removed, 'failed_volumes': failed, 'reclaimed_count': len(removed)}

    def shell(self, identity, command):
        if not isinstance(command, str) or not 0 < len(command) <= 65536 or '\0' in command:
            raise Fault('Invalid Android command', 400)
        with self.lock:
            row = self.row(identity)
            created = row['created']
            d = self.owned(row)
            if not d['State']['Running']:
                raise Fault('Instance not running', 201)
            spec_cpus = json.loads(row['spec']).get('cpus')
        # The wall captures a PNG periodically. This is observation, not input:
        # it must not keep every visible idle guest at foreground CPU shares.
        if command.strip() == 'screencap -p | base64':
            if self.privileged:
                self.scheduler.preview(identity, spec_cpus, container=d)
        else:
            self.scheduler.touch(identity, spec_cpus, container=d)
        # A slow guest command must not hold the host-wide SQLite/lifecycle lock.
        # Execute only the captured immutable Docker ID, then recheck generation.
        marker = '__KILORAY_EXIT_' + uuid.uuid4().hex + '__='
        script = command + '\n'
        wrapped = '/system/bin/sh -c ' + self.quote(script) + ' 2>&1; r=$?; printf "\\n' + marker + '%s\\n" "$r"'
        output = self.docker.run(['exec', d['Id'], '/system/bin/sh', '-c', wrapped], 30)
        with self.lock:
            current = self.row(identity)
            if current['created'] != created or self.owned(current)['Id'] != d['Id']:
                raise Fault('Instance generation changed during execution', 409)
        match = re.search(r'\n' + re.escape(marker) + r'(\d+)\n?$', output)
        if not match:
            raise Fault('Android execution receipt missing', 502)
        text = output[:match.start()]
        return {'exit_code': int(match.group(1)), 'stdout': text, 'stderr': '', 'message': text,
                'truncated': False, 'max_output_bytes': 2 * 1024**2}

    @staticmethod
    def quote(text):
        return "'" + text.replace("'", "'\"'\"'") + "'"

    def storage_info(self):
        """Probe the actual default Docker named-volume filesystem, not Mac disk size."""
        with self.storage_lock:
            if self.storage_cache and time.monotonic() - self.storage_cache[0] < 15:
                return self.storage_cache[1]
            image_id = self._probe_image_id()
            # This short-lived, unprivileged utility has no network or account data.
            # All created /data volumes use this same default local volume driver.
            # Android 10+ APEX images resolve /system/bin/linker64 through /apex,
            # which is unmounted when bypassing /init; use bootstrap/linker64 first.
            base = ['run', '--rm', '--network', 'none', '--read-only',
                '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--pids-limit', '32',
                '--memory', '64m', '--label', 'kiloray.probe=' + self.owner,
                '--mount', 'type=volume,source=kiloray-capacity-' + self.owner + ',target=/data,readonly']
            try:
                text = self.docker.run(base + ['--entrypoint', '/system/bin/bootstrap/linker64',
                    image_id, '/system/bin/df', '-Pk', '/data'], 15)
            except Fault:
                text = self.docker.run(base + ['--entrypoint', '/system/bin/df', image_id, '-Pk', '/data'], 15)
            # Toybox df may print another bind mount sharing the same block device
            # (e.g. /etc/hosts on /dev/vda1) even when queried specifically for /data.
            matches = re.findall(r'^\S+\s+(\d+)\s+(\d+)\s+(\d+)\s+\d+%\s+/\S*\s*$', text, re.M)
            if len(matches) != 1:
                raise Fault('Docker volume capacity probe did not return a valid reading', 502)
            total, used, available = [int(value) * 1024 for value in matches[0]]
            if total <= 0 or used > total or available > total:
                raise Fault('Docker volume capacity reading is inconsistent', 502)
            staging = shutil.disk_usage(self.root)
            result = {'scope': 'default-local-docker-data-volume', 'total_bytes': total,
                      'used_bytes': used, 'available_bytes': available,
                      'used_percent': 100 * (total - available) / total,
                      'backup_staging_available_bytes': staging.free}
            self.storage_cache = (time.monotonic(), result)
            return result

    def _probe_image_id(self):
        profile = next((p for p in self.profiles().values() if p.get('validated') and selectable_profile(p)), None)
        if profile is None:
            raise Fault('A validated local image is required for volume operations', 503)
        images = json.loads(self.docker.run(['image', 'inspect', profile['reference']]))
        image_id = images[0]['Id'] if images else ''
        if (not re.fullmatch(r'sha256:[a-f0-9]{64}', image_id)
                or profile.get('image_id') is not None and image_id != profile['image_id']):
            raise Fault('Probe image identity is unavailable', 503)
        return image_id

    def recreate(self, identity, properties=None, template=None, image=None, wipe_data=False, start=True, expected_stopped_generation=None):
        """Admit a replacement before removing the original container."""
        with self.lock:
            prior = self.row(identity)
        admission = self.boots.admit(json.loads(prior['spec'])['memory'], identity) if start else nullcontext()
        with admission:
            return self._recreate(identity, properties, template, image, wipe_data, start,
                                  expected_stopped_generation, prior['created'])

    def _recreate(self, identity, properties, template, image, wipe_data, start, expected_stopped_generation, original):
        with self.lock:
            if self.row(identity)['created'] != original:
                raise Fault('Cloud generation changed while waiting to rebuild', 409)
            if identity in self.busy_instances:
                raise Fault('Instance has an active data operation', 409)
            row = self.row(identity)
            actual = self.owned(row)
            if expected_stopped_generation is not None:
                if row['created'] != expected_stopped_generation or actual['State']['Running']:
                    raise Fault('Stopped instance generation changed', 409)
                if wipe_data or properties is not None or template is not None or image is not None:
                    raise Fault('Preserving rebuild cannot change data or image settings', 400)
            spec = json.loads(row['spec'])
            profile_key = image or spec.get('image') or next(
                (k for k, v in self.profiles().items() if v['reference'] == row['image']), 'redroid16')
            profile = self.profiles().get(profile_key)
            if not profile or profile.get('disabled'):
                raise Fault('Image profile not configured', 400)
            if image is not None and image != spec.get('image'):
                spec.pop('expected_gms_image_id', None)
            creation_image = self._creation_image(profile_key, profile, spec.get('expected_gms_image_id'))
            merged_props = dict(spec.get('properties') or {})
            if properties is not None:
                self._check_properties(properties)
                merged_props.update(properties)
            self._check_properties(merged_props)
            spec['properties'] = merged_props
            if template is not None:
                spec['template'] = template
            if spec.get('template') is not None and (not isinstance(spec['template'], dict)
                    or str(spec['template'].get('aosp_version')) != str(profile['android'])):
                raise Fault('机型模板与目标镜像的 Android 版本不一致', 409)
            spec['image'] = profile_key
            spec['android'] = profile['android']
            spec['initialization_required'] = False
            if profile.get('arm_translation'):
                spec['arm_translation'] = profile['arm_translation']
            else:
                spec.pop('arm_translation', None)
            self.busy_instances.add(identity)
        try:
            args = self._create_args(identity, self._guest_network(spec, profile), creation_image,
                                     profile.get('gpu', 'guest'), row['port'], profile)
            if actual['State']['Running']:
                self.docker.run(['stop', '--timeout', '3', actual['Id']], 20)
            self.docker.run(['rm', actual['Id']], 20)
            self.boots.stopped(identity)
            self.scheduler.forget(identity)
            if wipe_data:
                self.docker.run(['volume', 'rm', '-f', 'kiloray-data-' + identity], 30)
            self._create_android(identity, args)
            with self.lock:
                born = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')
                canonical = json.dumps(spec, sort_keys=True)
                self.db.execute('UPDATE instances SET image=?, created=?, spec=?, state=? WHERE id=?',
                                (profile['reference'], born, canonical, 'stopped', identity))
                fresh = self.row(identity)
                self.db.commit()
            detail = self.owned(fresh)
            if start:
                detail = self._launch(fresh, detail)
            with self.lock:
                if start:
                    self.db.execute('UPDATE instances SET state=? WHERE id=?', (detail['State']['Status'], identity))
                self.event(identity, 'recreate', 'wipe=%s start=%s' % (bool(wipe_data), bool(start)))
                return self.describe(self.row(identity), detail)
        finally:
            with self.lock:
                self.busy_instances.discard(identity)

    def reset(self, identities):
        if not isinstance(identities, list) or not 1 <= len(identities) <= 32 or len(set(identities)) != len(identities):
            raise Fault('db_ids must contain 1..32 unique IDs', 400)
        rows = [self.recreate(identity, wipe_data=True, start=True) for identity in identities]
        return {'list': rows, 'db_ids': [r['db_id'] for r in rows]}

    def clone(self, body):
        source_id = body.get('db_id')
        if not isinstance(source_id, str) or not re.fullmatch(r'KILO[A-F0-9]{20}', source_id):
            raise Fault('Valid source db_id is required', 400)
        prefix = str(body.get('user_name') or '').strip()
        if not 1 <= len(prefix) <= 100 or any(ord(c) < 32 for c in prefix):
            raise Fault('Invalid user_name', 400)
        count = self.integer(body, 'count', 1, 1, 16)
        update_prop = bool(body.get('update_prop', True))
        bool_start = bool(body.get('bool_start', False))
        with self.lock:
            if source_id in self.busy_instances:
                raise Fault('Source instance has an active data operation', 409)
            src_row = self.row(source_id)
            src_detail = self.owned(src_row)
            src_spec = json.loads(src_row['spec'])
            self._check_instance_translation(src_spec, src_detail)
            self.busy_instances.add(source_id)
        if not hasattr(self, '_clone_jobs'):
            self._clone_jobs = []
        job = {'job_id': 'clone-' + uuid.uuid4().hex[:12], 'source_id': source_id, 'status': 'running',
               'total': count, 'completed': 0, 'created_ids': [], 'started_at': time.time(), 'finished_at': None}
        self._clone_jobs.insert(0, job)
        del self._clone_jobs[20:]
        created_rows = []
        was_running = bool(src_detail['State']['Running'])

        def restore_source():
            nonlocal was_running
            if was_running:
                was_running = False
                with self.boots.admit(src_spec['memory'], source_id):
                    current = self.owned(src_row)
                    if current['Id'] != src_detail['Id']:
                        raise Fault('Clone source changed before restart', 409)
                    if not current['State']['Running']:
                        self._launch(src_row, current)

        try:
            if was_running:
                self.docker.run(['stop', '--timeout', '5', src_detail['Id']], 25)
                self.boots.stopped(source_id)
            image_id = self._probe_image_id()
            for index in range(count):
                name = prefix if count == 1 else '%s-clone-%d' % (prefix, index + 1)
                new_props = dict(src_spec.get('properties') or {})
                if update_prop:
                    new_props['ro.serialno'] = uuid.uuid4().hex[:16].upper()
                req = {'image': src_spec.get('image') or next(
                           (k for k, v in self.profiles().items() if v['reference'] == src_row['image']), 'redroid16'),
                       'name': name, 'width': src_spec['width'], 'height': src_spec['height'],
                       'fps': src_spec['fps'], 'dpi': src_spec['dpi'], 'memory': src_spec['memory'],
                       'cpuset': src_spec.get('cpuset', ''), 'dns': src_spec.get('dns', []),
                       'properties': new_props, 'template': src_spec.get('template'),
                       'remark': src_spec.get('remark', ''), 'bool_start': False}
                res = self.create(req, 'clone-%s-%d-%s' % (source_id, index, uuid.uuid4().hex[:8]))
                new_id = res['db_id']
                self._clone_volume('kiloray-data-' + source_id, 'kiloray-data-' + new_id, image_id)
                with self.lock:
                    row = self.row(new_id)
                    created_rows.append(self.describe(row, self.owned(row)))
                job['completed'] += 1
                job['created_ids'].append(new_id)
            # Restore the original before the copies can consume its memory.
            restore_source()
            if bool_start:
                created_rows = self.action('run', job['created_ids'])['list']
            job['status'] = 'completed'
            return {'job_id': job['job_id'], 'list': created_rows, 'db_ids': job['created_ids']}
        except Exception as error:
            job['status'] = 'failed'
            job['error'] = str(error)
            raise
        finally:
            try:
                restore_source()
            finally:
                job['finished_at'] = time.time()
                with self.lock:
                    self.busy_instances.discard(source_id)

    def _read_templates(self):
        if not self.templates_file.exists():
            return {}
        try:
            data = json.loads(self.templates_file.read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_templates(self, data):
        tmp = self.templates_file.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
        tmp.replace(self.templates_file)

    @staticmethod
    def _template_volume_name(image_id):
        return 'kiloray-tpl-' + hashlib.sha256(str(image_id).encode()).hexdigest()[:16]

    def _template_for_image(self, image_id, *, architecture=None, android_version=None):
        entry = self._read_templates().get(image_id)
        if not isinstance(entry, dict):
            return None
        if architecture is not None and entry.get('architecture') and entry.get('architecture') != architecture:
            return None
        if android_version is not None and entry.get('android') and str(entry.get('android')) != str(android_version):
            return None
        return entry.get('volume')

    def _forget_template(self, image_id):
        with self.lock:
            data = self._read_templates()
            if image_id in data:
                data.pop(image_id, None)
                self._write_templates(data)

    def _clone_volume(self, source_volume, target_volume, image_id, *, strip_identity=False):
        copy_base = ['run', '--rm', '--network', 'none', '--pids-limit', '64', '--memory', '128m',
                     '--label', 'kiloray.probe=' + self.owner,
                     '--mount', 'type=volume,source=' + source_volume + ',target=/src,readonly',
                     '--mount', 'type=volume,source=' + target_volume + ',target=/dst']
        if strip_identity:
            # Fail fast (`set -e`, no `|| true`): any copy or key/identity cleanup error must
            # abort template cloning so `create()` cleans up `/dst` and falls back to a fresh boot.
            script = (
                'set -e; '
                'cp -a /src/. /dst/; '
                'rm -rf /dst/system/users/0/settings_ssaid.xml '
                '/dst/misc/adb /dst/misc/keystore /dst/misc/vold '
                '/dst/misc/keychain /dst/system_de/0/accounts_de.db* '
                '/dst/property/persistent_properties '
                '/dst/tombstones/* /dst/anr/*'
            )
            try:
                self.docker.run(copy_base + ['--entrypoint', '/system/bin/bootstrap/linker64', image_id,
                                             '/system/bin/sh', '-c', script], 180)
            except Fault:
                self.docker.run(copy_base + ['--entrypoint', '/system/bin/sh', image_id,
                                             '-c', script], 180)
            return
        try:
            self.docker.run(copy_base + ['--entrypoint', '/system/bin/bootstrap/linker64', image_id,
                                         '/system/bin/cp', '-a', '/src/.', '/dst/'], 180)
        except Fault:
            self.docker.run(copy_base + ['--entrypoint', '/system/bin/cp', image_id,
                                         '-a', '/src/.', '/dst/'], 180)

    def template_status(self):
        return {'templates': self._read_templates()}

    def delete_template(self, profile_name):
        profiles = self.profiles()
        if profile_name not in profiles:
            raise Fault('Unknown image profile: ' + str(profile_name), 404)
        image_id = profiles[profile_name].get('image_id') or profiles[profile_name].get('reference')
        vol = self._template_for_image(image_id)
        self._forget_template(image_id)
        if vol:
            with suppress(Fault):
                self.docker.run(['volume', 'rm', '-f', vol], 30)
        return {'deleted': bool(vol), 'profile': profile_name, 'volume': vol}

    def prewarm_template(self, profile_name, *, boot_timeout=150):
        """Boot a clean probe container once on a fresh unique volume to capture an atomic Golden /data template."""
        if not self.privileged:
            raise Fault('Android runtime not enabled', 503)
        profiles = self.profiles()
        if profile_name not in profiles:
            raise Fault('Unknown image profile: ' + str(profile_name), 404)
        profile = profiles[profile_name]
        image_id = profile.get('image_id') or profile.get('reference')
        # Always allocate a fresh unique volume per prewarm so a locked/busy old template volume
        # can never be silently reused; atomically swap the pointer only after clean capture.
        vol_name = self._template_volume_name(image_id) + '-' + uuid.uuid4().hex[:6]
        probe_name = 'kiloray-tpl-probe-' + uuid.uuid4().hex[:10]
        spec = {'width': 720, 'height': 1280, 'fps': 30, 'dpi': 320, 'memory': 2048,
                'cpuset': '', 'dns': [], 'properties': {}, 'arm_translation': profile.get('arm_translation')}
        args = self._create_args('TPL' + uuid.uuid4().hex[:17].upper(), spec, image_id,
                                 profile.get('gpu', 'guest'), 0, profile)
        patched = []
        skip_next = False
        for idx, token in enumerate(args):
            if skip_next:
                skip_next = False
                continue
            if token == '--name':
                patched += ['--name', probe_name]
                skip_next = True
            elif token == '--publish':
                skip_next = True
            elif token == '--mount' and idx + 1 < len(args) and ',target=/data' in args[idx + 1]:
                patched += ['--mount', 'type=volume,source=' + vol_name + ',target=/data']
                skip_next = True
            else:
                patched.append(token)
        cid = self.docker.run(patched, 60).strip()
        try:
            self.docker.run(['start', cid], 30)
            deadline = time.monotonic() + boot_timeout
            booted = False
            while time.monotonic() < deadline:
                try:
                    if self.docker.run(['exec', cid, '/system/bin/getprop', 'sys.boot_completed'], 4).strip() == '1':
                        booted = True
                        break
                except Fault:
                    pass
                time.sleep(1.5)
            if not booted:
                raise Fault('Golden /data template pre-warm timed out waiting for boot', 504)
            self._optimize_booted_guest('template', cid)
            self.docker.run(['stop', '--timeout', '10', cid], 30)
        except Exception:
            with suppress(Fault):
                self.docker.run(['rm', '-f', cid], 20)
            with suppress(Fault):
                self.docker.run(['volume', 'rm', '-f', vol_name], 20)
            raise
        with suppress(Fault):
            self.docker.run(['rm', '-f', cid], 20)
        with self.lock:
            data = self._read_templates()
            old_vol = (data.get(image_id) or {}).get('volume') if isinstance(data.get(image_id), dict) else None
            data[image_id] = {
                'profile': profile_name,
                'volume': vol_name,
                'architecture': profile.get('architecture'),
                'android': str(profile.get('android', '')),
                'created_at': time.time(),
            }
            self._write_templates(data)
        if old_vol and old_vol != vol_name:
            with suppress(Fault):
                self.docker.run(['volume', 'rm', '-f', old_vol], 20)
        return {
            'profile': profile_name,
            'image_id': image_id,
            'architecture': profile.get('architecture'),
            'android': str(profile.get('android', '')),
            'volume': vol_name,
            'ready': True,
        }

    def clone_status(self):
        jobs = getattr(self, '_clone_jobs', [])
        return {'jobs': jobs, 'running': any(j['status'] == 'running' for j in jobs)}

    def build_image_recipe(self, kit_dir):
        from image_builder import build_recipe
        with self.image_operation():
            return build_recipe(self, kit_dir)

    def import_image_tar(self, tar_path, name=None, android_version='16', arm_translation=None):
        if not isinstance(tar_path, (str, pathlib.Path)) or (name is not None and not isinstance(name, str)):
            raise Fault('Invalid image archive or profile name', 400)
        p = pathlib.Path(tar_path)
        if not p.is_file() or p.stat().st_size <= 0:
            raise Fault('Image archive file is missing or empty', 400)
        if not re.fullmatch(r'[1-9][0-9]?', str(android_version)):
            raise Fault('Android version must be an integer from 1 to 99', 400)
        if arm_translation not in (None, '') and (
                not isinstance(arm_translation, str) or arm_translation not in self.ARM_TRANSLATION_PROPS):
            raise Fault('Unsupported arm_translation mode', 400)
        if arm_translation and not translation_supported(arm_translation, android_version):
            raise Fault('该转译组件不支持所选 Android 版本', 400)
        # Resolve the key before Docker load can change a tag. The gateway also
        # supplies the archive stem when no explicit profile name was chosen.
        key = re.sub(r'[^A-Za-z0-9_.-]+', '-', name or p.stem)[:64].strip('-') or ('imported-' + uuid.uuid4().hex[:8])
        with self.image_operation():
            profiles = self.profiles()
            if key in profiles:
                raise Fault('Image profile name already exists', 409)
            out = self.docker.run(['load', '-i', str(p)], 600)
            refs = re.findall(r'Loaded image(?:\s+ID)?:\s+(\S+)', out)
            if not refs:
                raise Fault('Docker load did not report any loaded image', 502)
            ref = refs[-1]
            try:
                inspected = json.loads(self.docker.run(['image', 'inspect', ref]))
            except json.JSONDecodeError as error:
                raise Fault('Docker returned invalid image metadata', 502) from error
            info = inspected[0] if isinstance(inspected, list) and inspected else None
            architecture = info.get('Architecture') if isinstance(info, dict) else None
            if not isinstance(architecture, str) or not architecture:
                raise Fault('Docker did not report an image architecture', 502)
            image_id = info.get('Id')
            if (not isinstance(image_id, str) or not re.fullmatch(r'sha256:[a-f0-9]{64}', image_id)
                    or len(inspected) != 1):
                raise Fault('Docker did not report a unique image ID', 502)
            arch = {'aarch64': 'arm64', 'amd64': 'x86_64'}.get(architecture, architecture)
            if info.get('Os') != 'linux' or arch not in ('x86_64', 'arm64'):
                raise Fault('仅支持 Linux x86_64 或 ARM64 镜像', 409)
            self._check_image_platform(arch, arm_translation)
            entry = {'reference': ref, 'image_id': image_id, 'architecture': arch, 'android': str(android_version),
                     'gpu': 'guest', 'validated': False, 'imported': True}
            from image_defaults import read_image_defaults
            defaults = read_image_defaults(info, str(android_version))
            if defaults:
                entry['kiloray_defaults'] = defaults
            if arm_translation:
                entry['arm_translation'] = arm_translation
            profiles[key] = entry
            self._write_profiles(profiles)
        return {'name': key, 'reference': ref, 'image_id': image_id, 'architecture': arch,
                'android': str(android_version), 'arm_translation': entry.get('arm_translation'), 'imported': True}

    def prune_images(self, images=None):
        removed = []
        if images:
            for item in images:
                if not isinstance(item, str) or not re.fullmatch(r'[A-Za-z0-9_.:/@-]{1,256}', item):
                    raise Fault('Invalid image identifier', 400)
                self.docker.run(['image', 'rm', item], 60)
                removed.append(item)
            return {'removed': removed, 'pruned': True}
        out = self.docker.run(['image', 'prune', '-f'], 60)
        return {'removed': removed, 'pruned': True, 'output': out.strip()}

    def _host_adb_pubkey(self):
        """Return the stream-relay host ADB public key line, deriving it via `adb pubkey` if needed."""
        adb_dir = self.stream_dir.parent / 'adb' / '.android'
        pub_file = adb_dir / 'adbkey.pub'
        key_file = adb_dir / 'adbkey'
        raw = ''
        try:
            if pub_file.is_file():
                raw = pub_file.read_text(encoding='utf-8', errors='ignore').strip()
            elif key_file.is_file():
                adb_bin = shutil.which('adb')
                if adb_bin:
                    out = subprocess.run(
                        [adb_bin, 'pubkey', str(key_file)],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        text=True, timeout=5, check=False,
                    )
                    if out.returncode == 0:
                        raw = out.stdout.strip()
        except Exception:
            return ''
        line = raw.splitlines()[0].strip() if raw else ''
        if not line or any(ord(ch) < 0x20 or ord(ch) > 0x7e for ch in line):
            return ''
        return line

    def _ensure_guest_adb_auth(self, cid):
        """Authorize the host stream-relay ADB key inside ro.adb.secure=1 guests (e.g. LineageOS/RK3588)."""
        pubkey = self._host_adb_pubkey()
        if not pubkey:
            return False
        script = (
            'if [ "$(getprop ro.adb.secure)" = "1" ] && [ -n "$KILORAY_ADB_PUB" ]; then '
            'mkdir -p /data/misc/adb && '
            'grep -qxF "$KILORAY_ADB_PUB" /data/misc/adb/adb_keys 2>/dev/null || '
            '{ printf "%s\\n" "$KILORAY_ADB_PUB" >> /data/misc/adb/adb_keys && '
            'chown 1000:2000 /data/misc/adb/adb_keys 2>/dev/null || true; '
            'chmod 640 /data/misc/adb/adb_keys 2>/dev/null || true; '
            'setprop ctl.restart adbd 2>/dev/null || true; }; fi'
        )
        try:
            self.docker.run(
                ['exec', '-e', 'KILORAY_ADB_PUB=' + pubkey, cid, '/system/bin/sh', '-c', script],
                timeout=8,
            )
            return True
        except Exception:
            return False

    def _optimize_booted_guest(self, identity, cid):
        """Apply universal low-overhead guest settings once Android finishes boot."""
        try:
            self.docker.run(['exec', cid, '/system/bin/sh', '-c', UNIVERSAL_BOOT_OPTIMIZE_SCRIPT], timeout=8)
        except Exception:
            pass
        self._ensure_guest_adb_auth(cid)

    def _freeze_guest(self, cid):
        """Freeze a deep-idle container via cgroup.freeze (0% CPU, cold RAM compressed to zRAM)."""
        self.docker.run(['pause', cid], timeout=8)

    def _thaw_guest(self, cid):
        """Thaw a frozen container before restoring CPU quota or handling user/API traffic."""
        self.docker.run(['unpause', cid], timeout=8)

    def _deep_idle_guest(self, cid):
        """Sleep only a lit display and remember ownership in this boot's /dev."""
        # The directory contains no data and vanishes on container restart.
        # Never unlock, or wake a display that the operator already switched off.
        self.docker.run(
            ['exec', cid, '/system/bin/sh', '-c',
             'if dumpsys power | grep "mWakefulness=Awake" >/dev/null && '
             'mkdir -m 700 /dev/.kiloray-auto-idle 2>/dev/null; then '
             'input keyevent 223 >/dev/null 2>&1 && '
             'dumpsys deviceidle force-idle >/dev/null 2>&1 || true; fi; '
             'am send-trim-memory --all RUNNING_CRITICAL >/dev/null 2>&1 || true'],
            timeout=6,
        )

    def _wake_guest(self, cid):
        """Release our own Doze request before mirroring the first frame."""
        self.docker.run(
            ['exec', cid, '/system/bin/sh', '-c',
             'test -d /dev/.kiloray-auto-idle || exit 0; '
             'dumpsys deviceidle unforce >/dev/null 2>&1 || true; '
             'input keyevent 224 >/dev/null 2>&1 || exit 1; '
             'sleep 0.2; '
             'dumpsys power | grep "mWakefulness=Awake" >/dev/null && rmdir /dev/.kiloray-auto-idle'],
            timeout=6,
        )

    def host_metrics(self):
        from image_capabilities import detect_host_hw_accel
        info = self._host_info()
        with self.lock:
            running_count = self.db.execute("SELECT COUNT(*) FROM instances WHERE state='running'").fetchone()[0]
        accel = self._detect_hw_accel() if hasattr(self, '_detect_hw_accel') else detect_host_hw_accel()
        return {'kernel_version': info.get('KernelVersion'), 'os_version': info.get('OperatingSystem'),
                'ncpu': info.get('NCPU'), 'mem_total_bytes': info.get('MemTotal'),
                'architecture': info.get('Architecture'),
                'hw_accel': accel,
                **self.boots.metrics(running_count=running_count, host_cpus=info.get('NCPU')),
                **self.scheduler.metrics()}

    def diagnostics(self):
        from image_capabilities import detect_host_hw_accel
        try:
            info = self._host_info()
            docker = {'available': True, 'architecture': info.get('Architecture'), 'os': info.get('OSType')}
        except (Fault, OSError) as e:
            docker = {'available': False, 'error': str(e)}
        accel = self._detect_hw_accel() if hasattr(self, '_detect_hw_accel') else detect_host_hw_accel()
        return {'docker': docker, 'android_runtime_enabled': self.privileged,
                'device_path_probe_scope': 'controller-host-not-docker-guest',
                'binderfs': os.path.exists('/dev/binderfs'), 'binfmt_misc': os.path.exists('/proc/sys/fs/binfmt_misc'),
                'mali': accel['mali'],
                'rga': accel['rga'],
                'dri': os.path.exists('/dev/dri'), 'mpp': accel['mpp'],
                'hw_accel': accel,
                'profiles': self.profiles(), 'hardware_runtime_verified': False}
