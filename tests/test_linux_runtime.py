"""Linux release layout and Android boot checks. No Docker or ADB connection."""
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import runtime_paths
from android_errors import AndroidError, MissingNetworkRuntime
from engine import Docker, Fault, Platform
from host_resources import HostSampler
from multipart_form import MultipartForm
from test_host_resources import COUNTERS
from kiloray_gateway import Gateway


class PortableRuntime(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.state = self.root / 'var/lib/kiloray'
        self.state.mkdir(parents=True)
        self.release = self.root / 'opt/kiloray/releases/release-id'
        self.release.mkdir(parents=True)
        (self.release / 'state').symlink_to(self.state)
        for name, value in [('runtime_paths.PROJECT', self.release),
                            ('runtime_paths.RESOURCES', self.release / 'resources'),
                            ('platform.system', 'Linux'), ('platform.machine', 'x86_64')]:
            change = patch(name, return_value=value) if isinstance(value, str) else patch(name, value)
            change.start()
            self.addCleanup(change.stop)
        with patch('shutil.which', return_value='/usr/bin/adb'), patch.dict(
                os.environ, {'ADB_SERVER_SOCKET': 'unused', 'ANDROID_ADB_SERVER_PORT': '5037'}):
            self.gateway = Gateway('http://127.0.0.1:18194', self.release / 'state/compat-host-id')
        self.android = self.gateway.android
        self.identity = 'KILO' + 'A' * 20

    def test_release_can_be_renamed_and_omits_legacy_desktop_assets(self):
        self.assertEqual(self.android.resources, self.release / 'resources')
        self.assertEqual(self.android.adb, Path('/usr/bin/adb'))
        self.assertNotIn('ANDROID_ADB_SERVER_PORT', self.android.env)
        self.assertNotIn('ADB_SERVER_SOCKET', self.android.env)
        self.assertEqual(Path(self.android.env['HOME']).resolve(), self.state / 'adb')
        self.assertEqual(self.gateway.stream_dir.resolve(), self.state / 'streams')
        self.assertEqual(self.gateway.proxy.binary, self.release / 'resources/proxy/mihomo')
        self.assertEqual(self.gateway.adi.builtin, self.release / 'resources/adi')
        self.assertEqual(self.gateway.adi.listing({})['list'], [])
        self.assertEqual(self.gateway.adi.resolve({'device_type': 'virtual'}, '16'), ({}, None))
        # A release without external ADI archives still has built-in profiles.
        _, profile = self.gateway.adi.resolve({}, '16')
        self.assertTrue(profile['auto_selected'])
        self.assertEqual(profile['aosp_version'], '16')

    def test_native_docker_profiles_only_seed_a_new_state(self):
        for system, machine, expected in [('Linux', 'x86_64', 'x86_64'), ('Linux', 'aarch64', 'arm64'),
                                          ('Darwin', 'x86_64', 'arm64')]:
            directory = self.root / (system + machine)
            with patch('platform.system', return_value=system), patch('platform.machine', return_value=machine):
                app = Platform(directory, Docker())
                self.addCleanup(app.db.close)
                self.assertEqual(app.profiles()['redroid16']['architecture'], expected)
                self.assertFalse(app.profiles()['redroid16']['validated'])
            app.profiles_file.write_text('{"existing": {}}')
            reopened = Platform(directory, Docker())
            self.addCleanup(reopened.db.close)
            self.assertEqual(reopened.profiles(), {'existing': {}})

    def test_x86_guest_can_finish_boot_without_arm_curl(self):
        row = {'db_id': self.identity, 'created': 'first', 'state': 'running'}
        self.android.target = lambda _: row
        self.android.text = lambda _, cmd: {'getprop sys.boot_completed': '1', 'uname -m': 'x86_64'}[cmd]
        self.android.push = lambda *_: self.fail('ARM executable sent to x86')
        queue = self.gateway.initialization
        queue.queue(row, queue.normalize({}))
        self.assertEqual(queue.apply(self.identity), 'ready')
        self.assertEqual(queue.status(self.identity, row)['network_tools'],
                         {'abi': 'x86_64', 'available': False, 'reason': 'not_packaged'})
        with self.assertRaises(MissingNetworkRuntime):
            self.android.ensure_network_tools(self.identity)
        self.assertFalse({'http/request', 'file/download', 'package/install_uri_sync'}
                         & self.android.available_operations())

    def test_x86_wrong_abi_cannot_be_treated_as_optional(self):
        directory = self.android.resources / 'net-x86_64'
        directory.mkdir(parents=True)
        (directory / 'manifest.json').write_text(json.dumps({'abi': 'arm64-v8a'}))
        self.android.text = lambda *_: 'x86_64'
        with self.assertRaisesRegex(AndroidError, 'ABI mismatch'):
            self.android.ensure_network_tools(self.identity)

    def test_linux_telemetry_reads_the_local_kernel(self):
        with patch('host_resources.subprocess.run') as run:
            run.return_value.stdout = COUNTERS
            data = HostSampler('/var/run/docker.sock').sample()
            self.assertEqual(data['metrics_source'], 'linux')
            self.assertEqual(data['mem_available'], 3072)
            self.assertEqual(run.call_args.args[0][:2], ['/bin/sh', '-c'])


class StreamHardwareTests(unittest.TestCase):
    def test_only_accessible_render_character_device_and_executable(self):
        with patch.object(runtime_paths, 'Path') as paths, patch('runtime_paths.os.access', return_value=True) as access:
            for invalid in ('/dev/dri/renderD127', '/dev/dri/renderD192', '/dev/dri/renderD128/..', 128):
                self.assertFalse(runtime_paths._capture_available(invalid))
            paths.assert_not_called()
            node, ffmpeg = Mock(), Mock()
            paths.side_effect = lambda name: {'/dev/dri/renderD129': node, '/usr/bin/ffmpeg': ffmpeg}[name]
            node.resolve.return_value = node
            ffmpeg.resolve.return_value = ffmpeg
            ffmpeg.is_file.return_value = True
            node.lstat.return_value.st_mode = stat.S_IFCHR
            self.assertTrue(runtime_paths._capture_available('/dev/dri/renderD129'))
            access.return_value = False
            self.assertFalse(runtime_paths._capture_available('/dev/dri/renderD129'))
            access.return_value = True
            node.lstat.return_value.st_mode = stat.S_IFREG
            self.assertFalse(runtime_paths._capture_available('/dev/dri/renderD129'))


class StreamMountTests(unittest.TestCase):
    """Use real directory FDs inside a temporary tree and simulate only root ownership and GPU access."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / 'etc/kiloray/vaapi.json'
        self.config.parent.mkdir(parents=True)
        self.ipc = self.root / 'var/lib/kiloray/stream-ipc'
        self.ipc.parent.mkdir(parents=True)
        self.identity = 'KILO' + 'A' * 20
        self.settings = {'device': '/dev/dri/renderD129', 'transport': 'auto'}
        self.config.write_text(json.dumps(self.settings))
        self.owners = {}
        self.fs = SimpleNamespace(**vars(os))
        self.fs.geteuid = lambda: 0

        def opened(name, flags, *, dir_fd):
            if dir_fd is None:
                self.assertIn(name, ('/etc', '/var'))
                name = self.root / name[1:]
            else:
                self.assertNotIn('/', name)
            return os.open(name, flags, dir_fd=dir_fd)

        def metadata(fd):
            info = os.fstat(fd)
            uid, gid = self.owners.get(info.st_ino, (0, 0))
            return SimpleNamespace(st_mode=info.st_mode, st_uid=uid, st_gid=gid, st_size=info.st_size)

        self.fs.open = opened
        self.fs.fstat = metadata
        self.fs.fchown = lambda fd, uid, gid: self.owners.update({os.fstat(fd).st_ino: (uid, gid)})
        for change in (patch.object(runtime_paths, 'os', self.fs),
                       patch.object(runtime_paths, 'platform', SimpleNamespace(system=lambda: 'Linux')),
                       patch.object(runtime_paths, '_capture_available', lambda device: device == '/dev/dri/renderD129')):
            change.start()
            self.addCleanup(change.stop)

    def test_private_per_guest_readonly_mount_under_restrictive_umask(self):
        for mode, identity in [('auto', self.identity), ('local', 'KILO' + 'B' * 20)]:
            self.config.write_text(json.dumps(dict(self.settings, transport=mode)))
            expected = ['--mount', f'type=bind,source=/var/lib/kiloray/stream-ipc/{identity},target=/dev/kiloray-stream,readonly']
            self.assertEqual(runtime_paths.android_stream_mount(identity), expected)
            self.assertEqual(runtime_paths.android_stream_mount(identity), expected)
            guest = self.ipc / identity
            for path, permissions, group in ((self.ipc, 0o700, 0), (guest, 0o710, 2000)):
                info = path.stat()
                self.assertEqual(self.owners[info.st_ino], (0, group))
                self.assertEqual(stat.S_IMODE(info.st_mode), permissions)
        self.assertEqual(len(list(self.ipc.iterdir())), 2)

    def test_platform_identity_configuration_and_permissions_are_opt_in(self):
        for identity in ('../other', self.identity + '/x', 'KILO', None):
            self.assertEqual(runtime_paths.android_stream_mount(identity), [])
        with patch.object(runtime_paths.platform, 'system', return_value='Darwin'):
            self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])
        with patch.object(self.fs, 'geteuid', return_value=501):
            self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])
        for raw in ['{', '[]', '{}', json.dumps(dict(self.settings, invalid=float('nan'))),
                    json.dumps(dict(self.settings, transport='adb')),
                    json.dumps(dict(self.settings, device='/wrong')), ' ' * 1024 + json.dumps(self.settings)]:
            self.config.write_text(raw)
            self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])
        self.config.write_text(json.dumps(self.settings))
        self.config.chmod(0o666)
        self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])
        self.config.chmod(0o600)
        self.owners[self.config.stat().st_ino] = (1000, 0)
        self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])
        self.owners.clear()
        saved = self.config.rename(self.root / 'saved')
        self.config.symlink_to(saved)
        self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])
        self.config.unlink()
        self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])
        self.assertFalse(self.ipc.exists())

    def test_no_permission_repairs_or_link_traversal(self):
        guest = self.ipc / self.identity
        target = self.root / 'other'
        target.mkdir(mode=0o700)
        self.ipc.symlink_to(target)
        self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])
        self.assertFalse(list(target.iterdir()))
        self.ipc.unlink()
        self.ipc.mkdir(mode=0o700)
        with patch.object(self.fs, 'listxattr', create=True, return_value=['system.posix_acl_access']):
            self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])
            self.assertFalse(guest.exists())
        guest.symlink_to(target)
        self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])
        guest.unlink()
        self.assertTrue(runtime_paths.android_stream_mount(self.identity))
        guest.chmod(0o755)
        self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])
        self.assertEqual(stat.S_IMODE(guest.stat().st_mode), 0o755)
        guest.chmod(0o710)
        (guest / 'other').symlink_to(target)
        self.assertEqual(runtime_paths.android_stream_mount(self.identity), [])

    def test_mount_failures_fall_back_but_unknown_docker_receipts_never_retry(self):
        app = Platform.__new__(Platform)
        app.privileged, app.docker = True, Mock(spec=Docker)
        args = ['create', '--name', 'kiloray-' + self.identity, 'image']
        with patch.object(self.fs, 'mkdir', side_effect=PermissionError):
            app._create_android(self.identity, args)
            app.docker.run.assert_called_once_with(args, 60)
        app.docker.run.reset_mock()
        rejected = 'Docker: invalid mount config for type "bind": missing /var/lib/kiloray/stream-ipc/' + self.identity
        app.docker.run.side_effect = [Fault(rejected, 502), 'new-container']
        self.assertEqual(app._create_android(self.identity, args), 'new-container')
        first, retry = app.docker.run.call_args_list
        self.assertEqual(first.args[0], ['create', *runtime_paths.android_stream_mount(self.identity), *args[1:]])
        self.assertEqual(retry.args[0], args)
        for err in (Fault(rejected, 504), Fault('unrelated Docker failure', 502)):
            app.docker.run.reset_mock()
            app.docker.run.side_effect = err
            with self.assertRaises(Fault):
                app._create_android(self.identity, args)
            app.docker.run.assert_called_once()


class MultipartTests(unittest.TestCase):
    content_type = 'multipart/form-data; boundary="Kilo"'

    def parse(self, body, **kwargs):
        fields = MultipartForm(io.BytesIO(body), self.content_type, len(body), **kwargs)
        self.addCleanup(fields.close)
        return fields

    @staticmethod
    def part(data, key='file', name='image.tar'):
        filename = '' if name is None else '; filename="' + name + '"'
        header = '--Kilo\r\nContent-Disposition: form-data; name="' + key + '"' + filename + '\r\n\r\n'
        return header.encode() + data + b'\r\n'

    def test_binary_and_multiple_files_survive_boundary_splits(self):
        payload = bytes(range(256)) * 1032 + b'\r\n--KiloXYZ\r\n--Kilo--y'
        data = self.part(payload) + self.part(b'two', name='中文.apk') + self.part('名称'.encode(), 'name', None)
        body = data + b'--Kilo--\r\n'
        class Fragmented(io.BytesIO):
            def read(self, size):
                return super().read(min(19, size))
        fields = MultipartForm(Fragmented(body), self.content_type, len(body))
        self.addCleanup(fields.close)
        self.assertEqual(fields['file'][0].file.read(), payload)
        self.assertEqual(fields['file'][1].file.read(), b'two')
        self.assertEqual(fields['file'][1].filename, '中文.apk')
        self.assertEqual(fields.getfirst('name'), '名称')
        fields.close()
        self.assertTrue(fields['file'][0].file.closed)

    def test_content_length_is_a_hard_read_boundary(self):
        body = self.part(b'archive') + b'--Kilo--'
        source = io.BytesIO(body + b'trailing bytes')
        fields = MultipartForm(source, self.content_type, len(body))
        self.addCleanup(fields.close)
        self.assertEqual(source.read(), b'trailing bytes')
        self.assertEqual(fields['file'].file.read(), b'archive')

    def test_rejects_truncation_unbounded_text_and_invalid_parts(self):
        base = self.part(b'first')
        for body in (base[:-3], base + b'--Kilo--\r\ntrailing',
                     self.part(b'bogus', name=None) + b'--Kilo--',
                     self.part(b'a' * (1024**2 + 1), 'name', None) + b'--Kilo--',
                     base + base + b'--Kilo--'):
            with self.assertRaises(ValueError):
                self.parse(body, max_fields=1)


if __name__ == '__main__':
    unittest.main()
