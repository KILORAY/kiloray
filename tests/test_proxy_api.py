import gzip
import hashlib
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from proxy_api import ARM64, X86_64, ProxyAPI
from android_api import AndroidAPI, AndroidError


class ProxyConfigTests(unittest.TestCase):
    def test_socks_chain_keeps_credentials_and_routes_via_the_last_node(self):
        config = ProxyAPI.translate({'nodes': [{'proxyName': 'socks5', 'ip': 'relay.example', 'port': 1080,
            'account': 'test-user', 'password': 'test-value'}, {'proxyName': 'socks5', 'ip': 'exit.example', 'port': 1081}],
            'udpDisabled': True})
        self.assertEqual(config['proxies'][0]['username'], 'test-user')
        self.assertEqual(config['proxies'][1]['dialer-proxy'], 'kiloray-node-0')
        self.assertEqual(config['proxy-groups'][0]['proxies'], ['kiloray-node-1'])
        self.assertTrue(config['tun']['enable'])
        self.assertEqual(config['mode'], 'global')
        self.assertFalse(config['proxies'][0]['udp'])

    def test_unsupported_modes_are_rejected_instead_of_being_ignored(self):
        for body in [{'engineType': 1}, {'dnsOverProxyDisabled': True}, {'routingRules': [{}]},
                     {'proxyName': 'unknown', 'ip': 'example.com', 'port': 80}]:
            with self.subTest(body=body), self.assertRaises(AndroidError):
                ProxyAPI.translate(body)

    def test_transport_validation_happens_before_a_config_is_returned(self):
        for node in [{'proxyName': 'socks5', 'ip': 'bad server;cmd', 'port': 1080},
                     {'proxyName': 'socks5', 'ip': 'example.com', 'port': True}]:
            with self.subTest(node=node), self.assertRaises(AndroidError):
                ProxyAPI.translate({'nodes': [node]})


class ProxyRuntimeTests(unittest.TestCase):
    identity = 'KILO' + 'A' * 20
    config = {'proxyName': 'socks5', 'ip': 'fixture.invalid', 'port': 1080}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)
        self.android = SimpleNamespace(
            resources=Path(__file__).resolve().parents[1] / 'resources',
            text=Mock(return_value='x86_64'), push=Mock(), quote=AndroidAPI.quote,
            target=Mock(return_value={'created': 'one'}))
        self.proxy = ProxyAPI(SimpleNamespace(android=self.android, identity_file=self.temp / 'host'))
        self.proxy.binary = self.temp / 'mihomo'
        self.proxy.root = Mock()

    def test_guest_kernel_selects_official_android_elf_even_with_arm_translation(self):
        for machine, runtime in [('aarch64', ARM64), ('arm64', ARM64), ('x86_64\r\n', X86_64), ('amd64', X86_64)]:
            self.android.text.return_value = machine
            self.assertIs(self.proxy.runtime(self.identity), runtime)
            self.android.text.assert_called_with(self.identity, 'uname -m')
        for runtime, machine in [(ARM64, 183), (X86_64, 62)]:
            with self.subTest(arch=runtime.architecture), self.proxy.open_runtime(runtime) as stream:
                header = stream.read(64)
                self.assertEqual(header[:7], b'\x7fELF\x02\x01\x01')
                self.assertEqual(struct.unpack_from('<HH', header, 16), (3, machine))
                offset, = struct.unpack_from('<Q', header, 32)
                size, count = struct.unpack_from('<HH', header, 54)
                self.assertEqual(size, 56)
                stream.seek(offset)
                sections = list(struct.iter_unpack('<IIQQQQQQ', stream.read(size * count)))
                interp, = [entry for entry in sections if entry[0] == 3]
                stream.seek(interp[2])
                self.assertEqual(stream.read(interp[5]), b'/system/bin/linker64\0')

    def test_unknown_or_missing_x86_never_falls_back_to_arm_or_touches_guest_files(self):
        self.android.resources = self.temp
        self.proxy.binary.write_bytes(b'legacy ARM runtime')
        for arch in ('i686', 'riscv64', '', 'arm64-v8a', 'x86_64'):
            self.android.text.return_value = arch
            with self.subTest(machine=arch), self.assertRaisesRegex(AndroidError, 'Unsupported|unavailable'):
                self.proxy.set(self.identity, self.config)
        self.android.push.assert_not_called()
        self.proxy.root.assert_not_called()

    def test_corrupt_asset_rejected_before_push_even_if_legacy_runtime_is_present(self):
        self.android.resources = self.temp
        self.proxy.binary.write_bytes(b'legacy ARM runtime')
        (self.temp / 'proxy').mkdir()
        for arch, runtime in [('arm64', ARM64), ('amd64', X86_64)]:
            self.android.text.return_value = arch
            (self.temp / 'proxy' / runtime.archive).write_bytes(b'other archive')
            with self.subTest(machine=arch), self.assertRaisesRegex(AndroidError, 'hash mismatch'):
                self.proxy.set(self.identity, self.config)
        self.android.push.assert_not_called()
        self.proxy.root.assert_not_called()

    def test_legacy_arm_runtime_must_still_match_the_pin(self):
        archive = self.android.resources / 'proxy' / ARM64.archive
        self.android.resources = self.temp
        with gzip.open(archive) as source, self.proxy.binary.open('wb') as dest:
            for block in iter(lambda: source.read(1024 * 1024), b''):
                dest.write(block)
        with self.proxy.open_runtime(ARM64) as stream:
            self.assertEqual(stream.read(4), b'\x7fELF')
        self.proxy.binary.write_bytes(b'corrupt')
        with self.assertRaisesRegex(AndroidError, 'hash mismatch'), self.proxy.open_runtime(ARM64):
            self.fail('corrupted executable accepted')

    def test_x86_upload_checks_remote_hash_before_config_then_persists_architecture(self):
        received = []

        def push(_, upload, path):
            if 'kiloray-proxy-runtime-' in path:
                digest = hashlib.sha256()
                for block in iter(lambda: upload.file.read(1024 * 1024), b''):
                    digest.update(block)
                received.append(digest.hexdigest())

        self.android.push.side_effect = push
        self.proxy.root.return_value = {'stdout': ARM64.binary_sha256}
        with self.assertRaisesRegex(AndroidError, 'Guest proxy runtime hash mismatch'):
            self.proxy.set(self.identity, self.config)
        self.assertEqual(self.android.push.call_count, 1)
        self.assertFalse((self.proxy.state / (self.identity + '.json')).exists())
        self.proxy.root.return_value = {'stdout': X86_64.binary_sha256}
        self.proxy.running = Mock(side_effect=[False, True])
        self.proxy.get = Mock(return_value={'proxy_config': {'enabled': True, 'forwardingMode': 'global'}})
        self.proxy.set(self.identity, self.config)
        self.assertEqual(received, [X86_64.binary_sha256] * 2)
        saved = json.loads((self.proxy.state / (self.identity + '.json')).read_text())
        self.assertEqual(saved['architecture'], 'x86_64')

    def test_keeper_checks_guest_arch_and_hash_without_replacing_credentials(self):
        record = dict(enabled=True, created='one', architecture='x86_64', secret='test')
        self.android.text.return_value = 'aarch64'
        with self.assertRaisesRegex(AndroidError, 'architecture changed'):
            self.proxy.start_existing(self.identity, record)
        self.proxy.root.assert_not_called()
        self.android.text.return_value = 'x86_64'
        self.proxy.root.return_value = {'stdout': ARM64.binary_sha256}
        with self.assertRaisesRegex(AndroidError, 'hash mismatch'):
            self.proxy.start_existing(self.identity, record)
        self.proxy.running = Mock(return_value=True)
        self.proxy.get = Mock(return_value='running')
        for machine, runtime in [('amd64', X86_64), ('arm64', ARM64)]:
            if runtime == ARM64:
                record.pop('architecture')  # Older ARM64 records have no architecture field.
            self.android.text.return_value = machine
            self.proxy.root.side_effect = [
                {'stdout': runtime.binary_sha256},
                {'stdout': '{"secret":"test","external-controller":"127.0.0.1:19090"}'}]
            self.assertEqual(self.proxy.start_existing(self.identity, record), 'running')
        self.android.push.assert_not_called()


if __name__ == '__main__':
    unittest.main()
