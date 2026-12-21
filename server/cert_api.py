"""X.509 CA certificate storage and Android guest certificate injection."""
import io
import pathlib
import re
import subprocess
from types import SimpleNamespace
from urllib.parse import urlsplit
from android_errors import AndroidError


class CertAPI:
    def __init__(self, gateway):
        self.gateway = gateway
        self.android = gateway.android
        self.dir = gateway.identity_file.parent / 'certs'
        self.dir.mkdir(parents=True, exist_ok=True)

    def _normalize_and_hash(self, raw_bytes):
        if not raw_bytes or len(raw_bytes) > 256 * 1024:
            raise AndroidError('Invalid certificate payload size', 400)
        inform = 'PEM' if b'-----BEGIN CERTIFICATE-----' in raw_bytes else 'DER'
        proc = subprocess.run(
            ['openssl', 'x509', '-inform', inform, '-subject_hash_old', '-subject', '-outform', 'PEM'],
            input=raw_bytes, capture_output=True, timeout=15)
        if proc.returncode != 0:
            raise AndroidError('Invalid X.509 certificate', 400)
        text = proc.stdout.decode('utf-8', 'replace')
        lines = text.splitlines()
        cert_hash = lines[0].strip() if lines else ''
        if not re.fullmatch(r'[0-9a-f]{8}', cert_hash):
            raise AndroidError('Unable to compute certificate hash', 502)
        pem_start = text.find('-----BEGIN CERTIFICATE-----')
        if pem_start < 0:
            raise AndroidError('PEM conversion failed', 502)
        pem = text[pem_start:].encode('ascii')
        subject = lines[1].strip() if len(lines) > 1 and lines[1].startswith('subject=') else ''
        return cert_hash, pem, subject

    def store(self, raw_bytes, filename='cert.pem'):
        cert_hash, pem, subject = self._normalize_and_hash(raw_bytes)
        dest = self.dir / (cert_hash + '.0')
        dest.write_bytes(pem)
        dest.chmod(0o644)
        return {'cert_hash': cert_hash, 'filename': pathlib.PurePosixPath(filename or 'cert.pem').name,
                'subject': subject, 'android_path': '/data/misc/user/0/cacerts-added/' + cert_hash + '.0'}

    def install_to_guest(self, identity, cert_hash):
        if not re.fullmatch(r'[0-9a-f]{8}', str(cert_hash or '')):
            raise AndroidError('Invalid cert_hash', 400)
        src = self.dir / (cert_hash + '.0')
        if not src.is_file():
            raise AndroidError('Certificate not found: ' + cert_hash, 404)
        data = src.read_bytes()
        remote_dir = '/data/misc/user/0/cacerts-added'
        remote = remote_dir + '/' + cert_hash + '.0'
        staging = '/data/local/tmp/kiloray-cert-' + cert_hash + '.0'
        q = self.android.quote
        self.android.push(identity, SimpleNamespace(file=io.BytesIO(data)), staging)
        install_cmd = (
            'mkdir -p ' + q(remote_dir) + ' && chmod 755 ' + q(remote_dir) +
            ' && mv ' + q(staging) + ' ' + q(remote) +
            ' && chmod 644 ' + q(remote) + ' && chown 1000:1000 ' + q(remote) +
            ' && test -s ' + q(remote) + ' && echo OK'
        )
        check = self.android.text(identity, 'su 0 /system/bin/sh -c ' + q(install_cmd))
        if check.strip() != 'OK':
            raise AndroidError('Guest certificate readback failed', 502)
        return {'db_id': identity, 'cert_hash': cert_hash, 'path': remote, 'installed': True}

    def list_certs(self):
        items = []
        for path in sorted(self.dir.glob('*.0')):
            cert_hash = path.stem
            if not re.fullmatch(r'[0-9a-f]{8}', cert_hash):
                continue
            subject = ''
            try:
                proc = subprocess.run(
                    ['openssl', 'x509', '-in', str(path), '-noout', '-subject'],
                    capture_output=True, timeout=5)
                if proc.returncode == 0:
                    subject = proc.stdout.decode('utf-8', 'replace').strip()
            except (OSError, subprocess.SubprocessError):
                pass
            items.append({
                'cert_hash': cert_hash,
                'filename': path.name,
                'subject': subject,
                'size': path.stat().st_size,
                'android_path': '/data/misc/user/0/cacerts-added/' + path.name,
            })
        return items

    def handle(self, method, raw_path, body, fields, host):
        path = urlsplit(raw_path).path
        if path == '/certificate_manage/list':
            if method != 'GET':
                return {'code': 405, 'data': {}, 'msg': 'Incorrect HTTP method'}
            return {'code': 200, 'data': {'list': self.list_certs(), 'host_ip': host}, 'msg': 'success'}
        if path not in ('/certificate_manage/content_import_cert', '/certificate_manage/file_import_cert',
                        '/container_api/v1/update_cert'):
            return None
        if method != 'POST':
            return {'code': 405, 'data': {}, 'msg': 'Incorrect HTTP method'}
        try:
            if path == '/certificate_manage/content_import_cert':
                content = (body or {}).get('cert_content') or (body or {}).get('content')
                if not isinstance(content, str) or not content.strip():
                    raise AndroidError('cert_content is required', 400)
                rec = self.store(content.encode('utf-8'), (body or {}).get('filename') or 'cert.pem')
                return {'code': 200, 'data': dict(rec, results=[rec], host_ip=host), 'msg': 'success'}
            if path == '/certificate_manage/file_import_cert':
                if fields is None or 'file' not in fields:
                    raise AndroidError('Multipart certificate file is required', 400)
                uploads = fields['file']
                if not isinstance(uploads, list):
                    uploads = [uploads]
                results = []
                for upload in uploads[:16]:
                    upload.file.seek(0)
                    results.append(self.store(upload.file.read(256 * 1024 + 1), upload.filename or 'cert.pem'))
                return {'code': 200, 'data': {'results': results, 'cert_hash': results[0]['cert_hash'], 'host_ip': host}, 'msg': 'success'}
            # /container_api/v1/update_cert
            ids = self.gateway.legacy.ids((body or {}).get('db_ids'))
            cert_hash = (body or {}).get('cert_hash')
            if not cert_hash and (body or {}).get('cert_content'):
                cert_hash = self.store(body['cert_content'].encode('utf-8'))['cert_hash']
            results = [self.install_to_guest(identity, cert_hash) for identity in ids]
            return {'code': 200, 'data': {'results': results, 'cert_hash': cert_hash, 'host_ip': host}, 'msg': 'success'}
        except AndroidError as error:
            return {'code': error.code, 'data': {}, 'msg': str(error)}
