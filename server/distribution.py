"""One verified HTTPS download per batch, shared across owned Android guests."""
from contextlib import contextmanager
import hashlib
import http.client
import ipaddress
import re
import socket
import ssl
import tempfile
import threading
import time
from types import SimpleNamespace
from urllib.parse import urlsplit, unquote, urljoin

from android_errors import AndroidError

LIMIT = 512 * 1024 * 1024
SLOTS = threading.BoundedSemaphore(2)


def validate_url(url):
    if (not isinstance(url, str) or not 1 <= len(url) <= 4096 or not url.isascii()
            or re.search(r'[\x00-\x20\x7f\\]', url)):
        raise AndroidError('Expected an encoded HTTPS URL', 400)
    try:
        parts = urlsplit(url)
        if (parts.scheme != 'https' or parts.port not in (None, 443) or parts.username is not None
                or parts.fragment or not re.fullmatch(r'[a-zA-Z0-9.-]{1,253}', parts.hostname or '')):
            raise ValueError()
        return parts
    except ValueError:
        raise AndroidError('Only public HTTPS URLs on port 443 are supported', 400) from None


def public_connection(host, timeout):
    # Pin an IPv4 address for the TCP connection, retaining the original hostname
    # for Host, TLS SNI and certificate validation. Revalidate every redirect.
    entries = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    addresses = [ipaddress.IPv4Address(entry[4][0]) for entry in entries]
    if not addresses or any(not a.is_global or a.is_multicast or a.is_reserved for a in addresses):
        raise AndroidError('Download destination must be public', 400)
    context = ssl.create_default_context()
    conn = http.client.HTTPSConnection(host, timeout=timeout, context=context)
    with socket.create_connection((str(addresses[0]), 443), timeout=timeout) as sock:
        conn.sock = context.wrap_socket(sock, server_hostname=host)
    return conn


def fetch(url, output):
    deadline = time.monotonic() + 120
    for _ in range(4):
        parts = validate_url(url)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AndroidError('Download timed out', 504)
        conn = public_connection(parts.hostname, min(20, remaining))
        try:
            target = (parts.path or '/') + ('?' + parts.query if parts.query else '')
            conn.request('GET', target, headers={'Accept-Encoding': 'identity'})
            with conn.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader('Location')
                    if not location:
                        raise AndroidError('Missing redirect destination', 502)
                    url = urljoin(url, location)
                    continue
                if response.status != 200 or response.getheader('Content-Encoding', 'identity') != 'identity':
                    raise AndroidError('Server did not provide a complete unencoded file', 502)
                length = response.getheader('Content-Length')
                if length is not None:
                    if not re.fullmatch(r'[0-9]{1,18}', length):
                        raise AndroidError('Invalid Content-Length', 502)
                    if int(length) > LIMIT:
                        raise AndroidError('File exceeds 512 MiB', 413)
                digest = hashlib.sha256()
                size = 0
                while True:
                    if time.monotonic() > deadline:
                        raise AndroidError('Download timed out', 504)
                    chunk = response.read1(1024 * 256)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > LIMIT:
                        raise AndroidError('File exceeds 512 MiB', 413)
                    output.write(chunk)
                    digest.update(chunk)
                if not size or (length is not None and size != int(length)):
                    raise AndroidError('Empty or incomplete download', 502)
                return size, digest.hexdigest()
        finally:
            conn.close()
    raise AndroidError('Too many redirects', 502)


@contextmanager
def download(body, install):
    if set(body) - {'url', 'db_ids', 'filename', 'sha256'}:
        raise AndroidError('Unsupported distribution parameters', 400)
    parts = validate_url(body.get('url'))
    name = body.get('filename', unquote(parts.path.rsplit('/', 1)[-1]))
    if (not isinstance(name, str) or not re.fullmatch(r'[\w][\w .()+-]{0,190}', name)
            or name.endswith((' ', '.')) or len(name.encode()) > 240):
        raise AndroidError('Specify a valid filename', 400)
    if install and not name.lower().endswith(('.apk', '.apks', '.xapk', '.apkm', '.zip')):
        raise AndroidError('Expected an APK or split APK archive', 415)
    expected = body.get('sha256')
    if expected is not None and (not isinstance(expected, str) or not re.fullmatch('[a-fA-F0-9]{64}', expected)):
        raise AndroidError('Invalid SHA-256', 400)
    if not SLOTS.acquire(blocking=False):
        raise AndroidError('Distribution is busy', 429)
    try:
        with tempfile.TemporaryFile() as file:
            try:
                size, digest = fetch(body['url'], file)
            except (OSError, http.client.HTTPException, ValueError):
                raise AndroidError('HTTPS download failed', 502) from None
            if expected and expected.lower() != digest:
                raise AndroidError('SHA-256 mismatch', 422)
            file.seek(0)
            yield SimpleNamespace(filename=name, file=file, size=size, sha256=digest)
    finally:
        SLOTS.release()


def export_apks(android, identity, package):
    """Return a seekable private stream. The HTTP writer owns it on success."""
    from pathlib import Path
    import subprocess
    import zipfile

    package = android.package(package)
    command = 'pm path --user 0 ' + android.quote(package)
    original = android.target(identity)
    listing = android.text(identity, command).splitlines()
    if not listing:
        raise AndroidError('Package not found', 404)
    paths = []
    for line in listing:
        if not re.fullmatch(r'package:/data/app/(?:[A-Za-z0-9._=+~-]+/)+[A-Za-z0-9._-]+\.apk', line):
            raise AndroidError('Only installed user APKs can be exported', 415)
        path = Path(line[8:])
        if '..' in path.parts or '.' in line.split('/') or (paths and path.parent != paths[0].parent):
            raise AndroidError('Unexpected Android package location', 502)
        paths.append(path)
    if len(set(paths)) != len(paths) or len(paths) > 32 or not any(p.name == 'base.apk' for p in paths):
        raise AndroidError('Incomplete or unsupported APK set', 415)
    if not SLOTS.acquire(blocking=False):
        raise AndroidError('Distribution is busy', 429)
    try:
        with tempfile.TemporaryDirectory() as directory:
            files, total = [], 0
            for path in paths:
                local = Path(directory) / path.name
                size = android.text(identity, 'stat -c %s ' + android.quote(str(path)))
                if not size.isdecimal() or not 0 < int(size) <= LIMIT - total:
                    raise AndroidError('APK size unavailable or exceeds 512 MiB', 413)
                total += int(size)
                result = android.execute(identity, ['pull', str(path), str(local)], timeout=180)
                if (result['exit_code'] or local.is_symlink() or not local.is_file()
                        or local.stat().st_size != int(size)):
                    raise AndroidError('APK transfer incomplete', 502)
                with zipfile.ZipFile(local) as apk:
                    if 'AndroidManifest.xml' not in apk.namelist():
                        raise AndroidError('Invalid APK contents', 415)
                files.append(local)
            if (android.text(identity, command).splitlines() != listing or
                    android.target(identity)['created'] != original['created']):
                raise AndroidError('Package or instance changed during export', 409)
            if len(files) == 1:
                return files[0].open('rb'), 'application/vnd.android.package-archive'
            stream = tempfile.TemporaryFile()
            try:
                with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_STORED) as archive:
                    for local in sorted(files):
                        archive.write(local, local.name)
                stream.seek(0)
                return stream, 'application/zip'
            except Exception:
                stream.close()
                raise
    except (OSError, subprocess.SubprocessError, zipfile.BadZipFile):
        raise AndroidError('Could not export Android package', 502) from None
    finally:
        SLOTS.release()
