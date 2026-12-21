"""Small synthetic catalogs for offline tests. Never included in the installer."""
import json
import os
from pathlib import Path
import shutil
import zipfile

PROPS = {'ro.product.brand': 'Example', 'ro.product.manufacturer': 'Example Corp',
         'ro.product.model': 'Model One', 'ro.product.name': 'one', 'ro.product.device': 'one',
         'ro.build.version.release': '16', 'ro.product.cpu.abilist': 'arm64-v8a,armeabi-v7a',
         'ro.hardware': 'vendor-chip', 'ro.adb.secure': '0', 'ro.build.version.sdk': '36',
         'ro.build.fingerprint': 'Example/one/one:16/BUILD/123:user/release-keys'}


def catalog(root):
    external = os.environ.get('KILORAY_TEST_ADI_DIR')
    if external:
        return Path(external).resolve()
    directory = Path(root) / 'test-catalog'
    directory.mkdir()
    # The original compatibility suite expects 19 Android 16 records, including
    # one encrypted sample with ID 3135. Its test password is public by design.
    rows = []
    for i in range(19):
        name = f'example-{i}.zip'
        if i == 0:
            # Generated with pyzipper 0.3.6, WZ_AES, DEFLATE, containing only PROPS.
            shutil.copyfile(Path(__file__).resolve().parent / 'fixtures/example-aes.zip', directory / name)
        else:
            with zipfile.ZipFile(directory / name, 'w') as archive:
                props = dict(PROPS, **{'ro.product.model': f'Example {i}'})
                archive.writestr('adb_debug.prop', '\n'.join(f'{k}={v}' for k, v in props.items()))
        rows.append(dict(name=name, id=str(3135+i), asopVersion='16', brand='Example',
                         model='Model One' if not i else f'Example {i}',
                         pwd='' if i else 'example-fixture-only', layout='480x854x240'))
    (directory / 'template.json').write_text(json.dumps(rows))
    return directory
