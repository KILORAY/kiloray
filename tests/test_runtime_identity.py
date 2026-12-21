import json
import pathlib
import tempfile
import threading
import unittest
import urllib.request

from project_layout import source_path
from runtime_identity import COMPONENT_FILES, capture_runtime
from server import CONTROL_RUNTIME, make_server
from kiloray_gateway import GATEWAY_RUNTIME, Gateway


class RuntimeIdentityTests(unittest.TestCase):
    def test_release_entry_points_resolve_in_both_layouts(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        paths = {
            'automation-runner.cjs': 'server',
            'project-root.cjs': 'server',
            'public-gateway.cjs': 'server',
            'dashboard.html': 'server',
            'build-x86-arm-image.py': 'tools',
            'x86-arm-translation.Dockerfile': 'deploy/images',
            'resources/redroid-images.json': '',
        }
        with tempfile.TemporaryDirectory() as directory:
            flat = pathlib.Path(directory)
            for name, folder in paths.items():
                with self.subTest(name=name):
                    expected = root / folder / name
                    self.assertTrue(expected.is_file())
                    self.assertEqual(source_path(name, root), expected)
                    self.assertEqual(source_path(name, flat), flat / name)

    def test_source_tree_matches_flat_linux_release(self):
        source = pathlib.Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            release = pathlib.Path(directory)
            for component, names in COMPONENT_FILES.items():
                for name in names:
                    src = source_path(name, source)
                    dest = release / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(src.read_bytes())
                checkout = capture_runtime(component, source)
                installed = capture_runtime(component, release)
                self.assertEqual(set(checkout['source_files']), set(names))
                self.assertEqual(checkout['source_files'], installed['source_files'])
                self.assertEqual(checkout['source_sha256'], installed['source_sha256'])

    def test_captured_source_does_not_change_when_disk_sources_are_updated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            for name in COMPONENT_FILES['control']:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text('original')
            loaded = capture_runtime('control', root)
            (root / 'engine.py').write_text('new delete implementation')
            current = capture_runtime('control', root)
            self.assertNotEqual(loaded['source_sha256'], current['source_sha256'])
            self.assertNotEqual(loaded['source_files']['engine.py'], current['source_files']['engine.py'])
            self.assertEqual(set(loaded['source_files']), set(COMPONENT_FILES['control']))
            self.assertNotIn(directory, json.dumps(loaded))

    def test_http_runtime_identity_does_not_require_a_working_docker_engine(self):
        class UnavailablePlatform:
            def diagnostics(self):
                raise AssertionError('Version identification must not probe Docker')
        server = make_server(UnavailablePlatform(), ('127.0.0.1', 0))
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            with urllib.request.urlopen('http://127.0.0.1:%d/api/runtime' % server.server_address[1]) as response:
                receipt = json.load(response)
            self.assertEqual(receipt['code'], 200)
            self.assertEqual(receipt['data']['source_sha256'], CONTROL_RUNTIME['source_sha256'])
            self.assertTrue(receipt['data']['lifecycle']['owned_running_delete'])
            self.assertTrue(receipt['data']['lifecycle']['data_volume_retained'])
            self.assertFalse(receipt['data']['complete_replica'])
        finally:
            server.shutdown()
            server.server_close()
            worker.join()

    def test_gateway_identifies_both_loaded_services_without_claiming_old_backend_was_upgraded(self):
        with tempfile.TemporaryDirectory() as directory:
            gateway = Gateway('http://127.0.0.1:18194', pathlib.Path(directory) / 'id')
            gateway.call = lambda path: {'code': 501, 'data': {}}
            old = gateway.handle('GET', '/replica/version', {}, '127.0.0.1')
            self.assertEqual(old['data']['runtime']['source_sha256'], GATEWAY_RUNTIME['source_sha256'])
            self.assertIsNone(old['data']['upstream_runtime'])
            gateway.call = lambda path: {'code': 200, 'data': CONTROL_RUNTIME}
            upgraded = gateway.handle('GET', '/replica/version', {}, '127.0.0.1')
            self.assertEqual(upgraded['data']['upstream_runtime'], CONTROL_RUNTIME)
            self.assertFalse(upgraded['data']['complete_replica'])


if __name__ == '__main__':
    unittest.main()
