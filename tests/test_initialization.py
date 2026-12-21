import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from android_api import AndroidAPI, AndroidError
from initialization import Initialization


class InitializationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.identity = 'KILO' + 'A' * 20
        self.row = dict(db_id=self.identity, created='generation-one', state='running')
        self.calls = []
        android = SimpleNamespace(target=lambda _: self.row, quote=AndroidAPI.quote,
            text=lambda *_: '1', ensure_network_tools=lambda _: self.calls.append('network'),
            v2=lambda *args: self.calls.append('timezone'), framework=self.framework)
        self.gateway = SimpleNamespace(android=android, identity_file=pathlib.Path(self.temp.name) / 'id')
        self.initialization = Initialization(self.gateway)

    def framework(self, identity, operation, payload):
        self.calls.append(payload)
        return dict(locale='de-DE', language='de', country='DE')

    def tearDown(self):
        self.temp.cleanup()

    def test_wrong_base_version_never_ready(self):
        cfg = {'expected_android': '16', 'wallpaper': True}
        self.initialization.queue(self.row, cfg)
        with self.assertRaises(AndroidError):
            self.initialization.apply(self.identity)
        state = self.initialization.status(self.identity, self.row)
        self.assertEqual(state['failed_stage'], 'android_release')
        self.assertEqual(state['status'], 'failed')
        self.assertFalse(self.calls)

    def test_invalid_timezone_and_proxy_fail_before_creating_any_record(self):
        for body in [{'timezone': 'not/a/timezone'}, {'proxy': {'ip': 'invalid server', 'port': 80}},
                     {'bool_language_country_timezone': 'false'}, {'bool_gms_disabled': 'false'}]:
            with self.subTest(body=body), self.assertRaises(AndroidError):
                self.initialization.normalize(body)
        self.assertFalse(list(self.initialization.state.glob('*.json')))

    def test_do_not_disable_gms_does_not_require_installing_google_packages(self):
        self.assertEqual(self.initialization.normalize({'bool_gms_disabled': False}), {'network_tools': True})

    def test_gms_disable_requires_package_manager_readback_and_never_claims_an_install(self):
        self.initialization.queue(self.row, {'disable_gms': True})
        self.gateway.android.quote = lambda value: "'" + value + "'"
        self.gateway.android.v2 = lambda *args: [{'package_name': 'com.google.android.gms'},
                                                {'package_name': 'com.example.app'}]
        self.gateway.android.text = lambda identity, command: (
            '1' if 'boot_completed' in command else 'package:com.google.android.gms'
            if command == 'pm list packages -d --user 0' else self.calls.append(command) or '')
        self.assertEqual(self.initialization.apply(self.identity), 'ready')
        self.assertIn("pm disable-user --user 0 'com.google.android.gms'", self.calls)
        self.assertFalse(any('com.example.app' in str(command) for command in self.calls))

    def test_failed_gms_readback_does_not_mark_initialization_ready(self):
        self.initialization.queue(self.row, {'disable_gms': True})
        self.gateway.android.quote = str
        self.gateway.android.v2 = lambda *args: [{'package_name': 'com.google.android.gms'}]
        self.gateway.android.text = lambda identity, command: '1' if 'boot_completed' in command else ''
        with self.assertRaisesRegex(AndroidError, 'GMS disabled-state'):
            self.initialization.apply(self.identity)
        self.assertEqual(self.initialization.status(self.identity, self.row)['status'], 'pending')

    def test_disabled_locale_switch_ignores_inactive_form_values(self):
        self.assertEqual(self.initialization.normalize({'bool_language_country_timezone': False,
                         'locale': 'inactive', 'country': 'inactive', 'timezone': 'inactive'}), {'network_tools': True})

    def test_job_is_private_idempotent_and_survives_service_restart(self):
        config = self.initialization.normalize({'locale': 'de_DE', 'country': 'de', 'timezone': 'Europe/Berlin'})
        self.initialization.queue(self.row, config)
        self.assertEqual(self.initialization.file(self.identity).stat().st_mode & 0o777, 0o600)
        restarted = Initialization(self.gateway)
        self.assertEqual(restarted.apply(self.identity), 'ready')
        self.assertIn('timezone', self.calls)
        self.assertIn('network', self.calls)
        before = list(self.calls)
        self.assertEqual(Initialization(self.gateway).apply(self.identity), 'ready')
        self.assertEqual(self.calls, before)
        self.assertEqual(restarted.queue(self.row, config)['status'], 'ready')
        with self.assertRaisesRegex(AndroidError, 'changed initialization'):
            restarted.queue(self.row, {'locale': 'en-US'})

    def test_changed_generation_never_applies_an_old_job(self):
        self.initialization.queue(self.row, {'locale': 'de-DE'})
        self.gateway.android.target = lambda _: dict(self.row, created='other-generation')
        with self.assertRaisesRegex(AndroidError, 'another guest generation'):
            self.initialization.apply(self.identity)
        self.assertFalse(self.calls)

    def test_boot_and_retry_limits_do_not_report_ready(self):
        self.initialization.queue(self.row, {'timezone': 'Europe/Berlin'})
        self.gateway.android.text = lambda *_: '0'
        self.assertEqual(self.initialization.apply(self.identity), 'booting')
        self.assertEqual(self.initialization.status(self.identity, self.row)['attempts'], 0)
        self.gateway.android.text = lambda *_: '1'
        def unavailable(*_):
            raise AndroidError('Readback failed', 502)
        self.gateway.android.v2 = unavailable
        for attempt in range(5):
            with self.assertRaises(AndroidError):
                self.initialization.apply(self.identity)
        status = self.initialization.status(self.identity, self.row)
        self.assertEqual((status['status'], status['attempts']), ('failed', 5))
        self.assertNotIn('config', status)
        self.assertEqual(self.initialization.apply(self.identity), 'failed')

    def test_failure_stage_is_durable_and_readback_diagnostics_never_include_values(self):
        expected = 'expected-private-property-value'
        self.initialization.queue(self.row, {'initial_properties': {'ro.product.model': expected}})
        self.gateway.android.properties = lambda _: {'ro.product.model': 'observed-private-value'}
        with self.assertRaisesRegex(AndroidError, 'property readback mismatch'):
            self.initialization.apply(self.identity)
        status = self.initialization.status(self.identity, self.row)
        self.assertEqual(status['failed_stage'], 'initial_properties')
        self.assertEqual(status['mismatched_properties'], ['ro.product.model'])
        self.assertNotIn(expected, str(status))
        self.assertNotIn('observed-private-value', str(status))
        self.gateway.android.properties = lambda _: {'ro.product.model': expected}
        self.assertEqual(self.initialization.apply(self.identity), 'ready')
        status = self.initialization.status(self.identity, self.row)
        self.assertEqual(status['stage'], 'ready')
        self.assertNotIn('failed_stage', status)
        self.assertNotIn('mismatched_properties', status)

    def test_network_runtime_failure_is_distinguished_from_property_or_locale_failure(self):
        self.initialization.queue(self.row, {'network_tools': True, 'timezone': 'Europe/Berlin'})
        def fail(_):
            raise AndroidError('Sensitive details must not be persisted', 502)
        self.gateway.android.ensure_network_tools = fail
        with self.assertRaises(AndroidError):
            self.initialization.apply(self.identity)
        status = self.initialization.status(self.identity, self.row)
        self.assertEqual(status['failed_stage'], 'network_tools')
        self.assertEqual(status['error_code'], 502)
        self.assertNotIn('Sensitive details', str(status))
        self.assertNotIn('timezone', self.calls)


if __name__ == '__main__':
    unittest.main()
