"""Offline GMS checks. All APKs, archives and Docker operations are synthetic."""
import io
import json
from pathlib import Path
import struct
import tarfile
import tempfile
import threading
import unittest
import urllib.request
import zipfile

from engine import Fault, Platform
from gms_image import PACKAGES, check_catalog_image
from test_image_builder import BuildDouble


def apk(package, utf8=True, split=False, decoy=False):
    strings = ['manifest', 'package', package, 'split', 'com.example.other']
    pool = bytearray()
    offsets = []
    for s in strings:
        offsets.append(len(pool))
        if utf8:
            pool += bytes((len(s), len(s))) + s.encode() + b'\0'
        else:
            pool += struct.pack('<H', len(s)) + s.encode('utf-16le') + b'\0\0'
    pool += b'\0' * (-len(pool) % 4)
    header = 28 + 4 * len(offsets)
    xml = struct.pack('<HH6I', 1, 28, header + len(pool), len(strings), 0, 256 if utf8 else 0, header, 0)
    xml += struct.pack('<5I', *offsets) + pool
    attr = lambda key, value: struct.pack('<IIIHBBI', 0xffffffff, key, value, 8, 0, 3, value)
    attrs = attr(1, 4 if decoy else 2) + (attr(3, 2) if split else b'')
    xml += struct.pack('<HHIIIII6H', 0x102, 16, 36 + len(attrs), 1, 0xffffffff, 0xffffffff, 0,
                       20, 20, len(attrs) // 20, 0, 0, 0) + attrs
    xml += struct.pack('<HHIIIII', 0x103, 16, 24, 1, 0xffffffff, 0xffffffff, 0)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as out:
        out.writestr('AndroidManifest.xml', struct.pack('<II', 0x80003, len(xml) + 8) + xml)
    return archive.getvalue()


class Images(BuildDouble):
    cid = 'f' * 64

    def __init__(self):
        super().__init__()
        self.filesystems = {
            '/product/priv-app': {'priv-app/PrebuiltGmsCore/base.apk': apk(PACKAGES[0])},
            '/system/priv-app': {'priv-app/GSF/base.apk': apk(PACKAGES[1], False),
                                 'priv-app/Phonesky/base.apk': apk(PACKAGES[2])}}

    def run(self, args, timeout=25):
        if args[0] in ('create', 'rm'):
            self.calls.append(args)
            return self.cid
        return super().run(args, timeout)

    def transfer(self, args, output, **kwargs):
        self.calls.append(args)
        assert args[0] == 'cp' and args[1].startswith(self.cid + ':/') and args[2] == '-'
        assert kwargs.get('missing_path') is True
        key = args[1].split(':', 1)[1]
        if key not in self.filesystems:
            raise Fault('No directory', 404)
        if isinstance(self.filesystems[key], Exception):
            raise self.filesystems[key]
        with tarfile.open(fileobj=output, mode='w') as tar:
            folder = tarfile.TarInfo('priv-app/')
            folder.type = tarfile.DIRTYPE
            tar.addfile(folder)
            for path, payload in self.filesystems[key].items():
                entry = tarfile.TarInfo(path)
                entry.size = len(payload)
                tar.addfile(entry, io.BytesIO(payload))


class OptionalGmsImage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.docker = Images()
        self.app = Platform(temp.name, self.docker)
        self.addCleanup(self.app.db.close)
        self.base = dict(reference=self.docker.base, architecture='arm64', android='16', imported=True)
        self.app._write_profiles({'base': self.base})
        self.kit = Path(temp.name) / 'image-builds' / 'recipe-abcdef12'
        self.kit.mkdir(parents=True)
        self.tag = 'kiloray/studio-gms:v1'
        self.selection = dict(name='base', reference=self.docker.base)

    def build(self, **opts):
        manifest = dict(version=1, base=self.docker.base, tag=self.tag, android=16, architecture='arm64', assets=[], **opts)
        (self.kit / 'kiloray.json').write_text(json.dumps(manifest))
        return self.app.build_image_recipe(str(self.kit))

    def test_default_build_does_not_scan_or_trust_labels(self):
        self.docker.initial['Config']['Labels'] = {'gms': 'yes'}
        result = self.build()
        self.assertNotIn('gms_system_apks', result)
        self.assertFalse(any(a[0] in ('create', 'cp', 'rm') for a in self.docker.calls))

    def test_only_explicit_imported_images_and_boolean_setting(self):
        for value in ('true', 1, None, []):
            with self.assertRaises(Fault):
                self.build(require_gms=value)
        self.base.pop('imported')
        self.app._write_profiles({'base': self.base})
        with self.assertRaisesRegex(Fault, '导入'):
            self.build(require_gms=True)
        self.assertEqual(self.docker.calls, [])

    def test_read_only_checks_across_partitions_before_new_tag(self):
        result = self.build(require_gms=True)
        proof = result['gms_system_apks']
        self.assertEqual(proof['image_id'], result['image_id'])
        self.assertEqual(set(proof['packages']), set(PACKAGES))
        self.assertEqual(proof['packages'][PACKAGES[0]], '/product/priv-app/PrebuiltGmsCore/base.apk')
        self.assertFalse(result['validated'])
        self.assertEqual(self.app.profiles()['base'], self.base)
        self.assertEqual(self.app.profiles()[result['name']]['gms_system_apks'], proof)
        self.assertEqual(result['gms_check'], dict(proof, complete=True, missing=[]))
        calls = self.docker.calls
        create = next(c for c in calls if c[0] == 'create')
        self.assertEqual(create[-1], result['image_id'])
        for flag in ('--network=none', '--pull=never', '--read-only'):
            self.assertIn(flag, create)
        self.assertLess(calls.index(['rm', '--volumes', self.docker.cid]),
                        calls.index(['image', 'tag', result['image_id'], self.tag]))
        self.assertFalse(any('/data' in str(a) or a[0] in ('run', 'start') for a in calls))

    def test_wrong_package_splits_invalid_apks_and_other_paths_do_not_count(self):
        for payload in (apk(PACKAGES[0], decoy=True), apk(PACKAGES[0], split=True), b'bad APK'):
            self.docker.filesystems['/product/priv-app'] = {
                'priv-app/PrebuiltGmsCore/base.apk': payload,
                'app/Other/base.apk': apk(PACKAGES[0]),
                'priv-app/subdir/deeper/base.apk': apk(PACKAGES[0])}
            with self.assertRaisesRegex(Fault, 'com.google.android.gms'):
                self.build(require_gms=True)
            self.assertEqual(self.docker.calls[-1], ['rm', '--volumes', self.docker.cid])
            self.assertNotIn(self.tag, self.docker.images)
            self.assertEqual(self.app.profiles(), {'base': self.base})

    def test_no_readable_archive_and_transfer_failure_fail_closed(self):
        self.docker.filesystems = {}
        with self.assertRaisesRegex(Fault, 'priv-app'):
            self.build(require_gms=True)

        def fail(*args, **kwargs):
            raise Fault('No space', 507)
        self.docker.transfer = fail
        with self.assertRaisesRegex(Fault, 'No space'):
            self.build(require_gms=True)
        self.assertEqual(self.docker.calls[-1], ['rm', '--volumes', self.docker.cid])
        self.assertNotIn(self.tag, self.docker.images)

    def test_direct_checks_do_not_build_or_require_imported_profile(self):
        self.base.pop('imported')
        self.app._write_profiles({'base': self.base})
        result = check_catalog_image(self.app, self.selection)
        entry = self.app.profiles()['base']
        self.assertTrue(result['complete'])
        self.assertEqual(result['missing'], [])
        self.assertEqual(set(result['packages']), set(PACKAGES))
        self.assertEqual(entry['image_id'], self.docker.initial['Id'])
        self.assertEqual(entry['gms_check'], result)
        self.assertEqual(entry['gms_system_apks'], dict(image_id=entry['image_id'], packages=result['packages']))
        self.assertNotIn('validated', entry)
        self.assertFalse(any(c[0] in ('build', 'load', 'run', 'pull', 'start') for c in self.docker.calls))
        create = next(c for c in self.docker.calls if c[0] == 'create')
        self.assertEqual(create[-1], self.docker.initial['Id'])

    def test_partial_and_empty_scans_clear_legacy_proof(self):
        image_id = self.docker.initial['Id']
        self.base['gms_system_apks'] = dict(image_id=image_id, packages={pkg: 'older' for pkg in PACKAGES})
        self.app._write_profiles({'base': self.base})
        del self.docker.filesystems['/product/priv-app']
        result = check_catalog_image(self.app, self.selection)
        self.assertEqual(result['missing'], [PACKAGES[0]])
        self.assertEqual(set(result['packages']), set(PACKAGES[1:]))
        self.assertFalse(result['complete'])
        self.assertNotIn('gms_system_apks', self.app.profiles()['base'])
        self.docker.filesystems['/system/priv-app'].clear()
        result = check_catalog_image(self.app, self.selection)
        self.assertEqual(result, dict(image_id=image_id, packages={}, complete=False, missing=list(PACKAGES)))
        self.assertEqual(self.app.profiles()['base']['gms_check'], result)

    def test_unreadable_or_corrupt_directory_does_not_report_missing_components(self):
        for failure in (Fault('transport', 502), Fault('disk', 507),
                        {'priv-app/App/base.apk': b'corrupted'}, None):
            self.docker.filesystems = {} if failure is None else {
                '/product/priv-app': {'priv-app/App/one.apk': apk(PACKAGES[0])},
                '/system/priv-app': failure}
            with self.subTest(failure=failure), self.assertRaises(Fault):
                check_catalog_image(self.app, self.selection)
            self.assertEqual(self.app.profiles(), {'base': self.base})
            self.assertEqual(self.docker.calls[-1], ['rm', '--volumes', self.docker.cid])

    def test_invalid_selection_disabled_and_locked_profile_do_not_reach_docker(self):
        for values in ({'name': 'unknown'}, {'name': '../test'}, {'reference': 'other/image:16'},
                       {'reference': '--flag'}, {'path': '/data'}, {'reference': '/tmp/image.tar'}, {'name': None}):
            with self.subTest(values=values), self.assertRaises(Fault):
                check_catalog_image(self.app, dict(self.selection, **values))
        for changes in ({'disabled': True}, {'native_runtime': True, 'validated': False}):
            self.app._write_profiles({'base': dict(self.base, **changes)})
            with self.assertRaises(Fault):
                check_catalog_image(self.app, self.selection)
        self.app._write_profiles({'base': self.base})
        with self.app.image_operation(), self.assertRaisesRegex(Fault, 'progress'):
            check_catalog_image(self.app, self.selection)
        self.assertFalse(self.docker.calls)

    def test_rejects_retag_or_profile_replacement_before_publishing(self):
        other = 'sha256:' + 'a' * 64
        for changes in ({'image_id': other}, {'gms_system_apks': {'image_id': other}}):
            self.app._write_profiles({'base': dict(self.base, **changes)})
            with self.assertRaisesRegex(Fault, '不一致'):
                check_catalog_image(self.app, self.selection)
        self.assertFalse(any(c[0] == 'create' for c in self.docker.calls))
        self.app._write_profiles({'base': self.base})
        original = self.docker.transfer

        def retag(*args, **kwargs):
            original(*args, **kwargs)
            self.docker.initial['Id'] = other
        self.docker.transfer = retag
        with self.assertRaisesRegex(Fault, '已更换'):
            check_catalog_image(self.app, self.selection)
        self.assertEqual(self.app.profiles(), {'base': self.base})

        def replace(*args, **kwargs):
            original(*args, **kwargs)
            self.app._write_profiles({'base': dict(self.base, disabled=True)})
        self.docker.transfer = replace
        with self.assertRaisesRegex(Fault, '配置已变更'):
            check_catalog_image(self.app, self.selection)
        self.assertEqual(self.app.profiles(), {'base': dict(self.base, disabled=True)})

    def test_gateway_control_round_trip_keeps_partial_status_and_strict_json(self):
        from server import make_server
        from kiloray_gateway import Gateway, make_gateway

        def start(server):
            self.addCleanup(server.server_close)
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
            thread.start()
            self.addCleanup(server.shutdown)
            return 'http://127.0.0.1:' + str(server.server_port)
        upstream = start(make_server(self.app, ('127.0.0.1', 0)))
        gateway = Gateway(upstream, self.app.root / 'id')
        public = start(make_gateway(gateway, ('127.0.0.1', 0)))

        def request(selection, suffix='', content_type='application/json'):
            request = urllib.request.Request(public + '/v1/check_gms_image' + suffix,
                data=json.dumps(selection).encode() if selection is not None else None,
                headers={'Content-Type': content_type})
            with urllib.request.urlopen(request, timeout=3) as response:
                return json.load(response)
        self.assertEqual(request(None)['code'], 405)
        self.assertEqual(request(dict(self.selection, path='/tmp'))['code'], 400)
        self.assertEqual(request(self.selection, '?id=123')['code'], 400)
        self.assertEqual(request(self.selection, content_type='text/plain')['code'], 400)
        self.assertEqual(request(dict(self.selection, name='other'))['code'], 404)
        self.assertFalse(self.docker.calls)
        self.docker.filesystems['/system/priv-app'] = {}
        receipt = request(self.selection)
        self.assertEqual(receipt['code'], 200)
        self.assertEqual(receipt['data']['missing'], list(PACKAGES[1:]))
        with urllib.request.urlopen(public + '/v1/get_img_list', timeout=3) as response:
            listing = json.load(response)
        self.assertEqual(listing['data'][0]['gms_check'], receipt['data'])


class PinnedImages(unittest.TestCase):
    def setUp(self):
        from test_platform import EngineDouble
        self.pinned = 'sha256:' + 'd' * 64
        self.other = 'sha256:' + 'b' * 64
        self.local_id = self.pinned
        self.docker = EngineDouble()
        run_original = self.docker.run
        self.before_inspect = lambda: None

        def run(args, timeout=25):
            if args[:2] == ['image', 'inspect']:
                self.docker.calls.append(args)
                self.before_inspect()
                return json.dumps([dict(Id=self.local_id, Architecture='arm64', Os='linux')])
            return run_original(args, timeout)
        self.docker.run = run

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = Platform(temp.name, self.docker, privileged=True)
        self.addCleanup(self.app.db.close)
        self.paths = {p: '/system/priv-app/' + p + '/base.apk' for p in PACKAGES}
        self.proof = dict(image_id=self.pinned, packages=self.paths)
        self.profile = dict(reference='local/android:16', architecture='arm64', android='16', imported=True,
                            image_id=self.pinned, gms_system_apks=self.proof,
                            gms_check=dict(self.proof, complete=True, missing=[]))
        self.app._write_profiles({'local': self.profile})
        self.request = dict(image='local', bool_start=False, expected_gms_image_id=self.pinned)

    def test_only_matching_complete_receipts_qualify(self):
        from image_profiles import verified_gms_id
        self.assertEqual(verified_gms_id(self.profile), self.pinned)
        legacy = dict(self.profile)
        legacy.pop('gms_check')
        self.assertEqual(verified_gms_id(legacy), self.pinned)
        for changes in ({'image_id': self.other}, {'disabled': True}, {'image_id': ''},
                        {'gms_check': None}, {'gms_check': {}}, {'gms_check': self.proof}):
            self.assertIsNone(verified_gms_id(dict(self.profile, **changes)))
        for changes in (dict(complete=False), dict(complete=1), dict(missing=[PACKAGES[1]]),
                        dict(image_id=self.other), dict(packages={}),
                        dict(packages={**self.paths, PACKAGES[0]: '/data/app/base.apk'}),
                        dict(packages={**self.paths, PACKAGES[0]: '/system/priv-app/../base.apk'}),
                        dict(packages={**self.paths, PACKAGES[0]: self.paths[PACKAGES[1]]})):
            altered = dict(self.profile, gms_check=dict(self.profile['gms_check'], **changes))
            self.assertIsNone(verified_gms_id(altered))

    def test_pinned_create_and_rebuild_keep_display_tag_but_use_digest(self):
        for index, body in enumerate((self.request, dict(image='local', bool_start=False))):
            result = self.app.create(body, 'pinned-' + str(index))
            self.assertEqual(result['list'][0]['image'], self.profile['reference'])
            record = self.app.recreate(result['db_id'], start=False)
            self.assertEqual(record['image'], self.profile['reference'])
        creates = [a for a in self.docker.calls if a[0] == 'create']
        self.assertEqual(len(creates), 4)
        for args in creates:
            self.assertIn(self.pinned, args)
            self.assertIn('--pull=never', args)
            self.assertNotIn(self.profile['reference'], args)
        # A request key cannot be replayed without its originally required GMS binding.
        with self.assertRaisesRegex(Fault, 'Idempotency'):
            self.app.create(dict(image='local', bool_start=False), 'pinned-0')

    def test_expected_id_rejects_incomplete_or_changed_receipt(self):
        for value in ('', None, self.other, 1, {}):
            with self.subTest(value=value), self.assertRaises(Fault):
                self.app.create(dict(self.request, expected_gms_image_id=value), 'invalid')
        self.profile['gms_check']['complete'] = False
        self.app._write_profiles({'local': self.profile})
        with self.assertRaisesRegex(Fault, 'GMS'):
            self.app.create(self.request, 'stale')
        self.assertEqual(self.docker.calls, [])

    def test_changed_tag_aborts_before_stopping_removing_or_wiping(self):
        result = self.app.create(dict(self.request, bool_start=True), 'stable')
        self.local_id = self.other
        self.docker.calls.clear()
        with self.assertRaisesRegex(Fault, '镜像已变更'):
            self.app.recreate(result['db_id'], wipe_data=True, start=False)
        with self.assertRaisesRegex(Fault, '镜像已变更'):
            self.app.create(dict(image='local', bool_start=False), 'new')
        self.assertTrue(all(a[:2] == ['image', 'inspect'] for a in self.docker.calls))
        self.assertEqual(self.app.row(result['db_id'])['state'], 'running')

    def test_profile_replaced_while_inspecting_before_create(self):
        def replace():
            self.app._write_profiles({'local': dict(self.profile, image_id=self.other)})
        self.before_inspect = replace
        with self.assertRaisesRegex(Fault, '配置已更换'):
            self.app.create(dict(image='local', bool_start=False), 'changed', expected_gms_image_id=self.pinned)
        self.assertFalse(any(c[0] == 'create' for c in self.docker.calls))
        self.assertEqual(self.app.db.execute('SELECT count(*) FROM instances').fetchone()[0], 0)

    def test_transfer_only_skips_the_exact_optional_directory(self):
        from engine import Docker
        from unittest.mock import Mock, patch
        cid = 'a' * 64
        args = ['cp', cid + ':/product/priv-app', '-']
        absent = 'Error response from daemon: Could not find the file /product/priv-app in container ' + cid
        docker = Docker()

        def fail(*args, stderr, **kwargs):
            stderr.write((message + '\n').encode())
            return Mock(returncode=1)
        for message, optional, code in ((absent, True, 404), (absent, False, 502),
                                        (absent.replace('/product', '/vendor'), True, 502),
                                        ('Cannot connect to the Docker daemon', True, 502)):
            with patch('engine.subprocess.Popen', side_effect=fail), self.assertRaises(Fault) as error:
                docker.transfer(args, missing_path=optional)
            self.assertEqual(error.exception.code, code)
            self.assertNotIn(cid, str(error.exception))
