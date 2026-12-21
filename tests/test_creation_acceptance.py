import importlib.util
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from runtime_identity import capture_runtime

source = pathlib.Path(__file__).resolve().parents[1] / 'tools' / 'verify-creation-workflow.py'
spec = importlib.util.spec_from_file_location('verify_creation', source)
verification = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verification)


class CreationAcceptanceTests(unittest.TestCase):
    def versions(self):
        return {field: capture_runtime(component) for field, component in
                [('runtime', 'gateway'), ('upstream_runtime', 'control')]}

    def test_old_runtime_cannot_create_an_acceptance_guest(self):
        with patch.object(verification, 'checked', return_value={}) as checked:
            with self.assertRaisesRegex(RuntimeError, 'no cloud created'):
                verification.validate()
        self.assertEqual(checked.call_count, 1)

    def test_unconfirmed_prior_acceptance_cannot_create_another_guest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            (root / 'creation-validation-intent.json').write_text('{"success":false}')
            with patch.object(verification, 'STATE', root), \
                    patch.object(verification, 'checked', return_value=self.versions()) as checked:
                with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
                    verification.validate()
            self.assertEqual(checked.call_count, 1)

    def test_missing_native_image_stops_before_submitting_any_creation(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(verification, 'STATE', pathlib.Path(directory)), \
                patch.object(verification, 'checked', side_effect=[self.versions(), []]) as checked:
            with self.assertRaisesRegex(RuntimeError, 'no cloud created'):
                verification.validate()
            self.assertFalse(any(call.args[0].endswith('/create') for call in checked.call_args_list))

    def test_existing_or_changed_guest_can_never_be_used_for_preparation_verification(self):
        original = {'KILO' + 'A' * 20: 'original'}
        row = dict(db_id='KILO' + 'B' * 20, user_name='acceptance-new', created='new-generation')
        verification.require_fresh(row, original, 'acceptance-new', (row['db_id'], row['created']))
        for changed in [dict(row, db_id=next(iter(original))), dict(row, user_name='account-device'),
                        dict(row, created='different-generation')]:
            with self.subTest(row=changed), self.assertRaises(RuntimeError):
                verification.require_fresh(changed, original, 'acceptance-new', (row['db_id'], row['created']))


if __name__ == '__main__':
    unittest.main()
