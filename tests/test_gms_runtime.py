"""Offline GMS receipts and initialization checks. No live Android or sockets."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from android_errors import AndroidError
from gms_runtime import PACKAGES, _COMMAND, _CRASHES, _STATUS_COMMAND
from kiloray_gateway import Gateway


ID = 'KILO' + 'F' * 20
PATH = '/android_api/v1/gms_status/' + ID
GMS, GSF, STORE = PACKAGES
ROW = {'db_id': ID, 'state': 'running', 'created': 'one', 'adb_port': 31000, 'image': 'fixture'}
LAUNCHER = 'com.android.vending/.MainActivity'


def receipt(installed=PACKAGES, disabled=(), third=(), user='0', boot='1', launcher=LAUNCHER):
    all_packages = ['android', *installed]
    lines = ['@begin', user, boot]

    def inventory(name, packages):
        lines.append('@' + name)
        lines.extend('package:' + pkg + ' versionCode:36' for pkg in packages)

    inventory('all', all_packages)
    inventory('enabled', [n for n in all_packages if n not in disabled])
    inventory('disabled', disabled)
    inventory('system', [n for n in all_packages if n not in third])
    inventory('third', third)
    for pkg in installed:
        lines.extend(['@' + pkg, '  Package [' + pkg + '] (afa6848):',
                      '    versionCode=36 minSdk=31 targetSdk=36', '    versionName=25.4 (123)'])
    lines.extend(['@launcher', launcher])
    inventory('final', all_packages)
    lines.extend(['@end', user, boot, '@done'])
    return dict(stdout='\r\n'.join(lines) + '\r\n', stderr='', exit_code=0, truncated=False)


class GmsRuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        with patch.object(Gateway, 'call', side_effect=AssertionError('Unexpected control call')):
            self.gateway = Gateway('http://127.0.0.1:1', Path(temp.name) / 'identity')
        self.init = self.gateway.initialization
        self.android = self.gateway.android
        self.android.target = Mock(return_value=ROW)
        self.android.shell = Mock(return_value=receipt())
        self.android.text = Mock(return_value='1')
        self.android.ensure_network_tools = Mock()

    def request(self, path=PATH, method='GET', body=None, fields=None):
        return self.gateway.handle(method, path, body or {}, '127.0.0.1', fields)

    def test_fixed_script_filters_private_information_and_factory_copy(self):
        # Run the actual shell filter against in-memory Android command doubles.
        doubles = r"""
am() { [ "$*" = get-current-user ] && echo 0; }
getprop() { [ "$1" = sys.boot_completed ] && echo 1; }
pm() {
    [ "$1 $2 $3 $4 $5" = 'list packages --show-versioncode --user 0' ] || exit 22
    case "$6" in
        -3|-d) return 0 ;;
        -e|-s|'') ;;
        *) exit 23 ;;
    esac
    printf 'package:%s versionCode:36\n' android com.example.private com.google.android.gms com.google.android.gsf com.android.vending
}
dumpsys() {
    [ "$1" = package ] || exit 22
    printf 'Packages:\n  Package [%s] (afa6848):\n    versionCode=36 minSdk=31 targetSdk=36\n    versionName=25.4 (123)\n' "$2"
    printf '    private=do-not-copy\nHidden system packages:\n  Package [%s] (def):\n    versionCode=31\n    versionName=older\n' "$2"
}
cmd() {
    [ "$*" = 'package resolve-activity --components --user 0 -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p com.android.vending' ] || exit 24
    echo com.android.vending/.MainActivity
}
"""
        script = doubles + _COMMAND.replace('PATH=/system/bin', 'PATH=/bin:/usr/bin')
        proc = subprocess.run(['/bin/bash', '--noprofile', '--norc'], input=script, check=True,
                              text=True, capture_output=True, timeout=5, env={})
        self.assertEqual(proc.stdout, receipt()['stdout'].replace('\r', ''))
        self.assertNotIn('private', proc.stdout)
        self.assertFalse(proc.stderr)

    def test_owner_snapshot_includes_versions_and_independent_flags(self):
        self.android.shell.return_value = receipt(disabled=[GSF], third=[GMS])
        data = self.request()['data']
        self.assertTrue(data['booted'])
        self.assertTrue(data['store_launchable'])
        self.assertEqual(set(data['packages']), set(PACKAGES))
        self.assertEqual(data['packages'][GMS], dict(installed=True, enabled=True, system=False, version='25.4 (123)'))
        self.assertFalse(data['packages'][GSF]['enabled'])
        self.assertTrue(data['packages'][GSF]['system'])
        self.android.shell.assert_called_once_with(ID, _STATUS_COMMAND, checked=False, timeout=18)
        self.android.text.assert_not_called()

    def diagnostic(self, logs='', code=0):
        # Exercise the same shell pipeline and pipefail behavior as the guest.
        # The test double permits only read-only access to the crash buffer.
        doubles = r"""
set -e -o pipefail
timeout() {
    [ "$*" = '2 logcat -d -b crash -v brief AndroidRuntime:E DEBUG:F *:S' ] || exit 11
    printf '%s' "$LOGS"
    return "$CODE"
}
"""
        proc = subprocess.run(['/bin/bash', '--noprofile', '--norc'], input=doubles + _CRASHES,
                              check=True, text=True, capture_output=True, timeout=5,
                              env={'PATH': '/bin:/usr/bin', 'LOGS': logs, 'CODE': str(code)})
        self.assertFalse(proc.stderr)
        self.assertRegex(proc.stdout, r'^@crashes\n(?:unavailable|[0-9]+ [0-9]+ [0-9]+ [0-9]+)\n$')
        sample = receipt()
        sample['stdout'] = sample['stdout'].replace('@final', proc.stdout + '@final')
        self.android.shell.return_value = sample
        response = self.request()
        self.assertEqual(response['code'], 200)
        self.assertNotIn('private', str(response))
        return response['data']['crashes']

    def test_crashes_filtered_on_guest_by_exact_process_and_pid(self):
        logs = """--------- beginning of crash
E/AndroidRuntime( 1270): FATAL EXCEPTION: main
E/AndroidRuntime( 1270): Process: com.google.android.gms, PID: 1270
E/AndroidRuntime( 1270): java.lang.IllegalArgumentException: Unexpected safety source: AdvancedProtection
E/AndroidRuntime( 1270): Caused by: java.lang.IllegalArgumentException: Unexpected safety source: AdvancedProtection
E/AndroidRuntime( 1270):     at private.stack.frame(private.java:22)
E/AndroidRuntime(  512): Process: com.google.android.gms.persistent, PID: 512
E/AndroidRuntime(  513): Process: com.android.vending:background, PID: 513
E/AndroidRuntime(  513): java.lang.SecurityException: private
E/AndroidRuntime(  512): Caused by: java.lang.IllegalArgumentException: Unexpected safety source: AdvancedProtection
E/AndroidRuntime(  514): Process: com.google.android.gms:identitycredentials, PID: 514
E/AndroidRuntime(  515): Process: com.google.android.gsf, PID: 515
E/AndroidRuntime(  516): Process: com.google.process.gservices, PID: 516
E/AndroidRuntime(  517): Process: com.google.android.gsf.login, PID: 517
E/AndroidRuntime(  518): Process: com.google.android.gms.other, PID: 518
E/AndroidRuntime(  518): java.lang.IllegalArgumentException: Unexpected safety source: AdvancedProtection
E/AndroidRuntime(  519): Process: com.android.vending, PID: 1111
E/AndroidRuntime(  520): Process: com.android.vending.other, PID: 520
E/AndroidRuntime(  521): Process: com.google.android.gms.unstable, PID: 521
F/DEBUG   (12345): Cmdline: com.android.vending
F/DEBUG   (12345): pid: 4523, tid: 4542, name: private  >>> com.android.vending <<<
F/DEBUG   (12346): pid: 4524, tid: 4543, name: private  >>> com.android.vending.other <<<
"""
        self.assertEqual(self.diagnostic(logs), dict(readable=True, total=8, advanced_protection=2,
                                                     packages={GMS: 4, GSF: 2, STORE: 2}))

    def test_empty_crash_buffer_is_distinct_from_failed_or_unsupported_read(self):
        self.assertEqual(self.diagnostic(), dict(readable=True, total=0, advanced_protection=0,
                                                 packages={GMS: 0, GSF: 0, STORE: 0}))
        unknown = dict(readable=False, total=None, packages=None, advanced_protection=None)
        for logs, code in (('private logcat error', 0), ('', 127), ('', 124),
                           ('E/AndroidRuntime( 1270): Process: com.google.android.gms, PID: 1270\n', 1)):
            self.assertEqual(self.diagnostic(logs, code), unknown)
        for extra in ('', '@crashes\nprivate\n', '@crashes\n0 1 2 3\n', '@crashes\n1 2 3\n'):
            sample = receipt()
            sample['stdout'] = sample['stdout'].replace('@final', extra + '@final')
            self.android.shell.return_value = sample
            self.assertEqual(self.request()['data']['crashes'], unknown)

    def test_missing_components_are_not_transport_errors(self):
        self.android.shell.return_value = receipt(installed=(), boot='0', launcher='No activity found')
        response = self.request()
        self.assertEqual(response['code'], 200)
        self.assertFalse(response['data']['booted'])
        self.assertFalse(response['data']['store_launchable'])
        for pkg in PACKAGES:
            self.assertEqual(response['data']['packages'][pkg], dict(installed=False, enabled=False, system=False, version=''))

    def test_version_code_fallback_and_fully_qualified_launcher(self):
        sample = receipt(launcher='com.android.vending/com.example.Store$Launcher')
        sample['stdout'] = sample['stdout'].replace('versionName=25.4 (123)', 'versionName=null')
        self.android.shell.return_value = sample
        result = self.request()['data']
        self.assertEqual(result['packages'][GMS]['version'], '36')
        self.assertTrue(result['store_launchable'])

    def test_resolver_result_cannot_imply_a_disabled_store_is_launchable(self):
        self.android.shell.return_value = receipt(disabled=[STORE], launcher='No activity found')
        self.assertFalse(self.request()['data']['store_launchable'])
        self.android.shell.return_value = receipt(disabled=[STORE])
        self.assertEqual(self.request()['code'], 409)
        for component in ('other.app/.Main', 'com.android.vending/.', 'com.android.vending/123'):
            self.android.shell.return_value = receipt(launcher=component)
            self.assertEqual(self.request()['code'], 502)

    def test_does_not_accept_method_query_body_multipart_or_invalid_id(self):
        self.assertEqual(self.request(method='POST')['code'], 405)
        self.assertEqual(self.request(path=PATH + '?user=1')['code'], 400)
        self.assertEqual(self.request(body={'package_name': 'other.app'})['code'], 400)
        self.assertEqual(self.request(fields={})['code'], 400)
        self.assertGreaterEqual(self.request(path=PATH + '-invalid')['code'], 400)
        self.android.shell.assert_not_called()
        self.android.target.assert_not_called()

    def test_unknown_and_inconsistent_results_fail_closed(self):
        sample = receipt()['stdout']
        for output in ('', sample[:-7], sample + 'private', sample.replace('@enabled', '@all'),
                       sample.replace('package:android versionCode:36', ''), sample.replace('versionCode=36', 'versionCode=39'),
                       sample.replace('versionName=', 'noName='), sample.replace('package:' + GMS, 'other'),
                       sample.replace('@end\r\n0', '@end\r\n10'), sample.replace('@begin\r\n0', '@begin\r\n42'),
                       sample.replace('@disabled', '@disabled\r\npackage:' + GMS + ' versionCode:36')):
            self.android.shell.return_value = dict(receipt(), stdout=output)
            result = self.request()
            self.assertIn(result['code'], (409, 502))
            self.assertEqual(result['data'], {})
        for error in (dict(stderr='private'), dict(truncated=True), dict(exit_code=1)):
            self.android.shell.return_value = dict(receipt(), **error)
            result = self.request()
            self.assertEqual(result['code'], 502)
            self.assertNotIn('private', str(result))

    def test_generation_and_owned_transport_errors_do_not_leak_values(self):
        for replacement in (dict(ROW, created='two'), dict(ROW, adb_port=31111), dict(ROW, image='new')):
            self.android.target.side_effect = [ROW, replacement]
            self.assertEqual(self.request()['code'], 409)
        self.android.target.side_effect = AndroidError('private', 201)
        result = self.request()
        self.assertEqual(result['code'], 409)
        self.assertNotIn('private', str(result))

    def test_opt_in_is_strict_and_default_creation_is_unchanged(self):
        self.assertEqual(self.init.normalize({'require_gms': False}), {'network_tools': True})
        for value in [None, 0, 1, 'false', 'true', [], {}]:
            with self.assertRaises(AndroidError):
                self.init.normalize({'require_gms': value})
        with self.assertRaises(AndroidError):
            self.init.normalize({'require_gms': True, 'bool_gms_disabled': True})
        self.init.queue(ROW, self.init.normalize({}))
        self.assertEqual(self.init.apply(ID), 'ready')
        self.android.shell.assert_not_called()

    def test_initialization_demands_all_components_and_launcher_then_clears_failures(self):
        config = self.init.normalize({'require_gms': True, 'bool_gms_disabled': False})
        self.assertIs(config['require_gms'], True)
        self.init.queue(ROW, config)
        self.android.shell.return_value = receipt(installed=[GSF, STORE], disabled=[GSF],
                                                  third=[STORE], boot='0', launcher='No activity found')
        with self.assertRaises(AndroidError):
            self.init.apply(ID)
        state = self.init.status(ID, ROW)
        self.assertEqual(state['status'], 'pending')
        self.assertEqual(state['failed_stage'], 'gms_verification')
        self.assertEqual(state['gms_failures'], ['Android 尚未完成启动', 'Google Play 服务未安装',
                                                 'Google 服务框架已停用', 'Play 商店未作为系统应用安装', 'Play 商店缺少启动入口'])
        self.gateway.legacy.detail = Mock(return_value=ROW)
        pending = self.request('/container_api/v1/rom_status/' + ID)
        self.assertEqual(pending['code'], 409)
        self.assertFalse(pending['data']['ready'])
        self.assertEqual(pending['data']['gms_failures'], state['gms_failures'])
        self.android.shell.return_value = receipt()
        self.android.shell.return_value['stdout'] += '@crashes\n0 0 0 0\n'
        self.assertEqual(self.init.apply(ID), 'ready')
        self.android.shell.assert_called_with(ID, _STATUS_COMMAND, checked=False, timeout=18)
        self.assertNotIn('logcat', _COMMAND)
        state = self.init.status(ID, ROW)
        for key in ('error_code', 'failed_stage', 'gms_failures'):
            self.assertNotIn(key, state)

    def test_gms_crash_loop_is_not_ready_even_when_all_packages_are_present(self):
        self.init.queue(ROW, {'require_gms': True})
        self.android.shell.return_value = receipt()
        self.android.shell.return_value['stdout'] += '@crashes\n10 0 3 0\n'
        with self.assertRaises(AndroidError):
            self.init.apply(ID)
        state = self.init.status(ID, ROW)
        self.assertEqual(state['status'], 'pending')
        self.assertEqual(state['gms_failures'], ['Google Play 服务启动期间重复崩溃', 'Play 商店启动期间重复崩溃'])

    def test_unavailable_status_fails_initialization_without_persisting_raw_error(self):
        self.init.queue(ROW, {'require_gms': True})
        self.android.shell.side_effect = AndroidError('private', 502)
        for _ in range(5):
            with self.assertRaises(AndroidError):
                self.init.apply(ID)
        state = self.init.status(ID, ROW)
        self.assertEqual(state['status'], 'failed')
        self.assertEqual(state['failed_stage'], 'gms_verification')
        self.assertTrue(state['gms_failures'])
        self.assertNotIn('private', json.dumps(self.init.load(ID, ROW)))
        self.gateway.legacy.detail = Mock(return_value=ROW)
        failed = self.request('/container_api/v1/rom_status/' + ID)
        self.assertEqual(failed['code'], 422)
        self.assertEqual(failed['data']['gms_failures'], state['gms_failures'])
        self.assertNotIn('private', str(failed))

    def test_new_generation_between_boot_and_gms_never_marks_original_ready(self):
        self.init.queue(ROW, {'require_gms': True})
        other = dict(ROW, created='other')
        self.android.target.side_effect = [ROW, other, other, other]
        with self.assertRaises(AndroidError):
            self.init.apply(ID)
        self.assertEqual(self.init.status(ID, ROW)['status'], 'failed')


if __name__ == '__main__':
    unittest.main()
