"""Android native camera contract tests using only synthetic guest responses."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from android_errors import AndroidError
from camera_api import _ENABLE, _DISABLE, _HELP, _PROBE, _START, _SESSION, _stop
from kiloray_gateway import Gateway

ID = 'KILO' + 'A' * 20
PATH = '/android_api/v1/test_camera/' + ID
HELP = 'enable_test_camera --camera_id=(ID)\ndisable_test_camera'
ADD = '  12-17 01:05:02 : ADD device 97, reason: (Device added)'
INACTIVE = 'Session=42:341\nNumber of camera devices: 0'
ACTIVE = ('Session=42:341\nNumber of camera devices: 1\n' + ADD +
          '\n== Camera device 97 dynamic info: ==\n'
          '== Camera HAL device device@1.1/virtual/97 (v1.1) static information: ==')
SUCCESS = 'Successfully registered test camera device@1.1/virtual/97\nRegisteredBy=42:341'


def reply(output, code=0):
    return dict(stdout=output.replace('\n', '\r\n') + '\r\n', stderr='', exit_code=code)


class VirtualCameraTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        with patch.object(Gateway, 'call', side_effect=AssertionError('Unexpected control API call')):
            self.gateway = Gateway('http://127.0.0.1:1', root / 'identity')
        self.record = root / 'test-camera' / (ID + '.json')
        self.android = self.gateway.android
        self.guest = dict(db_id=ID, created='generation-one', adb_port=31005, image='test:16')
        self.android.target = Mock(side_effect=lambda identity: dict(self.guest))
        self.shell = self.android.shell = Mock()
        sleep = patch('camera_api.time.sleep')
        sleep.start()
        self.addCleanup(sleep.stop)

    def call(self, enabled=None, *, path=PATH, method=None, fields=None, body=None):
        method = method or ('GET' if enabled is None else 'POST')
        if body is None:
            body = {} if enabled is None else {'enabled': enabled}
        return self.gateway.handle(method, path, body, '127.0.0.1', fields)

    def answers(self, *outputs):
        self.shell.reset_mock()
        self.shell.side_effect = [reply(out) if isinstance(out, str) else out for out in outputs]

    def commands(self):
        return [call.args[1] for call in self.shell.call_args_list]

    def test_supported_read_only_and_unsupported_image(self):
        self.answers(HELP, INACTIVE)
        state = self.call()
        self.assertEqual(state['code'], 200)
        self.assertEqual(state['data'], dict(enabled=False, supported=True, reason='', host_ip='127.0.0.1'))
        self.assertEqual(len(self.commands()), 2)
        self.assertIn(_HELP, self.commands()[0])
        self.assertEqual(self.commands()[1], _PROBE)
        self.assertFalse(self.record.exists())
        self.answers(reply('missing', 1))
        self.assertFalse(self.call()['data']['supported'])
        self.answers('bad command')
        self.assertEqual(self.call(True)['code'], 501)

    def test_rejects_extra_options_including_paths_or_custom_media(self):
        for body in ({}, {'enabled': 'true'}, {'enabled': 1}, {'enabled': None},
                     {'enabled': True, 'path': 'file'}, {'enabled': True, 'camera_id': 4}):
            self.assertEqual(self.call(method='POST', body=body)['code'], 400)
        for kwargs in ({'path': PATH + '?enabled=1'}, {'fields': {}}, {'method': 'GET', 'body': {'enabled': True}}):
            self.assertEqual(self.call(**kwargs)['code'], 400)
        self.assertEqual(self.call(method='DELETE')['code'], 405)
        self.shell.assert_not_called()

    def activate(self):
        self.answers(HELP, INACTIVE, SUCCESS, INACTIVE, ACTIVE)
        result = self.call(True)
        self.assertEqual(result['code'], 200, result)
        self.assertTrue(result['data']['enabled'])
        self.assertTrue(self.record.exists())
        self.assertEqual(self.commands().count(_START), 1)
        self.assertIn(_ENABLE, self.commands()[2])

    def test_enable_and_owned_disable_require_fresh_readback(self):
        self.activate()
        for command in self.commands():
            subprocess.run(['sh', '-n'], input=command, text=True, check=True)
        self.answers(HELP, ACTIVE)
        self.assertTrue(self.call()['data']['enabled'])
        self.answers(HELP, ACTIVE)
        self.assertTrue(self.call(True)['data']['enabled'])
        self.assertEqual(len(self.commands()), 2)
        self.answers(HELP, ACTIVE, '', ACTIVE, INACTIVE + '\n' + ADD)
        self.assertFalse(self.call(False)['data']['enabled'])
        self.assertFalse(self.record.exists())
        stop = self.commands()[2]
        self.assertIn('42:341', stop)
        self.assertIn('sha256sum', stop)
        self.assertIn(_DISABLE, stop)
        subprocess.run(['sh', '-n'], input=stop, text=True, check=True)

    def test_android_return_code_zero_on_gl_failure_is_not_success(self):
        failure = 'Failed to create test camera (error 0)\nMissing=GL_EXT_YUV_target'
        self.answers(HELP, INACTIVE, failure, INACTIVE)
        result = self.call(True)
        self.assertEqual(result['code'], 501)
        self.assertIn('GL_EXT_YUV_target', result['msg'])
        self.answers(HELP, INACTIVE)
        self.assertFalse(self.call()['data']['supported'])
        self.guest['created'] = 'different-generation'
        self.answers(HELP, INACTIVE)
        self.assertTrue(self.call()['data']['supported'])

    def test_other_failures_and_stale_events_are_not_registrations(self):
        for output, status in (('Failed to create test camera (error 0)', 501),
                               ('Test camera is already enabled (device@1.1/virtual/97).', 409),
                               ('private response text', 502)):
            self.answers(HELP, INACTIVE, output, INACTIVE)
            result = self.call(True)
            self.assertEqual(result['code'], status)
            self.assertNotIn('private', result['msg'])
        for after in (INACTIVE + '\n' + ADD, ACTIVE.replace(ADD, ''), ACTIVE.replace('97', '197')):
            self.answers(HELP, INACTIVE, SUCCESS, *([after] * 4))
            self.assertEqual(self.call(True)['code'], 502)
            self.assertFalse(self.record.exists())

    def test_refuses_external_camera_even_if_it_has_id_97(self):
        self.answers(HELP, ACTIVE)
        self.assertFalse(self.call()['data']['supported'])
        for before in (ACTIVE, ACTIVE.replace('97', '14'), ACTIVE.replace('virtual/', 'internal/')):
            for desired in (True, False):
                self.answers(HELP, before)
                self.assertEqual(self.call(desired)['code'], 409)
                self.assertEqual(len(self.commands()), 2)

    def test_refuses_disable_after_recreation_or_process_change(self):
        self.activate()
        for changed in (ACTIVE.replace('42:341', '42:500'), ACTIVE.replace('01:05:02', '01:05:09'),
                        ACTIVE + '\n' + ADD, ACTIVE.replace(ADD, '')):
            self.answers(HELP, changed)
            self.assertEqual(self.call(False)['code'], 409)
            self.assertEqual(len(self.commands()), 2)
        self.guest['created'] = 'new'
        self.answers(HELP, ACTIVE)
        self.assertEqual(self.call(False)['code'], 409)
        self.assertEqual(len(self.commands()), 2)

    def test_service_change_during_enable_does_not_create_ownership(self):
        self.answers(HELP, INACTIVE, SUCCESS, ACTIVE.replace('42:341', '42:607'))
        self.assertEqual(self.call(True)['code'], 409)
        self.assertFalse(self.record.exists())

    def test_guest_rechecks_live_hal_and_event_before_disable(self):
        # Exercise the stop guard with local synthetic commands only.
        command = _stop('42:341', ADD).replace(_SESSION, """
session() { echo '42:341'; }
dumpsys() { printf '%s\\n' "$inventory"; }
sha256sum() { python3 -c 'import sys,hashlib; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())'; }
""").replace(_DISABLE, "echo stopped")
        for inventory, code in ((ACTIVE, 0), (INACTIVE + '\n' + ADD, 79),
                                (ACTIVE.replace(ADD, ''), 79), (ACTIVE + '\n' + ADD, 79),
                                (ACTIVE + '\n' + ACTIVE.replace('97', '98'), 79)):
            result = subprocess.run(['sh', '-c', 'inventory=$1; ' + command, 'guard', inventory],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertEqual(result.stdout.strip(), 'stopped' if not code else '')

    def test_generation_race_or_unconfirmed_disable_never_erase_ownership(self):
        self.activate()
        self.answers(HELP, ACTIVE, reply('', 79))
        self.assertEqual(self.call(False)['code'], 409)
        self.assertTrue(self.record.exists())
        self.answers(HELP, ACTIVE, '', *([ACTIVE] * 4))
        self.assertEqual(self.call(False)['code'], 502)
        self.assertTrue(self.record.exists())
        self.answers(HELP, ACTIVE)
        self.android.target.side_effect = [self.guest] * 5 + [dict(self.guest, adb_port=31001)]
        self.assertEqual(self.call(False)['code'], 409)
        self.assertEqual(len(self.commands()), 2)

    def test_stopped_guest_timeout_and_unreadable_inventory(self):
        self.answers(HELP, 'unreadable')
        self.assertEqual(self.call()['code'], 502)
        self.answers(reply('', 124))
        self.assertEqual(self.call()['code'], 504)
        self.android.target.side_effect = AndroidError('not running', 201)
        self.assertEqual(self.call()['code'], 409)
