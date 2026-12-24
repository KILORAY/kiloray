#!/usr/bin/env python3
"""Export only reviewed repository files. No Git history, local data or build output."""
import argparse
import base64
import gzip
import hashlib
from io import BytesIO
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'tools/source-files.txt'
PUBLIC_CA = {'resources/net-x86_64/cacert.pem', 'resources/net/cacert.pem'}
PUBLIC_CA_SHA = 'a3aa1fa1ea9b934de842d60f357bfdc76d805d7cf48a2667afe65cb105117627'
CERTIFICATE = re.compile(rb'(?m)^(-----BEGIN CERTIFICATE-----\r?\n)([a-zA-Z0-9+/=\r\n]+)(-----END CERTIFICATE-----\r?)$')
EXCLUDE = {'.git', '.ssh', 'artifacts', 'node_modules', 'outputs', 'dist', 'state', '__pycache__', '.ds_store',
           'plugin-trust', 'private', 'kiloray-private', 'secrets', 'credentials', 'backups', 'uploads'}
PRIVATE_SUFFIXES = {'.log', '.key', '.sqlite', '.sqlite3', '.sql', '.db', '.p12', '.pfx', '.keystore',
                    '.mobileprovision', '.jks', '.kplug', '.bak', '.har', '.ppk'}
PUBLIC_DIRS = {'aosp', 'deploy', 'desktop', 'docs', 'native', 'plugin-sdk', 'plugin-standard', 'resources',
               'server', 'server-rust', 'tests', 'tools'}
SENSITIVE = re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----|kiloray1\.[A-Za-z0-9_-]{64,}|/Users[/][^/\s]{1,64}/|/var/folders[/][^/]+/|/private/tmp[/][^/\s]+/')

def scan_content(name, data):
    """Scan pinned public certificates as DER, preserving surrounding text and the original archive bytes."""
    if name not in PUBLIC_CA:
        return data
    if hashlib.sha256(data).hexdigest() != PUBLIC_CA_SHA:
        raise SystemExit('Unreviewed public CA bundle: ' + name)

    def decoded(match):
        body = b''.join(match[2].splitlines())
        der = base64.b64decode(body, validate=True)
        if base64.b64encode(der) != body:
            raise SystemExit('Invalid public CA encoding: ' + name)
        return match[1] + der + b'\n' + match[3]

    content, count = CERTIFICATE.subn(decoded, data)
    if not count or count != data.count(b'-----BEGIN CERTIFICATE-----') or count != data.count(b'-----END CERTIFICATE-----'):
        raise SystemExit('Malformed public CA bundle: ' + name)
    return content


def validate_path(name):
    rel = PurePosixPath(name)
    if (not name or str(rel) != name or rel.is_absolute() or '\\' in name or '..' in rel.parts
            or any(ord(c) < 32 for c in name)
            or (len(rel.parts) > 1 and rel.parts[0] not in PUBLIC_DIRS and name != '.claude/settings.json')
            or any(part.lower() in EXCLUDE or part.lower().endswith('.private')
                   or part.lower().startswith('.env') for part in rel.parts)
            or rel.name.lower() in {'preinstalled-apps.local.json', 'id_rsa', 'id_ed25519', '.npmrc', '.netrc'}
            or rel.suffix.lower() in PRIVATE_SUFFIXES
            or (rel.suffix.lower() == '.pem' and name not in PUBLIC_CA)):
        raise SystemExit('Unsafe release path: ' + repr(name))
    return rel


def staged_files(names):
    """Compare against the index, including a staged file that was later edited or deleted."""
    raw = subprocess.check_output(['git', 'ls-files', '--stage', '-z'], cwd=ROOT)
    staged = {}
    for record in raw.split(b'\0'):
        if not record:
            continue
        meta, path = record.split(b'\t', 1)
        mode, oid, stage = meta.decode('ascii').split()
        if stage != '0' or mode not in {'100644', '100755', '120000'}:
            raise SystemExit('Unexpected index entry or unresolved merge')
        staged[os.fsdecode(path)] = mode, oid
    mismatch = set(staged).symmetric_difference(names)
    if mismatch:
        raise SystemExit('Release list differs from Git index: ' + repr(sorted(mismatch)[:5]))
    return staged


def check_blob(name, data, mode, staged):
    git_mode, oid = staged[name]
    digest = hashlib.new('sha256' if len(oid) == 64 else 'sha1')
    digest.update(f'blob {len(data)}\0'.encode('ascii'))
    digest.update(data)
    if git_mode != mode or digest.hexdigest() != oid:
        raise SystemExit('File differs from Git index: ' + name)


def export(forbidden, check_index=False):
    names = MANIFEST.read_text(encoding='utf-8').splitlines()
    if not names or names != sorted(set(names)):
        raise SystemExit('Expected a sorted, unique list of release files')
    staged = staged_files(names) if check_index else None
    out = ROOT / 'artifacts'
    out.mkdir(exist_ok=True)
    dest = out / 'KILORAY-source.tar.gz'
    with tempfile.TemporaryDirectory(dir=out) as temp:
        packet = Path(temp) / dest.name
        with packet.open('wb') as raw, gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0) as gz, tarfile.open(fileobj=gz, mode='w|') as tar:
            for name in names:
                rel = validate_path(name)
                path = ROOT / rel
                if path.parent.resolve() != path.parent:
                    raise SystemExit('Unsafe release path: ' + name)
                if forbidden and forbidden.search(name.encode()):
                    raise SystemExit('Unexpected identifier: ' + name)
                info = tarfile.TarInfo('KILORAY/' + name)
                if path.is_symlink():
                    if name != 'kiloray' or os.readlink(path) != 'desktop/bin/kiloray':
                        raise SystemExit('Unsupported link: ' + name)
                    info.type, info.linkname, info.mode = tarfile.SYMTYPE, 'desktop/bin/kiloray', 0o755
                    if staged is not None:
                        check_blob(name, info.linkname.encode(), '120000', staged)
                    tar.addfile(info)
                    continue
                if not path.is_file():
                    raise SystemExit('Missing release file: ' + name)
                data = path.read_bytes()
                if SENSITIVE.search(data):
                    raise SystemExit('Possible private data: ' + name)
                content = scan_content(name, data)
                if content is not data and SENSITIVE.search(content):
                    raise SystemExit('Possible private data: ' + name)
                if forbidden and forbidden.search(content):
                    raise SystemExit('Unexpected identifier: ' + name)
                info.size = len(data)
                info.mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
                if staged is not None:
                    check_blob(name, data, '100755' if info.mode == 0o755 else '100644', staged)
                tar.addfile(info, BytesIO(data))
        packet.replace(dest)
    digest = hashlib.sha256(dest.read_bytes()).hexdigest()
    dest.with_name(dest.name + '.sha256').write_text(digest + '  ' + dest.name + '\n')
    print(f'{len(names)} files, {dest.name}, SHA-256 {digest}')

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--forbid', action='append', default=[], help='Additional literal to reject, case insensitive')
    parser.add_argument('--check-index', action='store_true', help='Require exact paths, modes and bytes in the Git index')
    args = parser.parse_args()
    export(re.compile(b'|'.join(re.escape(term.encode()) for term in args.forbid), re.I) if args.forbid else None,
           check_index=args.check_index)
