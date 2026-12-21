"""Real archive/HTTP integration with explicit Docker double, not Android boot."""
import io
import json
import pathlib
import tarfile
import tempfile
import threading
import unittest
import urllib.request
from backup_api import BackupService, normalize_data
from engine import Platform, Fault
from server import make_server
from test_platform import EngineDouble
from kiloray_gateway import Gateway, make_gateway


def archive_bytes(entries):
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode='w') as archive:
        for name, kind, value in entries:
            entry = tarfile.TarInfo(name)
            entry.uid, entry.gid, entry.mode = 1000, 1000, 0o771 if kind == 'dir' else 0o600
            if kind == 'dir':
                entry.type = tarfile.DIRTYPE
            elif kind in ('link', 'hard'):
                entry.type = tarfile.SYMTYPE if kind == 'link' else tarfile.LNKTYPE
                entry.linkname = value
            elif kind == 'device':
                entry.type = tarfile.CHRTYPE
            else:
                entry.size = len(value)
            archive.addfile(entry, io.BytesIO(value) if kind == 'file' else None)
    return result.getvalue()


SAMPLE = archive_bytes([('.', 'dir', ''), ('user', 'dir', ''), ('user/session.bin', 'file', b'\x00secret\xff'),
                        ('data', 'link', '/data/user')])


class ArchiveDockerDouble(EngineDouble):
    def __init__(self):
        super().__init__()
        self.archives = {}
        self.transfers = []

    def run(self, args, timeout=25):
        if args[:2] == ['image', 'inspect']:
            return json.dumps([dict(Id='sha256:' + 'a' * 64, Os='linux', Architecture='arm64')])
        result = super().run(args, timeout)
        if args[0] == 'create':
            container = self.containers[args[args.index('--name') + 1]]
            identity = container['Config']['Labels']['kiloray.id']
            container['Image'] = 'sha256:' + 'a' * 64
            container['Mounts'] = [{'Destination': '/data', 'Type': 'volume', 'Name': 'kiloray-data-' + identity}]
            self.archives[container['Id']] = SAMPLE
        return result

    def transfer(self, args, source=None, output=None, **kwargs):
        self.transfers.append(args)
        if source is not None:
            self.archives[args[-1].split(':')[0]] = source.read()
        else:
            output.write(self.archives[args[-2].split(':')[0]])


class ArchiveValidationTests(unittest.TestCase):
    def normalize(self, payload):
        with tempfile.TemporaryDirectory() as directory:
            source = pathlib.Path(directory) / 'raw.tar'
            source.write_bytes(payload)
            return normalize_data(source, pathlib.Path(directory) / 'clean.tar', threading.Event())

    def test_real_tar_roundtrip_retains_root_ownership_and_internal_symlinks(self):
        record = self.normalize(SAMPLE)
        self.assertEqual(record['members'], 4)
        self.assertEqual(record['expanded_bytes'], 8)
        self.assertEqual(len(record['content_sha256']), 64)

    def test_traversal_devices_duplicates_and_symlink_ancestors_are_rejected(self):
        cases = [[('../escape', 'file', b'x')], [('/host', 'file', b'x')],
                 [('device', 'device', b'')], [('same', 'file', b'a'), ('same', 'file', b'b')],
                 [('link', 'link', '/etc'), ('link/file', 'file', b'x')],
                 [('link', 'link', 'sub'), ('link/file', 'file', b'x')],
                 [('a', 'hard', 'missing')], [('a', 'link', 'b'), ('b', 'link', 'a')]]
        for entries in cases:
            with self.subTest(entries=entries), self.assertRaises(Fault):
                self.normalize(archive_bytes(entries))

    def test_hardlink_inventory_is_independent_of_tar_writer_entry_choice(self):
        left = archive_bytes([('first', 'file', b'payload'), ('second', 'hard', 'first')])
        right = archive_bytes([('second', 'file', b'payload'), ('first', 'hard', 'second')])
        self.assertEqual(self.normalize(left), self.normalize(right))

    def test_oversized_metadata_is_rejected_before_tar_parser_allocates_it(self):
        entry = tarfile.TarInfo('pax')
        entry.type, entry.size = tarfile.XHDTYPE, 2 * 1024**2
        with self.assertRaisesRegex(Fault, 'metadata exceeds'):
            self.normalize(entry.tobuf() + b'\0' * 1024)


class BackupIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.docker = ArchiveDockerDouble()
        self.app = Platform(self.temp.name, self.docker, True)
        self.app.storage_info = lambda: {'available_bytes': 1024**4}
        self.backup = BackupService(self.app)
        self.identity = self.app.create({'bool_start': False}, 'original')['db_id']

    def tearDown(self):
        self.app.db.close()
        self.temp.cleanup()

    def bundle(self):
        file, context, name = self.backup.export(self.identity)
        try:
            return file.read_bytes()
        finally:
            context.cleanup()

    def test_full_data_roundtrip_creates_a_new_stopped_guest_and_retries_are_idempotent(self):
        bundle = self.bundle()
        result = self.backup.import_backup(io.BytesIO(bundle))
        self.assertTrue(result['data_verified'])
        self.assertNotEqual(result['db_id'], self.identity)
        self.assertEqual(result['list'][0]['state'], 'stopped')
        replay = self.backup.import_backup(io.BytesIO(bundle))
        self.assertTrue(replay['replayed'])
        self.assertEqual(replay['list'][0]['db_id'], result['db_id'])
        self.assertEqual(len(self.app.inventory()['list']), 2)
        self.assertEqual(self.docker.archives[self.app.owned(self.app.row(self.identity))['Id']], SAMPLE)

    def test_running_instance_cannot_be_exported_or_mutated_while_reserved(self):
        self.app.action('run', [self.identity])
        with self.assertRaisesRegex(Fault, 'Stop the instance'):
            self.backup.export(self.identity)
        self.app.action('stop', [self.identity])
        with self.backup.reservation(self.identity):
            for action in ('run', 'reboot', 'delete'):
                with self.assertRaisesRegex(Fault, 'active data operation'):
                    self.app.action(action, [self.identity])
        self.assertFalse(self.app.busy_instances)

    def test_corrupted_backup_and_foreign_layout_cannot_create_a_guest(self):
        for payload in [b'not a backup', archive_bytes([('data.tar', 'file', b'bad')])]:
            with self.assertRaises(Fault):
                self.backup.import_backup(io.BytesIO(payload))
        self.assertEqual(len(self.app.inventory()['list']), 1)

    def test_failed_restore_cannot_start_or_silently_retry_even_after_restart(self):
        bundle = self.bundle()
        original_transfer = self.docker.transfer
        def fail(args, **kwargs):
            if kwargs.get('source') is not None:
                raise Fault('uncertain transfer', 504)
            return original_transfer(args, **kwargs)
        self.docker.transfer = fail
        with self.assertRaises(Fault):
            self.backup.import_backup(io.BytesIO(bundle))
        restored = [r for r in self.app.inventory()['list'] if r['db_id'] != self.identity][0]
        with self.assertRaisesRegex(Fault, 'incomplete'):
            self.app.action('run', [restored['db_id']])

        with self.assertRaisesRegex(Fault, 'unconfirmed'):
            self.backup.import_backup(io.BytesIO(bundle))
        self.assertEqual(len(self.app.inventory()['list']), 2)
        root = self.app.root
        self.app.db.close()
        self.app = Platform(root, self.docker, True)
        with self.assertRaisesRegex(Fault, 'incomplete'):
            self.app.action('run', [restored['db_id']])

    def test_explicit_deletion_allows_a_new_upload_attempt_without_reusing_deleted_identity(self):
        bundle = self.bundle()
        first = self.backup.import_backup(io.BytesIO(bundle))
        self.app.action('delete', [first['db_id']])
        second = self.backup.import_backup(io.BytesIO(bundle))
        self.assertNotEqual(first['db_id'], second['db_id'])
        self.assertTrue(second['data_verified'])

    def test_payload_checksum_failure_never_creates_a_new_guest(self):
        bundle = self.bundle()
        with tarfile.open(fileobj=io.BytesIO(bundle)) as archive:
            manifest = json.load(archive.extractfile('manifest.json'))
            data = archive.extractfile('data.tar').read()
        manifest['data_sha256'] = '0' * 64
        corrupt = archive_bytes([('manifest.json', 'file', json.dumps(manifest).encode()), ('data.tar', 'file', data)])
        with self.assertRaisesRegex(Fault, 'checksum'):
            self.backup.import_backup(io.BytesIO(corrupt))
        self.assertEqual(len(self.app.inventory()['list']), 1)

    def test_active_export_cancellation_releases_reservation_and_staging(self):
        started = threading.Event()
        errors = []
        def wait(args, **kwargs):
            started.set()
            if not kwargs['cancel'].wait(3):
                raise AssertionError('Cancellation was not delivered')
            raise Fault('Backup cancelled', 409)
        self.docker.transfer = wait
        def worker():
            try:
                self.backup.export(self.identity)
            except Fault as error:
                errors.append(error)
        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(started.wait(3))
        self.assertTrue(self.backup.cancel(self.identity)['cancel_requested'])
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors[0].code, 409)
        self.assertFalse(self.app.busy_instances)
        self.assertFalse(list(self.backup.directory.iterdir()))

    def test_original_http_gateway_streams_binary_export_and_multipart_import(self):
        control = make_server(self.app, ('127.0.0.1', 0))
        adapter = Gateway('http://127.0.0.1:%d' % control.server_address[1], pathlib.Path(self.temp.name) / 'host-id')
        gateway = make_gateway(adapter, ('127.0.0.1', 0))
        workers = [threading.Thread(target=server.serve_forever) for server in (control, gateway)]
        for worker in workers:
            worker.start()
        root = 'http://127.0.0.1:%d' % gateway.server_address[1]
        try:
            with urllib.request.urlopen(root + '/backup/export?db_id=' + self.identity) as response:
                self.assertEqual(response.headers['Content-Type'], 'application/octet-stream')
                self.assertIn('attachment;', response.headers['Content-Disposition'])
                payload = response.read()
                self.assertEqual(len(payload), int(response.headers['Content-Length']))
            boundary = 'kiloray-backup-boundary'
            body = (('--' + boundary + '\r\nContent-Disposition: form-data; name="file"; filename="backup.tar"\r\n'
                     'Content-Type: application/octet-stream\r\n\r\n').encode() + payload + ('\r\n--' + boundary + '--\r\n').encode())
            request = urllib.request.Request(root + '/backup/import', data=body,
                headers={'Content-Type': 'multipart/form-data; boundary=' + boundary})
            with urllib.request.urlopen(request, timeout=5) as response:
                result = json.load(response)
            self.assertEqual(result['code'], 200)
            self.assertTrue(result['data']['data_verified'])
            self.assertNotEqual(result['data']['db_id'], self.identity)
            request = urllib.request.Request(root + '/backup/cancel', data=json.dumps({'db_id': self.identity}).encode(),
                headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(request) as response:
                self.assertFalse(json.load(response)['data']['cancel_requested'])
        finally:
            for server in (gateway, control):
                server.shutdown(); server.server_close()
            for worker in workers:
                worker.join()


if __name__ == '__main__':
    unittest.main()
