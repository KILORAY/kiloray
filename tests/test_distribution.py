"""Offline protocol and failure tests, no network or ADB access."""
import hashlib
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from android_api import AndroidAPI, AndroidError
from legacy_api import LegacyAPI
import distribution

A, B = 'KILO' + 'A'*20, 'KILO' + 'B'*20
URL = 'https://fixture.invalid/app.apk?secret=redacted'
SHA = hashlib.sha256(b'abc').hexdigest()
GMS = 'com.google.android.gms'
STORE = 'com.android.vending'


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.android = AndroidAPI(None, tmp.name)
        self.android.target = lambda identity: {'db_id': identity, 'created': 'one'}
        self.android.push = Mock(side_effect=lambda identity, upload, dest: len(upload.file.read()))
        self.android.text = Mock(return_value=SHA + '  file')
        self.android.install = Mock(return_value={'installed': True})
        self.rows = [dict(db_id=i, state='running', created='one') for i in (A, B)]
        self.api = LegacyAPI(SimpleNamespace(android=self.android, identity_file=Path(tmp.name)/'id',
            call=lambda path, *args: {'code': 200, 'data': {'list': self.rows}}))
        self.api.detail = lambda identity: next(row.copy() for row in self.rows if row['db_id'] == identity)
        mock = patch('distribution.public_connection')
        self.conn = mock.start()
        self.addCleanup(mock.stop)
        self.conn.return_value.getresponse.side_effect = [self.response()]

    @staticmethod
    def response(status=200, **headers):
        data = io.BytesIO(b'abc')
        data.status = status
        data.getheader = headers.get
        return data

    def post(self, install=False, **params):
        action = 'install_apk' if install else 'upload_file'
        return self.api.handle('POST', '/android_api/v1/' + action + '_from_url_batch',
                               dict({'url': URL, 'db_ids': A + ',' + B}, **params), 'localhost')

    def test_one_download_and_two_verified_writes(self):
        result = self.post(sha256=SHA, filename='中文 test.txt')
        self.assertEqual(result['code'], 200)
        self.assertEqual(self.android.push.call_count, 2)
        self.assertEqual(self.conn.call_count, 1)
        self.assertNotIn('secret', str(result))
        self.assertTrue(self.android.push.call_args.args[1].file.closed)

    def test_unchanged_instance_only(self):
        def change(*args):
            self.rows[0]['created'] = 'new'
            return self.response()
        self.conn.return_value.getresponse.side_effect = change
        response = self.post(True)
        self.assertEqual(response['code'], 502)
        self.assertEqual(response['data']['results'][A]['code'], 409)
        self.assertEqual(response['data']['results'][B]['code'], 200)
        self.assertEqual(self.android.install.call_count, 1)

    def test_rejects_before_download(self):
        for payload in [dict(filename='../test'), dict(url='http://example.com/app.apk'),
                        dict(url='https://x:y@example.com/app.apk'), dict(db_ids=[A,A]), dict(sha256='hello')]:
            self.assertEqual(self.post(**payload)['code'], 400)
        self.rows[1]['state'] = 'stopped'
        self.assertEqual(self.post(True)['code'], 409)
        self.conn.assert_not_called()

    def test_integrity_and_size_checked_before_install(self):
        self.assertEqual(self.post(True, sha256='0'*64)['code'], 422)
        for length, code in [('4', 502), (str(distribution.LIMIT+1), 413)]:
            self.conn.return_value.getresponse.side_effect = [self.response(**{'Content-Length': length})]
            self.assertEqual(self.post(True)['code'], code)
        self.android.install.assert_not_called()

    def test_redirect_revalidated_and_partial_body_rejected(self):
        self.conn.return_value.getresponse.side_effect = [self.response(302, Location='file:///bad')]
        self.assertEqual(self.post()['code'], 400)
        self.assertEqual(self.conn.call_count, 1)
        self.conn.return_value.getresponse.side_effect = [self.response(206)]
        self.assertEqual(self.post()['code'], 502)
        self.android.push.assert_not_called()

    def test_absent_gms_and_invalid_request(self):
        self.android.shell = Mock(return_value={'exit_code': 0, 'stdout': 'package:android\n---\n'})
        response = self.android.handle('POST', '/android_api/v2/'+A+'/google/set_enabled', {'enabled': 'true'}, '')
        self.assertEqual(response['code'], 400)
        self.android.shell.assert_not_called()
        for method, action in [('POST', 'set_enabled'), ('GET', 'get_enabled')]:
            response = self.android.handle(method, '/android_api/v2/'+A+'/google/'+action, {'enabled': True}, '')
            self.assertEqual(response['code'], 501)
        self.assertEqual(self.api.handle('GET', '/container_api/v1/gms_start', {}, '')['code'], 501)
        self.android.text.assert_not_called()

    def policy(self):
        state = {A:{GMS: True, STORE: False}, B:{GMS: False, STORE: False}}
        def shell(identity, cmd, **kwargs):
            if 'pm list packages' not in cmd:
                return {'exit_code': 1}
            output = '---\n'.join(''.join('package:'+pkg+'\r\n' for pkg, on in state[identity].items()
                                           if on == active) for active in (True, False))
            return {'exit_code': 0, 'stdout': output}
        def write(identity, cmd):
            state[identity][cmd.split()[-1].strip("'")] = cmd.startswith('pm enable')
        self.android.shell = shell
        self.android.text = write
        return state

    def test_conditional_gms_and_verified_batch(self):
        state = self.policy()
        self.assertIn('google/get_enabled', self.android.v2(A, 'base/version_info', {}, {})['supported_list'])
        self.assertTrue(self.android.v2(A, 'google/get_enabled', {}, {})['mixed'])
        for action in ('start', 'stop'):
            result = self.api.handle('GET', '/container_api/v1/gms_'+action, {}, '')
            self.assertEqual(result['code'], 200, result)
            self.assertEqual(state[A], state[B])
            self.assertEqual(set(state[A].values()), {action == 'start'})

    def test_rollback_when_readback_disagrees(self):
        state = self.policy()
        write = self.android.text
        self.android.text = lambda i, cmd: None if STORE in cmd else write(i,cmd)
        with self.assertRaisesRegex(AndroidError, 'readback'):
            self.android.v2(B, 'google/set_enabled', {'enabled': True}, {})
        self.assertFalse(any(state[B].values()))


class AddressTests(unittest.TestCase):
    def test_no_local_resolution_including_mixed_records(self):
        for ip in ['127.0.0.1', '10.0.0.1', '169.254.169.254', '224.0.0.1']:
            with patch('socket.getaddrinfo', return_value=[(0,0,0,0,(a,443)) for a in ('1.1.1.1',ip)]), \
                 patch('socket.create_connection') as connect, self.assertRaises(AndroidError):
                distribution.public_connection('fixture.invalid', 5)
            connect.assert_not_called()


class ExportTests(unittest.TestCase):
    def setUp(self):
        import zipfile
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        api = AndroidAPI(None, self.folder.name)
        self.api = api
        self.route = LegacyAPI(SimpleNamespace(identity_file=Path(self.folder.name)/'id', call=None, android=api))
        self.route.detail = api.target = lambda identity: dict(db_id=identity, created='one')
        self.names = ['base.apk']
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as z:
            z.writestr('AndroidManifest.xml', b'fixture')
        self.apk = data.getvalue()
        def read(identity, command):
            if command.startswith('pm path'):
                return '\n'.join('package:/data/app/~~test==/com.example.demo-id==/'+name for name in self.names)
            return str(len(self.apk))
        def pull(identity, args, timeout):
            self.assertEqual(args[0], 'pull')
            Path(args[2]).write_bytes(self.apk)
            return {'exit_code': 0}
        api.text = read
        api.execute = pull

    def export(self):
        return self.route.handle('POST', '/android_api/v1/export_phone_apk',
                                 {'db_id': A, 'package_name': 'com.example.demo'}, 'localhost')

    def test_single_apk_is_the_original_file(self):
        stream, mime = self.export()
        with stream:
            self.assertEqual(mime, 'application/vnd.android.package-archive')
            self.assertEqual(stream.read(), self.apk)

    def test_split_roundtrip_reuses_installer(self):
        self.names.append('split_config.arm64_v8a.apk')
        stream, mime = self.export()
        writes = []
        def shell(identity, command, **kwargs):
            output = 'Success: created install session [1]' if 'install-create' in command else 'Success'
            return dict(exit_code=0, stdout=output, stderr='')
        self.api.shell = shell
        self.api.push = lambda i,u,d: writes.append(u.file.read())
        self.api.text = lambda i,cmd: 'aarch64\narm64-v8a'
        with stream:
            self.assertEqual(mime, 'application/zip')
            result = self.api.install(A, SimpleNamespace(filename='fixture.apks', file=stream))
        self.assertTrue(result['installed'])
        self.assertEqual(writes, [self.apk, self.apk])

    def test_rejects_escape_or_incomplete_set(self):
        self.names = ['../base.apk']
        self.assertEqual(self.export()['code'], 502)
        self.names = ['split.apk']
        self.assertEqual(self.export()['code'], 415)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        from kiloray_gateway import Gateway
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.gateway = Gateway('http://127.0.0.1:9', Path(tmp.name)/'id')
        self.row = dict(db_id=A, state='stopped', created='first', image='redroid', adb_port=31000)
        self.gateway.legacy.detail = lambda identity: self.row.copy()

    def test_stream_default_and_explicit_fps_survive_other_edits(self):
        scd = self.gateway.legacy.scd
        self.assertEqual(scd(A)['config']['max_fps'], '30')
        scd(A, {'max_fps': 15})
        scd(A, {'max_size': 800})
        self.assertEqual(scd(A)['config']['max_fps'], '15')

    def test_rebuild_preserves_settings_and_requires_original_generation(self):
        path = '/container_api/v1/recreate_container/' + A

        def change(endpoint, body):
            self.assertEqual(endpoint, '/container_api/v1/recreate')
            self.assertFalse(body['wipe_data'])
            self.assertFalse(body['start'])
            self.assertEqual(body['expected_stopped_generation'], 'first')
            self.row.update(created='second')
            return {'code': 200, 'data': self.row.copy()}
        self.gateway.legacy.call = Mock(side_effect=change)
        self.gateway.legacy.scd(A, {'max_fps': 25})
        self.gateway.proxy.save(A, dict(db_id=A, created='first', enabled=True))
        self.assertEqual(self.gateway.handle('POST', path, {}, 'localhost')['code'], 409)
        self.gateway.proxy.save(A, dict(db_id=A, created='first', enabled=False))
        self.assertEqual(self.gateway.handle('POST', path, {'wipe_data': True}, 'localhost')['code'], 400)
        response = self.gateway.handle('POST', path, {'created':'first'}, 'localhost')
        self.assertEqual(response['code'], 200, response)
        self.assertEqual(self.gateway.legacy.scd(A)['config']['max_fps'], '25')
        self.assertFalse(self.gateway.proxy.record(A, self.row)['enabled'])
        self.assertEqual(self.gateway.handle('POST', path, {'created':'first'}, 'localhost')['code'], 409)
        self.gateway.legacy.call.assert_called_once()

    def test_config_does_not_report_a_network_change(self):
        self.assertEqual(self.gateway.handle('POST', '/tunnel/enable',
            {'url': 'https://fixture.invalid'}, '127.0.0.1')['code'], 400)
        for path in ('/v1/share/open','/sys/network/config'):
            reply = self.gateway.handle('POST', path, {'url':'https://fixture.invalid'}, '127.0.0.1')
            self.assertTrue(reply['data']['configuration_only'])
            self.assertFalse(reply['data']['applied'])
            self.assertFalse(reply['data'].get('enabled'))
            self.assertFalse(reply['data'].get('isShare'))

    def test_binary_http_body_is_closed(self):
        import json
        import threading
        from urllib.request import Request, urlopen
        from kiloray_gateway import make_gateway
        server = make_gateway(self.gateway, ('127.0.0.1', 0))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        content = b'fixture-apk'*40000
        stream = io.BytesIO(content)
        request = Request('http://127.0.0.1:%d/android_api/v1/export_phone_apk' % server.server_address[1],
                          data=json.dumps({'db_id':A, 'app':'com.example.fixture'}).encode(),
                          headers={'Content-Type':'application/json'})
        with patch('legacy_api.export_apks', return_value=(stream, 'application/zip')), urlopen(request, timeout=3) as response:
            self.assertEqual(response.headers.get_content_type(), 'application/zip')
            self.assertEqual(response.read(), content)
        server.shutdown()
        self.assertTrue(stream.closed)
