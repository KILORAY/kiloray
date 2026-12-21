import json
import pathlib
import tempfile
import unittest
from engine import Platform, Fault
from kiloray_gateway import Gateway


class ProbeDocker:
    def __init__(self, output):
        self.output, self.calls = output, []

    def run(self, args, timeout=25):
        self.calls.append(args)
        if args[:2] == ['image', 'inspect']:
            return json.dumps([{'Id': 'sha256:' + 'c' * 64}])
        return self.output


class StorageInfoTests(unittest.TestCase):
    def test_probe_uses_the_actual_named_volume_and_cache_without_account_mounts(self):
        with tempfile.TemporaryDirectory() as directory:
            docker = ProbeDocker('Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/vda1 20971520 1048576 19922944 5% /data\n')
            app = Platform(directory, docker)
            try:
                profile = app.profiles()
                profile['redroid16']['validated'] = True
                app.profiles_file.write_text(json.dumps(profile))
                info = app.storage_info()
                self.assertEqual(info['available_bytes'], 19922944 * 1024)
                self.assertEqual(info['total_bytes'], 20 * 1024**3)
                self.assertEqual(app.storage_info(), info)
                self.assertEqual(len(docker.calls), 2)
                command = docker.calls[-1]
                self.assertIn('none', command)
                self.assertIn('--read-only', command)
                self.assertIn('ALL', command)
                self.assertTrue(any('source=kiloray-capacity-' in part for part in command))
                self.assertFalse(any('source=kiloray-data-KILO' in part for part in command))
            finally:
                app.db.close()

    def test_missing_capacity_does_not_get_replaced_with_mac_disk_capacity(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Platform(directory, ProbeDocker('unknown'))
            try:
                profiles = app.profiles()
                profiles['redroid16']['validated'] = True
                app.profiles_file.write_text(json.dumps(profiles))
                with self.assertRaisesRegex(Fault, 'valid reading'):
                    app.storage_info()
            finally:
                app.db.close()

    def test_unchanged_client_space_preflight_receives_mb_and_percent(self):
        with tempfile.TemporaryDirectory() as directory:
            gateway = Gateway('http://127.0.0.1:18194', pathlib.Path(directory) / 'id')
            gateway.call = lambda path: {'code': 200, 'data': {'scope': 'default-local-docker-data-volume',
                'total_bytes': 20 * 1024**3, 'used_percent': 25, 'backup_staging_available_bytes': 100 * 1024**3}}
            data = gateway.handle('GET', '/v1/systeminfo', {}, '127.0.0.1')['data']
            available = data['ssd_total'] * 1024**2 * (100 - data['ssd_percent']) / 100
            self.assertEqual(available, 15 * 1024**3)
            self.assertIsNone(data['cpu'])


if __name__ == '__main__':
    unittest.main()
