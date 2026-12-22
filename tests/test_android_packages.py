"""Offline install tests using real in-memory ZIPs and a simulated Android PM."""
import io
import shlex
from types import SimpleNamespace
import unittest
import zipfile

from android_api import AndroidAPI, AndroidError
from android_packages import ABI_QUERY, install_flags


ID = 'KILO' + 'B' * 20
X86 = 'x86_64'
ARM = 'arm64-v8a'
ARM32 = 'armeabi-v7a'


def archive(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as bundle:
        for filename, data in files.items():
            bundle.writestr(filename, data)
    return output.getvalue()


def apk(label, *abis):
    files = {'AndroidManifest.xml': label}
    for abi in abis:
        files['lib/' + abi + '/libexample.so'] = abi
    return archive(files)


class AndroidPackageTests(unittest.TestCase):
    def setUp(self):
        self.api = AndroidAPI.__new__(AndroidAPI)
        self.api.text = self.text
        self.api.push = self.push
        self.api.shell = self.shell
        self.report = 'x86_64\nx86_64,arm64-v8a\nlib64'
        self.probes = 0
        self.help_queries = []
        self.pm_help = ''
        self.commands = []
        self.uploads = {}
        self.responses = {}

    def text(self, identity, command):
        self.assertEqual(identity, ID)
        if command == 'pm help':
            self.help_queries.append(command)
            return self.pm_help
        self.assertEqual(command, ABI_QUERY)
        self.probes += 1
        return self.report

    def push(self, identity, upload, destination):
        self.assertEqual(identity, ID)
        self.assertNotIn(destination, self.uploads)
        self.uploads[destination] = upload.file.read()

    def shell(self, identity, command, checked=True, **kwargs):
        self.assertEqual(identity, ID)
        argv = shlex.split(command)
        self.commands.append(argv)
        output = ''
        if argv[0] == 'pm':
            self.assertFalse(checked)
            if argv[1] in self.responses:
                return self.responses[argv[1]]
            if argv[1] == 'install-create':
                output = 'Success: created install session [123]'
            elif argv[1] == 'install-write':
                size = len(self.uploads[argv[-1]])
                self.assertEqual(argv[argv.index('-S') + 1], str(size))
                self.assertIn('123', argv)
                output = f'Success: streamed {size} bytes'
            else:
                self.assertIn(argv[1], ('install', 'install-commit', 'install-abandon'))
                output = 'Success'
        else:
            self.assertIn(argv[0], ('mkdir', 'rm'))
        return dict(stdout=output + '\r\n', stderr='', exit_code=0, truncated=False)

    def install(self, filename, data):
        upload = SimpleNamespace(filename=filename, file=io.BytesIO(data))
        return self.api.install(ID, upload)

    def rejected(self, filename, data, status, message=None):
        with self.assertRaises(AndroidError) as caught:
            self.install(filename, data)
        self.assertEqual(caught.exception.code, status)
        self.assertNotIn('private', str(caught.exception))
        if message:
            self.assertIn(message, str(caught.exception))

    def assert_cleaned(self):
        self.assertEqual(self.commands[0][0], 'mkdir')
        staging = self.commands[0][-1]
        self.assertTrue(staging.startswith('/data/local/tmp/'))
        self.assertEqual(self.commands[-1], ['rm', '-rf', staging])
        for path in self.uploads:
            self.assertEqual(path.rsplit('/', 1)[0], staging)

    def test_portable_single_apk_keeps_bytes_and_needs_no_abi_query(self):
        payload = apk('portable')
        result = self.install('My App.APK', payload)
        self.assertTrue(result['installed'])
        self.assertEqual(self.probes, 0)
        self.assertEqual(list(self.uploads.values()), [payload])
        self.assertEqual(self.commands[1][:2], ['pm', 'install'])
        self.assertNotIn('--abi', self.commands[1])
        self.assert_cleaned()

    def test_large_install_defers_compilation_only_when_pm_supports_skip(self):
        threshold = 128 * 1024 * 1024
        self.pm_help = "--dexopt-compiler-filter FILTER (use 'skip' to disable compilation)"
        self.assertEqual(install_flags(self.api, ID, threshold - 1, X86).split(), ['--abi', X86])
        self.assertEqual(self.help_queries, [])
        self.assertEqual(install_flags(self.api, ID, threshold, X86).split(),
                         ['--abi', X86, '--dexopt-compiler-filter', 'skip'])
        self.assertEqual(self.help_queries, ['pm help'])
        for help_text in ('', '--dexopt-compiler-filter FILTER', "unrelated 'skip' option"):
            with self.subTest(help_text=help_text):
                self.pm_help = help_text
                self.assertEqual(install_flags(self.api, ID, threshold + 1, X86).split(), ['--abi', X86])

    def test_multi_abi_single_apk_pins_native_abi_without_bridge(self):
        self.report = 'x86_64\narm64-v8a,x86_64'
        self.install('app.apk', apk('multi', ARM, X86))
        command = self.commands[1]
        self.assertEqual(command[command.index('--abi') + 1], X86)
        self.assert_cleaned()

    def test_arm64_apk_accepts_matching_bridge_and_native_arm_host(self):
        for report in (self.report, 'aarch64\narm64-v8a'):
            with self.subTest(report=report):
                self.report = report
                self.assertTrue(self.install('app.apk', apk('test', ARM))['installed'])
        self.assertEqual(self.probes, 2)

    def test_x86_missing_or_wrong_bitness_bridge_rejected_before_upload(self):
        for bridge in ('', '\nlib'):
            with self.subTest(bridge=bridge):
                self.report = 'x86_64\nx86_64,arm64-v8a' + bridge
                self.rejected('app.apk', apk('arm', ARM), 422, 'INSTALL_FAILED_NO_MATCHING_ABIS')
        self.assertFalse(self.uploads)

    def test_x86_64_only_image_explains_32_bit_limit(self):
        self.rejected('app.apk', apk('mobile', ARM32), 422, '32-bit')
        self.assertFalse(self.uploads)

    def test_unknown_guest_abi_is_not_reported_as_app_incompatibility(self):
        for report in ('', 'x86_64\nunknown'):
            with self.subTest(report=report):
                self.report = report
                self.rejected('app.apk', apk('x86', X86), 503)
        self.assertFalse(self.uploads)

    def test_xapk_falls_back_to_native_split_and_preserves_language_and_density(self):
        self.report = 'x86_64\narm64-v8a,x86_64'
        base, lang, dpi, intel = apk('base'), apk('en'), apk('mdpi'), apk('intel', X86)
        payload = archive({'base.apk': base, 'config.en.apk': lang, 'config.mdpi.apk': dpi,
                           'config.arm64_v8a.apk': apk('arm', ARM), 'config.x86_64.apk': intel,
                           'manifest.json': '{}'})
        result = self.install('My App.xapk', payload)
        expected = [base, lang, dpi, intel]
        self.assertEqual(result['split_count'], len(expected))
        self.assertCountEqual(list(self.uploads.values()), expected)
        self.assertEqual(self.probes, 1)
        create = self.commands[1]
        self.assertEqual(create[:2], ['pm', 'install-create'])
        self.assertEqual(create[create.index('--abi') + 1], X86)
        self.assertEqual(create[create.index('-S') + 1], str(sum(map(len, expected))))
        self.assertEqual(self.commands[-2], ['pm', 'install-commit', '123'])
        self.assertNotIn(['pm', 'install-abandon', '123'], self.commands)
        self.assert_cleaned()

    def test_bundletool_selects_one_abi_across_base_and_feature_and_skips_standalones(self):
        base, arm, feature = apk('base'), apk('base library', ARM), apk('feature', ARM)
        payload = archive({'splits/base-master.apk': base, 'splits/base-arm64_v8a.apk': arm,
                           'splits/base-x86_64.apk': apk('intel', X86), 'splits/camera-arm64_v8a.apk': feature,
                           'standalones/standalone-x86_64.apk': apk('standalone', X86)})
        self.assertTrue(self.install('bundle.apks', payload)['installed'])
        self.assertCountEqual(list(self.uploads.values()), [base, arm, feature])

    def test_mixed_module_abis_cannot_be_merged(self):
        payload = archive({'base.apk': apk('base', X86), 'split_config.arm64_v8a.apk': apk('split', ARM)})
        self.rejected('install.apkm', payload, 422, 'INSTALL_FAILED_NO_MATCHING_ABIS')
        self.assertFalse(self.uploads)

    def test_invalid_archives_are_rejected_before_upload(self):
        base = apk('base')
        for filename, payload in [
                ('broken.apk', b'not a ZIP'), ('app.xapk', b'not a ZIP'),
                ('empty.apk', archive({'classes.dex': b'dex'})),
                ('broken.apkm', archive({'base.apk': b'not a ZIP'})),
                ('inconsistent.zip', archive({'base.apk': base, 'config.x86_64.apk': apk('arm', ARM)})),
                ('assets.xapk', archive({'base.apk': base, 'private.obb': b'unsupported'})),
                ('missing.apks', archive({'meta.json': '{}'})),
                ('variants.apks', archive({'standalones/one.apk': base, 'standalones/two.apk': base}))]:
            with self.subTest(filename=filename):
                self.rejected(filename, payload, 415)
        self.assertFalse(self.uploads)

    def test_pm_failure_code_on_stderr_even_when_exit_is_zero(self):
        code = 'INSTALL_FAILED_UPDATE_INCOMPATIBLE'
        self.responses['install'] = dict(exit_code=0, stdout='Success', stderr=f'Failure [{code}: private]')
        self.rejected('app.apk', apk('base'), 422, code)
        self.assert_cleaned()

    def test_ambiguous_or_truncated_success_is_rejected(self):
        for output, exit_code, truncated in [('not Success', 0, False), ('Success', 1, False), ('Success', 0, True),
                                             ('Success: created install session [123]', 0, False)]:
            with self.subTest(output=output, exit_code=exit_code, truncated=truncated):
                self.responses['install'] = dict(exit_code=exit_code, stdout=output, stderr='', truncated=truncated)
                self.rejected('app.apk', apk('base'), 502)

    def test_wrong_write_byte_count_blocks_commit(self):
        self.responses['install-write'] = dict(exit_code=0, stdout='Success: streamed 1 bytes', stderr='')
        self.rejected('app.apks', archive({'base.apk': apk('base'), 'config.fr.apk': apk('fr')}), 502)
        self.assertEqual(self.commands[-2], ['pm', 'install-abandon', '123'])
        self.assertNotIn(['pm', 'install-commit', '123'], self.commands)
        self.assert_cleaned()

    def test_failed_split_write_abandons_without_commit(self):
        code = 'INSTALL_PARSE_FAILED_NO_CERTIFICATES'
        self.responses['install-write'] = dict(exit_code=1, stdout=f'Failure [{code}: private]', stderr='')
        self.rejected('app.apks', archive({'base.apk': apk('base'), 'config.fr.apk': apk('fr')}), 422, code)
        self.assertEqual(self.commands[-2], ['pm', 'install-abandon', '123'])
        self.assertNotIn(['pm', 'install-commit', '123'], self.commands)
        self.assert_cleaned()

    def test_interrupted_upload_also_abandons_session_and_removes_staging(self):
        def interrupted(identity, upload, destination):
            raise AndroidError('Transfer interrupted', 503)
        self.api.push = interrupted
        self.rejected('app.apks', archive({'base.apk': apk('base'), 'config.fr.apk': apk('fr')}), 503)
        self.assertEqual(self.commands[-2], ['pm', 'install-abandon', '123'])
        self.assertNotIn(['pm', 'install-commit', '123'], self.commands)
        self.assert_cleaned()

    def test_failed_commit_abandons_the_correct_session(self):
        code = 'INSTALL_FAILED_MISSING_SPLIT'
        self.responses['install-commit'] = dict(exit_code=1, stdout='', stderr=f'Failure [{code}: private]')
        self.rejected('app.apks', archive({'base.apk': apk('base'), 'config.fr.apk': apk('fr')}), 422, code)
        self.assertEqual(self.commands[-2], ['pm', 'install-abandon', '123'])
        self.assert_cleaned()
