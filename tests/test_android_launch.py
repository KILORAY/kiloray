"""Exercise the launch script locally against fake Android commands, never ADB."""
import subprocess
import unittest

from android_api import AndroidAPI, AndroidError


ID = 'KILO' + 'A' * 20
PACKAGE = 'com.example.app'
ENTRY = PACKAGE + '/.Main'
OK = 'Status: ok\r\nActivity: com.example.app/.Main\r\nComplete\r\n'
DOUBLES = r"""
cmd() {
    case "$*" in
        "package query-activities --components --user current -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p com.example.app")
            printf '%s\n' "$phone"
            return "$pm_exit" ;;
        "package query-activities --components --user current -a android.intent.action.MAIN -c android.intent.category.LEANBACK_LAUNCHER -p com.example.app")
            printf '%s\n' "$tv" ;;
        "activity start-activity -W --user current -a android.intent.action.MAIN -c android.intent.category.$expected_kind -f 0x10200000 -n $expected_activity")
            printf '%s' "$receipt"
            printf '%s' "$warning" >&2
            return "$am_exit" ;;
        *) echo '@unexpected-command' >&2; return 90 ;;
    esac
}
date() { echo '1700000000.123456789'; }
timeout() {
    [ "$*" = "1 logcat -b events -d -T 1700000000.123456789 -v brief am_crash:I am_anr:I *:S" ] || return 1
    printf '%s\n' "$events"
}
"""


class AndroidLaunchTests(unittest.TestCase):
    def setUp(self):
        self.api = AndroidAPI.__new__(AndroidAPI)
        self.env = dict(phone=ENTRY, tv='No activities found', pm_exit='0', am_exit='0',
                        expected_kind='LAUNCHER', expected_activity=ENTRY,
                        receipt=OK, warning='', events='')
        self.api.shell = self.shell
        self.calls = 0

    def shell(self, identity, command, checked, timeout):
        self.calls += 1
        self.assertEqual(identity, ID)
        self.assertFalse(checked)
        self.assertLessEqual(timeout, 30)
        script = DOUBLES + command.replace('PATH=/system/bin', 'PATH=/bin:/usr/bin')
        result = subprocess.run(['/bin/bash', '--noprofile', '--norc'], input=script,
                                text=True, capture_output=True, timeout=4, env=self.env)
        self.assertNotIn('@unexpected-command', result.stderr)
        self.assertNotIn('private-event', result.stdout + result.stderr)
        return dict(stdout=result.stdout, stderr=result.stderr, exit_code=result.returncode, truncated=False)

    def rejected(self, code, package=PACKAGE):
        with self.assertRaises(AndroidError) as caught:
            self.api.launch_package(ID, package)
        self.assertEqual(caught.exception.code, code)
        self.assertNotIn('private', str(caught.exception))
        return str(caught.exception)

    def test_one_session_first_launcher_alias_and_permission_handoff(self):
        alias = PACKAGE + '/org.other.Shell$Launcher'
        self.env.update(phone=alias + '\n' + ENTRY, expected_activity=alias,
                        receipt=OK.replace(ENTRY, 'com.android.permissioncontroller/.GrantPermissionsActivity'))
        self.assertIs(self.api.launch_package(ID, PACKAGE), True)
        self.assertEqual(self.calls, 1)

    def test_tv_only_and_no_entry(self):
        self.env.update(phone='No activities found', tv=ENTRY, expected_kind='LEANBACK_LAUNCHER')
        self.assertIs(self.api.launch_package(ID, PACKAGE), True)
        self.env.update(tv='No activities found')
        self.rejected(404)

    def test_malformed_package_never_reaches_shell(self):
        self.rejected(400, 'com.example; private')
        self.assertEqual(self.calls, 0)

    def test_bad_resolution_is_not_a_missing_app_or_permission_to_launch_another(self):
        for entry in ['android/.ResolverActivity', PACKAGE + '2/.Other', ENTRY + '; private',
                      'Error: private', ENTRY + '/.Other', '']:
            with self.subTest(entry=entry):
                self.env.update(phone=entry, tv=ENTRY)
                self.rejected(502)
        self.env.update(phone=ENTRY, pm_exit='1')
        self.rejected(502)

    def test_running_task_is_ok_but_blocked_switch_is_not(self):
        for warning in ['its current task has been brought to the front',
                        'intent has been delivered to currently running top-most instance.']:
            self.env.update(warning='Warning: Activity not started, ' + warning)
            self.assertIs(self.api.launch_package(ID, PACKAGE), True)
        self.env.update(warning='Warning: Activity not started because the current activity is being kept for the user.')
        self.rejected(502)

    def test_reject_timeout_errors_and_incomplete_receipts_without_raw_diagnostics(self):
        for changes, code in [
                (dict(receipt='Status: timeout\r\nComplete\r\n'), 504),
                (dict(receipt='Starting: Intent {private}'), 502),
                (dict(receipt='Status: failed\nComplete\n'), 502),
                (dict(receipt=OK + OK), 502),
                (dict(receipt=OK + 'Error type 3\n'), 502),
                (dict(warning='Error: private'), 502),
                (dict(warning='  Security exception: private'), 502),
                (dict(warning='java.lang.SecurityException: private'), 502),
                (dict(warning='private', am_exit='1'), 502)]:
            with self.subTest(changes=changes):
                self.env.update(receipt=OK, warning='', am_exit='0')
                self.env.update(changes)
                self.rejected(code)

    def test_reject_truncated_shell_response(self):
        self.api.shell = lambda *_args, **_kwargs: dict(stdout=OK, stderr='', exit_code=0, truncated=True)
        self.rejected(502)

    def test_immediate_failure_signals_are_package_scoped_and_filtered_on_guest(self):
        event = 'I/am_crash( 123): [0,123,com.example.app,0,Throwable,private-event,File,123,0]'
        self.env.update(events=event.replace('app,', 'app2,') + '\n' + event.replace(',0]', ',1]'))
        self.assertIs(self.api.launch_package(ID, PACKAGE), True)
        self.env.update(events=event)
        self.assertIn('crashed', self.rejected(502))
        self.env.update(events='I/am_anr  ( 123): [0,123,com.example.app,0,private-event]')
        self.assertIn('responding', self.rejected(504))
