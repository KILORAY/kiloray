import json
import pathlib
import tempfile
import time
import unittest
from types import SimpleNamespace
from sim_api import SimAPI
from android_api import AndroidError


class SimAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.identity = 'KILO' + 'A' * 20
        self.row = dict(db_id=self.identity, created='original-generation', state='running')
        self.restarts = []
        self.gateway = SimpleNamespace(identity_file=pathlib.Path(self.temp.name) / 'id',
            android=SimpleNamespace(target=lambda _: self.row),
            call=lambda *args: self.restarts.append(args) or {'code': 200})
        self.api = SimAPI(self.gateway)
        self.api.boot = lambda _: 'same-system-server'

    def tearDown(self):
        self.temp.cleanup()

    def test_guest_abi_and_binary_must_both_match_before_any_write(self):
        root = pathlib.Path(__file__).resolve().parents[1] / 'resources'
        api = self.gateway.android
        api.resources, api.quote = root, str
        self.gateway.legacy = SimpleNamespace(ids=lambda ids: ids)
        staged = []
        self.api.stage = lambda *args: staged.append(args)
        body = dict(db_ids=[self.identity], phone_number='+15555550100')
        for abi, folder in [('arm64-v8a', 'radio-aidl'), ('x86_64', 'radio-aidl-x86_64')]:
            digest = json.loads((root / folder / 'manifest.json').read_text())['sha256']
            api.text = lambda *_: abi
            for expected in (False, True):
                api.shell = lambda *a, **kw: dict(exit_code=0, stdout=digest if expected else 'other')
                staged.clear()
                result = self.api.handle('POST', '/container_api/v1/update_sim_phone', body, 'test')
                self.assertEqual(result['code'], 200 if expected else 503)
                self.assertEqual(len(staged), int(expected))

    def record(self, status='pending'):
        return dict(db_id=self.identity, created=self.row['created'], phone_number='+15555550101',
                    before_boot='same-system-server', status=status, requested_at=time.time())

    def test_pending_duplicate_does_not_rewrite_identity_or_submit_another_restart(self):
        self.api.save(self.record())
        self.api.root = lambda *_: self.fail('Pending SIM identity was rewritten')
        self.assertEqual(self.api.stage(self.row, '+15555550101', True)['status'], 'pending')
        self.assertFalse(self.restarts)
        self.assertEqual(self.api.file(self.identity).stat().st_mode & 0o777, 0o600)

    def test_uncertain_restart_is_observed_without_resubmitting(self):
        self.api.save(self.record())
        self.assertEqual(self.api.reconcile(self.identity), 'awaiting_boot')
        self.assertEqual(len(self.restarts), 1)
        self.assertEqual(self.api.reconcile(self.identity), 'awaiting_boot')
        self.assertEqual(len(self.restarts), 1)

    def test_guest_generation_change_never_restarts_another_guest(self):
        self.api.save(self.record())
        self.row = dict(self.row, created='replacement-generation')
        with self.assertRaisesRegex(AndroidError, 'another guest generation'):
            self.api.reconcile(self.identity)
        self.assertFalse(self.restarts)

    def test_readiness_requires_both_new_boot_and_framework_number(self):
        self.api.save(self.record('awaiting_boot'))
        self.api.boot = lambda _: 'new-system-server'
        self.gateway.android.framework = lambda *_: dict(sim_ready=True, number='+15555550100')
        self.assertEqual(self.api.reconcile(self.identity), 'awaiting_boot')
        self.gateway.android.framework = lambda *_: dict(sim_ready=True, number='+15555550101')
        self.assertEqual(self.api.reconcile(self.identity), 'ready')
        self.assertFalse(self.restarts)


if __name__ == '__main__':
    unittest.main()
