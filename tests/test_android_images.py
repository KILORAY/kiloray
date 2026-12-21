"""Real package and HTTP handling. The image daemon and Android are test doubles."""
import hashlib
from importlib import import_module
import io
import json
from pathlib import Path
import tarfile
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.request

import android_images as images
import digitalis
from engine import Fault, ImageCatalog
from image_profiles import verified_translation_id
from server import make_server
from kiloray_gateway import Gateway, make_gateway

verify = import_module('verify-x86-translation')


class DockerFixture:
    def __init__(self):
        self.arch = 'amd64'
        self.local = {}
        self.calls = []
        self.cid = 'd' * 64
        self.prop = ('ro.zygote=zygote64\nro.vendor.build.version.sdk=36\nro.dalvik.vm.isa.arm64=x86_64\n'
                     'ro.vendor.product.cpu.abilist=x86_64,arm64-v8a\nro.dalvik.vm.native.bridge=libnb.so\n'
                     'ro.enable.native.bridge.exec=1\n')

    def info(self):
        return dict(OSType='linux', Architecture=self.arch)

    def transfer(self, args, output, **kwargs):
        assert args[0] == 'cp' and args[1].startswith(self.cid + ':/')
        data = self.prop.encode()
        with tarfile.open(fileobj=output, mode='w') as tar:
            member = tarfile.TarInfo('build.prop')
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))

    def run(self, cmd, timeout=25):
        self.calls.append(cmd)
        if cmd[:2] == ['image', 'inspect']:
            if cmd[2] not in self.local:
                raise Fault('Docker: No such image: ' + cmd[2], 502)
            return json.dumps([self.local[cmd[2]]])
        if cmd[0] == 'pull':
            assert cmd[1:4] == ['--quiet', '--platform', 'linux/' + self.arch]
            image = dict(Architecture=self.arch, Os='linux', Config={}, Id=digitalis.BASE_ID,
                         RootFS={'Layers': [digitalis.BASE_LAYER]}, RepoDigests=[cmd[-1]])
            self.local[cmd[-1]] = self.local[image['Id']] = image
        elif cmd[:2] == ['image', 'tag']:
            assert cmd[3] not in self.local
            self.local[cmd[3]] = self.local[cmd[2]]
        elif cmd[0] == 'create':
            assert '--network=none' in cmd and '--privileged' not in cmd
            return self.cid
        elif cmd[0] == 'rm':
            assert cmd[-1] == self.cid
        elif cmd[0] == 'build':
            ctx = Path(cmd[-1])
            assert '--network=none' in cmd and '--pull=false' in cmd
            assert (ctx / 'system/lib64/libnb.so').readlink() == Path(digitalis.BRIDGE)
            assert not (ctx / 'system/etc/init').exists()
            assert not (ctx / 'system/etc/binfmt_misc').exists()
            assert not list((ctx / 'system/bin').glob('berberis*'))
            assert (ctx / 'system/lib64/arm64/libc.so').stat().st_size > 0
            apex = (ctx / 'system/apex/com.android.runtime.apex').read_bytes()
            assert hashlib.sha256(apex).hexdigest() == digitalis.RUNTIME_SHA256
            prop = (ctx / 'vendor/build.prop').read_text()
            assert 'ro.enable.native.bridge.exec=0' in prop and digitalis.BRIDGE in prop
            derived = 'sha256:' + 'b' * 64
            self.local[derived] = dict(Architecture=self.arch, Os='linux', Id=derived,
                RootFS={'Layers': [digitalis.BASE_LAYER, 'new']},
                Config={'Labels': {'kiloray.x86-arm-bridge': 'digitalis'}})
            Path(cmd[cmd.index('--iidfile') + 1]).write_text(derived)
        else:
            raise AssertionError(cmd)
        return ''


class SelectionTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.client = DockerFixture()
        self.store = ImageCatalog(self.root, self.client)
        self.store._write_profiles({})
        self.request = dict(reference=digitalis.BASE_REFERENCE, android='16', arm_translation='digitalis')
        self.meminfo = self.root / 'mock-meminfo'
        self.meminfo.write_text('MemAvailable: 4000000 kB\n')
        patcher = patch.object(verify, 'MEMINFO', self.meminfo)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_both_architectures_all_locked_versions_without_network(self):
        for arch in ('arm64', 'amd64'):
            self.client.arch = arch
            offered = images.sources(self.client)
            self.assertEqual({int(o['android']) for o in offered}, set(range(8, 17)))
            self.assertEqual(sum(r.get('arm_translation') == 'digitalis' for r in offered), int(arch == 'amd64'))
            self.assertEqual(sum('_64only' in o['reference'] and not o.get('arm_translation') for o in offered), 5)
            for version in images.VERSIONS:
                key, bridge = images.preset(version, arch)
                self.assertIn(key, images.SOURCES)
                self.assertEqual(bridge, arch == 'amd64' and version == '16')
        self.assertFalse(self.client.calls)

    def test_compatible_store_formats_and_safety_against_mismatched_runtime(self):
        for image_id in (digitalis.BASE_ID, images.SOURCES[digitalis.BASE_REFERENCE]['amd64']):
            self.assertTrue(digitalis.compatible(dict(Id=image_id, RootFS={'Layers': [digitalis.BASE_LAYER]})))
        self.assertFalse(digitalis.compatible(dict(Id=image_id, RootFS={'Layers': ['changed']})))
        corrupt = self.root / 'corrupt'
        corrupt.write_bytes(b'damaged')
        with self.assertRaises(Fault):
            digitalis.unpack(self.root, corrupt)
        with patch.object(digitalis, 'RUNTIME', corrupt), self.assertRaises(Fault):
            images.pull(self.store, self.request)
        self.assertFalse(any(c[0] == 'build' for c in self.client.calls))

    def test_bad_requests_never_download_or_start_anything(self):
        for changes in (dict(android='15'), dict(reference='--help'), dict(name='../bad'),
                        dict(reference='http://untrusted/repo:tag'), dict(arm_translation='ndk'),
                        dict(reference='registry.example/repo:16'), dict(extra='unexpected')):
            with self.subTest(changes=changes), self.assertRaises(Fault):
                images.pull(self.store, dict(self.request, **changes))
        self.client.arch = 'arm64'
        with self.assertRaises(Fault):
            images.pull(self.store, self.request)
        self.assertFalse(self.client.calls)

    def test_real_pinned_overlay_one_build_retry_then_reuse_and_revoke(self):
        receipt = dict(bridge='digitalis', bridge_library=digitalis.BRIDGE, guest_abi='x86_64', apk_abi='arm64-v8a',
                       apk_sha256=verify.PROBE_SHA256, jni_result_verified=True, checked_at=123)
        with patch.object(verify, 'run_guest', side_effect=[RuntimeError('failed'), receipt, RuntimeError('fail again')]) as probe:
            with self.assertRaisesRegex(Fault, 'failed'):
                images.pull(self.store, self.request)
            self.assertFalse(any(verified_translation_id(row) for row in self.store.profiles().values()))
            result = images.pull(self.store, self.request)
            self.assertEqual(verified_translation_id(result), 'sha256:' + 'b' * 64)
            self.assertEqual(images.pull(self.store, self.request), result)
            self.assertEqual(probe.call_count, 2)
            self.assertEqual([c[0] for c in self.client.calls if c[0] in ('pull','build')], ['pull', 'build'])
            self.assertEqual(len(self.store.profiles()), 2)
            with self.assertRaisesRegex(Fault, 'fail again'):
                images.verify_request(self.store, dict(name=result['name'], reference=result['reference']))
            self.assertFalse(verified_translation_id(self.store.profiles()[result['name']]))

    def test_custom_image_version_checked_without_executing_the_image(self):
        self.client.prop = 'ro.build.version.release=14\nro.build.version.sdk=34\n'
        data = dict(reference='registry.example.org/systems/custom:v14', android='15', name='custom')
        with self.assertRaisesRegex(Fault, '版本'):
            images.pull(self.store, data)
        self.assertEqual(self.store.profiles(), {})
        rec = images.pull(self.store, dict(data, android='14'))
        self.assertFalse(rec['validated'])
        self.assertEqual(rec['android'], '14')
        self.assertFalse(any(c[0] in ('start', 'run') for c in self.client.calls))
        self.assertEqual(sum(c[0]=='rm' for c in self.client.calls), 2)

    def test_online_sources_and_pull_cross_both_http_layers(self):
        def serve(server):
            self.addCleanup(server.server_close)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            return 'http://127.0.0.1:' + str(server.server_port)
        control = serve(make_server(self.store, ('127.0.0.1', 0)))
        endpoint = serve(make_gateway(Gateway(control, self.root / 'id'), ('127.0.0.1', 0)))
        with urllib.request.urlopen(endpoint + '/v1/image_sources', timeout=4) as response:
            rows = json.load(response)['data']
        choice = next(o for o in rows if o['android'] == '14')
        body = json.dumps(dict(android='14', reference=choice['reference'], name='demo14')).encode()
        request = urllib.request.Request(endpoint + '/v1/pull_image', data=body, headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(request, timeout=4) as response:
            result = json.load(response)
        self.assertEqual(result['code'], 200)
        self.assertEqual(result['data']['name'], 'demo14')
        self.assertEqual(self.store.profiles()['demo14']['android'], '14')
        self.assertEqual(len(self.store.profiles()), 1)
