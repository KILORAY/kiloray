"""Versioned full-/data backups for independently owned containers.

This format is for this runtime, not an assertion of vendor backup compatibility.
Imports create a new stopped guest and never overwrite an existing guest.
"""
import contextlib
import hashlib
import json
import os
import pathlib
import posixpath
import shutil
import tarfile
import tempfile
import threading
import time
import uuid
from engine import Fault

MAX_ARCHIVE = 16 * 1024**3
MAX_EXPANDED = 64 * 1024**3
MAX_MEMBERS = 200000
FORMAT = 'kiloray-full-data'


class BoundedTarInfo(tarfile.TarInfo):
    def _proc_pax(self, archive):
        if self.size > 1024**2:
            raise Fault('Archive metadata exceeds limit', 413)
        return super()._proc_pax(archive)

    def _proc_gnulong(self, archive):
        if self.size > 1024**2:
            raise Fault('Archive metadata exceeds limit', 413)
        return super()._proc_gnulong(archive)

    def _proc_sparse(self, archive):
        raise Fault('Sparse archive entries are not supported', 400)


def digest_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024**2), b''):
            digest.update(chunk)
    return digest.hexdigest()


def safe_name(name, root=False):
    if not isinstance(name, str) or len(name) > 4096 or '\\' in name or any(ord(c) < 32 for c in name):
        raise Fault('Invalid backup archive path', 400)
    parts = name.split('/')
    if name.startswith('/') or '..' in parts:
        raise Fault('Backup archive path escapes its data directory', 400)
    clean = '/'.join(p for p in parts if p not in ('', '.'))
    if not clean and not root:
        raise Fault('Empty archive member name', 400)
    return clean


def link_destination(name, target, hard=False):
    if target.startswith('/data/') or target == '/data':
        target = target[6:] if target.startswith('/data/') else '.'
        destination = posixpath.normpath(target)
    else:
        if target.startswith('/') or '\\' in target or any(ord(c) < 32 for c in target):
            raise Fault('Backup link escapes its data directory', 400)
        destination = posixpath.normpath(target if hard else posixpath.join(posixpath.dirname(name), target))
    if destination == '..' or destination.startswith('../'):
        raise Fault('Backup link escapes its data directory', 400)
    return destination


def normalize_data(source, destination, cancel):
    """Validate an untrusted tar and produce a canonical extraction-safe tar.

    No archive member is ever extracted on the controller filesystem. Files below
    symlinks, device nodes, duplicate paths, sparse entries and escaping links fail.
    """
    records, links, expanded = {}, {}, 0
    try:
        with tarfile.open(source, 'r|*', tarinfo=BoundedTarInfo) as incoming, tarfile.open(destination, 'w', format=tarfile.PAX_FORMAT) as outgoing:
            for entry in incoming:
                if cancel.is_set():
                    raise Fault('Backup cancelled', 409)
                name = safe_name(entry.name, root=True)
                if not name:
                    if not entry.isdir():
                        raise Fault('Archive root must be a directory', 400)
                    name = '.'
                if name in records or len(records) >= MAX_MEMBERS:
                    raise Fault('Duplicate archive path or too many archive entries', 400)
                if entry.sparse is not None or not (entry.isfile() or entry.isdir() or entry.issym() or entry.islnk()):
                    raise Fault('Unsupported special or sparse backup entry', 400)
                expanded += entry.size
                if expanded > MAX_EXPANDED or entry.size < 0:
                    raise Fault('Expanded backup exceeds limit', 413)
                if not 0 <= entry.uid < 2**32 or not 0 <= entry.gid < 2**32:
                    raise Fault('Invalid archive ownership', 400)
                normalized = tarfile.TarInfo(name)
                normalized.mode, normalized.uid, normalized.gid = entry.mode & 0o7777, entry.uid, entry.gid
                normalized.mtime, normalized.type = entry.mtime, entry.type
                normalized.size = entry.size if entry.isfile() else 0
                attributes = {k: v for k, v in entry.pax_headers.items() if k.startswith('SCHILY.xattr.')}
                if len(json.dumps(attributes).encode()) > 1024**2:
                    raise Fault('Backup extended attributes exceed limit', 413)
                normalized.pax_headers = attributes
                record = {'kind': 'file' if entry.isfile() else 'directory' if entry.isdir() else 'symlink' if entry.issym() else 'hardlink',
                          'uid': entry.uid, 'gid': entry.gid, 'mode': entry.mode & 0o7777}
                if attributes:
                    record['xattrs'] = attributes
                if entry.issym() or entry.islnk():
                    target = link_destination(name, entry.linkname, entry.islnk())
                    links[name] = (target, entry.islnk())
                    normalized.linkname = target if entry.islnk() else posixpath.relpath(target, posixpath.dirname(name) or '.')
                    record['target'] = target
                if entry.isfile():
                    # A bounded temporary file makes the content digest independent of tar headers.
                    digest = hashlib.sha256()
                    with tempfile.TemporaryFile(dir=pathlib.Path(destination).parent) as payload:
                        reader = incoming.extractfile(entry)
                        remaining = entry.size
                        while remaining:
                            if cancel.is_set():
                                raise Fault('Backup cancelled', 409)
                            if shutil.disk_usage(pathlib.Path(destination).parent).free < 128 * 1024**2:
                                raise Fault('Insufficient archive validation space', 507)
                            chunk = reader.read(min(1024**2, remaining))
                            if not chunk:
                                raise Fault('Truncated backup entry', 400)
                            payload.write(chunk); digest.update(chunk); remaining -= len(chunk)
                        payload.seek(0)
                        if shutil.disk_usage(pathlib.Path(destination).parent).free < entry.size + 128 * 1024**2:
                            raise Fault('Insufficient archive staging space', 507)
                        outgoing.addfile(normalized, payload)
                    record.update(size=entry.size, sha256=digest.hexdigest())
                else:
                    outgoing.addfile(normalized)
                records[name] = record
                if outgoing.fileobj.tell() > MAX_EXPANDED + 512 * MAX_MEMBERS:
                    raise Fault('Backup payload exceeds limit', 413)
        for name in records:
            parent = posixpath.dirname(name)
            while parent:
                if parent in links or parent in records and records[parent]['kind'] != 'directory':
                    raise Fault('Archive member traverses a non-directory entry', 400)
                parent = posixpath.dirname(parent)
        for name, (target, hard) in links.items():
            if hard and (target not in records or records[target]['kind'] != 'file'):
                raise Fault('Hard link must refer to an archived regular file', 400)
            seen, current = {name}, target
            while current in links:
                if current in seen:
                    raise Fault('Cyclic archive link', 400)
                seen.add(current); current = links[current][0]
        # Tar writers may choose a different hard-link name as the regular entry.
        # Compare inode groups and file contents independently of that choice.
        groups = {}
        for name, (target, hard) in links.items():
            if hard:
                groups.setdefault(target, {target}).add(name)
        for target, names in groups.items():
            original = dict(records[target])
            for name in names:
                records[name] = dict(original, hardlink_group=sorted(names))
        content = hashlib.sha256(json.dumps(records, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        return {'content_sha256': content, 'members': len(records), 'expanded_bytes': expanded}
    except (tarfile.TarError, EOFError, OSError, ValueError) as error:
        if isinstance(error, OSError) and not isinstance(error, EOFError):
            raise
        raise Fault('Invalid or truncated backup archive', 400) from error


class BackupService:
    def __init__(self, app):
        self.app = app
        self.directory = app.root / 'backups'
        self.directory.mkdir(mode=0o700, exist_ok=True)
        self.jobs, self.lock = {}, threading.RLock()
        with app.lock:
            app.db.execute('CREATE TABLE IF NOT EXISTS backup_imports(digest TEXT PRIMARY KEY, instance_id TEXT, status TEXT NOT NULL, request_id TEXT)')
            app.db.commit()

    @contextlib.contextmanager
    def reservation(self, identity):
        with self.app.lock:
            if identity in self.app.busy_instances:
                raise Fault('Instance has an active data operation', 409)
            self.app.busy_instances.add(identity)
            scheduler = getattr(self.app, 'scheduler', None)
        lease_ctx = contextlib.nullcontext()
        if scheduler is not None:
            try:
                with self.app.lock:
                    detail = self.app.owned(self.app.row(identity))
                if detail.get('State', {}).get('Running'):
                    lease_ctx = scheduler.protect(identity, reason='backup', ttl=600.0, container=detail)
            except Fault:
                pass
        try:
            with lease_ctx:
                yield
        except RuntimeError as exc:
            raise Fault('容器解冻失败，已阻止备份/恢复操作', 503) from exc
        finally:
            with self.app.lock:
                self.app.busy_instances.discard(identity)

    def cancel(self, identity):
        if not isinstance(identity, str) or not self.app.ID.fullmatch(identity):
            raise Fault('Invalid instance ID', 400)
        with self.app.lock:
            self.app.row(identity)
        with self.lock:
            event = self.jobs.get(identity)
            if event:
                event.set()
        return {'db_id': identity, 'cancel_requested': event is not None}

    def capture(self, identity):
        with self.app.lock:
            row = self.app.row(identity)
            actual = self.app.owned(row)
            if actual['State']['Running'] or actual['State']['Status'] not in ('exited', 'created'):
                raise Fault('Stop the instance before full backup', 409)
            mounts = actual.get('Mounts', [])
            if not any(m.get('Destination') == '/data' and m.get('Type') == 'volume' and
                       m.get('Name') == 'kiloray-data-' + identity for m in mounts):
                raise Fault('Expected the original dedicated data volume', 409)
            return dict(row), actual

    def confirm(self, identity, original, container):
        row, actual = self.capture(identity)
        if row['created'] != original['created'] or actual['Id'] != container['Id']:
            raise Fault('Backup instance generation changed', 409)

    def export(self, identity):
        if not isinstance(identity, str) or not self.app.ID.fullmatch(identity):
            raise Fault('Invalid instance ID', 400)
        cancel = threading.Event()
        with self.lock:
            if identity in self.jobs:
                raise Fault('Backup already in progress', 409)
            self.jobs[identity] = cancel
        temporary = tempfile.TemporaryDirectory(prefix='export-', dir=self.directory)
        try:
            with self.reservation(identity):
                row, actual = self.capture(identity)
                work = pathlib.Path(temporary.name)
                if shutil.disk_usage(work).free < 256 * 1024**2:
                    raise Fault('Insufficient local backup staging space', 507)
                raw, data = work / 'raw.tar', work / 'data.tar'
                with raw.open('wb') as output:
                    self.app.docker.transfer(['cp', '-a', actual['Id'] + ':/data/.', '-'],
                                             output=output, cancel=cancel, limit=MAX_EXPANDED)
                if shutil.disk_usage(work).free < raw.stat().st_size * 2 + 256 * 1024**2:
                    raise Fault('Insufficient space to finalize the full backup', 507)
                inventory = normalize_data(raw, data, cancel)
                raw.unlink()
                self.confirm(identity, row, actual)
                manifest = {'format': FORMAT, 'version': 1, 'image': row['image'], 'image_id': actual['Image'],
                            'source_id': identity, 'source_created': row['created'], 'name': row['name'],
                            'spec': json.loads(row['spec']), 'data_sha256': digest_file(data), **inventory,
                            'limitations': ['same image and compatible runtime required', 'host proxy policies and vendor backups are not included']}
                manifest_file = work / 'manifest.json'
                manifest_file.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True))
                bundle = work / 'backup.tar'
                with tarfile.open(bundle, 'w') as archive:
                    archive.add(manifest_file, arcname='manifest.json', recursive=False)
                    archive.add(data, arcname='data.tar', recursive=False)
                if bundle.stat().st_size > MAX_ARCHIVE:
                    raise Fault('Backup exceeds downloadable archive limit', 413)
                if cancel.is_set():
                    raise Fault('Backup cancelled', 409)
                self.confirm(identity, row, actual)
                return bundle, temporary, identity + '-kiloray-backup.tar'
        except Exception:
            temporary.cleanup()
            raise
        finally:
            with self.lock:
                self.jobs.pop(identity, None)

    def unpack(self, upload, work):
        seen = set()
        try:
            with tarfile.open(fileobj=upload, mode='r|*', tarinfo=BoundedTarInfo) as archive:
                for entry in archive:
                    if entry.name not in ('manifest.json', 'data.tar') or entry.name in seen or not entry.isfile():
                        raise Fault('Expected an KILORAY backup; unsupported archive layout', 415)
                    limit = 1024**2 if entry.name == 'manifest.json' else MAX_ARCHIVE
                    if not 0 <= entry.size <= limit:
                        raise Fault('Backup member exceeds limit', 413)
                    with (work / entry.name).open('xb') as output:
                        remaining, source = entry.size, archive.extractfile(entry)
                        while remaining:
                            chunk = source.read(min(1024**2, remaining))
                            if not chunk:
                                raise Fault('Truncated backup file', 400)
                            output.write(chunk); remaining -= len(chunk)
                    seen.add(entry.name)
            if seen != {'manifest.json', 'data.tar'}:
                raise Fault('Incomplete backup archive', 400)
            manifest = json.loads((work / 'manifest.json').read_text())
            if manifest.get('format') != FORMAT or manifest.get('version') != 1:
                raise Fault('Unsupported backup format or version', 415)
            if digest_file(work / 'data.tar') != manifest.get('data_sha256'):
                raise Fault('Backup payload checksum mismatch', 400)
            inventory = normalize_data(work / 'data.tar', work / 'validated.tar', threading.Event())
            if any(manifest.get(key) != value for key, value in inventory.items()):
                raise Fault('Backup content inventory mismatch', 400)
            return manifest
        except (tarfile.TarError, EOFError, ValueError, TypeError, KeyError) as error:
            raise Fault('Invalid backup archive', 400) from error

    def import_backup(self, upload):
        # Hashing the complete upload provides stable retry semantics for the unmodified client.
        upload.seek(0)
        digest = hashlib.sha256()
        size = 0
        for chunk in iter(lambda: upload.read(1024**2), b''):
            size += len(chunk); digest.update(chunk)
            if size > MAX_ARCHIVE:
                raise Fault('Backup upload exceeds limit', 413)
        key = digest.hexdigest()
        upload.seek(0)
        with tempfile.TemporaryDirectory(prefix='import-', dir=self.directory) as directory:
            work = pathlib.Path(directory)
            if shutil.disk_usage(work).free < size * 3 + 256 * 1024**2:
                raise Fault('Insufficient space to validate and restore backup', 507)
            manifest = self.unpack(upload, work)
            if not isinstance(manifest.get('spec'), dict) or not isinstance(manifest.get('name'), str):
                raise Fault('Invalid backup creation settings', 400)
            capacity = self.app.storage_info()
            with self.app.lock:
                previous = self.app.db.execute('SELECT * FROM backup_imports WHERE digest=?', (key,)).fetchone()
                request_id = 'restore-' + key
                if previous:
                    old = self.app.db.execute('SELECT * FROM instances WHERE id=? OR request_id=?',
                        (previous['instance_id'], previous['request_id'] or request_id)).fetchone()
                    if old and old['state'] == 'deleted':
                        # A new explicit upload after explicit deletion is a new restore attempt.
                        # The old data volume is retained by the normal deletion contract.
                        request_id += '-' + uuid.uuid4().hex[:8]
                    else:
                        if previous['status'] != 'complete':
                            raise Fault('Original restore is unconfirmed; inspect or delete its new instance before retrying', 409)
                        row = self.app.row(previous['instance_id'])
                        return {'list': [self.app.describe(row, self.app.owned(row))], 'replayed': True}
                profile = next((name for name, value in self.app.profiles().items()
                                if value['reference'] == manifest.get('image') and not value.get('disabled')), None)
                if profile is None:
                    raise Fault('Restore requires the original image profile to be installed', 409)
                if capacity['available_bytes'] < manifest['expanded_bytes'] + 256 * 1024**2:
                    raise Fault('Insufficient Android data volume space for restore', 507)
                image = json.loads(self.app.docker.run(['image', 'inspect', manifest['image']]))
                if not image or image[0].get('Id') != manifest.get('image_id'):
                    raise Fault('Restore image digest differs from the backup', 409)
                settings = manifest['spec']
                body = {field: settings[field] for field in ('width', 'height', 'fps', 'dpi', 'memory', 'cpuset', 'dns', 'properties', 'template', 'remark') if field in settings}
                body.update(image=profile, name=(manifest['name'][:110] + '-restored'), bool_start=False)
                if previous:
                    self.app.db.execute('DELETE FROM backup_imports WHERE digest=?', (key,))
                self.app.db.execute('INSERT INTO backup_imports(digest,instance_id,status,request_id) VALUES(?,NULL,?,?)',
                                    (key, 'creating', request_id))
                self.app.db.commit()
                # create() is idempotent; an interrupted import never resubmits a second guest.
                created = self.app.create(body, request_id)
                row = created['list'][0]
                identity = row['db_id']
                self.app.db.execute('UPDATE backup_imports SET instance_id=?, status=? WHERE digest=?', (identity, 'restoring', key))
                self.app.db.commit()
            try:
                with self.reservation(identity):
                    original, actual = self.capture(identity)
                    if actual['Image'] != manifest['image_id']:
                        raise Fault('Created restore image differs from backup', 409)
                    with (work / 'validated.tar').open('rb') as source:
                        self.app.docker.transfer(['cp', '-a', '-', actual['Id'] + ':/data/'], source=source)
                    self.confirm(identity, original, actual)
                    with (work / 'readback.tar').open('wb') as output:
                        self.app.docker.transfer(['cp', '-a', actual['Id'] + ':/data/.', '-'], output=output, limit=MAX_EXPANDED)
                    observed = normalize_data(work / 'readback.tar', work / 'readback-normalized.tar', threading.Event())
                    if observed['content_sha256'] != manifest['content_sha256']:
                        raise Fault('Restored data content or ownership did not match', 502)
                    with self.app.lock:
                        self.app.db.execute("UPDATE backup_imports SET status='complete' WHERE digest=?", (key,))
                        self.app.db.execute("UPDATE instances SET state='stopped' WHERE id=?", (identity,))
                        self.app.event(identity, 'restore', 'content-verified')
                    return {'list': [self.app.describe(self.app.row(identity), self.app.owned(self.app.row(identity)))],
                            'db_id': identity, 'restored': True, 'data_verified': True, 'started': False}
            except Exception:
                with self.app.lock:
                    self.app.db.execute("UPDATE backup_imports SET status='failed' WHERE digest=?", (key,))
                    self.app.db.commit()
                raise
