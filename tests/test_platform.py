"""Control-plane integration tests. Docker is a test double, not an Android boot test."""
import copy
import json
import pathlib
import re
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.request
from engine import Platform, Fault
from server import make_server


class EngineDouble:
    def __init__(self):
        self.containers = {}
        self.calls = []
        self.lose_create_receipt = False
        self.unavailable = False

    def info(self):
        if self.unavailable:
            raise Fault('test engine offline', 503)
        return {'OSType': 'linux', 'Architecture': 'aarch64'}

    def inspect(self, name):
        if name in self.containers:
            return copy.deepcopy(self.containers[name])
        for c in self.containers.values():
            if c['Id'] == name:
                return copy.deepcopy(c)
        raise Fault('container missing', 404)

    def run(self, args, timeout=25):
        self.calls.append(args)
        if self.unavailable:
            raise Fault('test engine offline', 503)
        op = args[0]
        if op == 'ps':
            label = args[args.index('--filter') + 1].split('=', 2)[2]
            return '\n'.join(json.dumps({'Names': n, 'ID': c['Id'], 'State': c['State']['Status']})
                for n, c in self.containers.items() if c['Config']['Labels']['kiloray.owner'] == label)
        if op == 'image':
            return json.dumps([dict(Id='sha256:' + 'a' * 64, Os='linux', Architecture='arm64')])
        if op == 'create':
            labels = {}
            for i, a in enumerate(args):
                if a == '--label':
                    k, v = args[i + 1].split('=', 1)
                    labels[k] = v
            name = args[args.index('--name') + 1]
            self.containers[name] = {'Id': 'cid-' + name, 'Config': {'Labels': labels},
                                     'State': {'Status': 'created', 'Running': False}}
            if self.lose_create_receipt:
                raise Fault('lost receipt', 504)
            return self.containers[name]['Id']
        if op in ['start', 'stop', 'restart', 'rm']:
            c = self.inspect(args[-1])
            name = next(n for n, v in self.containers.items() if v['Id'] == c['Id'])
            if op == 'rm':
                del self.containers[name]
            else:
                self.containers[name]['State'] = {'Status': 'exited' if op == 'stop' else 'running',
                                                  'Running': op != 'stop'}
            return c['Id']
        if op == 'exec':
            marker = re.search(r'__KILORAY_EXIT_[a-f0-9]+__=', args[-1]).group()
            return 'ready\n\n' + marker + '7\n'
        raise AssertionError(args)


class PlatformTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = EngineDouble()
        self.app = Platform(self.temp.name, self.engine, True)

    def tearDown(self):
        self.app.db.close()
        self.temp.cleanup()

    def create(self, key='request-one', body=None):
        return self.app.create(body or {}, key)['db_id']

    def test_lifecycle_and_persisted_inventory(self):
        i = self.create()
        self.assertEqual(self.app.inventory()['list'][0]['status'], 'running')
        self.app.db.close()
        self.app = Platform(self.temp.name, self.engine, True)
        self.assertEqual(self.app.inventory()['list'][0]['db_id'], i)
        self.app.action('stop', [i])
        self.app.action('delete', [i])
        self.assertEqual(self.app.inventory()['count'], 0)
        self.assertFalse(any('--volumes' in c or '-v' in c for c in self.engine.calls if c[0] == 'rm'))

    def test_create_lost_receipt_never_creates_duplicate(self):
        self.engine.lose_create_receipt = True
        with self.assertRaises(Fault):
            self.create()
        replay = self.app.create({}, 'request-one')
        self.assertTrue(replay['replayed'])
        self.assertEqual(len(self.engine.containers), 1)
        self.assertEqual(sum(c[0] == 'create' for c in self.engine.calls), 1)

    def test_idempotency_conflict(self):
        self.create()
        with self.assertRaisesRegex(Fault, 'another request'):
            self.app.create({'width': 720}, 'request-one')

    def test_preserving_recreate_checks_generation_and_running_state(self):
        identity = self.create()
        before = self.app.inventory()['list'][0]
        with self.assertRaises(Fault):
            self.app.recreate(identity, expected_stopped_generation=before['created'])
        self.app.action('stop', [identity])
        with self.assertRaises(Fault):
            self.app.recreate(identity, expected_stopped_generation='old')
        with self.assertRaises(Fault):
            self.app.recreate(identity, expected_stopped_generation=before['created'], wipe_data=True)
        self.assertFalse(any(args[0] == 'rm' for args in self.engine.calls))
        after = self.app.recreate(identity, start=False, expected_stopped_generation=before['created'])
        self.assertNotEqual(before['created'], after['created'])
        for key in ('db_id', 'image', 'adb_port'):
            self.assertEqual(before[key], after[key])
        self.assertEqual(after['state'], 'stopped')
        self.assertFalse(any(args[:2] == ['volume', 'rm'] for args in self.engine.calls))

    def test_running_delete_stops_exact_owned_container_and_is_idempotent(self):
        i = self.create()
        before = len(self.engine.calls)
        deleted = self.app.action('delete', [i])
        calls = self.engine.calls[before:]
        self.assertEqual(deleted['list'][0]['db_id'], i)
        self.assertEqual(len(self.engine.containers), 0)
        self.assertLess(next(j for j,c in enumerate(calls) if c[0]=='stop'),
                        next(j for j,c in enumerate(calls) if c[0]=='rm'))
        self.assertFalse(any('--volumes' in c or '-v' in c for c in calls))
        before = len(self.engine.calls)
        self.assertEqual(self.app.action('delete', [i])['list'][0]['db_id'], i)
        self.assertEqual(len(self.engine.calls), before)

    def test_foreign_container_never_mutated(self):
        i = self.create()
        self.engine.containers['kiloray-' + i]['Config']['Labels']['kiloray.owner'] = 'foreign'
        before = len(self.engine.calls)
        with self.assertRaisesRegex(Fault, 'ownership'):
            self.app.action('stop', [i])
        self.assertEqual(len(self.engine.calls), before)

    def test_offline_inventory_not_reported_as_empty(self):
        self.create()
        self.engine.unavailable = True
        with self.assertRaises(Fault):
            self.app.inventory()

    def test_new_android_defaults_to_thirty_fps(self):
        self.create()
        args = next(c for c in self.engine.calls if c[0] == 'create')
        self.assertIn('androidboot.redroid_fps=30', args)

    def test_previous_default_fps_replay_preserves_the_guest(self):
        original = self.create(body={'fps': 15})
        retry = self.app.create({}, 'request-one')
        self.assertTrue(retry['replayed'])
        self.assertEqual(retry['db_id'], original)
        with self.assertRaisesRegex(Fault, 'another request'):
            self.create(body={'fps': 30})
        self.assertEqual(sum(c[0] == 'create' for c in self.engine.calls), 1)

    def test_resource_options_and_loopback_adb(self):
        self.create(body={'memory': 3072, 'cpuset': '1-3', 'width': 480, 'fps': 15})
        args = next(c for c in self.engine.calls if c[0] == 'create')
        self.assertIn('3072m', args)
        self.assertIn('127.0.0.1:31000:5555', args)
        self.assertIn('androidboot.redroid_fps=15', args)
        self.assertNotIn('--pid=host', args)

    def test_initial_dns_and_model_are_passed_to_redroid_without_a_host_shell(self):
        i = self.create(body={'dns': ['8.8.8.8', '2001:4860:4860::8888'],
                              'properties': {'ro.product.model': 'Test Model'}})
        args = next(c for c in self.engine.calls if c[0] == 'create')
        self.assertIn('androidboot.redroid_net_ndns=2', args)
        self.assertIn('androidboot.redroid_net_dns1=8.8.8.8', args)
        self.assertIn('ro.product.model="Test Model"', args)
        self.assertEqual(self.app.inventory()['list'][0]['dns'], ['8.8.8.8', '2001:4860:4860::8888'])
        self.assertEqual(self.app.rename(i, 'Renamed Guest')['user_name'], 'Renamed Guest')
        self.assertEqual(self.app.inventory()['list'][0]['user_name'], 'Renamed Guest')

    def test_bad_initialization_parameters_fail_before_any_container_is_created(self):
        for body in [{'dns': ['not-an-ip']}, {'properties': {'ro.product.model': 'bad\nvalue'}},
                     {'properties': {'persist.example': 'not-an-initial-readonly-property'}}]:
            with self.subTest(body=body), self.assertRaises(Fault):
                self.create(body=body)
        self.assertFalse(any(c[0] == 'create' for c in self.engine.calls))

    def test_pre_upgrade_request_identity_survives_default_spec_extension(self):
        i = self.create()
        row = self.app.row(i)
        spec = json.loads(row['spec'])
        spec.pop('dns'); spec.pop('properties')
        self.app.db.execute('UPDATE instances SET spec=? WHERE id=?', (json.dumps(spec), i))
        self.app.db.commit()
        self.assertEqual(self.app.create({}, 'request-one')['db_id'], i)

    def test_host_options_not_accepted_from_api(self):
        with self.assertRaises(Fault):
            self.create(body={'mounts': ['/:/host']})
        self.assertFalse(self.engine.calls)

    def test_android_exit_receipt_preserved(self):
        i = self.create()
        result = self.app.shell(i, "printf '%s' 'hello'; exit 7")
        self.assertEqual(result['exit_code'], 7)
        self.assertEqual(result['stdout'], 'ready\n')

    def test_long_guest_command_does_not_block_other_inventory_requests(self):
        identity = self.create()
        entered, release = threading.Event(), threading.Event()
        original = self.engine.run
        def slow(args, timeout=25):
            if args[0] == 'exec':
                entered.set()
                if not release.wait(3):
                    raise AssertionError('Guest command was not released')
            return original(args, timeout)
        self.engine.run = slow
        with ThreadPoolExecutor(max_workers=2) as pool:
            command = pool.submit(self.app.shell, identity, 'long guest command')
            self.assertTrue(entered.wait(1))
            try:
                inventory = pool.submit(self.app.inventory).result(timeout=.5)
                self.assertEqual(inventory['count'], 1)
            finally:
                release.set()
            self.assertEqual(command.result(timeout=1)['exit_code'], 7)

    def test_no_creation_without_runtime_enable(self):
        self.app.privileged = False
        with self.assertRaises(Fault):
            self.create()
        self.assertEqual(self.app.db.execute('SELECT COUNT(*) FROM instances').fetchone()[0], 0)

    def test_unknown_ids_not_forwarded_to_docker(self):
        with self.assertRaises(Fault):
            self.app.action('stop', ['../../foreign-container'])
        self.assertFalse(self.engine.calls)

    def test_missing_instance_is_visible(self):
        self.create()
        self.engine.containers.clear()
        self.assertEqual(self.app.inventory()['list'][0]['status'], 'missing')

    def test_http_contract_auth_and_unsupported_capability(self):
        server = make_server(self.app, ('127.0.0.1', 0), 'x' * 40)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = 'http://127.0.0.1:%d' % server.server_address[1]
        try:
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(base + '/v1/heartbeat')
            self.assertEqual(error.exception.code, 401)
            def request(path, data=None, headers=None):
                h = {'Authorization': 'Bearer ' + 'x' * 40, **(headers or {})}
                req = urllib.request.Request(base + path, data=data, headers=h)
                return json.load(urllib.request.urlopen(req))
            first = request('/container_api/v1/create', b'{}', {'Idempotency-Key': 'http-one'})
            second = request('/container_api/v1/create', b'{}', {'Idempotency-Key': 'http-one'})
            self.assertEqual(first['data']['db_id'], second['data']['db_id'])
            self.assertEqual(request('/container_api/v1/get_db', b'{}')['data']['count'], 1)
            with self.assertRaises(urllib.error.HTTPError) as error:
                request('/android_api/v2/anything/made_up', b'{}')
            self.assertEqual(error.exception.code, 501)
            with self.assertRaises(urllib.error.HTTPError) as error:
                request('/v1/heartbeat', headers={'Origin': 'https://evil.invalid'})
            self.assertEqual(error.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main(verbosity=2)
