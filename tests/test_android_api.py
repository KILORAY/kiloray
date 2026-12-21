import pathlib
import hashlib
import json
import tempfile
import unittest
from android_api import AndroidAPI, AndroidError


class AndroidAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.api = AndroidAPI(lambda *_: {'code': 200, 'data': {}}, self.temp.name)
        self.identity = 'KILO' + 'A' * 20
        self.api.target = lambda _: {'db_id': self.identity, 'created': 'one', 'adb_port': 31000}
        self.commands = []

    def tearDown(self):
        self.temp.cleanup()

    def test_automation_busy_rejects_stale_manual_actions(self):
        from unittest.mock import Mock
        self.api.automation = Mock()
        self.api.automation.occupied.return_value = True
        self.api.v2 = Mock()
        result = self.api.handle('POST', '/android_api/v1/shell/' + self.identity,
                                 {'command': 'input keyevent 3'}, '127.0.0.1')
        self.assertEqual(result['code'], 409)
        self.api.v2.assert_not_called()
        from android_probe import PROBE
        path = '/android_api/v2/' + self.identity + '/system/shell'
        self.api.shell = Mock(return_value={'stdout': '1'})
        for command, expected in [(PROBE, 200), (PROBE + 'input keyevent 3', 409)]:
            self.assertEqual(self.api.handle('POST', path, {'command': command}, 'localhost')['code'], expected)
        self.api.shell.assert_called_once_with(self.identity, PROBE, checked=False, timeout=9)

    def test_wrong_http_method_never_performs_mutation(self):
        self.api.shell = lambda *_: self.fail('Mutation executed')
        result = self.api.handle('GET', '/android_api/v2/' + self.identity + '/package/clear?package_name=com.example.app', {}, '127.0.0.1')
        self.assertEqual(result['code'], 405)

    def test_read_only_properties_are_not_falsely_reported_as_applied(self):
        self.api.shell = lambda *_: self.fail('Read-only mutation attempted')
        with self.assertRaisesRegex(AndroidError, 'Read-only properties'):
            self.api.v2(self.identity, 'system/set_prop', {'properties': {'persist.one': '1', 'ro.product.model': 'fake'}}, {})

    def test_file_list_matches_existing_client_schema_and_preserves_names(self):
        def text(_, command):
            if command.startswith('test '):
                return ''
            import base64
            return base64.b64encode('/sdcard/a b|文.txt'.encode()).decode() + '|23|1700000000|regular file'
        self.api.text = text
        data = self.api.v2(self.identity, 'file/list', {}, {'path': ['/sdcard']})
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['files'][0]['absolute_path'], '/sdcard/a b|文.txt')
        self.assertEqual(data['files'][0]['size'], 23)
        self.assertEqual(data['files'][0]['last_modified'], 1700000000000)

    def test_settings_are_verified_and_values_cannot_become_shell_syntax(self):
        value = 'a\'$(touch /host-file)'
        def text(_, command):
            self.commands.append(command)
            return value if 'settings get' in command else ''
        self.api.text = text
        self.assertTrue(self.api.v2(self.identity, 'system/settings_put', {'namespace': 'system', 'key': 'example', 'value': value}, {}))
        self.assertIn("'\"'\"'", self.commands[0])
        self.api.text = lambda *_: 'different'
        with self.assertRaisesRegex(AndroidError, 'readback'):
            self.api.v2(self.identity, 'system/settings_put', {'key': 'example', 'value': 'expected'}, {})

    def test_capabilities_do_not_advertise_missing_framework_features(self):
        self.api.shell = lambda *args, **kwargs: {'exit_code': 1}
        data = self.api.v2(self.identity, 'base/version_info', {}, {})
        # sensor/set_data stays conditional on the native HAL socket; battery/set
        # and the GMS/inject families are never advertised on the base image.
        for unsupported in ['sensor/set_data', 'battery/set', 'media/inject', 'media/inject_status',
                            'google/set_enabled', 'google/get_enabled', 'google/reset_gaid',
                            'accessibility/set_hidden', 'accessibility/get_hidden']:
            self.assertNotIn(unsupported, data['supported_list'])
        # Real implementations added in the full-replica pass must be advertised.
        for implemented in ['sms/receive', 'accessibility/node', 'input/text', 'clipboard/set',
                            'contact/add', 'workflow/execute', 'ai_agent/task_run', 'display/info']:
            self.assertIn(implemented, data['supported_list'])
        self.assertFalse(data['partial_support']['battery/set']['full_contract_supported'])
        self.assertFalse(data['partial_support']['clipboard/list']['history_supported'])

    def test_unimplemented_capabilities_return_honest_501_without_side_effects(self):
        self.api.text = lambda *_: self.fail('An unimplemented capability touched the guest')
        for operation in ['media/inject', 'media/inject_status', 'google/reset_gaid', 'accessibility/set_hidden']:
            method = 'GET' if operation in ('google/get_enabled', 'accessibility/get_hidden') else 'POST'
            response = self.api.handle(method, '/android_api/v2/' + self.identity + '/' + operation, {}, '127.0.0.1')
            self.assertEqual(response['code'], 501, operation)

    def test_full_unchanged_client_battery_batch_is_rejected_before_any_partial_write(self):
        self.api.text = lambda *_: self.fail('An incomplete battery batch was applied')
        body = dict(level=70, plugged=0, status=3, health=2, technology='Li-ion', temperature=290, voltage=3980)
        response = self.api.handle('POST', '/android_api/v2/' + self.identity + '/battery/set', body, '127.0.0.1')
        self.assertEqual(response['code'], 501)
        self.assertNotIn('battery', response['data'])

    def test_battery_dump_preserves_ac_power_after_header_and_typed_values(self):
        lines = [
            'Current Battery Service state:',
            '  AC powered: true',
            '  USB powered: false',
            '  Wireless powered: false',
            '  Charge counter: 4100000',
            '  status: 2',
            '  health: 2',
            '  present: true',
            '  level: 82',
            '  scale: 100',
            '  voltage: 4085',
            '  temperature: 305',
            '  technology: Li-ion',
        ]
        for ending in ('\n', '\r\n'):
            with self.subTest(ending=ending):
                self.api.text = lambda *_: ending.join(lines) + ending
                result = self.api.v2(self.identity, 'battery/get', {}, {})
                self.assertEqual(result, {
                    'ac_powered': True, 'usb_powered': False, 'wireless_powered': False,
                    'charge_counter': 4100000, 'status': 2, 'health': 2, 'present': True,
                    'level': 82, 'scale': 100, 'voltage': 4085, 'temperature': 305,
                    'technology': 'Li-ion', 'plugged': 1,
                })
                self.assertIs(result['ac_powered'], True)
                self.assertIs(result['present'], True)
                self.assertIs(type(result['plugged']), int)

    def test_battery_dump_preserves_power_mask_independent_of_status(self):
        for usb, wireless, expected in [('false', 'false', 0), ('true', 'false', 2),
                                         ('false', 'true', 4), ('true', 'true', 6)]:
            with self.subTest(usb=usb, wireless=wireless):
                self.api.text = lambda *_: (
                    'Current Battery Service state:\r\n  AC powered: false\r\n'
                    f'  USB powered: {usb}\r\n  Wireless powered: {wireless}\r\n'
                    '  status: 3\r\n  temperature: -15\r\n')
                result = self.api.v2(self.identity, 'battery/get', {}, {})
                self.assertEqual(result['plugged'], expected)
                self.assertEqual(result['status'], 3)
                self.assertEqual(result['temperature'], -15)

    def test_missing_battery_readings_are_not_inferred_from_other_lines(self):
        self.api.text = lambda *_: (
            'Current Battery Service state:\n  (UPDATES STOPPED -- use reset to restart)\n'
            '  level:   \n  scale: 100\n  temperature:\n  present: false\n  technology:\n')
        self.assertEqual(self.api.v2(self.identity, 'battery/get', {}, {}), {'scale': 100, 'present': False})
        self.api.text = lambda *_: 'AC powered: false\nUSB powered:\nWireless powered: false\n'
        self.assertNotIn('plugged', self.api.v2(self.identity, 'battery/get', {}, {}))
        self.api.text = lambda *_: 'Current Battery Service state:\r\n'
        self.assertEqual(self.api.v2(self.identity, 'battery/get', {}, {}), {})
        with self.assertRaisesRegex(AndroidError, 'readback mismatch'):
            self.api.v2(self.identity, 'battery/set', {'plugged': 0}, {})

    def test_partial_battery_writes_still_require_actual_framework_readback(self):
        state = {'level': 50, 'temperature': 250}
        def text(identity, command):
            self.commands.append(command)
            if command == 'dumpsys battery':
                return '  level: %s\r\n  temperature: %s\r\n  health: 2\r\n  technology: Li-ion\r\n' % (
                    state['level'], state['temperature'])
            if command.startswith('dumpsys battery set '):
                name, value = command.split()[-2:]
                state['temperature' if name == 'temp' else name] = int(value)
            return ''
        self.api.text = text
        self.assertTrue(self.api.v2(self.identity, 'battery/set', {'level': 70, 'temperature': 290}, {}))
        self.assertEqual(self.api.v2(self.identity, 'battery/get', {}, {})['level'], 70)
        self.api.text = lambda *args: 'level: 50\n'
        with self.assertRaisesRegex(AndroidError, 'readback mismatch'):
            self.api.v2(self.identity, 'battery/set', {'level': 71}, {})

    def test_crlf_property_receipts_preserve_all_identity_fields(self):
        self.api.text = lambda *_: '[ro.product.brand]: [Example]\r\n[ro.product.model]: [One]\r\n'
        self.assertEqual(self.api.properties(self.identity), {'ro.product.brand': 'Example', 'ro.product.model': 'One'})

    def test_network_runtime_uses_verified_ca_bytes_without_fresh_apex_globs(self):
        self.check_network_runtime('net', 'aarch64')

    def test_x86_64_network_runtime_uploads_verified_x86_curl_and_ca(self):
        self.check_network_runtime('net-x86_64', 'x86_64')

    def check_network_runtime(self, folder, machine):
        local = self.api.resources / folder
        manifest = json.loads((local / 'manifest.json').read_text())
        hashes, uploads = {}, []
        def shell(identity, command, **kwargs):
            self.commands.append(command)
            for name in ('curl', 'cacert.pem'):
                if 'sha256sum ' in command and command.endswith('/' + name + "'"):
                    return {'exit_code': 0 if name in hashes else 1, 'stdout': hashes.get(name, '')}
            return {'exit_code': 0, 'stdout': ''}
        def text(identity, command):
            if command == 'uname -m':
                return machine
            if command == 'curl --version':
                return 'curl ' + manifest['curl_version'] + ' (' + machine + '-linux-android)'
            return shell(identity, command)['stdout']
        def push(identity, upload, destination):
            name = pathlib.PurePosixPath(destination).name.removesuffix('.new')
            hashes[name] = hashlib.sha256(upload.file.read()).hexdigest()
            uploads.append(name)
        self.api.shell, self.api.text, self.api.push = shell, text, push
        result = self.api.ensure_network_tools(self.identity)
        self.assertEqual(uploads, ['curl', 'cacert.pem'])
        self.assertEqual(hashes['curl'], manifest['sha256'])
        self.assertEqual(hashes['cacert.pem'], manifest['ca_bundle_sha256'])
        self.assertTrue(result['tls_verification_enabled'])
        self.assertFalse(result['tls_handshake_verified'])
        self.assertFalse(any('cacerts/*' in command for command in self.commands))
        self.api.ensure_network_tools(self.identity)
        self.assertEqual(uploads, ['curl', 'cacert.pem'])

    def test_mislabeled_arm_binary_cannot_be_installed_on_x86(self):
        net = self.api.resources / 'net'
        arm_manifest = json.loads((net / 'manifest.json').read_text())
        arm_manifest['abi'] = 'x86_64'
        self.api.resources = pathlib.Path(self.temp.name) / 'resources'
        target = self.api.resources / 'net-x86_64'
        target.mkdir(parents=True)
        (target / 'manifest.json').write_text(json.dumps(arm_manifest))
        (target / 'curl').write_bytes((net / 'curl').read_bytes())
        self.api.text = lambda *_: 'x86_64'
        self.api.push = lambda *_: self.fail('incompatible binary upload')
        with self.assertRaisesRegex(AndroidError, 'ELF ABI mismatch'):
            self.api.ensure_network_tools(self.identity)

    def test_legacy_shell_uses_guarded_android_transport(self):
        self.api.execute = lambda identity, args, stdin, **kwargs: self.commands.append(
            (identity, args, stdin)) or {'exit_code': 0, 'stdout': 'actual', 'stderr': ''}
        result = self.api.handle('POST', '/android_api/v1/shell/' + self.identity,
                                 {'cmd': 'curl --version'}, '127.0.0.1')
        self.assertEqual(result['code'], 200)
        self.assertEqual(result['data']['stdout'], 'actual')
        self.assertEqual(self.commands[0][0], self.identity)
        self.assertIn(b'PATH=/data/local/tmp/kiloray-net:$PATH', self.commands[0][2])
        self.assertTrue(self.commands[0][2].endswith(b'curl --version\n'))

    def test_file_path_rejects_escape_and_control_characters(self):
        for value in ['../host', '/sdcard/../data', '/sdcard/a\nb', '/sdcard/\x00']:
            with self.subTest(value=value), self.assertRaises(AndroidError):
                self.api.filepath(value)


if __name__ == '__main__':
    unittest.main()
