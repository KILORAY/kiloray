#!/usr/bin/env python3
"""KILORAY desktop HTTP gateway and local service adapter."""
import argparse
import sys
import base64
import ipaddress
import json
import pathlib
import re
import socketserver
import shutil
import threading
import tempfile
import time
import http.client
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from android_api import AndroidAPI, AndroidError
from legacy_api import LegacyAPI
from proxy_api import ProxyAPI
from initialization import Initialization
from sim_api import SimAPI
from adi_api import AdiAPI
from cert_api import CertAPI
from creation import Creation
from ops_api import OpsAPI
import relay_control
from image_profiles import client_repository, verified_translation_id
from host_resources import METRIC_FIELDS, ADMISSION_FIELDS
from runtime_identity import capture_runtime
from multipart_form import MultipartForm
from backup_transport import BACKUP_PATHS, MAX_UPLOAD, forward_backup
from project_layout import PROJECT, SERVER

GATEWAY_RUNTIME = capture_runtime('gateway')


def image_upload_limit_mib(host):
    # Large local build artifacts are accepted only on the loopback listener.
    return 4096 if host in ('127.0.0.1', 'localhost', '::1') else 512


class Gateway:
    def __init__(self, upstream, identity_file):
        url = urlsplit(upstream)
        if url.scheme != 'http' or url.hostname not in ['127.0.0.1', 'localhost']:
            raise ValueError('The adapter only connects to the local independent runtime')
        self.upstream = upstream.rstrip('/')
        self.identity_file = pathlib.Path(identity_file)
        self.identity_file.parent.mkdir(parents=True, exist_ok=True)
        if not self.identity_file.exists():
            import uuid
            self.identity_file.write_text(uuid.uuid4().hex)
        self.identity = self.identity_file.read_text().strip()
        self.discovery_listeners = set()
        self.trace = []
        self.lock = threading.Lock()
        self.stream_dir = self.identity_file.parent / 'streams'
        self.screenshots = {}
        self.captures = {}
        self.capture_slots = threading.BoundedSemaphore(3)
        self.delete_lock = threading.Lock()
        self.android = AndroidAPI(self.call, self.identity_file.parent)
        self.legacy = LegacyAPI(self)
        self.proxy = ProxyAPI(self)
        self.initialization = Initialization(self)
        self.sim = SimAPI(self)
        self.adi = AdiAPI(self)
        self.cert = CertAPI(self)
        self.ops = OpsAPI(self)
        self.creation = Creation(self)

    def delete(self, body, host):
        """Match the desktop client's delete semantics, including a running guest.

        The independently running backend may predate automatic stop-on-delete.
        Use its owned lifecycle API rather than requiring a backend restart.
        """
        identities = body.get('db_ids')
        if (not isinstance(identities, list) or not 1 <= len(identities) <= 32
                or any(not isinstance(i, str) or not re.fullmatch(r'KILO[A-F0-9]{20}', i)
                       for i in identities) or len(set(identities)) != len(identities)):
            return {'code': 400, 'data': {}, 'msg': 'db_ids must contain 1..32 unique instance IDs'}
        with self.delete_lock:
            # Upgraded backends perform stop+remove as one owned operation and
            # retain idempotent deletion receipts. Preserve those semantics.
            direct = self.call('/container_api/v1/delete', {'db_ids': identities})
            if direct.get('code') != 409 or direct.get('msg') != 'Stop the original instance before deletion':
                return self.deletion_receipt(direct, identities, host)
            # Validate every ownership/generation before stopping any guest.
            targets = []
            for identity in identities:
                result = self.call('/container_api/v1/get_android_detail/' + identity)
                if result.get('code') != 200:
                    return result
                row = result['data']
                if row.get('db_id') != identity or not row.get('created'):
                    return {'code': 502, 'data': {}, 'msg': 'Instance identity receipt mismatch'}
                targets.append(row)
            running = [row['db_id'] for row in targets if row.get('state') == 'running']
            if running:
                result = self.call('/container_api/v1/stop', {'db_ids': running})
                if result.get('code') != 200:
                    return result
            for original in targets:
                result = self.call('/container_api/v1/get_android_detail/' + original['db_id'])
                if result.get('code') != 200:
                    return result
                current = result['data']
                if (current.get('db_id') != original['db_id'] or
                        current.get('created') != original['created'] or
                        current.get('state') not in ('stopped', 'exited', 'created')):
                    return {'code': 409, 'data': {}, 'msg': 'Original instance stop is not confirmed'}
            return self.deletion_receipt(self.call('/container_api/v1/delete', {'db_ids': identities}), identities, host)

    def deletion_receipt(self, result, identities, host):
        if result.get('code') == 200:
            rows = result.get('data', {}).get('list', [])
            if (len(rows) != len(identities) or {row.get('db_id') for row in rows} != set(identities) or
                    any(row.get('state') != 'deleted' for row in rows)):
                return {'code': 502, 'data': {}, 'msg': 'Deletion receipt is incomplete'}
            for row in rows:
                row.update(id=row['db_id'], host_ip=host, user_ip=host)
                with self.lock:
                    self.screenshots.pop(row['db_id'], None)
                    self.captures.pop(row['db_id'], None)
        return result

    def _screenshot_ttl(self):
        count = len(self.screenshots)
        if count >= 9:
            return 10.0
        if count >= 5:
            return 5.0
        return 2.0

    def screenshot(self, identity):
        import re
        if not re.fullmatch(r'KILO[A-F0-9]{20}', identity):
            return {'code': 400, 'data': {}, 'msg': 'Invalid instance ID'}
        now = time.monotonic()
        with self.lock:
            ttl = self._screenshot_ttl()
            cached = self.screenshots.get(identity)
            if cached and now - cached[0] < ttl:
                return cached[1], 'image/png'
            pending = self.captures.get(identity)
            if pending is None:
                self.captures[identity] = ticket = threading.Event()
        busy = {'code': 503, 'data': {}, 'msg': 'Preview busy'}
        if pending is not None:
            if pending.wait(5):
                with self.lock:
                    cached = self.screenshots.get(identity)
                    if cached and time.monotonic() - cached[0] < self._screenshot_ttl():
                        return cached[1], 'image/png'
            if cached and time.monotonic() - cached[0] < 30.0:
                return cached[1], 'image/png'
            return busy
        try:
            if not self.capture_slots.acquire(timeout=1.5):
                if cached and time.monotonic() - cached[0] < 30.0:
                    return cached[1], 'image/png'
                return busy
            try:
                return self._capture(identity, ticket)
            finally:
                self.capture_slots.release()
        finally:
            with self.lock:
                if self.captures.get(identity) is ticket:
                    self.captures.pop(identity)
                ticket.set()

    def _capture(self, identity, ticket):
        # shell() checks running state and verifies ownership before and after
        # exec. No third Docker inspect for every tile on the wall.
        result = self.call('/android_api/v1/shell/' + identity,
                           {'cmd': 'screencap -p | base64'})
        if result.get('code') != 200:
            return result
        if result['data'].get('exit_code') != 0:
            return {'code': 502, 'data': {}, 'msg': 'Android screenshot capture failed'}
        try:
            raw = base64.b64decode(''.join(result['data']['stdout'].split()), validate=True)
        except (ValueError, TypeError):
            return {'code': 502, 'data': {}, 'msg': 'Invalid screenshot receipt'}
        if not raw.startswith(b'\x89PNG\r\n\x1a\n'):
            return {'code': 502, 'data': {}, 'msg': 'Android did not return a PNG'}
        with self.lock:
            if self.captures.get(identity) is not ticket:
                return {'code': 409, 'data': {}, 'msg': 'Capture invalidated'}
            self.screenshots[identity] = (time.monotonic(), raw)
            if len(self.screenshots) > 64:
                self.screenshots.pop(next(iter(self.screenshots)))
        return raw, 'image/png'

    def stream(self, row):
        identity = row.get('db_id', '')
        import re
        if not re.fullmatch(r'KILO[A-F0-9]{20}', identity):
            return {}
        try:
            record = json.loads((self.stream_dir / (identity + '.json')).read_text())
            if (record.get('db_id') != identity or record.get('created') != row.get('created')
                    or not record.get('listening') or row.get('state') != 'running'
                    or not 0 <= time.time() * 1000 - record.get('updated_at', 0) < 10000):
                return {}
            for key in ['video_port', 'audio_port', 'touch_port']:
                if type(record.get(key)) is not int or not 1024 <= record[key] <= 65535:
                    return {}
            return record
        except (OSError, ValueError, TypeError):
            return {}

    def call(self, path, body=None, key=None):
        headers = {'Content-Type': 'application/json'}
        if key:
            headers['Idempotency-Key'] = key
        req = urllib.request.Request(self.upstream + path,
              data=None if body is None else json.dumps(body).encode(), headers=headers)
        try:
            # Image import can spend 600s loading and another 25s inspecting.
            timeout = (840 if path == '/api/images/build'
                       else 660 if path == '/api/images/import'
                       else 240 if path == '/container_api/v1/clone'
                       else 180 if path == '/api/images/template/prewarm'
                       else 40)
            if path == '/api/images/install':
                timeout = 1790
            elif path == '/api/images/verify_translation':
                timeout = 540
            elif path == '/api/images/check_gms':
                timeout = 600
            elif path in ('/container_api/v1/run', '/container_api/v1/reboot', '/container_api/v1/reset'):
                ids = (body or {}).get('db_ids')
                timeout = 120 * (max(1, min(32, len(ids))) if isinstance(ids, list) else 1)
            elif body and path in ('/container_api/v1/create', '/container_api/v1/recreate'):
                timeout = 180
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            return json.load(e)

    def build_image(self, fields):
        # Only accept the manifest and numbered inputs. The engine generates its
        # own Dockerfile after validating the complete kit against local profiles.
        invalid = {'code': 400, 'data': {}, 'msg': '镜像清单或素材不完整'}
        if fields is None or 'kiloray.json' not in fields:
            return invalid
        names = set(fields.keys())
        if not 1 <= len(names) <= 66 or names != {'kiloray.json'} | {'asset-' + str(i) for i in range(len(names) - 1)}:
            return invalid
        root = self.identity_file.parent.resolve() / 'linux-runtime' / 'image-builds'
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if root.resolve() != root:
            return invalid
        with tempfile.TemporaryDirectory(dir=root, prefix='recipe-') as directory:
            for name in names:
                item = fields[name]
                if isinstance(item, list) or item.filename != name or item.file is None or item.done == -1:
                    return invalid
                length = item.file.seek(0, 2)
                if not 0 < length <= (128 * 1024 if name == 'kiloray.json' else 1024**3):
                    return invalid
                item.file.seek(0)
                with (pathlib.Path(directory) / name).open('xb') as output:
                    shutil.copyfileobj(item.file, output, 1024**2)
            return self.call('/api/images/build', {'kit_dir': directory})

    def handle(self, method, path, body, host, fields=None, request_key=None):
        raw_path, path = path, urlsplit(path).path
        with self.lock:
            # Only endpoint/method observations, never user commands or credentials.
            self.trace.append({'method': method, 'path': path})
            self.trace = self.trace[-200:]
        if path in ('/v1/image_sources', '/v1/pull_image', '/v1/verify_translation'):
            listing = path == '/v1/image_sources'
            if method != ('GET' if listing else 'POST'):
                return {'code': 405, 'data': {}, 'msg': '镜像请求方法错误'}
            if path != raw_path or fields is not None or not listing and not isinstance(body, dict):
                return {'code': 400, 'data': {}, 'msg': '镜像请求参数错误'}
            if listing:
                return self.call('/api/images/sources')
            return self.call('/api/images/install' if path == '/v1/pull_image' else '/api/images/verify_translation', body)
        if path == '/v1/build_image' and method == 'POST':
            return self.build_image(fields)
        if path == '/v1/check_gms_image':
            if method != 'POST':
                return {'code': 405, 'data': {}, 'msg': '镜像检查仅支持 POST'}
            if (path != raw_path or fields is not None or not isinstance(body, dict)
                    or set(body) != {'name', 'reference'}):
                return {'code': 400, 'data': {}, 'msg': '镜像检查仅接受镜像名称和引用'}
            return self.call('/api/images/check_gms', body)
        if path in ('/', '/ui', '/ui/') and method == 'GET':
            html = (SERVER / 'dashboard.html').read_bytes()
            return html, 'text/html; charset=utf-8'
        ops = self.ops.handle(method, raw_path, body, fields, host)
        if ops is not None:
            return ops
        if path == '/v1/discover' and method == 'GET':
            with self.lock:
                listeners = sorted(self.discovery_listeners)
            return {'code': 200, 'msg': 'success', 'data': {
                'enabled': bool(listeners), 'device_id': self.identity, 'protocol': 'lgcloud',
                'listeners': [{'ip': ip, 'port': port} for ip, port in listeners]}}
        if path == '/replica/version' and method == 'GET':
            upstream = self.call('/api/runtime')
            return {'code': 200, 'data': {'runtime': GATEWAY_RUNTIME,
                    'upstream_runtime': upstream.get('data') if upstream.get('code') == 200 else None,
                    'complete_replica': False}, 'msg': 'success'}
        if path == '/v1/authenticity/keybox':
            from device_authenticity import DeviceAuthenticityManager
            mgr = DeviceAuthenticityManager(self.identity_file.parent, android=self.android)
            if method == 'GET':
                return {'code': 200, 'data': mgr.keybox_status(), 'msg': 'success'}
            if method == 'POST':
                try:
                    data = mgr.delete_keybox() if body.get('action') == 'delete' else mgr.save_keybox(body.get('xml', ''))
                    return {'code': 200, 'data': data, 'msg': 'success'}
                except ValueError as exc:
                    return {'code': 400, 'data': {}, 'msg': str(exc)}
        if path == '/v1/authenticity/apply' and method == 'POST':
            iid = str(body.get('id') or body.get('instance_id') or '')
            if re.fullmatch(r'KILO[A-F0-9]{20}', iid):
                from device_authenticity import DeviceAuthenticityManager
                mgr = DeviceAuthenticityManager(self.identity_file.parent, android=self.android)
                try:
                    return {'code': 200, 'data': mgr.apply_android_hardening(iid, extra_targets=body.get('targets')), 'msg': 'success'}
                except Exception as exc:
                    return {'code': 502, 'data': {}, 'msg': str(exc)}
            return self.call(raw_path, body)
        if path == '/v1/authenticity/audit' and method == 'GET':
            qs = parse_qs(urlsplit(raw_path).query) if 'raw_path' in locals() else {}
            iid = (qs.get('id') or [''])[0]
            if re.fullmatch(r'KILO[A-F0-9]{20}', iid):
                from device_authenticity import DeviceAuthenticityManager
                mgr = DeviceAuthenticityManager(self.identity_file.parent, android=self.android)
                try:
                    return {'code': 200, 'data': mgr.audit_android(iid), 'msg': 'success'}
                except Exception as exc:
                    return {'code': 502, 'data': {}, 'msg': str(exc)}
            return self.call(raw_path)
        if path.startswith('/v1/managed_workflows') or path.startswith('/v1/cf_email'):
            return self.call(raw_path, body if method == 'POST' else None)
        if path == '/v1/automation':
            if method != 'POST' or not hasattr(self.android, 'automation'):
                return {'code': 405, 'data': {}, 'msg': '主机未启用脚本执行器'}
            try:
                return {'code': 200, 'data': self.android.automation.request(body), 'msg': 'success'}
            except AndroidError as error:
                return {'code': error.code, 'data': {}, 'msg': str(error)}
        if path == '/replica/compatibility':
            return {'code': 200, 'data': {'backend': 'kiloray',
                'host_id': self.identity, 'requests': self.trace,
                'runtime': GATEWAY_RUNTIME,
                'client_add_host_ready': True, 'video_verified': False,
                'android_boot_verified': False}, 'msg': 'success'}
        initialization_status = re.fullmatch(r'/container_api/v1/initialization_status/(KILO[A-F0-9]{20})', path)
        if initialization_status and method == 'GET':
            identity = initialization_status.group(1)
            try:
                data = self.initialization.status(identity, self.legacy.detail(identity))
                return {'code': 200, 'data': data, 'msg': 'success'}
            except AndroidError as error:
                return {'code': error.code, 'data': {}, 'msg': str(error)}
        if path.startswith('/android_api/v2/') or path.startswith('/android_api/v1/shell/'):
            # The desktop client treats this exact shell probe as admission to
            # preparation. Boot=1 alone does not mean host initialization finished.
            # Return an explicit pending response rather than falsifying getprop.
            probe = body.get('cmd', body.get('command'))
            boot_match = re.fullmatch(r'/android_api/(?:v1/shell/(KILO[A-F0-9]{20})|v2/(KILO[A-F0-9]{20})/system/shell)', path)
            if method == 'POST' and boot_match and isinstance(probe, str) and probe.strip() == 'getprop sys.boot_completed':
                identity = next(i for i in boot_match.groups() if i)
                try:
                    row = self.legacy.detail(identity)
                    status = self.initialization.status(identity, row)
                    if (status['status'] not in ('ready', 'not_requested') or
                            status['status'] == 'not_requested' and row.get('initialization_required')):
                        return {'code': 422 if status['status'] == 'failed' else 409,
                                'data': dict(status, host_ip=host),
                                'msg': 'Android initialization ' + status['status'] +
                                       (' at ' + status['stage'] if status.get('stage') else '')}
                except AndroidError as error:
                    return {'code': error.code, 'data': {}, 'msg': str(error)}
            result = self.android.handle(method, raw_path, body, host, fields)
            if result is not None:
                return result
        proxy = self.proxy.handle(method, raw_path, body, host)
        if proxy is not None:
            return proxy
        sim = self.sim.handle(method, raw_path, body, host)
        if sim is not None:
            return sim
        adi = self.adi.handle(method, raw_path, fields, host)
        if adi is not None:
            return adi
        cert = self.cert.handle(method, raw_path, body, fields, host)
        if cert is not None:
            return cert
        if path == '/v1/import_image' and method == 'POST':
            if fields is None or 'file' not in fields:
                return {'code': 400, 'data': {}, 'msg': 'Multipart image archive file is required'}
            upload = fields['file'][0] if isinstance(fields['file'], list) else fields['file']
            if not upload.filename or not upload.file:
                return {'code': 400, 'data': {}, 'msg': 'Missing image upload'}
            with tempfile.NamedTemporaryFile(prefix='kiloray-img-', suffix='.tar') as tmp:
                upload.file.seek(0)
                shutil.copyfileobj(upload.file, tmp, 1024 * 1024)
                tmp.flush()
                tmp_path = tmp.name
                return self.call('/api/images/import', {
                    'tar_path': tmp_path,
                    'name': fields.getfirst('name', '') or pathlib.Path(upload.filename or '').stem,
                    'android': fields.getfirst('android', '16') or '16',
                    'arm_translation': fields.getfirst('arm_translation', '') or None,
                })
        legacy = self.legacy.handle(method, raw_path, body, host, fields, request_key)
        if legacy is not None:
            return legacy
        if path == '/v1/get_hardware_cfg':
            # Discovery identifies this host service even while Android is bootstrapping.
            # Inventory, lifecycle and media still report their actual availability.
            hm = {}
            try:
                res = self.call('/api/host_metrics')
                if isinstance(res, dict) and res.get('code') == 200:
                    hm = res.get('data') or {}
            except Exception:
                hm = {}
            mem_mb = round(hm['mem_total_bytes'] / 1024**2, 1) if hm.get('mem_total_bytes') else None
            return {'code': 200, 'data': {'device_id': self.identity, 'node_id': self.identity,
                'ip': host, 'model': 'KILORAY', 'version': '0.2.0',
                'os_version': hm.get('os_version') or 'independent-runtime',
                'kernel_version': hm.get('kernel_version'),
                'ncpu': hm.get('ncpu'), 'architecture': hm.get('architecture'),
                'isShare': False, 'url': '', 'mem_total': hm.get('mem_total') or mem_mb,
                'mem_use': round(hm['mem_total'] - hm['mem_available'], 1)
                           if hm.get('mem_total') and hm.get('mem_available') is not None else None,
                'cpuload': hm.get('cpu_percent'), 'cputemp': None, 'mmc_total': None, 'mmc_use': None,
                'ssd_total': None, 'ssd_use': None}, 'msg': 'success'}
        if path == '/v1/systeminfo':
            storage = self.call('/api/storage')
            capacity = storage['data'] if storage.get('code') == 200 else {}
            hm = {}
            try:
                res = self.call('/api/host_metrics')
                if isinstance(res, dict) and res.get('code') == 200:
                    hm = res.get('data') or {}
            except Exception:
                hm = {}
            mem_mb = round(hm['mem_total_bytes'] / 1024**2, 1) if hm.get('mem_total_bytes') else None
            if not capacity and not hm:
                return storage
            metrics = {key: hm.get(key) for key in METRIC_FIELDS + ADMISSION_FIELDS}
            metrics['mem_total'] = hm.get('mem_total') or mem_mb
            return {'code': 200, 'data': {'node_id': self.identity, 'cbs_version': '0.2.0',
                'kernel_version': hm.get('kernel_version'), 'cpu': hm.get('cpu_percent'), 'ncpu': hm.get('ncpu'),
                'architecture': hm.get('architecture'),
                **metrics, 'temperatures': None, 'mmc_percent': None, 'ssd_percent': capacity.get('used_percent'),
                'mmc_total': None, 'ssd_total': capacity['total_bytes'] / 1024**2 if capacity else None,
                'storage_scope': capacity.get('scope'),
                'backup_staging_available_bytes': capacity.get('backup_staging_available_bytes')}, 'msg': 'success'}
        if path == '/v1/net_info' and method == 'GET':
            try:
                net = ipaddress.ip_network(host + '/24', strict=False)
                gw = str(net.network_address + 1)
                subnet = str(net)
            except ValueError:
                gw, subnet = '', ''
            return {'code': 200, 'data': {'host_ip': host, 'netmask': '255.255.255.0',
                    'gateway': gw, 'subnet': subnet, 'network_mode': 'bridge'}, 'msg': 'success'}
        if path == '/v1/prune_images' and method == 'GET':
            return self.call(raw_path)
        if path == '/v1/heartbeat':
            from gms_bundle import X86_BASE
            result = self.call(path)
            if result.get('code') == 200:
                result['data'].update(automation_version=int(hasattr(self.android, 'automation')), commit_id='kiloray',
                    hosted_sdk_version=int(hasattr(getattr(self.android, 'automation', None), 'hosted')),
                    plugin_sdk_version=int(hasattr(getattr(self.android, 'automation', None), 'plugins')),
                    image_upload_limit_mib=image_upload_limit_mib(host),
                    image_recipe_version=1, gms_bundle_version=1, gms_x86_base=X86_BASE,
                    adi_custom_modify_supported=False, adi_preserve_supported=False)
            return result
        if path == '/v1/get_img_list':
            result = self.call(path)
            if result.get('code') == 200:
                profiles = [p for p in result['data']['list'] if not p.get('disabled') and
                            not (p.get('native_runtime') and not p.get('validated'))]
                result['data'] = [dict(p, repository=client_repository(p),
                    image_id=p.get('image_id', ''), image=p['reference'], android_version=p['android']) for p in profiles]
                for profile in result['data']:
                    if profile.get('arm_translation'):
                        profile['arm_translation_ready'] = verified_translation_id(profile) is not None
            return result
        if path.startswith('/container_api/v1/screenshots/') and method == 'GET':
            return self.screenshot(path.rsplit('/', 1)[1])
        if path.startswith('/android_api/v1/proxy_get/') and method == 'GET':
            identity = path.rsplit('/', 1)[1]
            detail = self.call('/container_api/v1/get_android_detail/' + identity)
            if detail.get('code') != 200:
                return detail
            # This backend has no proxy setter yet; never invent an applied proxy.
            return {'code': 200, 'data': {'db_id': identity, 'proxy_config': None}, 'msg': 'Proxy is not configured by this runtime'}
        if path == '/container_api/v1/get_db' or path.startswith('/container_api/v1/get_android_detail/'):
            result = self.call(path, {} if path.endswith('/get_db') else None)
            if result.get('code') == 200:
                rows = result['data']['list'] if path.endswith('/get_db') else [result['data']]
                for row in rows:
                    row.update(host_ip=host, user_ip=host, ip='', network='bridge',
                        network_mode='bridge', adb=row.get('adb_port'), adb_index=row.get('adb_port'),
                        tcp_port=0, tcp_audio_port=0, tcp_control_port=0,
                        stream_ready=False, relay_ready=False, adaptive_stream=False)
                    stream = self.stream(row)
                    if stream:
                        row.update(tcp_port=stream['video_port'], tcp_audio_port=stream['audio_port'],
                            tcp_control_port=stream['touch_port'],
                            relay_ready=stream.get('on_demand') is True and stream.get('android_boot_verified') is True,
                            adaptive_stream=stream.get('adaptive_stream') is True,
                            main_active=stream.get('main_active') is True,
                            preview_active=stream.get('preview_active') is True,
                            stream_ready=stream.get('video_packets', 0) > 0)
                        if row['stream_ready'] and row['main_active']:
                            if stream.get('encoder') in ('android', 'h264_vaapi'):
                                row['stream_encoder'] = stream['encoder']
                                if stream.get('encoder_transport') in ('local', 'adb', 'android'):
                                    row['stream_transport'] = stream['encoder_transport']
                                if stream.get('encoder_policy') in ('local', 'low_memory', 'pixel_budget', 'no_mount', 'cooldown'):
                                    row['stream_policy'] = stream['encoder_policy']
                            if stream.get('encoder_fallback') == 'capture_unavailable':
                                row['stream_fallback'] = True
            return result
        if path == '/container_api/v1/delete' and method == 'POST':
            return self.delete(body, host)
        if path in ['/container_api/v1/' + a for a in ['run', 'stop', 'reboot', 'reset']]:
            if body.get('scdArgs'):
                try:
                    identities = self.legacy.ids(body.get('db_ids'))
                    for identity in identities:
                        self.legacy.scd(identity, body['scdArgs'])
                except (ValueError, TypeError, AndroidError):
                    return {'code': 400, 'data': {}, 'msg': 'Invalid streaming settings'}
            res = self.call(path, {key: value for key, value in body.items() if key != 'scdArgs'})
            if path.endswith('/reset') and res.get('code') == 200:
                for row in res.get('data', {}).get('list', []):
                    if row.get('db_id'):
                        self.initialization.clear(row['db_id'])
            return res
        if path == '/container_api/v1/clone' and method == 'POST':
            return self.call(path, body)
        if path == '/container_api/v1/clone_status' and method == 'GET':
            return self.call(path)
        if path in ('/container_api/v1/update_resources', '/container_api/v1/wake',
                        '/container_api/v1/watchdog/reset') and method == 'POST':
            return self.call(path, body)
        if path == '/container_api/v1/watchdog/status' and method == 'GET':
            return self.call(raw_path)
        if path == '/api/images/capabilities' and method == 'POST':
            return self.call(path, body)
        if path in ('/api/images/template/prewarm', '/api/images/template/delete') and method == 'POST':
            return self.call(path, body)
        if path == '/api/images/template/status' and method == 'GET':
            return self.call(path)
        if re.fullmatch(r'/container_api/v1/rename/KILO[A-F0-9]{20}/.+', path) and method == 'GET':
            return self.call(path)
        if raw_path == '/ios_api/v1/list?probe=0' and method == 'GET':
            return self.call(raw_path)
        if path in ('/ios_api/v1/capabilities', '/ios_api/v1/list', '/ios_api/v1/snapshots',
                    '/ios_api/v1/accounts/backups', '/ios_api/v1/workflows/status',
                    '/ios_api/v1/workflows/templates', '/ios_api/v1/workflows/recipes',
                    '/ios_api/v1/pools', '/ios_api/v1/ui_tree',
                    '/pool_api/v1/accounts', '/pool_api/v1/accounts/export_csv',
                    '/pool_api/v1/config', '/pool_api/v1/batch/status') and method == 'GET':
            return self.call(raw_path)
        if path in ('/ios_api/v1/create', '/ios_api/v1/run', '/ios_api/v1/stop', '/ios_api/v1/reboot', '/ios_api/v1/delete',
                    '/ios_api/v1/clone', '/ios_api/v1/install_ipa', '/ios_api/v1/reset', '/ios_api/v1/disk/reclaim',
                    '/container_api/v1/disk/reclaim',
                    '/ios_api/v1/snapshots/create', '/ios_api/v1/snapshots/restore', '/ios_api/v1/snapshots/delete',
                    '/ios_api/v1/proxy/apply', '/ios_api/v1/proxy/clear', '/ios_api/v1/proxy/status',
                    '/ios_api/v1/env/set', '/ios_api/v1/input/text',
                    '/ios_api/v1/accounts/export', '/ios_api/v1/accounts/restore', '/ios_api/v1/accounts/delete',
                    '/ios_api/v1/pools/save', '/ios_api/v1/pools/assign_proxy',
                    '/ios_api/v1/workflows/run', '/ios_api/v1/workflows/stop',
                    '/ios_api/v1/workflows/recipes/save', '/ios_api/v1/workflows/recipes/delete',
                    '/pool_api/v1/config',
                    '/pool_api/v1/dm/import', '/pool_api/v1/schedule',
                    '/pool_api/v1/batch/start', '/pool_api/v1/batch/stop') and method == 'POST':
            return self.call(path, body)
        if re.fullmatch(r'/ios_api/v1/logs/IOS[A-F0-9]{20}', path) and method == 'GET':
            return self.call(path)
        return {'code': 501, 'data': {}, 'msg': 'Unsupported KILORAY operation: ' + path}

    def ios_panel_ports(self, identity):
        if not isinstance(identity, str) or not re.fullmatch(r'IOS[A-F0-9]{20}', identity):
            return None, None
        # Do not cache a port across requests: it can be reallocated on delete.
        # Older control servers ignore both parameters and return a complete list.
        listing = self.call('/ios_api/v1/list?id=' + identity + '&probe=0')
        if listing.get('code') != 200:
            return None, None
        for row in (listing.get('data') or {}).get('list', []):
            if row.get('id') == identity and row.get('state') == 'running':
                web, ws = row.get('web_port'), row.get('ws_port')
                if type(web) is int and 18400 <= web <= 18999 and type(ws) is int and ws == web + 1000:
                    return web, ws
        return None, None


def make_discovery(adapter, address, network=None):
    """Reply to the desktop client's unicast lgcloud/CBS discovery protocol."""
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            packet, sock = self.request
            if network and ipaddress.ip_address(self.client_address[0]) not in network:
                return
            if packet == b'lgcloud':
                reply = ('CBS:' + adapter.identity + ':KILORAY').encode('ascii')
                sock.sendto(reply, self.client_address)

    class DiscoveryServer(socketserver.UDPServer):
        def serve_forever(self, poll_interval=0.5):
            with adapter.lock:
                adapter.discovery_listeners.add(self.server_address)
            try:
                super().serve_forever(poll_interval)
            finally:
                with adapter.lock:
                    adapter.discovery_listeners.discard(self.server_address)

    return DiscoveryServer(address, Handler)


def make_gateway(adapter, address=('127.0.0.1', 18182), network=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def handle_request(self):
            fields = None
            try:
                self.connection.settimeout(45)
                if network and ipaddress.ip_address(self.client_address[0]) not in network:
                    raise ValueError('Peer outside configured LAN')
                host = self.headers.get('Host', '').split(':')[0]
                allowed_hosts = {address[0]}
                if ipaddress.ip_address(address[0]).is_loopback:
                    allowed_hosts.update(['127.0.0.1', 'localhost'])
                if host not in allowed_hosts:
                    raise ValueError('Unexpected Host')
                origin = self.headers.get('Origin')
                # Electron's file:// renderer origin is null, as in the existing client.
                if origin and origin != 'null' and origin != 'http://' + self.headers.get('Host'):
                    raise ValueError('Cross-origin request refused')
                length = int(self.headers.get('Content-Length', '0'))
                if urlsplit(self.path).path in BACKUP_PATHS:
                    if self.headers.get('Transfer-Encoding') or not 0 <= length <= MAX_UPLOAD:
                        raise ValueError('Invalid backup request length')
                    self.connection.settimeout(900)
                    forward_backup(self, adapter.upstream, length)
                    return
                ios_panel = re.fullmatch(r'/ios_api/v1/panel/(IOS[A-F0-9]{20})/(snapshot\.jpg|stream\.mjpg|api/status|api/touch|api/key|api/swipe)', urlsplit(self.path).path)
                if ios_panel:
                    ios_id, subpath = ios_panel.groups()
                    web_port, ws_port = adapter.ios_panel_ports(ios_id)
                    port = ws_port if subpath == 'snapshot.jpg' else web_port
                    if subpath == 'snapshot.jpg':
                        subpath += '?id=' + ios_id
                    if not port:
                        self.send_error(404, 'iOS panel unavailable')
                        return
                    payload = self.rfile.read(length) if self.command == 'POST' and 0 <= length <= 65536 else None
                    # A static iOS screen need not send a new MJPEG part every 15 s.
                    conn = http.client.HTTPConnection('127.0.0.1', int(port),
                                                      timeout=120 if subpath == 'stream.mjpg' else 15)
                    try:
                        hdrs = {'Content-Type': 'application/json'} if payload is not None else {}
                        snapshot = self.command == 'GET' and subpath.startswith('snapshot.jpg?')
                        try:
                            conn.request(self.command, '/' + subpath, body=payload, headers=hdrs)
                            resp = conn.getresponse()
                        except (OSError, http.client.HTTPException):
                            if not snapshot:
                                self.send_error(502, 'Panel unavailable')
                                return
                            resp = None
                        if snapshot and (resp is None or resp.status == 503):
                            # The guest web panel also keeps a JPEG. Recheck the
                            # running instance before a fallback to a different port.
                            if resp is not None:
                                resp.close()
                            conn.close()
                            if adapter.ios_panel_ports(ios_id) != (web_port, ws_port):
                                self.send_error(409, 'Panel changed')
                                return
                            conn = http.client.HTTPConnection('127.0.0.1', web_port, timeout=5)
                            conn.request('GET', '/frame.jpg')
                            resp = conn.getresponse()
                        self.send_response(resp.status)
                        ct = resp.getheader('Content-Type')
                        if ct:
                            self.send_header('Content-Type', ct)
                        self.send_header('Cache-Control', 'no-store')
                        self.end_headers()
                        if subpath == 'stream.mjpg':
                            self.connection.settimeout(15)
                            while True:
                                chunk = resp.read1(16384)
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                self.wfile.flush()
                        else:
                            data = resp.read()
                            self.wfile.write(data)
                    except (OSError, http.client.HTTPException):
                        pass
                    finally:
                        conn.close()
                    return
                multipart = self.headers.get('Content-Type', '').startswith('multipart/form-data')
                building = self.command == 'POST' and urlsplit(self.path).path == '/v1/build_image'
                if self.command == 'POST' and urlsplit(self.path).path in (
                        '/v1/check_gms_image', '/v1/pull_image', '/v1/verify_translation'):
                    if self.headers.get_content_type() != 'application/json' or length > 2048:
                        raise ValueError('Image checks require a JSON selection')
                if building and (not multipart or origin or self.headers.get('X-Kiloray-Build') != '1'):
                    raise ValueError('Image builds require the desktop client')
                image_upload = building or (multipart and self.command == 'POST' and urlsplit(self.path).path == '/v1/import_image')
                limit_mib = image_upload_limit_mib(host) if image_upload else (512 if multipart else 1)
                if self.headers.get('Transfer-Encoding') or not 0 <= length <= limit_mib * 1024**2:
                    raise ValueError('Invalid request length')
                if image_upload:
                    if shutil.disk_usage(tempfile.gettempdir()).free < (3 if building else 2) * length + 256 * 1024**2:
                        raise OSError('Insufficient image staging space')
                    self.connection.settimeout(900)
                if multipart:
                    fields = MultipartForm(self.rfile, self.headers['Content-Type'], length,
                                           max_fields=4 if image_upload and not building else 66)
                    body = {}
                else:
                    body = json.loads(self.rfile.read(length) or b'{}')
                    if not isinstance(body, dict):
                        raise ValueError('JSON object required')
                t0 = time.monotonic()
                if (self.command == 'POST' and urlsplit(self.path).path in (*relay_control.ACTIONS, '/v1/automation') and
                        (network or not relay_control.authorized(self.path, self.headers.get('X-Kiloray-Relay')))):
                    result = {'code': 403, 'data': {}, 'msg': '需要已配对的加密连接'}
                else:
                    result = adapter.handle(self.command, self.path, body, host, fields,
                        self.headers.get('X-Idempotency-Key') or self.headers.get('Idempotency-Key'))
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                status_code = 200 if isinstance(result, tuple) else result.get('code', 200)
                adapter.ops.record_request(self.command, urlsplit(self.path).path, status_code, elapsed_ms,
                                           result.get('msg', '') if not isinstance(result, tuple) else '')
            except (ValueError, TypeError):
                result = {'code': 400, 'data': {}, 'msg': 'Invalid request'}
            except (OSError, KeyError):
                result = {'code': 503, 'data': {}, 'msg': 'Independent runtime unavailable'}
            finally:
                if fields is not None:
                    fields.close()
            binary = isinstance(result, tuple)
            data = result[0] if binary else json.dumps(result, ensure_ascii=False).encode()
            if binary and hasattr(data, 'read'):
                with data:
                    size = data.seek(0, 2)
                    data.seek(0)
                    self.send_response(200)
                    self.send_header('Content-Type', result[1])
                    self.send_header('Content-Length', str(size))
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Content-Disposition', 'attachment')
                    self.end_headers()
                    shutil.copyfileobj(data, self.wfile, 256 * 1024)
                return
            self.send_response(200)
            self.send_header('Content-Type', result[1] if binary else 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        do_GET = handle_request
        do_POST = handle_request

    server = ThreadingHTTPServer(address, Handler)
    server.daemon_threads = True
    return server


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--upstream', default='http://127.0.0.1:18193')
    p.add_argument('--port', type=int, default=18182)
    p.add_argument('--identity-file', default=str(PROJECT / 'state/compat-host-id'))
    p.add_argument('--lan-cidr', action='append', default=[],
                   help='Own LAN IPv4/netmask, e.g. 192.168.50.240/24; enables HTTP and UDP discovery on that address')
    args = p.parse_args()
    adapter = Gateway(args.upstream, args.identity_file)
    if sys.platform.startswith('linux'):
        from automation import Automation
        Automation(adapter.android)
    interfaces = []
    for value in args.lan_cidr:
        interface = ipaddress.ip_interface(value)
        if (interface.version != 4 or not interface.ip.is_private or interface.ip.is_loopback
                or interface.ip in [interface.network.network_address, interface.network.broadcast_address]):
            p.error('--lan-cidr requires this machine\'s private LAN IPv4 address/netmask')
        if str(interface.ip) not in [str(i.ip) for i in interfaces]:
            interfaces.append(interface)
    servers = []
    try:
        servers.append(make_gateway(adapter, ('127.0.0.1', args.port)))
        for interface in interfaces:
            ip = str(interface.ip)
            servers.append(make_gateway(adapter, (ip, args.port), interface.network))
            servers.append(make_discovery(adapter, (ip, 7678), interface.network))
        for server in servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            print('%s listening: %s' % ('UDP discovery' if isinstance(server, socketserver.UDPServer)
                                      else 'KILORAY HTTP', server.server_address), flush=True)
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        for server in servers:
            server.server_close()
