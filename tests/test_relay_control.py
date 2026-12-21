"""FRP deployment tests, isolated from real services, networks and credentials."""
import hmac
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import relay_control as rc
from deploy.linux import pair, relay


class RelayTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = dict(host='relay.invalid', port=17443, token='k' * 43, cert='test')
        paths = dict(CONFIG=self.root, PUBLIC=self.root / 'public.json', RELAY=self.root / 'relay.json',
                     LOCK=self.root / 'lock', SERVICE_FILE=self.root / rc.UNIT)
        for change in (patch.multiple(rc, **paths), patch.object(relay, 'BIN', self.root)):
            change.start()
            self.addCleanup(change.stop)
        rc.SERVICE_FILE.touch()
        rc.PUBLIC.write_text(json.dumps(self.config))
        rc.RELAY.write_text(json.dumps(dict(host='relay.invalid', local_port=17443, remote_port=17444)))
        self.unit = dict(UnitFileState='enabled', ActiveState='active', MainPID='123')
        ctl = patch.object(rc, 'systemctl', return_value='')
        self.ctl = ctl.start()
        self.addCleanup(ctl.stop)

    def test_paired_proof_scoped_and_expires(self):
        path = '/tunnel/enable'
        stamp = str(int(time.time()))
        sig = hmac.digest(self.config['token'].encode(), (stamp + ':' + path).encode(), 'sha256').hex()
        proof = stamp + '.' + sig
        self.assertTrue(rc.authorized(path, proof))
        for other in ('/tunnel/disable', '/tunnel/enable?target=test', '/other'):
            self.assertFalse(rc.authorized(other, proof))
        for invalid in (None, '', 'x', '1.bad', stamp + '.伪造', '0.' + sig):
            self.assertFalse(rc.authorized(path, invalid))
        with patch.object(rc.time, 'time', return_value=int(stamp) + 31):
            self.assertFalse(rc.authorized(path, proof))

    def test_only_preconfigured_mapping(self):
        for remote in (17443, 7000, 18182, 18194, 5038, 0, 65536):
            with self.assertRaises(ValueError):
                relay.render(self.config, 7000, remote, self.config['token'])
        for token in ('x', 'x' * 24 + '\n', 'x' * 24 + '{{ .Envs.HOME }}', 'x' * 257):
            with self.assertRaises(ValueError):
                relay.render(self.config, 7000, 17444, token)
        conf = relay.render(self.config, 7000, 17444, self.config['token'])
        self.assertIn('localIP = "127.0.0.1"\nlocalPort = 17443', conf)
        self.assertIn('transport.tls.trustedCaFile', conf)
        self.assertEqual(conf.count('[[proxies]]'), 1)
        self.assertEqual(rc.handle('/tunnel/enable', {'endpoint': 'bad'}, '127.0.0.1')['code'], 400)
        self.assertEqual(rc.handle('/tunnel/enable', {}, '192.0.2.3')['code'], 400)
        self.ctl.assert_not_called()

    def test_running_requires_both_certificate_and_healthy_api(self):
        with patch.object(rc, 'unit_state', return_value=self.unit), patch.object(rc, 'verify_endpoint') as tls, \
                patch.object(rc, 'api_ready') as api:
            tls.return_value = False
            self.assertFalse(rc.state()['connected'])
            api.assert_not_called()
            tls.return_value = True
            api.return_value = False
            self.assertFalse(rc.state()['connected'])
            api.return_value = True
            status = rc.state()
            self.assertTrue(status['connected'])
            self.assertNotIn(self.config['token'], json.dumps(status))
            self.unit.update(MainPID='0')
            self.assertFalse(rc.state()['connected'])

    def test_missing_config_never_prevents_stop(self):
        rc.RELAY.unlink()
        with patch.object(rc, 'unit_state', return_value=self.unit):
            status = rc.state()
            self.assertTrue(status['running'])
            self.assertTrue(status['error'])
            self.assertFalse(rc.change('enable'))
            self.assertTrue(rc.change('disable'))
            self.ctl.assert_called_once_with('disable', '--now')

    def test_address_change_requires_reconfiguration(self):
        rc.PUBLIC.write_text(json.dumps(dict(self.config, port=17445)))
        self.assertEqual(rc.handle('/tunnel/enable', {}, '127.0.0.1')['code'], 503)
        self.ctl.assert_not_called()
        self.assertTrue(rc.change('disable'))

    def test_verified_archive_only(self):
        path = self.root / 'frp.tgz'
        path.write_bytes(b'corrupt download')
        with patch.object(relay.platform, 'machine', return_value='aarch64'), self.assertRaises(ValueError):
            relay.client(path)

    def test_failed_replacement_restores_ready_marker_and_previous_files(self):
        previous = rc.RELAY.read_bytes()
        secret = self.root / 'frpc.toml'
        secret.write_bytes(b'previous')
        replace = os.replace
        def fail_once(src, dst):
            if Path(src).name == 'frpc.toml':
                raise OSError('out of space')
            replace(src, dst)
        with patch.object(relay.os, 'replace', side_effect=fail_once), self.assertRaises(OSError):
            relay.publish({'frpc': b'new', 'frpc.toml': b'config', 'relay.json': b'new metadata'})
        self.assertEqual(rc.RELAY.read_bytes(), previous)
        self.assertEqual(secret.read_bytes(), b'previous')
        self.assertFalse((self.root / 'frpc').exists())

    def test_relay_only_survives_credential_rotation(self):
        pair.configure('init', '127.0.0.1', path=rc.PUBLIC, relay_only=True)
        initial = json.loads(rc.PUBLIC.read_text())
        self.assertTrue(initial['relay_only'])
        pair.configure('rotate', path=rc.PUBLIC)
        updated = json.loads(rc.PUBLIC.read_text())
        self.assertTrue(updated['relay_only'])
        self.assertNotEqual(initial['token'], updated['token'])
        pair.configure('init', '127.0.0.1', path=rc.PUBLIC, relay_only=False)
        self.assertFalse(json.loads(rc.PUBLIC.read_text())['relay_only'])
