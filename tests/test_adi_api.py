import io
import json
import pathlib
import tempfile
import unittest
import zipfile
from types import SimpleNamespace
from adi_api import AdiAPI, properties_from_zip
from adi_test_data import catalog
from android_api import AndroidError


PROPS = {'ro.product.brand': 'Example', 'ro.product.manufacturer': 'Example Corp',
         'ro.product.model': 'Model One', 'ro.product.name': 'one', 'ro.product.device': 'one',
         'ro.build.version.release': '16', 'ro.product.cpu.abilist': 'arm64-v8a,armeabi-v7a',
         'ro.hardware': 'vendor-chip', 'ro.adb.secure': '0', 'ro.build.version.sdk': '36',
         'ro.build.fingerprint': 'Example/one/one:16/BUILD/123:user/release-keys'}


class Fields(dict):
    def getfirst(self, key, default=None):
        return self.get(key, default)


class AdiTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temporary.name)
        self.builtin = self.root / 'builtin'
        self.builtin.mkdir()
        self.gateway = SimpleNamespace(identity_file=self.root / 'id')
        self.api = AdiAPI(self.gateway, self.builtin)
        self.archive = self.builtin / 'one.zip'
        self.write_zip(self.archive)
        (self.builtin / 'template.json').write_text(json.dumps([
            dict(id='16', name='one.zip', pwd='', asopVersion='16', brand='Example', model='Model One', layout='480x854x240'),
            dict(id='17', name='missing.zip', pwd='', asopVersion='16')]))

    def tearDown(self):
        self.temporary.cleanup()

    def write_zip(self, path, props=None, member='adb_debug.prop'):
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr(member, '\n'.join(k + '=' + v for k, v in (props or PROPS).items()))
            archive.writestr('lib64/libc.so', b'do not install this')

    def test_desktop_client_list_shape_filters_and_missing_files(self):
        result = self.api.handle('GET', '/v1/get_adi_list?brand=example&aosp_version=16', None, '127.0.0.1')
        self.assertEqual(result['code'], 200)
        self.assertEqual(len(result['data']['list']), 1)
        row = result['data']['list'][0]
        self.assertEqual(row['adiName'], 'one.zip')
        self.assertFalse(row['full_vendor_overlay_supported'])
        self.assertEqual(row['adaptation'], 'identity_properties')
        self.assertEqual(self.api.listing({'aosp_version': ['15']})['list'], [])
        self.assertEqual(self.api.handle('POST', '/v1/get_adi_list', None, 'localhost')['code'], 405)

    def test_resolution_by_id_takes_priority_and_never_copies_drivers_or_security(self):
        props, profile = self.api.resolve({'device_type': 'real', 'adiID': 16,
            'adiName': '../../wrong.zip', 'adiPass': 'inactive'}, '16')
        self.assertEqual(props['ro.product.model'], 'Model One')
        for key in ('ro.hardware', 'ro.adb.secure', 'ro.build.version.sdk', 'ro.product.cpu.abilist'):
            self.assertNotIn(key, props)
        self.assertNotIn('adiPass', profile)
        self.assertEqual(profile['ignored_property_count'], len(PROPS) - len(props))
        self.assertFalse((self.root / 'lib64').exists())

    def test_inactive_templates_are_ignored_in_virtual_mode(self):
        self.assertEqual(self.api.resolve({'device_type': 'virtual', 'adiName': '../inactive', 'adiID': 999}, '16'), ({}, None))
        for body, version in [({'device_type': 'unknown'}, '16'),
                              ({'adiID': 16}, '15'), ({'adiName': '../one.zip'}, '16')]:
            with self.subTest(body=body), self.assertRaises(AndroidError):
                self.api.resolve(body, version)

    def test_auto_real_device_profile_for_all_supported_android_versions(self):
        for version in ('8', '9', '10', '11', '12', '13', '14', '15', '16'):
            props, profile = self.api.resolve({}, version, seed='req-' + version)
            self.assertTrue(props.get('ro.product.model'))
            self.assertTrue(props.get('ro.build.fingerprint'))
            self.assertEqual(profile['aosp_version'], version)
            self.assertTrue(profile.get('auto_selected'))
            # Same seed is deterministic for idempotent retries
            props2, profile2 = self.api.resolve({'device_type': 'real'}, version, seed='req-' + version)
            self.assertEqual(props, props2)
            self.assertEqual(profile['adiID'], profile2['adiID'])

    def test_untrusted_zip_is_bounded_and_duplicate_properties_are_rejected(self):
        for payload in ['ro.product.model=one\nro.product.model=two', 'ro.build.version.release=16\n',
                        'x' * (1024**2 + 1)]:
            with zipfile.ZipFile(self.archive, 'w') as archive:
                archive.writestr('adb_debug.prop', payload)
            with self.assertRaises(AndroidError):
                properties_from_zip(self.archive, '')
        self.write_zip(self.archive, member='../adb_debug.prop')
        with self.assertRaises(AndroidError):
            properties_from_zip(self.archive, '')

    def test_multipart_import_is_idempotent_and_cannot_overwrite_existing_content(self):
        upload = self.root / 'upload.zip'
        self.write_zip(upload)
        with upload.open('rb') as file:
            fields = Fields(adiZip=SimpleNamespace(filename='uploaded.zip', file=file))
            result = self.api.import_zip(fields)
            self.assertEqual(result['filename'], 'uploaded.zip')
            self.assertTrue(self.api.import_zip(fields)['replayed'])
        self.assertEqual(self.api.catalog.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.api.directory / 'uploaded.zip').stat().st_mode & 0o777, 0o600)
        self.write_zip(upload, dict(PROPS, **{'ro.product.model': 'different'}))
        with upload.open('rb') as file, self.assertRaisesRegex(AndroidError, 'different content'):
            self.api.import_zip(Fields(adiZip=SimpleNamespace(filename='uploaded.zip', file=file)))
        self.assertEqual(len(self.api.listing({})['list']), 2)

    def test_preserved_custom_overlays_cannot_be_acknowledged_as_supported(self):
        with self.archive.open('rb') as file:
            for name in ['custom_one.zip', '../escape.zip']:
                with self.subTest(name=name), self.assertRaises(AndroidError):
                    self.api.import_zip(Fields(adiZip=SimpleNamespace(filename=name, file=file)))

    def test_synthetic_android16_encrypted_packages_are_read_without_extraction(self):
        builtin = catalog(self.root)
        rows = json.loads((builtin / 'template.json').read_text())
        rows = [row for row in rows if str(row.get('asopVersion')) == '16']
        self.assertEqual(len(rows), 19)
        for row in rows:
            with self.subTest(template=row['id']):
                version, props, ignored = properties_from_zip(builtin / row['name'], row['pwd'])
                self.assertEqual(version, '16')
                self.assertTrue(props['ro.product.model'])
                self.assertGreater(ignored, 0)

    def test_aes_password_and_content_authentication_fail_closed(self):
        builtin = catalog(self.root)
        rows = json.loads((builtin / 'template.json').read_text())
        row = next(r for r in rows if str(r['id']) == '3135')
        source = builtin / row['name']
        with self.assertRaisesRegex(AndroidError, 'authentication'):
            properties_from_zip(source, 'incorrect-password-for-test')
        raw = bytearray(source.read_bytes())
        with zipfile.ZipFile(source) as archive:
            member = archive.getinfo('adb_debug.prop')
            import struct
            name_length, extra_length = struct.unpack_from('<HH', raw, member.header_offset + 26)
            start = member.header_offset + 30 + name_length + extra_length
        raw[start + 20] ^= 1
        modified = self.root / 'modified.zip'
        modified.write_bytes(raw)
        with self.assertRaisesRegex(AndroidError, 'authentication'):
            properties_from_zip(modified, row['pwd'])


if __name__ == '__main__':
    unittest.main()
