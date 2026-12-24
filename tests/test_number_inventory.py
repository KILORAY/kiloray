"""Offline tests of the address book. Every fixture lives in a temporary directory."""
import hashlib
import json
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from engine import Fault
from ios_workflow_api import IosWorkflowAPI


class NumberInventoryTests(unittest.TestCase):
    phone = '+1 (415) 555-0101'
    url = 'https://directory.invalid:8443/contact/private-path?ref=private-query'

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        # Exercise the storage functions only. No host, worker or device is started.
        self.api = IosWorkflowAPI.__new__(IosWorkflowAPI)
        self.api.pools_file = Path(root.name) / 'pools.json'
        self.api._pools_lock = threading.Lock()
        for target in ('socket.getaddrinfo', 'socket.socket.connect', 'urllib.request.urlopen'):
            guard = patch(target, side_effect=AssertionError('Unexpected network I/O'))
            guard.start()
            self.addCleanup(guard.stop)

    def save(self, *rows):
        return self.api.save_pools({'numberImports': list(rows)})

    def test_metadata_is_private_and_legacy_saves_cannot_replace_it(self):
        self.assertEqual(1, self.api.get_pools()['numberApiVersion'])
        old = {'id': 'n1', 'phone': self.phone, 'country': 'CA', 'status': 'used', 'group': '旧分组'}
        first = self.api.save_pools({'numbers': [old]})
        self.assertEqual('', first['numbers'][0]['apiHint'])
        self.api.pools_file.chmod(0o644)
        imported = self.save({'phone': '14155550101', 'apiUrl': self.url, 'group': '新分组'})
        self.assertEqual({**old, 'apiHost': 'directory.invalid',
                          'apiHint': hashlib.sha256(self.url.encode()).hexdigest()[:8]}, imported['numbers'][0])
        self.assertEqual(0o600, stat.S_IMODE(self.api.pools_file.stat().st_mode))
        legacy = self.api.save_pools({'numbers': ['+14155550101', self.phone]})
        self.assertEqual(1, len(legacy['numbers']))
        self.assertEqual('旧分组', legacy['numbers'][0]['group'])
        self.assertEqual('used', legacy['numbers'][0]['status'])
        edited = self.api.save_pools({'numbers': [{'phone': self.phone, 'group': '编辑',
                                                    'apiUrl': 'https://replacement.invalid/'}]})
        self.assertEqual('编辑', edited['numbers'][0]['group'])
        self.assertEqual('n1', edited['numbers'][0]['id'])
        self.assertEqual(self.url, json.loads(self.api.pools_file.read_text())['numbers'][0]['apiUrl'])
        for response in (imported, legacy, edited, self.api.get_pools(), self.api.save_pools({})):
            self.assertEqual(1, response['numberApiVersion'])
            self.assertNotIn('apiUrl', json.dumps(response))
            self.assertNotIn('private-', json.dumps(response))

    def test_add_duplicate_and_repeat_import(self):
        a = {'phone': self.phone, 'apiUrl': self.url, 'country': 'CA', 'group': 'A'}
        b = {'phone': '12345', 'apiUrl': 'http://list.invalid/a'}
        c = {'phone': '123456789012345', 'apiUrl': 'http://list.invalid/b'}
        first = self.save(a, b, c, {**a, 'phone': '14155550101'})
        self.assertEqual(3, len(first['numbers']))
        self.assertEqual('CA', first['numbers'][0]['country'])
        self.assertEqual('A', first['numbers'][0]['group'])
        self.assertEqual('idle', first['numbers'][0]['status'])
        self.assertEqual(first, self.save(a, b, c))
        self.assertEqual(first, self.api.get_pools())

    def test_remove_one_id_preserves_rows_added_since_list_was_read(self):
        stale = self.save({'phone': self.phone, 'apiUrl': self.url})
        target = stale['numbers'][0]['id']
        recent = self.save({'phone': '12345', 'apiUrl': 'http://list.invalid/other'})
        actual = self.api.save_pools({'numberRemoveId': target})
        self.assertEqual([recent['numbers'][1]], actual['numbers'])
        self.assertEqual(actual, self.api.get_pools())
        self.assertNotIn(self.url, self.api.pools_file.read_text())
        before = self.api.pools_file.read_bytes()
        for body, code in (({'numberRemoveId': target}, 404), ({'numberRemoveId': None}, 400),
                           ({'numberRemoveId': recent['numbers'][1]['id'], 'numbers': []}, 400),
                           ({'numberImports': [], 'numbers': []}, 400)):
            with self.assertRaises(Fault) as error:
                self.api.save_pools(body)
            self.assertEqual(code, error.exception.code)
            self.assertEqual(before, self.api.pools_file.read_bytes())

    def test_invalid_storage_or_failed_replace_never_wipes_previous_data(self):
        self.api.pools_file.write_bytes(b'{')
        with self.assertRaises(Fault):
            self.save({'phone': self.phone, 'apiUrl': self.url})
        self.assertEqual(b'{', self.api.pools_file.read_bytes())
        self.api.pools_file.write_bytes(b'{}')
        with patch('ios_workflow_api.os.replace', side_effect=OSError), self.assertRaises(OSError):
            self.save({'phone': self.phone, 'apiUrl': self.url})
        self.assertEqual(b'{}', self.api.pools_file.read_bytes())
        self.assertEqual([self.api.pools_file], list(self.api.pools_file.parent.iterdir()))

    def test_conflicting_pairs_fail_without_partial_changes(self):
        a = {'phone': self.phone, 'apiUrl': self.url}
        for conflict in ({'phone': '14155550101', 'apiUrl': 'https://conflict.invalid'},
                         {'phone': '12345', 'apiUrl': self.url},
                         {'phone': '12345', 'apiUrl': self.url.replace('directory', 'DIRECTORY')}):
            with self.subTest(phone=conflict['phone']):
                with self.assertRaises(Fault) as error:
                    self.save(a, conflict)
                self.assertEqual(409, error.exception.code)
                self.assertIn('第 2 行', str(error.exception))
                self.assertNotIn('invalid', str(error.exception))
                self.assertFalse(self.api.pools_file.exists())
        self.save(a)
        before = self.api.pools_file.read_bytes()
        for conflict in ({'phone': self.phone, 'apiUrl': 'https://conflict.invalid'},
                         {'phone': '12345', 'apiUrl': self.url}):
            with self.assertRaises(Fault):
                self.save({'phone': '23456', 'apiUrl': 'https://example.invalid'}, conflict)
            self.assertEqual(before, self.api.pools_file.read_bytes())

    def test_invalid_input_is_atomic_and_error_does_not_include_address(self):
        self.api.save_pools({'numbers': [self.phone]})
        before = self.api.pools_file.read_bytes()
        bad = [{'phone': p, 'apiUrl': self.url} for p in ('1234', '1234567890123456', '12+345', '1x2345')]
        bad += [{'phone': '12345', 'apiUrl': u} for u in (
            '', None, 'file:///private-path', 'javascript:private-path', 'https://',
            'http://[bad', 'https://directory.invalid:bad/private-path', 'http://a b.invalid',
            'https://u:p@example.invalid/', 'http://bad\\bad.invalid')]
        for row in [*bad, None]:
            with self.assertRaises(Fault) as error:
                self.save({'phone': self.phone, 'apiUrl': self.url}, row)
            self.assertEqual(400, error.exception.code)
            self.assertIn('第 2 行', str(error.exception))
            self.assertNotIn('invalid', str(error.exception))
            self.assertNotIn('private-', str(error.exception))
            self.assertEqual(before, self.api.pools_file.read_bytes())
