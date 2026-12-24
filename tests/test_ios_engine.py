"""Unit tests for the ARM64 Linux iOS VM controller (ios_engine.py)."""
import io
import json
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from engine import Fault
from ios_engine import IosPlatform, IOS_IMAGE_DEFAULT, IOS_FIRMWARE_VOLUME_DEFAULT
from server import make_server
from kiloray_gateway import Gateway, make_gateway


class FakeArm64Docker:
    def __init__(self, arch='aarch64', kernel='6.8.0-generic'):
        self.arch = arch
        self.kernel = kernel
        self.containers = {}
        self.volumes = {IOS_FIRMWARE_VOLUME_DEFAULT}
        self.commands = []
        self.inspections = 0
        self.log_output = '[idroid] ready\n'

    def info(self):
        return {'Architecture': self.arch, 'OSType': 'linux', 'NCPU': 4, 'KernelVersion': self.kernel}

    def run(self, args, timeout=25):
        self.commands.append(args)
        cmd = args[0]
        if cmd == 'ps':
            filters = dict(args[i + 1].split('=', 1) for i, flag in enumerate(args) if flag == '--filter')
            lines = []
            for name, c in self.containers.items():
                labels = c['Config']['Labels']
                if 'name' in filters and name != filters['name']:
                    continue
                owner = labels['kiloray.ios.owner']
                if filters['label'] != 'kiloray.ios.owner=' + owner:
                    continue
                ports = []
                if c['State']['Running']:
                    for i, flag in enumerate(c['Args']):
                        if flag == '--publish':
                            host, guest = c['Args'][i+1].rsplit(':', 1)
                            ports.append(f'{host}->{guest}/tcp')
                lines.append('|'.join((name, c['Id'], c['State']['Status'], owner,
                                       labels['kiloray.ios.id'], ', '.join(ports))))
            return '\n'.join(lines)
        if cmd == 'image' and args[1] == 'inspect':
            return '[{"Id":"sha256:de3573f2bf48932e6593d8a2e06ee2c944ee3c5b4c28be24eb2c1bb793473725"}]'
        if cmd == 'volume' and args[1] == 'inspect':
            if args[2] not in self.volumes:
                raise Fault('No such volume', 404)
            return '[{"Name":"' + args[2] + '"}]'
        if cmd == 'volume' and args[1] == 'rm':
            self.volumes.discard(args[-1])
            return args[-1]
        if cmd == 'create':
            name = args[args.index('--name') + 1]
            labels = {}
            for i, a in enumerate(args):
                if a == '--label':
                    k, v = args[i + 1].split('=', 1)
                    labels[k] = v
            self.containers[name] = {
                'Id': 'cid-' + name,
                'Config': {'Labels': labels},
                'State': {'Running': False, 'Status': 'created'},
                'Args': args,
            }
            return 'cid-' + name
        if cmd == 'start':
            for c in self.containers.values():
                if c['Id'] == args[1]:
                    c['State'] = {'Running': True, 'Status': 'running'}
            return args[1]
        if cmd == 'stop':
            cid = args[-1]
            for c in self.containers.values():
                if c['Id'] == cid:
                    c['State'] = {'Running': False, 'Status': 'exited'}
            return cid
        if cmd == 'rm':
            cid = args[-1]
            for k, c in list(self.containers.items()):
                if c['Id'] == cid:
                    del self.containers[k]
            return cid
        if cmd == 'logs':
            return self.log_output
        if cmd == 'exec':
            joined = ' '.join(args)
            if '.results/' in joined:
                return 'installed\ncom.example.demo\n'
            return ''
        if cmd == 'cp':
            return ''
        if cmd == 'run':
            # Simulate tar snapshot archive creation when -c contains /out/
            if '-c' in args:
                script = args[args.index('-c') + 1]
                for i, a in enumerate(args):
                    if a == '--mount' and 'target=/out' in args[i + 1]:
                        src_dir = args[i + 1].split('source=', 1)[1].split(',', 1)[0]
                        import pathlib, re as _re
                        m = _re.search(r'/out/(ISNP[A-F0-9]+\.tar\.gz)', script)
                        if m:
                            (pathlib.Path(src_dir) / m.group(1)).write_bytes(b'fake-tar-gz')
            return ''
        return ''

    def inspect(self, name):
        self.inspections += 1
        if name not in self.containers:
            raise Fault('No such container', 404)
        return self.containers[name]


class IosPlatformTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Never reach a real panel while exercising the Docker double.
        mock_panel = patch('ios_engine.urlopen', side_effect=OSError('no panel'))
        self.panel = mock_panel.start()
        self.addCleanup(mock_panel.stop)

    def fleet(self, count):
        docker = FakeArm64Docker()
        ios = IosPlatform(self.tmp.name, docker)
        self.addCleanup(ios.db.close)
        self.addCleanup(ios._probes.shutdown)
        rows = [ios.create({'name': 'ios-' + str(i)}) for i in range(count)]
        docker.commands.clear()
        docker.inspections = 0
        self.panel.reset_mock()
        return ios, docker, rows

    def test_bulk_inventory_and_panel_cost(self):
        ios, docker, rows = self.fleet(32)
        self.panel.side_effect = lambda *a, **kw: io.BytesIO(b'{"connected":true,"width":780,"height":1688}')
        result = ios.inventory()
        self.assertEqual(result['count'], 32)
        self.assertTrue(all(row['ready'] for row in result['list']))
        self.assertEqual(self.panel.call_count, 32)
        self.assertEqual([a[0] for a in docker.commands], ['ps'])
        self.assertEqual(docker.inspections, 0)

        docker.commands.clear()
        self.panel.reset_mock()
        self.assertEqual(ios.inventory(probe=False)['count'], 32)
        for row in rows:
            got = ios.inventory(row['id'], probe=False)
            self.assertEqual([vm['id'] for vm in got['list']], [row['id']])
            self.assertIn('name=kiloray-ios-' + row['id'], docker.commands[-1])
        self.assertEqual([a[0] for a in docker.commands], ['ps'] * 33)
        self.assertEqual(docker.inspections, 0)
        self.panel.assert_not_called()

    def test_missing_foreign_or_misbound_never_ready_or_routable(self):
        ios, docker, rows = self.fleet(4)
        guests = [docker.containers['kiloray-ios-' + row['id']] for row in rows]
        guests[0]['Config']['Labels']['kiloray.ios.owner'] = 'foreign'
        guests[1]['Config']['Labels']['kiloray.ios.id'] = rows[0]['id']
        args = guests[2]['Args']
        args[args.index('--publish') + 1] = '127.0.0.1:18999:8080'
        del docker.containers['kiloray-ios-' + rows[3]['id']]
        result = ios.inventory()
        self.assertEqual(result['count'], 4)
        self.assertTrue(all(row['state'] == 'missing' and not row['ready'] for row in result['list']))
        self.assertTrue(all(row['web_port'] is None and row['ws_port'] is None for row in result['list']))
        self.panel.assert_not_called()
        with patch.object(docker, 'run', side_effect=Fault('offline', 503)):
            with self.assertRaises(Fault):
                ios.inventory()

    def test_idle_panel_ready_and_recycled_port_not_ready(self):
        ios, _, rows = self.fleet(1)
        row = rows[0]
        metadata = dict(connected=False, ready=True, width=780, height=1688, id=row['id'])
        self.panel.side_effect = lambda *a, **kw: io.BytesIO(json.dumps(metadata).encode())
        self.assertTrue(ios.inventory()['list'][0]['ready'])
        metadata.update(id='IOS' + '1' * 20, connected=True)
        self.assertFalse(ios.inventory()['list'][0]['ready'])
        metadata.update(id=row['id'], ready=False)
        self.assertFalse(ios.inventory()['list'][0]['ready'])

    def test_gateway_panel_query_current_and_legacy(self):
        ios, _, rows = self.fleet(2)
        a, b = rows
        gateway = Gateway('http://127.0.0.1:1234', ios.root / 'gateway')
        # Earlier control servers ignore the query string and return all rows.
        gateway.call = Mock(return_value={'code': 200, 'data': {'list': [b, a]}})
        self.assertEqual(gateway.ios_panel_ports(a['id']), (18400, 19400))
        gateway.call.assert_called_once_with('/ios_api/v1/list?id=' + a['id'] + '&probe=0')
        for invalid in (dict(a, state='stopped'), dict(a, ws_port=b['ws_port']), b):
            gateway.call.return_value['data']['list'] = [invalid]
            self.assertEqual(gateway.ios_panel_ports(a['id']), (None, None))
        gateway.handle('GET', '/ios_api/v1/list?probe=0', {}, 'localhost')
        gateway.call.assert_called_with('/ios_api/v1/list?probe=0')

    def test_http_panel_refresh_no_cached_ports(self):
        ios, docker, rows = self.fleet(3)
        app = Mock(ios=ios)
        server = make_server(app, ('127.0.0.1', 0))
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        gateway = Gateway('http://127.0.0.1:' + str(server.server_port), ios.root / 'gateway')
        vm = rows[1]
        with patch.object(ios, '_probe_phase', side_effect=AssertionError('panel queries cannot probe')):
            self.assertEqual(gateway.ios_panel_ports(vm['id']), (18401, 19401))
            self.assertEqual([a[0] for a in docker.commands], ['ps'])
            self.assertIn('name=kiloray-ios-' + vm['id'], docker.commands[0])
            ios.action('delete', [vm['id']])
            new_vm = ios.create({'name': 'replacement', 'bool_start': False})
            self.assertEqual(new_vm['web_port'], 18401)
            self.assertEqual(gateway.ios_panel_ports(vm['id']), (None, None))
            self.assertEqual(gateway.ios_panel_ports(new_vm['id']), (None, None))

    def test_snapshot_fallback_revalidates_instance(self):
        from http.client import HTTPConnection
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        requests = []
        class Panel(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                requests.append(self.path)
                fallback = self.path == '/frame.jpg'
                self.send_response(200 if fallback else 503)
                self.send_header('Content-Type', 'image/jpeg')
                self.end_headers()
                if fallback:
                    self.wfile.write(b'fixture')

        def serve(server):
            self.addCleanup(server.server_close)
            threading.Thread(target=server.serve_forever, args=(.01,), daemon=True).start()
            self.addCleanup(server.shutdown)
            return server.server_port

        address = ('127.0.0.1', 0)
        web, ws = [serve(ThreadingHTTPServer(address, Panel)) for _ in range(2)]
        adapter = Mock()
        adapter.ios_panel_ports.side_effect = [(web, ws)] * 3 + [(None, None)]
        port = serve(make_gateway(adapter, address))
        identity = 'IOS' + 'A' * 20
        for status in [200, 409]:
            client = HTTPConnection(address[0], port, timeout=3)
            self.addCleanup(client.close)
            client.request('GET', '/ios_api/v1/panel/' + identity + '/snapshot.jpg?t=123')
            with client.getresponse() as response:
                self.assertEqual(response.status, status)
                if status == 200:
                    self.assertEqual(response.read(), b'fixture')
        self.assertEqual(requests, ['/snapshot.jpg?id=' + identity, '/frame.jpg', '/snapshot.jpg?id=' + identity])

    def test_rejects_x86_host(self):
        ios = IosPlatform(self.tmp.name, FakeArm64Docker(arch='x86_64'))
        self.addCleanup(ios.db.close)
        self.assertFalse(ios.capabilities()['supported'])
        with self.assertRaises(Fault) as err:
            ios.create({'name': 'ios-1'})
        self.assertEqual(err.exception.code, 409)

    def test_multi_instance_lifecycle_and_resource_limits(self):
        docker = FakeArm64Docker(arch='aarch64')
        ios = IosPlatform(self.tmp.name, docker)
        self.addCleanup(ios.db.close)
        self.assertTrue(ios.capabilities()['supported'])
        vm1 = ios.create({'name': 'ios-one', 'memory': 6144, 'cpus': 2.0})
        vm2 = ios.create({'name': 'ios-two', 'device': 'iPhone15,2', 'memory': 4096})
        self.assertNotEqual(vm1['id'], vm2['id'])
        self.assertNotEqual(vm1['web_port'], vm2['web_port'])
        self.assertEqual(vm1['state'], 'running')
        self.assertEqual(vm2['device'], 'iPhone15,2')
        self.assertEqual(ios.inventory()['count'], 2)
        create_args = docker.containers['kiloray-ios-' + vm1['id']]['Args']
        self.assertIn('--cpus', create_args)
        self.assertIn('--oom-score-adj', create_args)
        self.assertIn('seccomp=unconfined', create_args)
        self.assertIn(IOS_IMAGE_DEFAULT, create_args)
        self.assertEqual(ios.logs(vm1['id'])['lines'], ['[idroid] ready'])
        ios.action('stop', [vm1['id']])
        self.assertEqual(ios.inventory()['list'][-1]['state'], 'stopped')
        ios.action('delete', [vm1['id'], vm2['id']])
        self.assertEqual(ios.inventory()['count'], 0)

    def test_only_retry_confirmed_volume_deletions_after_restart(self):
        docker = FakeArm64Docker(arch='aarch64')
        ios = IosPlatform(self.tmp.name, docker)
        vm = ios.create({'name': 'test-reclaim', 'memory': 6144})
        volume = 'kiloray-ios-data-' + vm['id']
        unknown = 'kiloray-ios-data-IOS' + 'A' * 20
        docker.volumes.update((volume, unknown))
        run = docker.run

        def busy(args, timeout=25):
            if args[:2] == ['volume', 'rm']:
                raise Fault('busy', 409)
            return run(args, timeout)

        with patch.object(docker, 'run', side_effect=busy):
            result = ios.action('delete', [vm['id']])
            self.assertTrue(result['list'][0]['cleanup_pending'])
        ios.db.close()
        reopened = IosPlatform(self.tmp.name, docker)
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.reclaim_disk()['removed_volumes'], [volume])
        self.assertIn(unknown, docker.volumes)
        self.assertEqual(reopened.reclaim_disk()['removed_volumes'], [])

    def test_delete_then_recreate_reuses_port_and_mounts_shared_firmware(self):
        docker = FakeArm64Docker(arch='aarch64')
        ios = IosPlatform(self.tmp.name, docker)
        self.addCleanup(ios.db.close)
        vm_a = ios.create({'name': 'ios-a', 'memory': 6144})
        self.assertEqual(vm_a['web_port'], 18400)
        self.assertEqual(vm_a['firmware_volume'], IOS_FIRMWARE_VOLUME_DEFAULT)
        create_args = docker.containers['kiloray-ios-' + vm_a['id']]['Args']
        self.assertIn(f'type=volume,source={IOS_FIRMWARE_VOLUME_DEFAULT},target=/data/firmware', create_args)

        ios.action('delete', [vm_a['id']])
        self.assertEqual(ios.inventory()['count'], 0)
        # Re-creating immediately after delete must reuse port 18400 without UNIQUE constraint error.
        vm_b = ios.create({'name': 'ios-b', 'memory': 6144})
        self.assertEqual(vm_b['web_port'], 18400)
        self.assertNotEqual(vm_b['id'], vm_a['id'])
        self.assertEqual(ios.inventory()['count'], 1)

    def test_capabilities_checks_kernel_and_firmware(self):
        old_kernel = IosPlatform(self.tmp.name, FakeArm64Docker(arch='aarch64', kernel='5.4.0-generic'))
        self.addCleanup(old_kernel.db.close)
        cap_old = old_kernel.capabilities()
        self.assertFalse(cap_old['supported'])
        self.assertFalse(cap_old['checks']['kernel_ok'])

        good = IosPlatform(self.tmp.name, FakeArm64Docker(arch='aarch64', kernel='6.8.0-generic'))
        self.addCleanup(good.db.close)
        cap_good = good.capabilities()
        self.assertTrue(cap_good['supported'])
        self.assertTrue(cap_good['checks']['kernel_ok'])
        self.assertTrue(cap_good['checks']['firmware_ready'])

    def test_phase_distinguishes_firmware_and_booting(self):
        docker = FakeArm64Docker(arch='aarch64')
        docker.log_output = 'fwprep: downloading ipsw firmware...\n'
        ios = IosPlatform(self.tmp.name, docker)
        self.addCleanup(ios.db.close)
        vm = ios.create({'name': 'ios-fw', 'memory': 6144})
        self.assertEqual(vm['phase'], 'preparing_firmware')
        self.assertFalse(vm['ready'])
        docker.log_output = 'launchd started\n'
        inv = ios.inventory()['list'][0]
        self.assertEqual(inv['phase'], 'booting')
        self.assertFalse(inv['ready'])

    def test_offline_snapshot_restore_and_clone(self):
        docker = FakeArm64Docker(arch='aarch64')
        ios = IosPlatform(self.tmp.name, docker)
        self.addCleanup(ios.db.close)
        vm = ios.create({'name': 'ios-base', 'memory': 6144})
        # Running VM cannot be snapshotted or cloned
        with self.assertRaises(Fault) as err:
            ios.create_snapshot({'id': vm['id'], 'name': 'snap-1'})
        self.assertEqual(err.exception.code, 409)
        with self.assertRaises(Fault) as err2:
            ios.clone({'id': vm['id']})
        self.assertEqual(err2.exception.code, 409)

        ios.action('stop', [vm['id']])
        snap = ios.create_snapshot({'id': vm['id'], 'name': 'clean-state'})
        self.assertEqual(snap['source_id'], vm['id'])
        self.assertGreater(snap['size_bytes'], 0)
        self.assertEqual(ios.list_snapshots(vm['id'])['count'], 1)

        res = ios.restore_snapshot({'id': vm['id'], 'snapshot_id': snap['id']})
        self.assertTrue(res['restored'])

        cloned = ios.clone({'id': vm['id'], 'name': 'ios-copy', 'bool_start': False})
        self.assertNotEqual(cloned['id'], vm['id'])
        self.assertEqual(cloned['name'], 'ios-copy')
        self.assertEqual(cloned['state'], 'created')
        self.assertEqual(ios.inventory()['count'], 2)

        ios.delete_snapshot({'snapshot_id': snap['id']})
        self.assertEqual(ios.list_snapshots()['count'], 0)

    def test_probe_script_errors_and_clipboard_redaction(self):
        import importlib.util, pathlib
        spec = importlib.util.spec_from_file_location(
            'probe_ios_capabilities',
            pathlib.Path(__file__).resolve().parents[1] / 'tools/probe-ios-capabilities.py',
        )
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)

        cases = [
            ({'code': 1, 'stdout': '', 'stderr': 'Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?'}, 'docker_daemon_unavailable'),
            ({'code': 1, 'stdout': '', 'stderr': 'permission denied while trying to connect to the Docker daemon socket'}, 'docker_permission_denied'),
            ({'code': 127, 'stdout': '', 'stderr': 'No such file or directory', 'not_found': True}, 'docker_not_installed'),
            ({'code': 0, 'stdout': '', 'stderr': ''}, 'no_running_ios_container'),
        ]
        for fake_res, expected_code in cases:
            with patch.object(probe, 'run', return_value=fake_res):
                container, err = probe.find_container(None)
                self.assertIsNone(container)
                self.assertEqual(err[0], expected_code)

        with patch.object(probe, 'run', return_value={'code': 0, 'stdout': 'false', 'stderr': ''}):
            container, err = probe.find_container('kiloray-ios-IOS' + 'A' * 20)
            self.assertIsNone(container)
            self.assertEqual(err[0], 'container_not_running')

        secret = 'my-private-clipboard-secret-12345'
        summary = probe.summarize_body('/api/clipboard', 'application/json', ('{"text":"' + secret + '"}').encode())
        self.assertTrue(summary['redacted'])
        self.assertEqual(summary['json_keys'], ['text'])
        self.assertNotIn(secret, json.dumps(summary))
        self.assertNotIn('preview', summary)

        plain = probe.summarize_body('/api/clipboard', 'text/plain', secret.encode())
        self.assertTrue(plain['redacted'])
        self.assertNotIn(secret, json.dumps(plain))

    def test_install_ipa_live_stopped_and_zipslip(self):
        import pathlib, zipfile
        docker = FakeArm64Docker(arch='aarch64')
        ios = IosPlatform(self.tmp.name, docker)
        self.addCleanup(ios.db.close)
        vm = ios.create({'name': 'ios-ipa', 'memory': 6144})

        good_ipa = pathlib.Path(self.tmp.name) / 'Demo.ipa'
        with zipfile.ZipFile(good_ipa, 'w') as zf:
            zf.writestr('Payload/Demo.app/Info.plist', b'plist')
        res = ios.install_ipa({'id': vm['id'], 'ipa_path': str(good_ipa)})
        self.assertTrue(res['installed'])
        self.assertEqual(res['apps'], ['Demo.app'])
        self.assertIn('com.example.demo', res['receipt'])
        joined_cmds = '\n'.join(' '.join(c) for c in docker.commands)
        self.assertIn('/private/var/idroid/install-jobs/', joined_cmds)
        self.assertIn('.wake', joined_cmds)

        # Zip-Slip path must be rejected
        bad_ipa = pathlib.Path(self.tmp.name) / 'Evil.ipa'
        with zipfile.ZipFile(bad_ipa, 'w') as zf:
            zf.writestr('Payload/../../evil.txt', b'x')
        with self.assertRaises(Fault) as err:
            ios.install_ipa({'id': vm['id'], 'ipa_path': str(bad_ipa)})
        self.assertEqual(err.exception.code, 400)

        # Stopped container stages for next boot
        ios.action('stop', [vm['id']])
        staged = ios.install_ipa({'id': vm['id'], 'ipa_path': str(good_ipa)})
        self.assertTrue(staged['queued'])
        self.assertEqual(staged['receipt'], 'staged_for_boot')

    def test_reset_restores_baseline_snapshot(self):
        docker = FakeArm64Docker(arch='aarch64')
        ios = IosPlatform(self.tmp.name, docker)
        self.addCleanup(ios.db.close)
        vm = ios.create({'name': 'ios-reset', 'memory': 6144})
        ios.action('stop', [vm['id']])
        ios.create_snapshot({'id': vm['id'], 'name': 'preinstalled-base'})
        ios.action('run', [vm['id']])

        restored = ios.reset({'id': vm['id']})
        self.assertEqual(restored['id'], vm['id'])
        self.assertEqual(restored['state'], 'running')
