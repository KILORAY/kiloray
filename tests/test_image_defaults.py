"""Offline tests. No Android, Docker or network connection."""
import base64
import json
import unittest
from unittest.mock import Mock
from engine import Fault
from android_errors import AndroidError
from image_defaults import read_image_defaults, apply_desktop, LABEL, WALLPAPER


class RecipeDefaults(unittest.TestCase):
    def test_large_uploads_require_loopback_listener(self):
        from kiloray_gateway import image_upload_limit_mib
        for host in ('127.0.0.1', 'localhost', '::1'):
            self.assertEqual(image_upload_limit_mib(host), 4096)
        for host in ('0.0.0.0', '::', '192.168.1.1', 'localhost.invalid', None):
            self.assertEqual(image_upload_limit_mib(host), 512)

    def decode(self, data):
        encoded = base64.b64encode(json.dumps({'version': 1, 'android': 16, **data}).encode()).decode()
        return read_image_defaults({'Config': {'Labels': {LABEL: encoded}}}, '16')

    def test_no_implicit_defaults_for_other_images(self):
        self.assertIsNone(read_image_defaults({'Config': {'Labels': None}}, '16'))
        android = Mock()
        apply_desktop(android, 'test', {}, {})
        self.assertFalse(android.mock_calls)

    def test_untrusted_metadata_rejected(self):
        for data in ({'version': True}, {'android': 17}, {'timezone':'Not/AZone'},
                     {'wallpaper':'/etc/hosts'}, {'launcher':'bad; date'}, {'country':'USA'},
                     {'launcher': 'app.name/.A\nexit'}, {'locale':{}}, {'command':'not accepted'}):
            with self.subTest(data=data), self.assertRaises(Fault):
                self.decode(data)
        with self.assertRaises(Fault):
            read_image_defaults({'Config':{'Labels':{LABEL:'!!!'}}}, '16')

    def test_wallpaper_and_home_require_receipts(self):
        data = self.decode(dict(launcher='com.example.launcher/.Home', timezone='Asia/Shanghai',
                                locale='zh', country='CN', wallpaper=True))
        android = Mock()
        android.quote.side_effect = lambda v: v
        android.text.side_effect = ['Success', 'com.example.launcher/.Home\n']
        android.execute.return_value = b'\xff\xd8\xffjpg-test'
        android.framework.return_value = {'wallpaper_id': 42, 'width': 2048, 'height': 1024}
        record = {}
        apply_desktop(android, 'test', data, record)
        self.assertTrue(android.text.call_args_list[0][0][1].endswith('com.example.launcher'))
        android.execute.assert_called_once_with('test', ['exec-out', 'cat', WALLPAPER], timeout=60, binary=True)
        self.assertEqual(record['stage'], 'wallpaper')
        self.assertEqual(android.framework.call_args[0][1], 'wallpaper.set')
        android.framework.return_value['wallpaper_id'] = 0
        with self.assertRaises(AndroidError):
            apply_desktop(android, 'test', dict(wallpaper=True), record)

    def test_launcher_component_must_match_even_for_same_package(self):
        android = Mock()
        android.quote.side_effect = lambda v: v
        android.text.side_effect = ['Success', 'app.home/app.home.Main', 'Success', 'app.home/.Other']
        config = dict(launcher='app.home/.Main')
        apply_desktop(android, 'test', config, {})
        with self.assertRaisesRegex(AndroidError, 'component readback mismatch'):
            apply_desktop(android, 'test', config, {})

    def test_missing_launcher_stops_before_wallpaper(self):
        android, record = Mock(), {}
        android.quote.side_effect = lambda v:v
        android.text.side_effect = ['Success', 'other.launcher/.Home']
        with self.assertRaises(AndroidError):
            apply_desktop(android, 'test', dict(launcher='app.home', wallpaper=True), record)
        self.assertEqual(record['stage'], 'launcher')
        android.execute.assert_not_called()
