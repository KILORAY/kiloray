"""Ephemeral, paired-host jobs for the KILORAY hosted plugin protocol.

The marketplace runs the workflow. Only explicitly granted device operations
reach this host. A ticket is single use, so there is no job replay on restart.
"""
import hashlib
import http.client
import json
import re
import threading
import time

from android_errors import AndroidError
from automation_device import Device, IosDevice
from plugin_format import authorize, validate_grants, validate_manifest


HOST = 'o0o0o0o0o0o0.xyz'
TOKEN = re.compile('[0-9a-f]{64}')
ACTIONS = {
    'battery': 0, 'screenshot_hash': 0, 'wait_change': 2, 'page': 0,
    'wait': 2, 'tap_point': 2, 'swipe': 0, 'swipe_points': 5, 'tap': 1,
    'press_key': 1, 'home': 0, 'back': 0, 'input': 1, 'open': 1,
}
MAX_RECEIPTS = 512
MAX_ACTIVE = 4
RETAIN_SECONDS = 1800


class HostedError(Exception):
    """Safe fixed error messages, never raw device, network or plugin errors."""


class Stopped(Exception):
    pass


def _token(value):
    return isinstance(value, str) and TOKEN.fullmatch(value)


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'), sort_keys=True).encode()


def _post(action, timeout, **payload):
    raw = _encode(payload)
    if len(raw) > 108 * 1024:
        raise HostedError('设备回执过大')
    # No client-supplied URL, redirects, ambient credentials or disabled TLS verification.
    conn = http.client.HTTPSConnection(HOST, timeout=timeout)
    try:
        conn.request('POST', '/api/hosted/' + action, raw,
                     {'Content-Type': 'application/json', 'Origin': 'https://' + HOST})
        response = conn.getresponse()
        if response.status != 200:
            messages = {
                401: '请重新登录插件市场', 403: '托管授权无效', 408: '托管执行超时',
                409: '授权或并发状态已变化，请刷新后核对', 410: '托管任务已过期或结束',
                429: '托管容量已满，请稍后重试',
            }
            raise HostedError(messages.get(response.status, '托管服务请求失败'))
        data = response.read(128 * 1024 + 1)
        if len(data) > 128 * 1024 or response.headers.get_content_type() != 'application/json':
            raise HostedError('托管响应无效')
        result = json.loads(data)
        if type(result) is not dict:
            raise HostedError('托管响应无效')
        return result
    finally:
        conn.close()


def _validate_request(data):
    expected = data.get('expected')
    identity = data.get('device')
    if not (data.keys() == {'op', 'id', 'device', 'ticket', 'expected'} and _token(data['ticket'])
            and type(expected) is dict
            and expected.keys() - {'created'} == {'productId', 'version', 'publisher', 'platform', 'grants'}
            and ('created' not in expected or (type(expected['created']) is str and 1 <= len(expected['created']) <= 100))
            and _token(expected['publisher']) and expected['platform'] in ('android', 'ios')
            and type(expected['productId']) is str and 1 <= len(expected['productId']) <= 128
            and type(expected['version']) is str and 1 <= len(expected['version']) <= 64
            and type(expected['grants']) is list and 1 <= len(expected['grants']) <= 7
            and all(type(v) is str and 1 <= len(v) <= 32 for v in expected['grants'])
            and len(set(expected['grants'])) == len(expected['grants'])
            and type(identity) is str and re.fullmatch(r'(KILO|IOS)[A-F0-9]{20}', identity)
            and identity.startswith('KILO' if expected['platform'] == 'android' else 'IOS')):
        raise AndroidError('托管任务参数无效', 400)


def _inspect(ticket, expected):
    info = _post('inspect', 12, ticket=ticket)
    try:
        manifest = validate_manifest(info['manifest'])
        validate_grants(manifest, expected['grants'])
        if (manifest['id'] == expected['productId'] and manifest['version'] == expected['version']
                and info['publisher'] == expected['publisher'] and info['platform'] == expected['platform']
                and info['platform'] in manifest['platforms']):
            return manifest
    except (TypeError, ValueError, KeyError):
        pass
    raise HostedError('插件版本、发布者、平台或权限不匹配')


def _generation(api, identity):
    if identity.startswith('KILO'):
        row = api.target(identity)
    else:
        response = api.call('/ios_api/v1/list?id=' + identity + '&probe=0')
        rows = response['data']['list'] if response.get('code') == 200 else []
        row = rows[0] if len(rows) == 1 else {}
    if row.get('db_id') != identity or not row.get('created'):
        raise HostedError('无法核对云机身份')
    return row['created']


class Job:
    """Keep only a request digest and a short-lived result after execution."""

    def __init__(self, key, digest):
        self.digest = digest
        self.cancel = threading.Event()
        self.receipt = dict(id=key, status='queued', step='', calls=0)
        self.expires = None
        self.deadline = time.monotonic() + 30

    def check(self):
        if self.cancel.is_set():
            raise Stopped()
        if time.monotonic() >= self.deadline:
            raise TimeoutError()

    def post(self, action, **payload):
        self.check()
        return _post(action, max(.1, self.deadline - time.monotonic()), **payload)

    def execute(self, ticket, device, manifest, lock):
        # This is the same pseudonymous device key as plugin-sdk/hosted.py.
        fingerprint = hashlib.sha256((device.id + '/' + str(device.created)).encode()).hexdigest()
        run, seq = None, 0
        self.deadline = time.monotonic() + manifest['limits']['timeoutMs'] / 1000 + 10
        try:
            job = self.post('start', ticket=ticket, deviceId=fingerprint)
            while 'result' not in job:
                if (job.keys() != {'op', 'args', 'seq', 'run'} or type(job['seq']) is not int
                        or job['seq'] != seq + 1 or not _token(job['run']) or run not in (None, job['run'])):
                    raise HostedError('托管步骤顺序错误')
                run, seq = job['run'], job['seq']
                self.check()
                op, args = job['op'], job['args']
                if (seq > manifest['limits']['maxCalls'] or type(op) is not str or op not in ACTIONS
                        or type(args) is not list or len(args) != ACTIONS[op]):
                    raise HostedError('托管动作无效')
                try:
                    authorize(manifest, op)
                except ValueError:
                    raise HostedError('插件动作未获授权') from None
                with lock:
                    self.receipt.update(step=op, calls=seq)
                device.target()
                if op == 'open':
                    args = [device.resolve_app(args[0])]
                value = device.action(op, args)
                device.target()
                job = self.post('next', run=run, seq=seq, value=value)
            self.check()
            encoded = _encode(job)
            if (job.keys() != {'result'} or len(encoded) > 4096 or ticket.encode() in encoded
                    or (run and run.encode() in encoded)):
                raise HostedError('托管结果无效')
            device.target()
            return job['result']
        except Exception:
            if run:
                try:
                    _post('abort', 5, run=run, seq=seq)
                except Exception:
                    # The service also expires lost continuations; never replay a
                    # possibly completed operation after a transport error.
                    pass
            raise


class HostedJobs:
    def __init__(self, queue, acquire):
        self.queue = queue
        self.acquire = acquire
        self.jobs = {}

    def request(self, data):
        key, op = data.get('id'), data['op']
        if not (isinstance(key, str) and re.fullmatch('[0-9a-f]{32}', key)):
            raise AndroidError('托管任务编号无效', 400)
        if op == 'hosted.run':
            _validate_request(data)
            digest = hashlib.sha256(_encode(data)).digest()
        elif op not in ('hosted.status', 'hosted.cancel') or data.keys() != {'id', 'op'}:
            raise AndroidError('托管任务参数无效', 400)
        q = self.queue
        with q.lock:
            now = time.monotonic()
            for old, value in list(self.jobs.items()):
                if value.expires is not None and value.expires <= now:
                    del self.jobs[old]
            job = self.jobs.get(key)
            if job:
                if op == 'hosted.run' and digest != job.digest:
                    raise AndroidError('托管任务编号已使用', 409)
                if op == 'hosted.cancel' and job.expires is None:
                    job.cancel.set()
                return job.receipt.copy()
            if op != 'hosted.run':
                raise AndroidError('托管任务不存在或已过期', 404)
            identity = data['device']
            if identity in q.active:
                raise AndroidError('云机正在执行任务', 409)
            if any(j['device'] == identity and j['status'] == 'review'
                   for b in q.batches.values() for j in b['jobs']):
                raise AndroidError('之前的操作待核对，请先处理对应批次', 409)
            if len(q.active) >= MAX_ACTIVE:
                raise AndroidError('主机任务并发已满', 429)
            if len(self.jobs) >= MAX_RECEIPTS:
                oldest = min((k for k, j in self.jobs.items() if j.expires is not None),
                             key=lambda k: self.jobs[k].expires)
                del self.jobs[oldest]
            job = self.jobs[key] = Job(key, digest)
            # Existing script scheduler, legacy workflow and manual controls
            # consult this same reservation. No entry is written to SQLite.
            q.active[identity] = 'hosted:' + key
            try:
                threading.Thread(target=self._worker, args=(job, identity, data['ticket'], data['expected']),
                                 daemon=True, name='hosted-plugin').start()
            except RuntimeError:
                del self.jobs[key], q.active[identity]
                raise AndroidError('主机任务并发已满', 429) from None
            return job.receipt.copy()

    def _worker(self, job, identity, ticket, expected):
        q = self.queue
        final = dict(status='failed', error='托管执行失败，请核对云机状态')
        try:
            job.check()
            ios = identity.startswith('IOS')
            created = _generation(q.api, identity)
            if 'created' in expected and expected['created'] != created:
                raise HostedError('云机不可用或已更换')
            with self.acquire(q.device_lock(identity), job.deadline, job.check):
                if not ios:
                    current = q.api._wf_state(identity)['current']
                    if current and current['status'] in ('PENDING', 'RUNNING'):
                        raise HostedError('云机正在执行任务')
                device = (IosDevice if ios else Device)(q.api, identity, created, job.check)
                try:
                    device.target()
                    manifest = _inspect(ticket, expected)
                    device.target()
                    with q.lock:
                        job.receipt.update(status='running')
                    result = job.execute(ticket, device, manifest, q.lock)
                    final = dict(status='success', result=result)
                finally:
                    device.close()
        except Stopped:
            final = dict(status='cancelled')
        except HostedError as exc:
            final['error'] = str(exc)
        except TimeoutError:
            final['error'] = '托管执行超时'
        except (http.client.HTTPException, OSError):
            final['error'] = '无法连接托管服务'
        except AndroidError:
            final['error'] = '云机不可用或已更换'
        except Exception:
            # Do not propagate raw exception messages or device payloads.
            pass
        finally:
            with q.lock:
                if job.cancel.is_set() and final['status'] != 'success':
                    final = dict(status='cancelled')
                job.receipt.update(final)
                job.expires = time.monotonic() + RETAIN_SECONDS
                del q.active[identity]
                q.wake.set()
