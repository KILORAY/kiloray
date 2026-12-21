"""Creation ordering and retries using an explicit Docker test double."""
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from engine import Platform, Fault
from test_platform import EngineDouble
from kiloray_gateway import Gateway
from android_api import AndroidError
from adi_test_data import catalog


class CreationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temporary.name)
        self.docker = EngineDouble()
        self.app = Platform(self.root / 'control', self.docker, True)
        self.gateway = Gateway('http://127.0.0.1:18194', self.root / 'gateway/id')
        self.calls = []
        self.gateway.adi.builtin = catalog(self.root)
        self.gateway.call = self.call
        self.gateway.legacy.call = self.call
        self.gateway.android.call = self.call
        self.body = {'image_repository': 'redroid16', 'user_name': 'workflow-new', 'bool_start': True,
                     'device_type': 'virtual', 'timezone': 'Europe/Berlin', 'locale': 'de-DE'}

    def tearDown(self):
        self.app.db.close()
        self.temporary.cleanup()

    def call(self, path, body=None, key=None):
        self.calls.append(path)
        try:
            if path == '/v1/get_img_list':
                data = {'list': [dict(name=k, **v) for k, v in self.app.profiles().items()]}
            elif path == '/container_api/v1/create':
                data = self.app.create(body, key)
            elif '/get_android_detail/' in path:
                row = self.app.row(path.rsplit('/', 1)[1])
                data = self.app.describe(row, self.app.owned(row))
            elif path == '/container_api/v1/run':
                for identity in body['db_ids']:
                    row = self.app.describe(self.app.row(identity))
                    self.assertNotEqual(self.gateway.initialization.status(identity, row)['status'], 'not_requested')
                data = self.app.action('run', body['db_ids'])
            else:
                raise AssertionError(path)
            return {'code': 200, 'data': data, 'msg': 'success'}
        except Fault as error:
            return {'code': error.code, 'data': {}, 'msg': str(error)}

    def create(self, body=None, intent='workflow-test'):
        return self.gateway.handle('POST', '/container_api/v1/create', body or self.body, '127.0.0.1', request_key=intent)

    def test_require_gms_checks_before_creation_then_pins_image_and_queues_validation(self):
        from image_profiles import GMS_PACKAGES
        body = dict(self.body, require_gms=True)
        self.assertEqual(self.create(body)['code'], 409)
        self.assertEqual(self.create(dict(body, bool_gms_disabled=True))['code'], 400)
        self.assertNotIn('/container_api/v1/create', self.calls)
        profiles = self.app.profiles()
        image_id = 'sha256:' + 'b' * 64
        profiles['redroid16'].update(image_id=image_id, gms_check={
            'image_id': image_id, 'complete': True, 'missing': [],
            'packages': {p: '/product/priv-app/' + p + '/base.apk' for p in GMS_PACKAGES}})
        self.app._write_profiles(profiles)
        with patch.object(self.gateway.creation, 'create', return_value={'code': 200, 'data': {}}) as submit:
            self.assertEqual(self.create(body)['code'], 200)
            translated, config = submit.call_args.args[:2]
            self.assertEqual(translated['expected_gms_image_id'], image_id)
            self.assertIs(config['require_gms'], True)
            self.assertEqual(config['expected_android'], '16')

    def test_image_boot_defaults_and_explicit_overrides_reach_queue(self):
        profiles = self.app.profiles()
        profiles['redroid16']['kiloray_defaults'] = {
            'android': 16, 'version': 1, 'launcher': 'com.example.home', 'wallpaper': True,
            'locale': 'fr', 'country': 'DE', 'timezone': 'Europe/Paris'}
        self.app.profiles_file.write_text(json.dumps(profiles))
        row = self.create()['data']['list'][0]
        record = self.gateway.initialization.load(row['db_id'], row)
        self.assertEqual(record['config'], {
            'network_tools': True, 'expected_android': '16', 'locale': 'de-DE', 'country': 'DE',
            'timezone': 'Europe/Berlin', 'launcher': 'com.example.home', 'wallpaper': True})

    def test_queue_is_durable_before_any_start_and_replay_does_not_restart_stopped_guest(self):
        result = self.create()
        self.assertEqual(result['code'], 200)
        row = result['data']['list'][0]
        self.assertEqual(row['state'], 'running')
        self.assertEqual(row['initialization']['status'], 'pending')
        self.assertTrue(row['initialization_required'])
        self.assertEqual(self.gateway.initialization.file(row['db_id']).stat().st_mode & 0o777, 0o600)
        self.app.action('stop', [row['db_id']])
        replayed = self.create()
        self.assertEqual(replayed['code'], 200)
        self.assertTrue(replayed['data']['replayed'])
        self.assertEqual(replayed['data']['list'][0]['state'], 'stopped')
        self.assertEqual(self.app.inventory()['count'], 1)
        self.assertEqual(self.calls.count('/container_api/v1/run'), 1)

    def test_disk_failure_leaves_new_guest_stopped_and_same_intent_resumes_that_guest(self):
        with patch.object(self.gateway.initialization, 'queue', side_effect=OSError('disk unavailable')):
            with self.assertRaises(OSError):
                self.create()
        row = self.app.inventory()['list'][0]
        self.assertEqual(row['state'], 'stopped')
        self.assertNotIn('/container_api/v1/run', self.calls)
        result = self.create()
        self.assertEqual(result['code'], 200)
        self.assertEqual(result['data']['db_ids'], [row['db_id']])
        self.assertEqual(self.calls.count('/container_api/v1/create'), 1)

    def test_changed_locale_proxy_or_start_cannot_reuse_the_original_creation_key(self):
        original = self.create()['data']['db_ids']
        for change in [{'timezone': 'Asia/Shanghai'}, {'bool_start': False}, {'count': 2}]:
            with self.subTest(change=change):
                result = self.create(dict(self.body, **change))
                self.assertEqual(result['code'], 409)
        self.assertEqual(self.app.inventory()['count'], len(original))

    def test_lost_start_response_reconciles_same_running_guest_without_another_start(self):
        original_call = self.gateway.call
        def lost(path, body=None, key=None):
            result = original_call(path, body, key)
            if path.endswith('/run'):
                raise OSError('lost receipt')
            return result
        self.gateway.call = lost
        with self.assertRaises(OSError):
            self.create()
        self.gateway.call = original_call
        result = self.create()
        self.assertEqual(result['code'], 200)
        self.assertEqual(self.calls.count('/container_api/v1/run'), 1)
        self.assertEqual(self.app.inventory()['count'], 1)

    def test_unconfirmed_stopped_start_never_repeats_or_creates_another_guest(self):
        original_call = self.gateway.call
        def unknown(path, body=None, key=None):
            if path.endswith('/run'):
                return {'code': 504, 'data': {}, 'msg': 'unconfirmed'}
            return original_call(path, body, key)
        self.gateway.call = unknown
        self.assertEqual(self.create()['code'], 504)
        self.gateway.call = original_call
        self.assertEqual(self.create()['code'], 409)
        self.assertEqual(self.app.inventory()['count'], 1)

    def test_batch_each_child_gets_independent_initialization_and_full_receipt(self):
        result = self.create(dict(self.body, count=3, bool_start=False))
        self.assertEqual(result['code'], 200)
        self.assertEqual(len(set(result['data']['db_ids'])), 3)
        self.assertTrue(all(row['state'] == 'stopped' for row in result['data']['list']))
        self.assertEqual([r['user_name'] for r in result['data']['list']], ['workflow-new-1', 'workflow-new-2', 'workflow-new-3'])
        self.assertEqual(self.create(dict(self.body, count=3, bool_start=False))['data']['db_ids'], result['data']['db_ids'])

    def test_deleted_completed_request_never_creates_or_restarts_a_replacement(self):
        identity = self.create()['data']['db_ids'][0]
        self.app.action('delete', [identity])
        self.assertNotEqual(self.create()['code'], 200)
        self.assertEqual(self.app.inventory()['count'], 0)
        self.assertEqual(self.calls.count('/container_api/v1/create'), 1)

    def test_inactive_template_and_user_properties_do_not_block_virtual_creation(self):
        result = self.create(dict(self.body, adiName='inactive.zip', adiID=999,
            bool_custom_properties=False, userProp='inactive invalid JSON', bool_start=False))
        self.assertEqual(result['code'], 200)

    def test_real_template_initialization_waits_for_android_property_readback(self):
        templates = self.gateway.adi.listing({'aosp_version': ['16']})['list']
        result = self.create(dict(self.body, device_type='real', adiID=templates[0]['adiID'],
            userProp=json.dumps({'persist.example.option': 'yes'}), lat=0, lon=0, remark='test remark'))
        self.assertEqual(result['code'], 200)
        row = result['data']['list'][0]
        self.assertEqual(row['device_type'], 'real')
        self.assertEqual(row['remark'], 'test remark')
        self.assertEqual(row['template_adaptation'], 'identity_properties')
        self.gateway.android.target = lambda _: row
        self.gateway.android.text = lambda *_: '1'
        self.gateway.android.properties = lambda _: {}
        with self.assertRaisesRegex(AndroidError, 'property readback mismatch'):
            self.gateway.initialization.apply(row['db_id'])
        self.assertEqual(self.gateway.initialization.status(row['db_id'], row)['status'], 'pending')
        record = self.gateway.initialization.load(row['db_id'], row)
        self.gateway.android.properties = lambda _: record['config']['initial_properties']
        self.gateway.android.ensure_network_tools = lambda _: None
        self.gateway.android.framework = lambda *args: {'locale': 'de-DE', 'language': 'de', 'country': 'DE'}
        calls = []
        self.gateway.android.v2 = lambda identity, operation, body, query: calls.append((operation, body))
        self.assertEqual(self.gateway.initialization.apply(row['db_id']), 'ready')
        self.assertIn(('location/set_data', {'latitude': 0, 'longitude': 0}), calls)
        self.assertIn(('system/set_prop', {'properties': {'persist.example.option': 'yes'}}), calls)

    def test_invalid_flags_gps_and_properties_fail_before_first_creation(self):
        for change in [{'bool_macvlan': 'false'}, {'bool_ping_disabled': True}, {'lat': 91, 'lon': 0},
                       {'lat': 1}, {'userProp': {'persist.test': '\n'}}, {'count': True}]:
            with self.subTest(change=change):
                self.assertNotEqual(self.create(dict(self.body, **change))['code'], 200)
        self.assertNotIn('/container_api/v1/create', self.calls)

    def test_unaccepted_native_image_is_not_exposed_to_the_desktop_client(self):
        profiles = self.app.profiles()
        profiles['native'] = dict(profiles['redroid16'], native_runtime=True, validated=False)
        self.app.profiles_file.write_text(json.dumps(profiles))
        listed = self.gateway.handle('GET', '/v1/get_img_list', {}, 'localhost')['data']
        self.assertEqual([p['name'] for p in listed], ['redroid16'])
        self.assertNotEqual(self.create(dict(self.body, image_repository='native'))['code'], 200)

    def test_image_picker_and_random_template_parser_receive_the_android_version(self):
        import re
        listed = self.gateway.handle('GET', '/v1/get_img_list', {}, 'localhost')['data']
        repository = listed[0]['repository']
        self.assertEqual(re.search(r'android(\d+)', repository).group(1), '16')
        self.assertEqual(re.search(r'(?:^|[\/_-])android[_-]?(\d+)(?:[\/_:.-]|$)', repository).group(1), '16')
        self.assertEqual(self.create(dict(self.body, image_repository=repository))['code'], 200)

    def test_hal_preflight_failure_can_retry_same_intent_without_orphan(self):
        with patch('engine.android_mounts', side_effect=RuntimeError('服务缺少执行权限')):
            rejected = self.create()
        self.assertEqual(rejected['code'], 503)
        self.assertIn('服务缺少执行权限', rejected['msg'])
        self.assertFalse(self.app.db.execute('SELECT id FROM instances').fetchall())
        self.assertFalse(self.docker.containers)
        self.assertEqual(self.create()['code'], 200)
        self.assertEqual(len(self.docker.containers), 1)

    def test_rom_status_reports_failed_stage_without_config_or_commands(self):
        row = self.create()['data']['list'][0]
        self.gateway.android.text = lambda *_: '1'
        path = '/container_api/v1/rom_status/' + row['db_id']
        record = self.gateway.initialization.load(row['db_id'], row)
        for state, code in [('pending', 409), ('failed', 422)]:
            record.update(status=state, failed_stage='network_tools', attempts=3, error_code=502)
            self.gateway.initialization.save(record)
            result = self.gateway.handle('GET', path, {}, 'localhost')
            self.assertEqual(result['code'], code)
            self.assertEqual(result['data']['db_id'], row['db_id'])
            self.assertEqual(result['data']['failed_stage'], 'network_tools')
            self.assertFalse(result['data']['ready'])
            self.assertNotIn('config', result['data'])
            self.assertNotIn('fingerprint', result['data'])

    def test_missing_initialization_job_never_claims_rom_ready_for_a_new_workflow_guest(self):
        row = self.create()['data']['list'][0]
        self.gateway.initialization.file(row['db_id']).unlink()
        self.gateway.android.text = lambda *_: '1'
        result = self.gateway.handle('GET', '/container_api/v1/rom_status/' + row['db_id'], {}, 'localhost')
        self.assertEqual(result['code'], 409)

    def test_desktop_client_boot_probe_waits_for_real_host_initialization(self):
        row = self.create()['data']['list'][0]
        seen = []
        def android(method, path, body, host, fields):
            seen.append(body)
            return {'code': 200, 'data': {'exit_code': 0, 'stdout': '1\n'}}
        self.gateway.android.handle = android
        path = '/android_api/v1/shell/' + row['db_id']
        response = self.gateway.handle('POST', path, {'cmd': 'getprop sys.boot_completed'}, 'localhost')
        self.assertEqual(response['code'], 409)
        self.assertNotIn('stdout', response['data'])
        self.assertFalse(seen)
        # Diagnostics remain available while preparation admission is pending.
        self.assertEqual(self.gateway.handle('POST', path, {'cmd': 'getprop'}, 'localhost')['code'], 200)
        record = self.gateway.initialization.load(row['db_id'], row)
        record.update(status='ready', stage='ready')
        self.gateway.initialization.save(record)
        response = self.gateway.handle('POST', path, {'cmd': 'getprop sys.boot_completed'}, 'localhost')
        self.assertEqual(response['code'], 200)
        self.assertEqual(response['data']['stdout'], '1\n')

    def test_failed_host_initialization_never_reaches_client_baseline_writes(self):
        row = self.create()['data']['list'][0]
        record = self.gateway.initialization.load(row['db_id'], row)
        record.update(status='failed', stage='locale', failed_stage='locale', error_code=502)
        self.gateway.initialization.save(record)
        self.gateway.android.handle = lambda *_: self.fail('Preparation was admitted before initialization')
        path = '/android_api/v2/' + row['db_id'] + '/system/shell'
        response = self.gateway.handle('POST', path, {'command': 'getprop sys.boot_completed'}, 'localhost')
        self.assertEqual(response['code'], 422)
        self.assertEqual(response['data']['failed_stage'], 'locale')


if __name__ == '__main__':
    unittest.main()
