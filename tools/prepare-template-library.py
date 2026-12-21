"""Convert a private ADI directory into a portable, data-only KILORAY catalog."""
import argparse
import base64
import concurrent.futures
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from adi_api import properties_from_zip, AndroidError


def pack(text, marker):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        entry = zipfile.ZipInfo('adb_debug.prop')
        entry.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(entry, text.encode('utf-8'))
        # Variants can share all supported fields. Each still needs a unique ID.
        z.comment = marker.encode('ascii')
    return buf.getvalue()


def convert(root, row):
    name = row['name']
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}\.zip', name):
        raise ValueError('Invalid ADI filename')
    source = root / name
    if source.is_symlink() or source.stat().st_size > 256 * 1024**2:
        raise ValueError('Invalid archive')
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    try:
        version, props, _ = properties_from_zip(source, row.get('pwd', ''))
    except AndroidError as error:
        # Only after the bounded, authenticated reader succeeded on the ZIP.
        cause = error.__context__
        if not isinstance(cause, UnicodeDecodeError):
            raise
        text = cause.object.decode('gb18030')
        version, props, _ = properties_from_zip(io.BytesIO(pack(text, digest)), '')
    if version != str(row['asopVersion']):
        raise ValueError('Version mismatch for ' + name)
    text = 'ro.build.version.release=' + version + '\n' + ''.join(
        k + '=' + v + '\n' for k, v in sorted(props.items()))
    blob = pack(text, digest)
    if properties_from_zip(io.BytesIO(blob), '')[:2] != (version, props):
        raise ValueError('Template readback mismatch for ' + name)
    return dict(name=name, version=version, brand=props['ro.product.brand'],
                model=props['ro.product.model'], label=row.get('model_name') or row['model'],
                layout=row.get('layout', ''), original=digest,
                sha256=hashlib.sha256(blob).hexdigest(), data=base64.b64encode(blob).decode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--out', type=Path, default=Path.home() / 'Library/Application Support/KILORAY-Templates/library.json')
    args = parser.parse_args()
    records = json.loads((args.directory / 'template.json').read_text())
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda r: convert(args.directory, r), records))
    if not rows or any(len({r[k] for r in rows}) != len(rows) for k in ('name','sha256')):
        raise ValueError('Empty or duplicate template library')
    args.out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=args.out.parent, delete=False) as out:
        json.dump({'format':1,'templates':rows}, out, ensure_ascii=False)
    os.replace(out.name, args.out)
    print(len(rows), 'verified templates, SHA256', hashlib.sha256(args.out.read_bytes()).hexdigest())


if __name__ == '__main__':
    main()
