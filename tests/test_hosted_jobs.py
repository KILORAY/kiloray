"""Paired-host job integration. Uses an in-memory market and temporary device state."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from android_errors import AndroidError
from automation import Automation
import hosted_jobs
from kiloray_gateway import Gateway
from test_automation import A, B, Devices


SAMPLE = Path(__file__).resolve().parents[1] / 'plugin-sdk/examples/battery-check/manifest.json'
META = json.loads(SAMPLE.read_text())
PUBLISHER = 'd' * 64
TICKET, RUN = 'c' * 64, 'a' * 64
KEY = 'e' * 32
PIN = dict(productId=META['id'], version=META['version'], platform='android',
           grants=['battery.read'], publisher=PUBLISHER)
SPEC = dict(manifest=META, publisher=PUBLISHER, platform='android', author='Example')
READ = dict(run=RUN, seq=1, op='battery', args=[])
FINISHED = {'success', 'failed', 'cancelled'}


class HostedJobTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.api = Devices(Path(tmp.name))
        self.queue = Automation(self.api, launch=False)
        self.addCleanup(self.queue.db.close)

    def submit(self, **options):
        return self.queue.request({**dict(op='hosted.run', id=KEY, device=A, ticket=TICKET, expected=PIN),
                                   **options})

    def status(self, key=KEY):
        return self.queue.request(dict(op='hosted.status', id=key))

    def finish(self, expected='success', key=KEY):
        end = time.monotonic() + 3
        while time.monotonic() < end:
            result = self.status(key)
            if result['status'] in FINISHED:
                self.assertEqual(result['status'], expected, result)
                return result
            time.sleep(.005)
        self.fail('Job remained active')

    @contextmanager
    def hold(self, stage):
        reached = threading.Event()
        release = threading.Event()

        def respond(action, timeout, **kwargs):
            if stage == action:
                reached.set()
                release.wait(3)
            return dict(inspect=SPEC, start=READ, next=dict(READ, seq=2), abort={'stopped': True})[action]

        with patch.object(hosted_jobs, '_post', side_effect=respond) as http:
            try:
                self.submit()
                self.assertTrue(reached.wait(2))
                yield http
            finally:
                release.set()
                self.finish('cancelled')

    def test_round_trip_is_ephemeral_idempotent_and_uses_generation_hash(self):
        with patch.object(hosted_jobs, '_post', side_effect=[SPEC, READ, dict(result={'ok': False})]) as http:
            original = self.submit(expected=dict(PIN, created=self.api.gen))
            self.assertEqual(original, dict(id=KEY, status='queued', calls=0, step=''))
            result = self.finish()
            self.assertEqual(result, dict(id=KEY, status='success', result={'ok': False}, step='battery', calls=1))
            self.assertEqual(result, self.submit(expected=dict(PIN, created=self.api.gen)))
            self.assertEqual(result, self.queue.request(dict(op='hosted.cancel', id=KEY)))
            self.assertEqual([c.args[0] for c in http.call_args_list], ['inspect', 'start', 'next'])
            self.assertEqual(http.call_args_list[1].kwargs,
                             dict(ticket=TICKET, deviceId=hashlib.sha256((A+'/first').encode()).hexdigest()))
            self.assertEqual(http.call_args.kwargs, dict(run=RUN, seq=1, value={'level': 82}))
        self.assertFalse(self.queue.occupied(A))
        self.assertFalse(self.queue.batches)
        self.assertEqual(self.queue.request(dict(op='list')), {'scripts': [], 'batches': []})
        for file in self.api.state.glob('automation.sqlite*'):
            for secret in (TICKET, RUN, KEY):
                self.assertNotIn(secret.encode(), file.read_bytes())
        self.assertNotIn(TICKET, repr(vars(self.queue.hosted.jobs[KEY])))
        for changes in [dict(device=B), dict(ticket='1'*64), dict(expected=dict(PIN, version='1.0.1'))]:
            with self.assertRaises(AndroidError) as caught:
                self.submit(**changes)
            self.assertEqual(caught.exception.code, 409)
        self.queue.hosted.jobs[KEY].expires = 0
        with self.assertRaises(AndroidError) as caught:
            self.status()
        self.assertEqual(caught.exception.code, 404)

    def test_live_updates_occupied_and_cancel(self):
        with self.hold('next') as http:
            result = self.status()
            self.assertEqual(result, dict(id=KEY, status='running', calls=1, step='battery'))
            self.assertEqual(self.submit(), result)
            self.assertTrue(self.queue.occupied(A))
            with self.assertRaises(AndroidError):
                self.queue.request(dict(op='inspect', device=A))
            with self.assertRaises(AndroidError):
                self.submit(id='0'*32)
            self.queue.request(dict(op='hosted.cancel', id=KEY))
        self.assertEqual(http.call_args.args[0], 'abort')
        self.assertEqual(http.call_args.kwargs, dict(run=RUN, seq=2))
        self.assertFalse(self.queue.occupied(A))

    def test_cancellation_before_start_does_not_claim_a_use(self):
        with self.hold('inspect') as http:
            self.queue.request(dict(op='hosted.cancel', id=KEY))
        self.assertEqual(http.call_count, 1)

    def test_host_concurrency_and_results_by_id(self):
        ready = threading.Barrier(5)
        done = threading.Event()

        def service(action, timeout, **kw):
            if action == 'inspect':
                return SPEC
            self.assertEqual(action, 'start')
            ready.wait(timeout=2)
            done.wait(2)
            return {'result': kw['ticket'][:1]}

        with patch.object(hosted_jobs, '_post', side_effect=service):
            try:
                for i in '0123':
                    self.submit(id=i*32, device='KILO'+i*20, ticket=i*64)
                ready.wait(timeout=2)
                with self.assertRaises(AndroidError) as error:
                    self.submit()
                self.assertEqual(error.exception.code, 429)
            finally:
                done.set()
            self.assertEqual([self.finish(key=i*32)['result'] for i in '0123'], list('0123'))
        self.assertFalse(self.queue.active)

    def test_preflight_grant_publisher_version_product_and_platform(self):
        for i, change in enumerate([dict(publisher='0'*64), dict(version='1.0.1'), dict(productId='x.y.z'),
                                    dict(grants=['battery.read', 'input.key']), dict(grants=['input.key']),
                                    dict(platform='ios')]):
            key = str(i)*32
            with self.subTest(change=change), patch.object(hosted_jobs, '_post', return_value=SPEC) as http:
                if change.get('platform') == 'ios':
                    identity = 'IOS'+'A'*20
                    self.api.ios_rows = [dict(db_id=identity, state='running', created='gen', web_port=10)]
                else:
                    identity = A
                self.submit(id=key, device=identity, expected=dict(PIN, **change))
                self.assertIn('不匹配', self.finish('failed', key)['error'])
                self.assertEqual(http.call_count, 1)
                self.assertEqual(http.call_args.args[0], 'inspect')

    def test_device_generation_before_and_during_start(self):
        with patch.object(hosted_jobs, '_post') as http:
            self.submit(expected=dict(PIN, created='other'))
            self.finish('failed')
            http.assert_not_called()

        def service(action, *args, **kwargs):
            if action == 'inspect':
                return SPEC
            self.api.gen = 'second'
            return READ

        with patch.object(hosted_jobs, '_post', side_effect=service) as http, patch.object(self.api, 'v2') as api:
            self.submit(id='0'*32)
            self.finish('failed', '0'*32)
            self.assertEqual(http.call_args.args[0], 'abort')
            api.assert_not_called()

    def test_malformed_arguments_never_reach_network(self):
        invalid = [dict(id='../path'), dict(ticket='not-a-ticket'), dict(host='example.invalid'),
                   dict(expected=dict(PIN, created=None)), dict(expected=dict(PIN, grants=[])),
                   dict(expected=dict(PIN, grants=['battery.read']*2)), dict(device='IOS'+'0'*20),
                   dict(device='other'), dict(expected=dict(PIN, endpoint='https://example.invalid'))]
        with patch.object(hosted_jobs, '_post') as http:
            for args in invalid:
                with self.subTest(args=args), self.assertRaises(AndroidError):
                    self.submit(**args)
            with self.assertRaises(AndroidError):
                self.queue.request(dict(op='hosted.status', id=KEY, ticket=TICKET))
            self.assertFalse(self.queue.active)
            http.assert_not_called()

    def test_unknown_or_ungranted_actions_fail_closed(self):
        for i, step in enumerate([dict(READ, op='input', args=['text']),dict(READ, op='shell'),
                                  dict(READ, op='log', args=['hi']),dict(READ, args=[True])]):
            key = str(i)*32
            with self.subTest(i=i), patch.object(hosted_jobs, '_post',side_effect=[SPEC,step,{}]) as http:
                with patch.object(self.api, 'v2') as api:
                    self.submit(id=key)
                    self.finish('failed', key)
                    api.assert_not_called()
                self.assertEqual(http.call_args.args[0], 'abort')

    def test_duplicate_sequence_changed_token_and_call_budget(self):
        for i, step in enumerate([READ, dict(READ, seq=2, run='f'*64), dict(READ, seq=2)]):
            key = str(i)*32
            limits = dict(META['limits'], maxCalls=1 if i==2 else 2)
            info = dict(SPEC,manifest=dict(META,limits=limits))
            with self.subTest(i=i), patch.object(hosted_jobs, '_post', side_effect=[info,READ,step,{}]):
                with patch.object(self.api, 'v2', wraps=self.api.v2) as api:
                    self.submit(id=key)
                    self.finish('failed', key)
                    self.assertEqual(api.call_count, 1)

    def test_redacts_errors_and_rejects_token_echo(self):
        for i, reply in enumerate([OSError(RUN), {'result':TICKET}, {'result':RUN},
                                   {'result':None,'run':RUN}, {'result':'z'*4097}]):
            key = str(i)*32
            with self.subTest(i=i), patch.object(hosted_jobs,'_post',side_effect=[SPEC,READ,reply,{}]) as http:
                self.submit(id=key)
                result = self.finish('failed',key)
                self.assertNotIn(TICKET,str(result))
                self.assertNotIn(RUN,str(result))
                self.assertEqual(http.call_args.args[0],'abort')

    def test_lock_conflicts_and_legacy_jobs(self):
        self.queue.batches['old'] = {'jobs':[{'device':A,'status':'review'}]}
        with self.assertRaises(AndroidError):
            self.submit()
        self.queue.batches.clear()
        with patch.object(hosted_jobs, '_post') as http:
            self.api._wf_state = lambda identity: {'current':{'status':'PENDING'}}
            self.submit()
            self.finish('failed')
            http.assert_not_called()
            with self.queue.device_lock(B):
                self.submit(id='0'*32,device=B)
                self.queue.request(dict(op='hosted.cancel',id='0'*32))
                self.finish('cancelled','0'*32)
            http.assert_not_called()

    def test_fixed_https_no_redirect_or_raw_error(self):
        with patch('hosted_jobs.http.client.HTTPSConnection') as tls:
            conn=tls.return_value
            response=conn.getresponse.return_value
            response.status=302
            with self.assertRaises(hosted_jobs.HostedError):
                hosted_jobs._post('inspect',12,ticket=TICKET)
            tls.assert_called_once_with('o0o0o0o0o0o0.xyz',timeout=12)
            self.assertEqual(conn.request.call_args.args[:2],('POST','/api/hosted/inspect'))
            response.read.assert_not_called()
            conn.close.assert_called_once()
            response.status=200
            response.headers.get_content_type.return_value='application/json'
            response.read.return_value=b'{"result":false}'
            self.assertEqual(hosted_jobs._post('next',12,run=RUN,seq=1,value=None),dict(result=False))
            response.read.return_value=b'x'*(128*1024+1)
            with self.assertRaises(hosted_jobs.HostedError):
                hosted_jobs._post('inspect',12,ticket=TICKET)

    def test_heartbeat_and_no_body_in_gateway_trace(self):
        gateway=Gateway('http://127.0.0.1:18194',self.api.state/'host-id')
        gateway.call=lambda path: dict(code=200,data={})
        gateway.android=self.api
        self.assertEqual(gateway.handle('GET','/v1/heartbeat',{},'127.0.0.1')['data']['hosted_sdk_version'],1)
        with patch.object(hosted_jobs,'_post',side_effect=[SPEC,dict(result=True)]):
            data=dict(op='hosted.run',id=KEY,device=A,ticket=TICKET,expected=PIN)
            response=gateway.handle('POST','/v1/automation',data,'127.0.0.1')
            self.assertEqual(response['code'],200)
            self.finish()
        self.assertNotIn(TICKET,str(gateway.trace))
