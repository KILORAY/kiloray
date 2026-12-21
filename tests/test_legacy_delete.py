import pathlib
import tempfile
import unittest
from kiloray_gateway import Gateway


class LegacyDeleteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gateway = Gateway('http://127.0.0.1:18194', pathlib.Path(self.tmp.name) / 'id')
        self.ids = ['KILO' + 'A' * 20, 'KILO' + 'B' * 20]
        self.rows = {i: dict(db_id=i, created='generation-one', state='running') for i in self.ids}
        self.mutations = []
        self.gateway.call = self.call

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, path, body=None):
        if '/get_android_detail/' in path:
            row = self.rows.get(path.rsplit('/', 1)[1])
            return {'code': 200, 'data': dict(row)} if row else {'code': 404, 'data': {}}
        if path.endswith('/delete') and any(self.rows.get(i, {}).get('state') == 'running' for i in body['db_ids']):
            return {'code': 409, 'data': {}, 'msg': 'Stop the original instance before deletion'}
        self.mutations.append((path, body))
        if path.endswith('/stop'):
            for i in body['db_ids']:
                self.rows[i]['state'] = 'exited'
            return {'code': 200, 'data': {}}
        if path.endswith('/delete'):
            rows = [dict(self.rows.pop(i), state='deleted') for i in body['db_ids']]
            return {'code': 200, 'data': {'list': rows, 'count': len(rows)}}
        raise AssertionError(path)

    def test_desktop_client_delete_stops_running_instances_and_returns_usable_ids(self):
        result = self.gateway.handle('POST', '/container_api/v1/delete', {'db_ids': self.ids}, '127.0.0.1')
        self.assertEqual(result['code'], 200)
        self.assertEqual([p for p, _ in self.mutations], ['/container_api/v1/stop', '/container_api/v1/delete'])
        self.assertEqual({r['id'] for r in result['data']['list']}, set(self.ids))
        self.assertTrue(all(r['host_ip'] == '127.0.0.1' for r in result['data']['list']))

    def test_invalid_or_unknown_batch_never_stops_other_instances(self):
        for ids in [[self.ids[0], 'KILO' + 'C' * 20], ['../foreign'], [self.ids[0]] * 2, [[]]]:
            with self.subTest(ids=ids):
                self.assertNotEqual(self.gateway.delete({'db_ids': ids}, '127.0.0.1')['code'], 200)
                self.assertFalse(self.mutations)

    def test_unconfirmed_stop_does_not_delete(self):
        original = self.call
        def stalled(path, body=None):
            if path.endswith('/stop'):
                return {'code': 200, 'data': {}}
            return original(path, body)
        self.gateway.call = stalled
        self.assertEqual(self.gateway.delete({'db_ids': self.ids}, '127.0.0.1')['code'], 409)
        self.assertFalse(self.mutations)


if __name__ == '__main__':
    unittest.main()
