import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

file = pathlib.Path(__file__).resolve().parents[1] / 'tools' / 'verify-delete-api.py'
spec = importlib.util.spec_from_file_location('verify_delete_api', file)
verification = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verification)


class DeleteAcceptanceSafetyTests(unittest.TestCase):
    def versions(self):
        return {'data': {field: verification.capture_runtime(component)
                        for field, component in [('runtime', 'gateway'), ('upstream_runtime', 'control')]}}

    def test_old_backend_cannot_create_a_validation_guest(self):
        version = self.versions()
        version['data']['upstream_runtime'] = None
        with patch.object(verification, 'request', return_value=version) as request, \
                patch('sys.argv', [str(file)]):
            with self.assertRaisesRegex(RuntimeError, 'no cloud created'):
                verification.main()
        self.assertEqual(request.call_count, 1)

    def test_uncertain_previous_attempt_never_creates_another_guest(self):
        with tempfile.TemporaryDirectory() as directory:
            state = pathlib.Path(directory)
            (state / 'delete-validation-intent.json').write_text(json.dumps({'state': 'creating'}))
            with patch.object(verification, 'STATE', state), \
                    patch.object(verification, 'request', return_value=self.versions()) as request, \
                    patch('sys.argv', [str(file)]):
                with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
                    verification.main()
            self.assertEqual(request.call_count, 1)

    def test_existing_guest_returned_by_creation_is_never_deleted(self):
        original = {'db_id': 'KILO' + 'A' * 20, 'created': 'old-generation',
                    'name': 'restored-account', 'state': 'running'}
        responses = [self.versions(), {'data': {'list': [{'name': 'base', 'validated': True}]}},
                     {'data': {'list': [original]}},
                     {'code': 200, 'data': {'list': [original]}}]
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(verification, 'STATE', pathlib.Path(directory)), \
                    patch.object(verification, 'request', side_effect=responses) as request, \
                    patch.object(verification, 'Docker') as docker, patch('sys.argv', [str(file)]):
                with self.assertRaisesRegex(RuntimeError, 'new_disposable_guest_only'):
                    verification.main()
            docker.assert_not_called()
            self.assertFalse(any(call.args[1].endswith('/delete') for call in request.call_args_list))
            report = json.loads((pathlib.Path(directory) / 'delete-validation-intent.json').read_text())
            self.assertFalse(report['success'])
            self.assertNotEqual(report['state'], 'complete')


if __name__ == '__main__':
    unittest.main()
