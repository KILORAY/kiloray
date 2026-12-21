"""Offline gateway tests with synthetic Android curl responses. No listeners or ADB."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from android_errors import AndroidError
from guest_network import _trusted_pairs, _LEGACY_ARM_PAIR
from kiloray_gateway import Gateway


ID = 'KILO' + 'A' * 20
GEO = '/android_api/v1/ip_geo/' + ID
TIMING = '/android_api/v1/https_latency/' + ID
SAMPLE = dict(success=True, ip='8.8.8.8', country='United States', country_code='US',
              region='California', city='Mountain View', latitude=37.4, longitude=-122.1)


def receipt(payload=SAMPLE, trailer='200 0 0.153270', exit_code=0):
    body = payload if isinstance(payload, str) else json.dumps(payload)
    return dict(stdout=body + '\r\n' + trailer + '\r\n', stderr='private error detail', exit_code=exit_code)


class GuestNetworkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        with patch.object(Gateway, 'call', side_effect=AssertionError('Unexpected control API call')):
            self.gateway = Gateway('http://127.0.0.1:1', root / 'identity')
        self.net = root / 'net'
        self.net.mkdir()
        self.manifest = self.net / 'manifest.json'
        self.manifest.write_text(json.dumps(dict(abi='arm64-v8a', sha256='a' * 64, ca_bundle_sha256='b' * 64)))
        android = self.gateway.android
        android.resources = root
        android.ensure_network_tools = Mock(side_effect=AssertionError('No guest installs'))
        self.shell = android.shell = Mock(return_value=receipt())

    def request(self, path=GEO, method='GET', body=None, fields=None):
        return self.gateway.handle(method, path, body or {}, '127.0.0.1', fields)

    def test_public_location_uses_one_bounded_verified_guest_request(self):
        result = self.request()
        self.assertEqual(result['code'], 200)
        data = result['data']
        self.assertEqual(data.pop('host_ip'), '127.0.0.1')
        self.assertEqual(data, dict({k: v for k, v in SAMPLE.items() if k != 'success'},
                                    lat=37.4, lon=-122.1, latency_ms=153.3, provider='ipwho.is'))
        self.shell.assert_called_once()
        (identity, command), options = self.shell.call_args
        self.assertEqual(identity, ID)
        self.assertEqual(options, dict(checked=False, timeout=14))
        subprocess.run(['/bin/sh', '-n'], input=command, text=True, check=True)
        self.assertEqual(command.count('https://'), 1)
        for text in ('https://ipwho.is/?fields=success,ip,', "'=https'", '--max-redirs 0', '--cacert',
                     '--tlsv1.2', '--max-time 9', '--connect-timeout 4', '--max-filesize 16384',
                     '%{ssl_verify_result}', '%{time_total}', 'a' * 64 + ':' + 'b' * 64):
            self.assertIn(text, command)
        for text in ('--insecure', ' -k', ' -L', '--location', ID):
            self.assertNotIn(text, command)
        self.assertNotIn(SAMPLE['ip'], str(self.gateway.trace))

    def test_latency_neither_requests_nor_returns_location(self):
        for reply in ({'success': True}, SAMPLE):
            self.shell.return_value = receipt(reply)
            self.assertEqual(self.request(TIMING)['data'], dict(
                provider='ipwho.is', latency_ms=153.3, host_ip='127.0.0.1'))
            self.assertIn("https://ipwho.is/?fields=success'", self.shell.call_args.args[1])

    def test_ipv6_and_missing_optional_coordinates(self):
        self.shell.return_value = receipt(dict(success=True, ip='2606:4700:4700::1111'))
        data = self.request()['data']
        self.assertEqual(data['ip'], '2606:4700:4700::1111')
        self.assertIsNone(data['latitude'])
        self.assertIsNone(data['lon'])
        self.assertEqual(data['city'], '')

    def test_never_accept_targets_or_repurpose_the_macvlan_setting(self):
        for path in (GEO, TIMING):
            self.assertEqual(self.request(path + '?url=https://example.invalid')['code'], 400)
            self.assertEqual(self.request(path, body={'ip': '8.8.8.8'})['code'], 400)
            self.assertEqual(self.request(path, fields={})['code'], 400)
            self.assertEqual(self.request(path, 'POST')['code'], 405)
            self.assertGreaterEqual(self.request(path + '/invalid')['code'], 400)
        self.assertEqual(self.request('/android_api/v1/ping_set/' + ID, 'POST')['code'], 501)
        self.shell.assert_not_called()

    def test_missing_or_corrupted_manifest_never_runs_a_command(self):
        self.manifest.unlink()
        self.assertEqual(self.request()['code'], 501)
        self.manifest.write_text(json.dumps(dict(abi='arm64-v8a', sha256='$(unsafe)', ca_bundle_sha256='b' * 64)))
        self.assertEqual(self.request()['code'], 501)
        self.shell.assert_not_called()

    def test_guest_must_match_its_kernel_abi_and_pinned_ca_pair(self):
        x86 = self.net.parent / 'net-x86_64'
        x86.mkdir()
        (x86 / 'manifest.json').write_text(json.dumps(dict(abi='x86_64', sha256='c' * 64, ca_bundle_sha256='d' * 64)))
        self.assertEqual(self.request()['code'], 200)
        command = self.shell.call_args.args[1]
        subprocess.run(['/bin/sh', '-n'], input=command, text=True, check=True)
        self.assertIn('/system/bin/uname -m', command)
        self.assertIn('x86_64:' + 'c' * 64 + ':' + 'd' * 64, command)
        self.assertNotIn('x86_64:' + 'a' * 64, command)
        self.assertNotIn('aarch64:' + 'c' * 64, command)
        self.assertNotIn(_LEGACY_ARM_PAIR, command)

    def test_existing_arm_guest_digest_is_accepted_only_for_arm(self):
        patterns = _trusted_pairs(Path(__file__).resolve().parents[1] / 'resources').split('|')
        self.assertIn('aarch64:' + _LEGACY_ARM_PAIR, patterns)
        self.assertNotIn('x86_64:' + _LEGACY_ARM_PAIR, patterns)

    def test_no_fallback_when_guest_is_unavailable_or_changes_generation(self):
        for error, expected in ((AndroidError('private', 201), 409), (AndroidError('private', 409), 409),
                                (subprocess.TimeoutExpired('private', 8), 504), (OSError('private'), 503)):
            self.shell.side_effect = error
            result = self.request()
            self.assertEqual(result['code'], expected)
            self.assertNotIn('private', str(result))
            self.assertEqual(result['data'], {})
        self.assertEqual(self.shell.call_count, 4)

    def test_transport_and_tls_errors_do_not_disclose_payload_or_stderr(self):
        for code, expected in ((28, 504), (60, 502), (6, 502), (63, 502), (125, 502), (126, 501)):
            self.shell.return_value = receipt(exit_code=code)
            result = self.request()
            self.assertEqual(result['code'], expected)
            self.assertEqual(result['data'], {})
            self.assertNotIn('private', str(result))
            self.assertNotIn(SAMPLE['ip'], str(result))

    def test_redirect_rate_limit_failed_verification_and_malformed_measurements(self):
        for trailer in ('302 0 0.1', '429 0 0.1', '200 20 0.1', '200 0 nan', '200 0 -1', '200 0', ''):
            self.shell.return_value = receipt(trailer=trailer)
            self.assertEqual(self.request()['code'], 429 if trailer.startswith('429') else 502)
        self.shell.return_value = dict(receipt(), truncated=True)
        self.assertEqual(self.request()['code'], 502)

    def test_nonpublic_ip_bad_coordinates_and_oversize_body_are_not_successes(self):
        for body in ('<html>', '{}', '[]', json.dumps(SAMPLE) + ' ' * 16384,
                     dict(SAMPLE, success=False), dict(SAMPLE, ip='127.0.0.1'), dict(SAMPLE, ip='ff00::1'),
                     dict(SAMPLE, ip='::1'), dict(SAMPLE, ip='8.8.8.8\nprivate'), dict(SAMPLE, city='a\nb'),
                     dict(SAMPLE, latitude=91), dict(SAMPLE, longitude=True), dict(SAMPLE, latitude=float('nan'))):
            self.shell.return_value = receipt(body)
            self.assertEqual(self.request()['code'], 502)


if __name__ == '__main__':
    unittest.main()
