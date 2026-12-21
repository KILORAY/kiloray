"""Plugin admin CLI tests using a temporary state directory and an isolated gateway stub."""
import base64
import contextlib
import hashlib
import io
import json
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'server'), str(ROOT)]

import relay_control
from deploy.linux import plugin_cli as cli


class PluginCLITest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.pem = self.state / 'author.pem'
        self.trust = self.state / 'plugin-trust'
        self.config = self.state / 'public.json'
        self.config.write_text(json.dumps(dict(token='x' * 43)))
        key = bytes.fromhex('302a300506032b6570032100') + bytes(range(32))
        self.pem.write_bytes(b'-----BEGIN PUBLIC KEY-----\n' + base64.b64encode(key) +
                             b'\n-----END PUBLIC KEY-----\n')
        self.publisher = hashlib.sha256(self.pem.read_bytes()).hexdigest()
        self.digest = '1' * 64
        self.dest = self.trust / (self.publisher + '.pem')
        for change in (patch.multiple(cli, TRUST=self.trust, PUBLIC=self.config),
                       patch.object(relay_control, 'PUBLIC', self.config)):
            change.start()
            self.addCleanup(change.stop)

    @staticmethod
    def invoke(*args):
        return cli.dispatch(cli.parse_args(list(args)))

    def test_pinned_public_key_is_root_private_and_reversible(self):
        for _ in range(2):
            result = self.invoke('trust', str(self.pem), '--sha256', self.publisher)
            self.assertEqual(result, dict(publisher=self.publisher, trusted=True))
            self.assertEqual(self.pem.read_bytes(), self.dest.read_bytes())
            self.assertEqual(stat.S_IMODE(self.trust.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode), 0o600)
        other = self.trust / (self.digest + '.pem')
        other.touch()
        for _ in range(2):
            self.assertFalse(self.invoke('untrust', self.publisher)['trusted'])
        self.assertFalse(self.dest.exists())
        self.assertTrue(other.exists())

    def test_bad_keys_and_wrong_pins_do_not_write(self):
        with self.assertRaisesRegex(ValueError, '指纹'):
            self.invoke('trust', str(self.pem), '--sha256', self.digest)
        # Synthetic header only. Keep the source export's private-key scanner strict.
        wrong_header = b'-----BEGIN %s-----\n' % b'PRIVATE KEY'
        for bad in (b'', wrong_header, b'x' * 1025,
                    self.pem.read_bytes() + self.pem.read_bytes()):
            self.pem.write_bytes(bad)
            with self.assertRaises(ValueError):
                self.invoke('trust', str(self.pem), '--sha256', hashlib.sha256(bad).hexdigest())
        self.assertFalse(self.trust.exists())

    def test_unsafe_directory_and_partial_update(self):
        self.trust.symlink_to(self.state, target_is_directory=True)
        for args in (('trust', str(self.pem), '--sha256', self.publisher), ('untrust', self.publisher)):
            with self.assertRaises(ValueError):
                self.invoke(*args)
        self.trust.unlink()
        with patch.object(cli.os, 'replace', side_effect=OSError()), self.assertRaises(OSError):
            self.invoke('trust', str(self.pem), '--sha256', self.publisher)
        self.assertEqual(list(self.trust.iterdir()), [])

    def test_missing_and_unsafe_fingerprints(self):
        with contextlib.redirect_stderr(io.StringIO()):
            for args in (('trust', str(self.pem)), ('install', 'bad.kplug'), ('untrust', '../x'),
                         ('remove', 'A' * 64), ('status', ''), ('run', self.digest, '--device', 'a', '--limit', '4')):
                with self.assertRaises(SystemExit):
                    cli.parse_args(list(args))

    def test_plugin_transfer_and_lifecycle(self):
        package = self.state / 'example.kplug'
        package.write_bytes(bytes(range(256)) * 256)
        with patch.object(cli, 'post') as post:
            self.invoke('install', str(package), '--publisher', self.publisher)
            post.assert_called_once_with(dict(op='plugin.install', publisher=self.publisher,
                                              bundle=base64.b64encode(package.read_bytes()).decode('ascii')))
            package.write_bytes(b'x' * 65537)
            with self.assertRaises(ValueError):
                self.invoke('install', str(package), '--publisher', self.publisher)
            self.assertEqual(post.call_count, 1)
            self.invoke('list')
            post.assert_called_with({'op': 'plugin.list'})
            self.invoke('remove', self.digest)
            post.assert_called_with(dict(op='plugin.remove', digest=self.digest))

    def test_batch_grants_and_id_reuse(self):
        first, second = 'KILO' + '1' * 20, 'KILO' + '2' * 20
        with patch.object(cli, 'post') as post:
            self.invoke('run', self.digest, '--device', first)
            batch = post.call_args.args[0]['id']
            self.assertRegex(batch, '^[a-f0-9]{32}$')
            post.assert_called_with(dict(op='plugin.run', digest=self.digest, grants=[], devices=[first],
                                         params={}, limit=2, id=batch))
            self.invoke('run', self.digest, '--device', first, '--device', second, '--limit', '1',
                        '--grant', 'battery.read', '--grant', 'screen.hash', '--params', '{"min":40}', '--id', batch)
            post.assert_called_with(dict(op='plugin.run', digest=self.digest, grants=['battery.read', 'screen.hash'],
                                         devices=[first, second], params={'min': 40}, limit=1, id=batch))
            self.invoke('status', batch)
            post.assert_called_with(dict(op='status', id=batch))
            with self.assertRaises(ValueError):
                self.invoke('run', self.digest, '--device', first, '--params', 'null')

    def test_proof_is_accepted_by_actual_gateway_verifier(self):
        with patch.object(cli.http.client, 'HTTPConnection') as http:
            connection = http.return_value
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"code":200,"data":{"items":[]}}'
            self.assertEqual(self.invoke('list'), {'items': []})
            http.assert_called_once_with('127.0.0.1', 18182, timeout=30)
            method, path, payload, headers = connection.request.call_args.args
            self.assertEqual((method, path, json.loads(payload)), ('POST', '/v1/automation', {'op': 'plugin.list'}))
            self.assertTrue(relay_control.authorized(path, headers['X-Kiloray-Relay']))
            self.assertNotIn('x' * 43, str(headers))
            connection.close.assert_called_once()
            response.read.return_value = b'{"code":403,"data":{},"msg":"denied"}'
            with self.assertRaisesRegex(ValueError, 'denied'):
                self.invoke('list')
            self.config.unlink()
            with self.assertRaisesRegex(ValueError, '凭据'):
                self.invoke('list')
            self.assertEqual(connection.request.call_count, 2)

    def test_network_failure_preserves_id_for_reconciliation_and_requires_root(self):
        with patch.object(cli, 'post', side_effect=TimeoutError('private')), patch.object(cli.os, 'geteuid') as uid:
            uid.return_value = 999
            with contextlib.redirect_stderr(io.StringIO()) as error:
                self.assertEqual(cli.main(['list']), 1)
            self.assertIn('sudo', error.getvalue())
            uid.return_value = 0
            with contextlib.redirect_stderr(io.StringIO()) as error:
                self.assertEqual(cli.main(['run', self.digest, '--device', 'KILO' + 'F' * 20]), 1)
            self.assertNotIn('private', error.getvalue())
            self.assertRegex(json.loads(error.getvalue())['id'], '^[a-f0-9]{32}$')


if __name__ == '__main__':
    unittest.main()
