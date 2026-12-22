"""Independent Android control API. All transport is to an owned guest over ADB.

No vendor HTTP service, host command endpoint, or fabricated HAL state is used.
The supported list is generated from the actual registered implementations.
"""
import base64
import hashlib
import io
import json
import os
import pathlib
import platform
import re
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager, suppress
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo
from android_errors import AndroidError, MissingNetworkRuntime
from android_input import InputOps
from android_app import AppOps
from android_packages import install_plan, install_receipt, parse_install_receipt
from android_content import ContentOps
from android_system import SystemOps
from android_ui import UiOps
from android_workflow import WorkflowOps
from android_ai import AiOps
from guest_network import network_target
import runtime_paths
from android_probe import PROBE


class _StreamInstallUnsupported(Exception):
    pass


class AndroidAPI(InputOps, AppOps, ContentOps, SystemOps, UiOps, WorkflowOps, AiOps):
    SUPPORTED = {
        'base/version_info', 'system/shell', 'system/get_prop', 'system/set_prop',
        'system/settings_get', 'system/settings_put', 'system/update_settings',
        'activity/start', 'activity/stop', 'activity/top_activity',
        'package/list', 'package/info', 'package/clear', 'package/uninstall',
        'package/install_sync', 'file/import', 'file/export', 'file/list',
        'battery/get', 'locale/list', 'location/get_data', 'location/set_data',
        'sensor/list', 'sensor/get_data', 'sim/get',
    } | InputOps.OPS | AppOps.OPS | ContentOps.OPS | SystemOps.OPS | UiOps.OPS | WorkflowOps.OPS | AiOps.OPS

    def __init__(self, call, state):
        self.call = call
        self.state = pathlib.Path(state)
        self.state.mkdir(parents=True, exist_ok=True)
        self.resources = runtime_paths.RESOURCES
        self.adb = runtime_paths.adb_binary()
        adb_home = self.state / 'adb'
        adb_home.mkdir(mode=0o700, exist_ok=True)
        self.env = dict(os.environ, ANDROID_USER_HOME=str(adb_home))
        if platform.system() == 'Linux':
            # Older distro builds use $HOME/.android even with ANDROID_USER_HOME.
            self.env['HOME'] = str(adb_home)
        for key in ('ADB_SERVER_SOCKET', 'ANDROID_ADB_SERVER_ADDRESS', 'ANDROID_ADB_SERVER_PORT'):
            self.env.pop(key, None)
        self.locks, self.lock = {}, threading.Lock()
        self.proxy_api = None  # wired by the gateway to the owned-guest ProxyAPI

    def target(self, identity):
        if not isinstance(identity, str) or not re.fullmatch(r'KILO[A-F0-9]{20}', identity):
            raise AndroidError('Invalid instance ID', 400)
        result = self.call('/container_api/v1/get_android_detail/' + identity)
        if result.get('code') != 200:
            raise AndroidError(result.get('msg', 'Instance unavailable'), result.get('code', 503))
        row = result['data']
        if row.get('db_id') != identity or row.get('state') != 'running':
            raise AndroidError('Instance not running', 201)
        port = row.get('adb_port')
        if type(port) is not int or not 1024 <= port <= 65535:
            raise AndroidError('Invalid owned ADB port', 502)
        return row

    @staticmethod
    def quote(value):
        return "'" + str(value).replace("'", "'\"'\"'") + "'"

    @staticmethod
    def package(value):
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+', value):
            raise AndroidError('Invalid Android package', 400)
        return value

    @staticmethod
    def filepath(value):
        if (not isinstance(value, str) or not value.startswith('/') or len(value) > 4096
                or any(ord(c) < 32 for c in value) or '..' in value.split('/')):
            raise AndroidError('Invalid Android file path', 400)
        return value

    def execute(self, identity, args, stdin=None, timeout=35, binary=False):
        original = self.target(identity)
        serial = '127.0.0.1:' + str(original['adb_port'])
        # A fixed local server avoids disturbing the user's ordinary ADB sessions.
        try:
            subprocess.run([str(self.adb), '-P', '5038', 'connect', serial], env=self.env,
                           capture_output=True, timeout=8, check=True)
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
            raise AndroidError('Android transport is not ready', 503) from exc
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as error:
            process = subprocess.Popen([str(self.adb), '-P', '5038', '-s', serial] + args,
                env=self.env, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=output, stderr=error)
            def write_input():
                try:
                    process.stdin.write(stdin)
                    process.stdin.close()
                except (BrokenPipeError, OSError):
                    pass
            writer = threading.Thread(target=write_input, daemon=True) if stdin is not None else None
            if writer:
                writer.start()
            deadline = time.monotonic() + timeout
            try:
                while process.poll() is None:
                    if time.monotonic() > deadline:
                        raise AndroidError('Android operation timed out; reconcile before retrying', 504)
                    if output.tell() + error.tell() > 16 * 1024 * 1024:
                        raise AndroidError('Android output exceeds limit', 413)
                    time.sleep(.025)
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                if writer:
                    writer.join(timeout=2)
            output.seek(0)
            error.seek(0)
            result = subprocess.CompletedProcess(args, process.returncode,
                output.read(16 * 1024 * 1024 + 1), error.read(16 * 1024 * 1024 + 1))
        current = self.target(identity)
        if (current.get('created'), current.get('adb_port')) != (original.get('created'), original.get('adb_port')):
            raise AndroidError('Instance generation changed', 409)
        # Do not include command lines or stderr in thrown transport errors.
        if len(result.stdout) + len(result.stderr) > 16 * 1024 * 1024:
            raise AndroidError('Android output exceeds limit', 413)
        if binary:
            if result.returncode:
                raise AndroidError('Android file read failed', 502)
            return result.stdout
        return dict(exit_code=result.returncode, stdout=result.stdout.decode(errors='replace'),
                    stderr=result.stderr.decode(errors='replace'), truncated=False)

    def shell(self, identity, command, checked=True, timeout=120):
        if not isinstance(command, str) or len(command.encode()) > 1024 * 1024 or '\0' in command:
            raise AndroidError('Invalid Android command', 400)
        # Stream over stdin: ADB's command service has a 64KiB boundary.
        command = 'PATH=/data/local/tmp/kiloray-net:$PATH\n' + command
        result = self.execute(identity, ['shell', '-T', '/system/bin/sh'], (command + '\n').encode(), timeout=timeout)
        if checked and result['exit_code']:
            raise AndroidError('Android operation failed (exit %s)' % result['exit_code'], 502)
        return result

    def text(self, identity, command):
        return self.shell(identity, command)['stdout'].strip()

    def properties(self, identity):
        return dict(re.findall(r'^\[([^\]]+)\]: \[(.*)\]\r?$', self.text(identity, 'getprop'), re.M))

    def available_operations(self):
        supported = set(self.SUPPORTED)
        if (platform.system() == 'Linux' and platform.machine() in ('x86_64', 'amd64')
                and not (self.resources / 'net-x86_64/manifest.json').is_file()):
            supported.difference_update(('http/request', 'package/install_uri_sync', 'file/download'))
        return supported

    def ensure_network_tools(self, identity):
        folder, abi, machine = network_target(self.text(identity, 'uname -m'))
        local = self.resources / folder
        if abi == 'x86_64' and not local.exists():
            raise MissingNetworkRuntime(abi)
        manifest = json.loads((local / 'manifest.json').read_text())
        if manifest.get('abi') != abi:
            raise AndroidError('Android network runtime ABI mismatch', 503)
        binary = (local / 'curl').read_bytes()
        if binary[:6] != b'\x7fELF\x02\x01' or int.from_bytes(binary[18:20], 'little') != machine:
            raise AndroidError('Android network runtime ELF ABI mismatch', 503)
        digest = hashlib.sha256(binary).hexdigest()
        if digest != manifest['sha256']:
            raise AndroidError('Android network runtime hash mismatch', 503)
        certificates = local / 'cacert.pem'
        ca_bytes = certificates.read_bytes()
        ca_digest = hashlib.sha256(ca_bytes).hexdigest()
        if (ca_digest != manifest.get('ca_bundle_sha256') or b'BEGIN CERTIFICATE' not in ca_bytes
                or b'PRIVATE KEY' in ca_bytes):
            raise AndroidError('Android CA bundle hash or format mismatch', 503)
        directory = '/data/local/tmp/kiloray-net'
        remote = directory + '/curl'
        q = self.quote
        actual = self.shell(identity, 'sha256sum ' + q(remote), checked=False)
        if actual['exit_code'] or actual['stdout'].split()[:1] != [digest]:
            self.text(identity, 'mkdir -p ' + q(directory) + '; chmod 755 ' + q(directory))
            self.push(identity, SimpleNamespace(file=io.BytesIO(binary)), remote + '.new')
            self.text(identity, 'chmod 755 ' + q(remote + '.new') + '; mv ' + q(remote + '.new') + ' ' + q(remote))
            if self.text(identity, 'sha256sum ' + q(remote)).split()[:1] != [digest]:
                raise AndroidError('Guest network runtime hash mismatch', 502)
        # A fresh base can expose an empty APEX cert directory. Use the same
        # pinned system CA bundle already packaged in the native image, rather
        # than treating an empty glob as initialization failure or disabling TLS.
        remote_ca = directory + '/cacert.pem'
        actual_ca = self.shell(identity, 'sha256sum ' + q(remote_ca), checked=False)
        if actual_ca['exit_code'] or actual_ca['stdout'].split()[:1] != [ca_digest]:
            self.text(identity, 'mkdir -p ' + q(directory) + '; chmod 755 ' + q(directory))
            self.push(identity, SimpleNamespace(file=io.BytesIO(ca_bytes)), remote_ca + '.new')
            self.text(identity, 'chmod 644 ' + q(remote_ca + '.new') + '; mv ' + q(remote_ca + '.new') + ' ' + q(remote_ca))
            if self.text(identity, 'sha256sum ' + q(remote_ca)).split()[:1] != [ca_digest]:
                raise AndroidError('Guest CA bundle hash mismatch', 502)
        version = self.text(identity, 'curl --version')
        if not version.startswith('curl ' + manifest['curl_version'] + ' '):
            raise AndroidError('Android network runtime version mismatch', 502)
        return {'sha256': digest, 'curl_version': manifest['curl_version'], 'ca_bundle_sha256': ca_digest,
                'tls_verification_enabled': True, 'tls_handshake_verified': False}

    def framework(self, identity, operation, payload=None):
        allowed = {'locale.get', 'locale.set', 'locale.list', 'location.get', 'location.set',
                   'location.clear', 'sensor.list', 'sensor.get', 'sensor.set', 'sensor.capabilities', 'sim.get',
                   'clipboard.get', 'clipboard.set', 'clipboard.clear', 'wallpaper.set', 'toast.show',
                   'image.compress', 'package.icon', 'package.launchers', 'account.list', 'account.add', 'account.delete',
                   'task.list', 'task.remove', 'task.move_to_front', 'process.list',
                   'media.get_volume', 'media.set_volume', 'media.mute', 'sms.deliver', 'media.scan',
                   'display.info'}
        if operation not in allowed:
            raise AndroidError('Unknown framework operation', 400)
        local = self.resources / 'framework'
        manifest = json.loads((local / 'manifest.json').read_text())
        dex = local / 'classes.dex'
        digest = hashlib.sha256(dex.read_bytes()).hexdigest()
        if digest != manifest['sha256'] or hashlib.sha256((local / 'FrameworkBridge.java').read_bytes()).hexdigest() != manifest['source_sha256']:
            raise AndroidError('Framework bridge build does not match its source', 503)
        directory = '/data/local/tmp/kiloray-framework-' + digest[:16]
        remote = directory + '/classes.dex'
        q = self.quote
        current = self.shell(identity, 'sha256sum ' + q(remote), checked=False)
        if current['exit_code'] or current['stdout'].split()[:1] != [digest]:
            self.text(identity, 'mkdir -p ' + q(directory) + '; chmod 755 ' + q(directory))
            with dex.open('rb') as stream:
                self.push(identity, SimpleNamespace(file=stream), remote + '.new')
            self.text(identity, 'chmod 644 ' + q(remote + '.new') + '; mv ' + q(remote + '.new') + ' ' + q(remote))
            if self.text(identity, 'sha256sum ' + q(remote)).split()[0] != digest:
                raise AndroidError('Guest framework bridge hash mismatch', 502)
        raw_json = json.dumps(payload or {}).encode()
        encoded = base64.b64encode(raw_json).decode()
        uid = '2000' if operation.startswith('clipboard.') else '1000'
        payload_file = None
        try:
            if len(encoded) > 32768:
                payload_file = '/data/local/tmp/kiloray-fw-' + uuid.uuid4().hex[:12] + '.json'
                self.push(identity, SimpleNamespace(file=io.BytesIO(raw_json)), payload_file)
                self.text(identity, 'chmod 644 ' + q(payload_file))
                arg_payload = '@' + payload_file
            else:
                arg_payload = encoded
            command = ('CLASSPATH=' + q(remote) + ' app_process / app.kiloray.framework.FrameworkBridge ' +
                       q(operation) + ' ' + q(arg_payload))
            raw = self.shell(identity, 'su ' + uid + ' /system/bin/sh -c ' + q(command), timeout=20)
        finally:
            if payload_file:
                self.shell(identity, 'rm -f ' + q(payload_file), checked=False)
        lines = [line[len('__KILORAY_FRAMEWORK__'):] for line in raw['stdout'].splitlines() if line.startswith('__KILORAY_FRAMEWORK__')]
        if len(lines) != 1:
            raise AndroidError('Android framework receipt missing', 502)
        response = json.loads(lines[0])
        if response.get('code') != 200:
            raise AndroidError('Android framework operation failed: ' + str(response.get('error_type', 'unknown')), response.get('code', 503))
        return response['data']

    def execute_stream(self, identity, args, stream, timeout=300):
        """Stream a file-like object directly to an ADB command's stdin without host temp copies."""
        original = self.target(identity)
        serial = '127.0.0.1:' + str(original['adb_port'])
        try:
            subprocess.run([str(self.adb), '-P', '5038', 'connect', serial], env=self.env,
                           capture_output=True, timeout=8, check=True)
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
            raise AndroidError('Android transport is not ready', 503) from exc
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as error:
            process = subprocess.Popen(
                [str(self.adb), '-P', '5038', '-s', serial] + args,
                env=self.env, stdin=subprocess.PIPE, stdout=output, stderr=error,
            )
            stream_err = []
            def pump():
                try:
                    total = 0
                    while True:
                        chunk = stream.read(1024 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > 512 * 1024 * 1024:
                            stream_err.append(AndroidError('Android upload exceeds 512MiB', 413))
                            break
                        process.stdin.write(chunk)
                    process.stdin.close()
                except (BrokenPipeError, OSError):
                    pass
            writer = threading.Thread(target=pump, daemon=True)
            writer.start()
            deadline = time.monotonic() + timeout
            try:
                while process.poll() is None:
                    if stream_err:
                        raise stream_err[0]
                    if time.monotonic() > deadline:
                        raise AndroidError('Android operation timed out; reconcile before retrying', 504)
                    if output.tell() + error.tell() > 16 * 1024 * 1024:
                        raise AndroidError('Android output exceeds limit', 413)
                    time.sleep(.025)
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                writer.join(timeout=2)
            if stream_err:
                raise stream_err[0]
            output.seek(0)
            error.seek(0)
            out_bytes = output.read(16 * 1024 * 1024 + 1)
            err_bytes = error.read(16 * 1024 * 1024 + 1)
        current = self.target(identity)
        if (current.get('created'), current.get('adb_port')) != (original.get('created'), original.get('adb_port')):
            raise AndroidError('Instance generation changed', 409)
        if len(out_bytes) + len(err_bytes) > 16 * 1024 * 1024:
            raise AndroidError('Android output exceeds limit', 413)
        return dict(exit_code=process.returncode, stdout=out_bytes.decode(errors='replace'),
                    stderr=err_bytes.decode(errors='replace'), truncated=False)

    @contextmanager
    def task_lease(self, identity, reason='task', ttl=600):
        """Acquire an auto-renewing scheduler lease on the controller while a task runs.
        Only skips on explicit 501 (legacy controller); blocks execution on 409/503/504/timeout or missing lease_id."""
        call = getattr(self, 'call', None)
        if not callable(call):
            yield None
            return
        try:
            resp = call('/container_api/v1/lease/acquire', {'db_id': identity, 'reason': reason, 'ttl': ttl})
        except AndroidError:
            raise
        except Exception as exc:
            raise AndroidError('任务保护租约申请失败或超时，已阻止任务执行', 503) from exc
        if not isinstance(resp, dict):
            raise AndroidError('任务保护租约响应无效，已阻止任务执行', 502)
        code = resp.get('code')
        if code == 501:
            # Legacy controller without lease endpoint.
            yield None
            return
        if code != 200:
            raise AndroidError(resp.get('msg') or '任务保护租约申请被拒绝', code if isinstance(code, int) else 503)
        data = resp.get('data')
        lease_id = data.get('lease_id') if isinstance(data, dict) else None
        if not isinstance(lease_id, str) or not lease_id:
            raise AndroidError('任务保护租约缺少有效的 lease_id，已阻止任务执行', 502)
        stop = threading.Event()
        lease_lost = threading.Event()
        interval = max(1.0, min(float(ttl) * 0.5, 120.0))

        def _renew():
            while not stop.wait(interval):
                try:
                    r = call('/container_api/v1/lease/renew',
                             {'db_id': identity, 'lease_id': lease_id, 'ttl': ttl})
                    if (not isinstance(r, dict) or r.get('code') != 200
                            or not isinstance(r.get('data'), dict) or r['data'].get('renewed') is not True):
                        lease_lost.set()
                        break
                except Exception:
                    lease_lost.set()
                    break

        renewer = threading.Thread(target=_renew, daemon=True)
        renewer.start()
        try:
            yield {'lease_id': lease_id, 'lost': lease_lost}
        finally:
            stop.set()
            renewer.join(timeout=1.0)
            with suppress(Exception):
                call('/container_api/v1/lease/release', {'db_id': identity, 'lease_id': lease_id})

    @staticmethod
    def _is_definite_stream_unsupported(result):
        if not isinstance(result, dict) or result.get('exit_code') == 0:
            return False
        diag = (result.get('stdout', '') + '\n' + result.get('stderr', '')).lower()
        if 'success' in diag:
            return False
        return bool(re.search(r'unknown option|usage:|inaccessible or not found|illegalargumentexception.*-s', diag))

    def _stream_pm_install(self, identity, stream, size, flags):
        # Use `adb shell -T` (8-bit clean, no PTY) instead of `exec-in`, which is
        # stdin-only and does not reliably return pm's stdout receipt.
        cmd_str = 'pm install -r -g' + flags + ' -S ' + str(size)
        argv = ['shell', '-T'] + cmd_str.split()
        result = self.execute_stream(identity, argv, stream, timeout=300)
        if self._is_definite_stream_unsupported(result):
            raise _StreamInstallUnsupported()
        return parse_install_receipt(result, cmd_str)

    def _stream_pm_write(self, identity, stream, size, session_id, name):
        cmd_str = 'pm install-write -S ' + str(size) + ' ' + session_id + ' ' + name + ' -'
        argv = ['shell', '-T'] + cmd_str.split()
        result = self.execute_stream(identity, argv, stream, timeout=180)
        return parse_install_receipt(result, cmd_str)

    @staticmethod
    def _ensure_lease_active(lease):
        if isinstance(lease, dict) and getattr(lease.get('lost'), 'is_set', lambda: False)():
            raise AndroidError('任务保护租约已失效，已中止后续安装步骤', 503)

    def install(self, identity, upload):
        with self.task_lease(identity, reason='install', ttl=600) as lease:
            with install_plan(self, identity, upload) as (archive, members, total, flags):
                self._ensure_lease_active(lease)
                inst_dict = getattr(self, '__dict__', {})
                can_stream = bool(getattr(self, 'adb', None)) and (
                    'execute_stream' in inst_dict or 'push' not in inst_dict
                )
                if can_stream and archive is None:
                    try:
                        output = self._stream_pm_install(identity, upload.file, total, flags)
                        return {'installed': True, 'streamed': True, 'result': output}
                    except _StreamInstallUnsupported:
                        # Only fall back to staged push when pm explicitly rejected `-S` before installing.
                        # Never blindly retry on uncertain 502/504 outcomes (prevents duplicate installs).
                        if not hasattr(upload.file, 'seek'):
                            raise AndroidError('Package manager does not support streaming install', 502)
                        upload.file.seek(0)
                staging = None
                session_id = None
                try:
                    if not can_stream:
                        staging = '/data/local/tmp/kiloray-api-install-' + uuid.uuid4().hex
                        self.shell(identity, 'mkdir -m 700 ' + self.quote(staging))
                    if archive is None:
                        self._ensure_lease_active(lease)
                        if staging is None:
                            staging = '/data/local/tmp/kiloray-api-install-' + uuid.uuid4().hex
                            self.shell(identity, 'mkdir -m 700 ' + self.quote(staging))
                        path = staging + '/application.apk'
                        self.push(identity, upload, path)
                        self._ensure_lease_active(lease)
                        output = install_receipt(self, identity, 'pm install -r -g' + flags + ' ' + self.quote(path))
                        return {'installed': True, 'result': output}
                    self._ensure_lease_active(lease)
                    output = install_receipt(self, identity, 'pm install-create -r -g' + flags + ' -S ' + str(total))
                    session_id = output.rsplit('[', 1)[1][:-1]
                    for index, member in enumerate(members):
                        self._ensure_lease_active(lease)
                        name = 'split-' + str(index) + '.apk'
                        if can_stream:
                            with archive.open(member) as stream:
                                self._stream_pm_write(identity, stream, member.file_size, session_id, name)
                        else:
                            destination = staging + '/' + name
                            with archive.open(member) as stream:
                                self.push(identity, SimpleNamespace(file=stream), destination)
                            self._ensure_lease_active(lease)
                            install_receipt(self, identity, 'pm install-write -S ' + str(member.file_size)
                                            + ' ' + session_id + ' ' + name + ' ' + self.quote(destination))
                    self._ensure_lease_active(lease)
                    output = install_receipt(self, identity, 'pm install-commit ' + session_id)
                    session_id = None
                    return {'installed': True, 'split_count': len(members), 'streamed': can_stream, 'result': output}
                finally:
                    if session_id is not None:
                        with suppress(AndroidError, OSError, subprocess.SubprocessError):
                            self.shell(identity, 'pm install-abandon ' + session_id, checked=False)
                    if staging is not None:
                        with suppress(AndroidError, OSError, subprocess.SubprocessError):
                            self.shell(identity, 'rm -rf ' + self.quote(staging), checked=False)

    def push(self, identity, upload, destination):
        destination = self.filepath(destination)
        # A private temporary file is removed even when ADB fails.
        with tempfile.NamedTemporaryFile(prefix='kiloray-android-upload-', dir=self.state) as tmp:
            total = 0
            while True:
                chunk = upload.file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > 512 * 1024 * 1024:
                    raise AndroidError('Android upload exceeds 512MiB', 413)
                tmp.write(chunk)
            tmp.flush()
            result = self.execute(identity, ['push', tmp.name, destination], timeout=180)
            if result['exit_code']:
                raise AndroidError('Android upload failed', 502)
        return total

    def import_file(self, identity, fields):
        upload = fields['file'] if 'file' in fields else None
        if isinstance(upload, list) or upload is None or not upload.filename:
            raise AndroidError('One uploaded file is required', 400)
        directory = self.filepath(fields.getfirst('dir_path', '/sdcard/Download'))
        name = pathlib.PurePosixPath(upload.filename).name
        if name != upload.filename or name in ('', '.', '..'):
            raise AndroidError('Invalid upload filename', 400)
        destination = directory.rstrip('/') + '/' + name
        q = self.quote
        if fields.getfirst('overwrite', 'false').lower() != 'true':
            exists = self.shell(identity, 'test ! -e ' + q(destination), checked=False)
            if exists['exit_code']:
                raise AndroidError('Destination already exists', 409)
        self.shell(identity, 'mkdir -p ' + q(directory))
        total = self.push(identity, upload, destination)
        if fields.getfirst('scan', 'false').lower() == 'true':
            self.shell(identity, 'am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d ' + q('file://' + destination))
        return {'path': destination, 'size': total}

    def v2(self, identity, operation, body, query, fields=None):
        q = self.quote
        self.target(identity)
        if operation == 'base/version_info':
            supported = self.available_operations()
            if self.gms_state(identity, optional=True):
                supported.update(('google/get_enabled', 'google/set_enabled'))
            if self.shell(identity, 'test -S /dev/socket/kiloray_sensors', checked=False)['exit_code'] == 0:
                capabilities = self.framework(identity, 'sensor.capabilities')
                if capabilities.get('can_inject'):
                    supported.add('sensor/set_data')
            return {'version_name': 'kiloray/1.0.0', 'version_code': 4,
                    'supported_list': sorted(supported),
                    'partial_support': {'battery/set': {
                        'writable_fields': ['level', 'status', 'plugged', 'temperature'],
                        'unsupported_fields': ['health', 'technology', 'voltage'],
                        'full_contract_supported': False},
                        'clipboard/list': {
                            'history_supported': False,
                            'note': 'AOSP exposes no clipboard history; only the current primary clip is reported'}}}
        if operation == 'system/shell':
            return self.shell(identity, body.get('command', body.get('cmd')), checked=False)
        if operation == 'system/get_prop':
            props = self.properties(identity)
            key = body.get('key', query.get('key', [None])[0])
            return props if key is None else {'key': key, 'value': props.get(key, '')}
        if operation == 'system/set_prop':
            props = body.get('properties')
            if not isinstance(props, dict) or not props or len(props) > 128:
                raise AndroidError('properties object is required', 400)
            for key, value in props.items():
                if not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', key) or not isinstance(value, (str, int, bool)):
                    raise AndroidError('Invalid Android property', 400)
                if key.startswith('ro.'):
                    raise AndroidError('Read-only properties require an image property service; this image has none', 503)
            for key, value in props.items():
                self.text(identity, 'setprop ' + q(key) + ' ' + q(value))
            actual = self.properties(identity)
            if any(actual.get(key) != str(value) for key, value in props.items()):
                raise AndroidError('Property readback mismatch', 502)
            return True
        if operation in ('system/settings_get', 'system/settings_put'):
            namespace, key = body.get('namespace', body.get('type', 'global')), body.get('key')
            if namespace not in ('global', 'secure', 'system') or not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', key):
                raise AndroidError('Invalid settings namespace/key', 400)
            if operation.endswith('_put'):
                value = str(body.get('value', ''))
                self.text(identity, 'settings put ' + namespace + ' ' + q(key) + ' ' + q(value))
                if self.text(identity, 'settings get ' + namespace + ' ' + q(key)) != value:
                    raise AndroidError('Settings readback mismatch', 502)
                return True
            return {'namespace': namespace, 'key': key,
                    'value': self.text(identity, 'settings get ' + namespace + ' ' + q(key))}
        if operation == 'system/update_settings':
            settings = body.get('settings', body)
            allowed = {'auto_time': 'global', 'auto_time_zone': 'global', 'font_scale': 'system',
                       'screen_brightness': 'system', 'screen_off_timeout': 'system',
                       'accelerometer_rotation': 'system', 'user_rotation': 'system'}
            if not settings or any(key not in set(allowed) | {'locale', 'timezone'} for key in settings):
                raise AndroidError('Unknown update_settings key', 400)
            if 'timezone' in settings:
                if not isinstance(settings['timezone'], str):
                    raise AndroidError('Invalid time zone', 400)
                ZoneInfo(settings['timezone'])
            if 'locale' in settings:
                locale = settings['locale']
                if not isinstance(locale, str) or not re.fullmatch(r'[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*', locale):
                    raise AndroidError('Invalid locale', 400)
            for key, value in settings.items():
                if key == 'timezone':
                    self.text(identity, 'cmd alarm set-timezone ' + q(value))
                    if self.text(identity, 'getprop persist.sys.timezone') != value:
                        raise AndroidError('Time zone readback mismatch', 502)
                elif key == 'locale':
                    actual = self.framework(identity, 'locale.set', {'locales': value.replace('_', '-')})
                    if actual['locale'].lower() != value.replace('_', '-').lower():
                        raise AndroidError('Framework locale readback mismatch', 502)
                else:
                    self.v2(identity, 'system/settings_put', {'namespace': allowed[key], 'key': key, 'value': value}, {})
            return True
        if operation == 'locale/list':
            return self.framework(identity, 'locale.list')
        if operation == 'sim/get':
            return self.framework(identity, 'sim.get')
        if operation == 'sensor/list':
            return self.framework(identity, 'sensor.list')
        if operation == 'sensor/get_data':
            value = body.get('type', query.get('type', [None])[0])
            if not str(value).isdigit() or not 1 <= int(value) <= 128:
                raise AndroidError('Invalid sensor type', 400)
            return self.framework(identity, 'sensor.get', {'type': int(value), 'timeout': 1500})
        if operation == 'sensor/set_data':
            return self.framework(identity, 'sensor.set', body)
        if operation in ('location/get_data', 'location/set_data'):
            data = self.framework(identity, 'location.get' if operation.endswith('get_data') else 'location.set', body)
            if operation.endswith('set_data'):
                if (not data.get('available') or abs(data['latitude'] - body['latitude']) > 1e-6 or
                        abs(data['longitude'] - body['longitude']) > 1e-6):
                    raise AndroidError('Location injection readback mismatch', 502)
            return data
        if operation in ('activity/start', 'activity/stop', 'package/info', 'package/clear', 'package/uninstall'):
            package = self.package(body.get('package_name', body.get('package', query.get('package_name', [None])[0])))
            if operation == 'activity/start':
                return self.launch_package(identity, package)
            if operation == 'activity/stop':
                self.text(identity, 'am force-stop ' + q(package))
                return True
            if operation == 'package/info':
                text = self.text(identity, 'dumpsys package ' + q(package))
                if 'Unable to find package' in text:
                    raise AndroidError('Package is not installed', 404)
                version = re.search(r'versionName=([^\s]+)', text)
                code = re.search(r'versionCode=(\d+)', text)
                return {'package_name': package, 'version_name': version.group(1) if version else None,
                        'version_code': int(code.group(1)) if code else None}
            output = self.text(identity, ('pm clear ' if operation == 'package/clear' else 'pm uninstall ') + q(package))
            if 'Success' not in output:
                raise AndroidError('Package operation not confirmed', 502)
            return True
        if operation == 'activity/top_activity':
            text = self.text(identity, 'dumpsys activity activities')
            matches = re.findall(r'(?:mResumedActivity|topResumedActivity).*?\s([A-Za-z0-9_.]+)/([A-Za-z0-9_.$]+)', text)
            if not matches:
                raise AndroidError('No resumed activity was reported', 409)
            package, activity = matches[-1]
            return {'package_name': package, 'class_name': activity, 'activity': package + '/' + activity}
        if operation == 'package/list':
            names = self.text(identity, 'pm list packages').splitlines()
            return [{'package_name': name[8:]} for name in names if name.startswith('package:')]
        if operation == 'package/install_sync':
            if fields is None or 'file' not in fields:
                raise AndroidError('Multipart APK file is required', 400)
            return self.install(identity, fields['file'])
        if operation == 'file/import':
            if fields is None:
                raise AndroidError('Multipart file is required', 400)
            return self.import_file(identity, fields)
        if operation == 'file/export':
            source = self.filepath(query.get('path', [''])[0])
            return self.execute(identity, ['exec-out', 'cat', source], timeout=120, binary=True), 'application/octet-stream'
        if operation == 'file/list':
            directory = self.filepath(query.get('path', ['/sdcard'])[0])
            self.text(identity, 'test -d ' + q(directory))
            script = ('for p do printf "%s|" "$(printf %s "$p" | base64 -w 0)"; '
                      'stat -c "%s|%Y|%F" "$p" || exit; done')
            records = self.text(identity, 'find -H ' + q(directory) + ' -mindepth 1 -maxdepth 1 -exec sh -c ' + q(script) + ' sh {} +')
            files = []
            hidden = query.get('show_hidden', ['false'])[0].lower() == 'true'
            for line in records.splitlines():
                encoded, size, modified, kind = line.split('|', 3)
                full = base64.b64decode(encoded, validate=True).decode('utf8')
                name = pathlib.PurePosixPath(full).name
                if name.startswith('.') and not hidden:
                    continue
                files.append({'name': name, 'absolute_path': full, 'is_directory': kind == 'directory',
                              'is_file': 'regular' in kind, 'size': int(size), 'last_modified': int(modified) * 1000})
            return {'path': directory, 'count': len(files), 'files': files}
        if operation == 'battery/get':
            parsed = {}
            # A header or empty reading must never consume the next line.
            for line in self.text(identity, 'dumpsys battery').splitlines():
                key, _, value = line.partition(':')
                key, value = key.strip(), value.strip()
                if not value or not re.fullmatch(r'[A-Za-z ]+', key):
                    continue
                if re.fullmatch(r'-?\d+', value):
                    value = int(value)
                elif value in ('true', 'false'):
                    value = value == 'true'
                parsed[key.replace(' ', '_').lower()] = value
            sources = (('ac_powered', 1), ('usb_powered', 2), ('wireless_powered', 4))
            plugged = sum(bit for source, bit in sources if parsed.get(source) is True)
            # Only report unplugged when every supported source is explicitly off.
            if plugged or all(parsed.get(source) is False for source, _ in sources):
                parsed['plugged'] = plugged
            return parsed
        if operation == 'battery/set':
            values = body.get('battery', body)
            allowed = {'level': (0, 100), 'status': (1, 5), 'temperature': (-1000, 2000),
                       'health': (1, 7), 'plugged': (0, 7)}
            if not isinstance(values, dict) or not values:
                raise AndroidError('Battery settings object is required', 400)
            if any(key not in set(allowed) | {'voltage', 'technology'} for key in values):
                raise AndroidError('Unsupported battery setting', 400)
            if any(key in values for key in ('voltage', 'technology')):
                # BatteryService shell has no setter for these fields. Never
                # apply a partial batch or echo requested values as real state.
                raise AndroidError('Complete battery writes require a compatible Health HAL; voltage/technology are unavailable', 501)
            for key, value in values.items():
                low, high = allowed[key]
                if type(value) is not int or not low <= value <= high:
                    raise AndroidError('Invalid battery value', 400)
            current = self.v2(identity, 'battery/get', {}, {})
            if 'health' in values and values['health'] != current.get('health'):
                raise AndroidError('This image has no writable battery health HAL', 503)
            for key, value in values.items():
                if key == 'health':
                    continue
                if key == 'plugged':
                    for name, bit in [('ac', 1), ('usb', 2), ('wireless', 4)]:
                        self.text(identity, 'dumpsys battery set ' + name + ' ' + str(int(bool(value & bit))))
                else:
                    self.text(identity, 'dumpsys battery set ' + ('temp' if key == 'temperature' else key) + ' ' + str(value))
            actual = self.v2(identity, 'battery/get', {}, {})
            if any(actual.get(key) != value for key, value in values.items() if key not in ('ac', 'usb', 'wireless')):
                raise AndroidError('Battery readback mismatch', 502)
            return True
        # Domain mixins register one method per operation (path '/' -> '_').
        # Unimplemented capabilities raise honest 501s inside their methods and
        # are deliberately absent from SUPPORTED/version_info.
        if '/' in operation:
            handler = getattr(self, operation.replace('/', '_'), None)
            if callable(handler):
                return handler(identity, body, query, fields)
        raise AndroidError('Android API requires an implementation for ' + operation, 501)

    def handle(self, method, raw_path, body, host, fields=None):
        parsed = urlsplit(raw_path)
        path, query = parsed.path, parse_qs(parsed.query)
        match = re.fullmatch(r'/android_api/v2/(KILO[A-F0-9]{20})/(.+)', path)
        legacy_shell = re.fullmatch(r'/android_api/v1/shell/(KILO[A-F0-9]{20})', path)
        if legacy_shell:
            identity, operation = legacy_shell.group(1), 'system/shell'
        elif match:
            identity, operation = match.groups()
        else:
            return None
        read_only = {'base/version_info', 'system/get_prop', 'activity/top_activity', 'package/list',
                     'package/info', 'file/export', 'file/list', 'battery/get', 'locale/list',
                     'location/get_data', 'sensor/list', 'sensor/get_data', 'sim/get',
                     'clipboard/get', 'clipboard/list', 'display/info', 'activity/processes',
                     'activity/recent_tasks', 'package/export', 'package/icon', 'permission/get',
                     'permission/list_permissions', 'permission/runtime_permissions',
                     'contact/list', 'sms/list', 'calllog/list', 'account/list', 'media/get_volume',
                     'power/status', 'screenshot/raw', 'screenshot/format', 'screenshot/data_url',
                     'notification/list', 'notification/channels', 'accessibility/dump',
                     'accessibility/dump_compact', 'workflow/current_execution', 'google/get_enabled'}
        # Operations whose HTTP method is not documented accept both GET and POST.
        flexible = {'system/settings', 'logic/sleep', 'proxy/get', 'media/inject_status',
                    'workflow/script_list', 'workflow/script_detail', 'accessibility/find_node',
                    'accessibility/get_hidden', 'base/list_action'}
        expected = 'GET' if operation in read_only else 'POST'
        if method != expected and not (operation in flexible and method in ('GET', 'POST')):
            return {'code': 405, 'data': {}, 'msg': 'Incorrect HTTP method'}
        with self.lock:
            lock = self.locks.setdefault(identity, threading.RLock())
        try:
            # The fixed process probe has no user parameters or UI side effects.
            if match and operation == 'system/shell' and body == {'command': PROBE}:
                result = self.shell(identity, PROBE, checked=False, timeout=9)
                return {'code': 200, 'data': result, 'msg': 'success'}
            # A stale manual action must not fire minutes later when a batch releases the device.
            queue = getattr(self, 'automation', None)
            while not lock.acquire(timeout=0.1):
                if queue and queue.occupied(identity):
                    raise AndroidError('云机正在执行自动化任务', 409)
            try:
                if queue and queue.occupied(identity):
                    raise AndroidError('云机正在执行自动化任务', 409)
                data = self.v2(identity, operation, body, query, fields)
            finally:
                lock.release()
            if isinstance(data, tuple):
                return data
            return {'code': 200, 'data': data, 'msg': 'success'}
        except AndroidError as error:
            return {'code': error.code, 'data': {'db_id': identity, 'host_ip': host}, 'msg': str(error)}
        except (OSError, subprocess.SubprocessError):
            return {'code': 503, 'data': {'db_id': identity, 'host_ip': host}, 'msg': 'Android transport unavailable'}
