import importlib.util
import pathlib
import unittest

file = pathlib.Path(__file__).resolve().parents[1] / 'tools' / 'verify-native-image.py'
spec = importlib.util.spec_from_file_location('verify_native_image', file)
verification = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verification)


class FreshImageIdentityTests(unittest.TestCase):
    def test_existing_guests_and_changed_image_or_name_never_pass_acceptance_admission(self):
        new = {'db_id': 'KILO' + 'A' * 20, 'name': 'native-image-test',
               'image': 'kiloray/android16-native:test', 'created': 'new-generation'}
        verification.require_new_guest(new, {}, new['name'], new['image'])
        cases = [(new, {new['db_id']: 'new-generation'}),
                 (dict(new, image='other-image'), {}),
                 (dict(new, name='restore-unrelated-guest'), {}),
                 (dict(new, created=''), {})]
        for row, before in cases:
            with self.subTest(row=row), self.assertRaises(RuntimeError):
                verification.require_new_guest(row, before, new['name'], new['image'])


if __name__ == '__main__':
    unittest.main()
