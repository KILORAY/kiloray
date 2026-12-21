import importlib.util
import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from adi_api import AdiAPI
from adi_test_data import catalog
from image_profiles import client_repository

source = pathlib.Path(__file__).resolve().parents[1] / 'tools' / 'verify-creation-config.py'
spec = importlib.util.spec_from_file_location('creation_config', source)
verification = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verification)


class CreationConfigTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = catalog(self.temporary.name)
        self.local = json.loads((root / 'template.json').read_text())
        api = AdiAPI(SimpleNamespace(identity_file=pathlib.Path(self.temporary.name) / 'id'), root)
        self.templates = {'code': 200, 'data': api.listing({})}
        self.profile = dict(name='redroid16-arm64-only', android='16', reference='redroid/redroid:16.0.0_64only-latest')

    def tearDown(self):
        self.temporary.cleanup()

    def test_screenshot_image_name_reproduces_unrecognizable_android_version(self):
        images = {'code': 200, 'data': [dict(self.profile, repository=self.profile['reference'])]}
        with self.assertRaisesRegex(RuntimeError, 'unrecognizable'):
            verification.verify_contract(images, self.templates, self.local)

    def test_current_gateway_alias_selects_nineteen_fixture_and_host_templates(self):
        images = {'code': 200, 'data': [dict(self.profile, repository=client_repository(self.profile))]}
        checks = verification.verify_contract(images, self.templates, self.local)
        self.assertEqual(checks[0]['android_version'], '16')
        self.assertEqual(checks[0]['local_template_count'], 19)
        self.assertEqual(checks[0]['matching_template_count'], 19)

    def test_old_list_shape_empty_templates_and_version_mismatch_fail_closed(self):
        images = {'code': 200, 'data': [dict(self.profile, repository=client_repository(self.profile))]}
        for templates in [{'code': 200, 'data': []}, {'code': 200, 'data': {'list': []}}]:
            with self.subTest(templates=templates), self.assertRaises(RuntimeError):
                verification.verify_contract(images, templates, self.local)
        images['data'][0]['android'] = '15'
        with self.assertRaisesRegex(RuntimeError, 'version differ'):
            verification.verify_contract(images, self.templates, self.local)


if __name__ == '__main__':
    unittest.main()
