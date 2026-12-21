"""Real loopback socket checks of the client's discovery/HTTP identity contract."""
import ipaddress
import json
import pathlib
import socket
import tempfile
import threading
import time
import unittest
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from kiloray_gateway import Gateway, make_discovery, make_gateway


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.adapter = Gateway('http://127.0.0.1:18193', pathlib.Path(self.tmp.name) / 'id')
        # Discovery is independent of Docker availability; HTTP still needs our backend.
        self.adapter.call = lambda *_: {'code': 200, 'data': {}}
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()
        self.tmp.cleanup()

    def start(self, s):
        self.servers.append(s)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        return s.server_address

    def test_discovery_and_http_report_same_persistent_identity(self):
        def offline(*_):
            raise OSError('Android backend is starting')
        self.adapter.call = offline
        udp = self.start(make_discovery(self.adapter, ('127.0.0.1', 0)))
        http = self.start(make_gateway(self.adapter, ('127.0.0.1', 0)))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.settimeout(.5)
            client.sendto(b'lgcloud', udp)
            reply, _ = client.recvfrom(512)
        self.assertEqual(reply.decode(), 'CBS:' + self.adapter.identity + ':KILORAY')
        with urllib.request.urlopen('http://%s:%d/v1/get_hardware_cfg' % http) as r:
            self.assertEqual(json.load(r)['data']['device_id'], self.adapter.identity)
        reloaded = Gateway('http://127.0.0.1:18193', self.adapter.identity_file)
        self.assertEqual(reloaded.identity, self.adapter.identity)

    def test_discovery_status_tracks_serving_socket_not_configuration(self):
        def status():
            return self.adapter.handle('GET', '/v1/discover', {}, '127.0.0.1')['data']
        server = make_discovery(self.adapter, ('127.0.0.1', 0))
        self.assertFalse(status()['enabled'])
        ip, port = self.start(server)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.settimeout(1)
            client.sendto(b'lgcloud', (ip, port))
            client.recvfrom(512)
        self.assertEqual(status()['listeners'], [{'ip': ip, 'port': port}])
        server.shutdown()
        self.assertFalse(status()['enabled'])

    def test_unrelated_packets_receive_no_discovery_reply(self):
        udp = self.start(make_discovery(self.adapter, ('127.0.0.1', 0)))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.settimeout(.1)
            client.sendto(b'not-lgcloud', udp)
            with self.assertRaises(socket.timeout):
                client.recvfrom(512)

    def test_discovery_restricted_to_configured_lan(self):
        udp = self.start(make_discovery(self.adapter, ('127.0.0.1', 0),
                                       ipaddress.ip_network('192.168.50.0/24')))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.settimeout(.1)
            client.sendto(b'lgcloud', udp)
            with self.assertRaises(socket.timeout):
                client.recvfrom(512)

    def test_wall_shares_one_capture_and_does_not_cache_failures(self):
        identity = 'KILO' + 'A' * 20
        requests = []
        def call(path, body):
            requests.append((path, body))
            time.sleep(.02)
            if len(requests) == 1:
                return {'code': 201}
            return {'code': 200, 'data': {'stdout': 'iVBORw0KGgo=', 'exit_code': 0}}
        self.adapter.call = call
        self.assertEqual(self.adapter.screenshot(identity), {'code': 201})
        with ThreadPoolExecutor(12) as pool:
            results = list(pool.map(self.adapter.screenshot, [identity] * 12))
        self.assertEqual(results, [(b'\x89PNG\r\n\x1a\n', 'image/png')] * 12)
        self.assertEqual(requests, [('/android_api/v1/shell/' + identity, {'cmd': 'screencap -p | base64'})] * 2)
        self.assertFalse(self.adapter.captures)

    def test_stream_ports_require_live_receipt_for_same_instance_generation(self):
        identity = 'KILO' + 'A' * 20
        self.adapter.stream_dir = pathlib.Path(self.tmp.name)
        row = {'db_id': identity, 'state': 'running', 'created': 'generation-one', 'adb_port': 31001}
        receipt = dict(db_id=identity, created=row['created'], listening=True,
                       updated_at=time.time() * 1000, video_port=18200, audio_port=18201,
                       touch_port=18202, video_packets=1)
        file = self.adapter.stream_dir / (identity + '.json')
        file.write_text(json.dumps(receipt))
        self.adapter.call = lambda *_: {'code': 200, 'data': {'count': 1, 'list': [dict(row)]}}
        path = '/container_api/v1/get_db'
        current = self.adapter.handle('POST', path, {}, '127.0.0.1')['data']['list'][0]
        self.assertEqual(current['tcp_port'], 18200)
        self.assertEqual(current['adb'], 31001)
        self.assertTrue(current['stream_ready'])
        self.assertFalse(current['adaptive_stream'])
        receipt.update(video_packets=0, android_boot_verified=True, on_demand=True, adaptive_stream=True)
        file.write_text(json.dumps(receipt))
        current = self.adapter.handle('POST', path, {}, '127.0.0.1')['data']['list'][0]
        self.assertTrue(current['relay_ready'])
        self.assertTrue(current['adaptive_stream'])
        self.assertFalse(current['stream_ready'])
        for change in [{'created': 'another-generation'}, {'updated_at': 0}, {'listening': False}]:
            with self.subTest(change=change):
                file.write_text(json.dumps(dict(receipt, **change)))
                current = self.adapter.handle('POST', path, {}, '127.0.0.1')['data']['list'][0]
                self.assertEqual(current['tcp_port'], 0)
                self.assertFalse(current['stream_ready'])
                self.assertFalse(current['relay_ready'])
                self.assertFalse(current['adaptive_stream'])


if __name__ == '__main__':
    unittest.main()
