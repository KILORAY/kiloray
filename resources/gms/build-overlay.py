"""Build a resource-only overlay from the exact ReDroid 16 SafetyCenter resources.

Pass SafetyCenterResources.apk from the unmodified supported system image
and the Android SDK path. Only the Apache-licensed AOSP XML is reused.
"""
import argparse
import hashlib
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parent
SOURCE = '326538fd1127538dc2f0bdd1d60f83b39ba5d256741d7cd0925dff186a0cae76'
CONFIG = 'res/raw-v36/safety_center_config.xml'
AOSP_XML = 'b9be733b1c6ef99ebd01888e772441cfbb2574598de54e20336fe4a3eb25c5fb'
# SDK 36 signer certificate of the supported GmsCore build (not the source stamp).
GMS_CERT = '5f2391277b1dbd489000467e4c2fa6af802430080457dce2f618992e9dfb5402'


def build(source, sdk):
    if hashlib.sha256(source.read_bytes()).hexdigest() != SOURCE:
        raise ValueError('Unsupported SafetyCenter version')
    with zipfile.ZipFile(source) as apk:
        original = apk.read(CONFIG)
    if hashlib.sha256(original).hexdigest() != AOSP_XML:
        raise ValueError('Unexpected AOSP Safety Center configuration')
    xml = original.decode('utf-8')
    marker = '            <dynamic-safety-source\n                id="AndroidWorkPolicyInfo"'
    if xml.count(marker) != 1 or 'id="AdvancedProtection"' in xml:
        raise ValueError('Unexpected source list')
    addition = f'''            <!-- KILORAY adds the GMS source. All AOSP safety sources are preserved. -->
            <dynamic-safety-source
                id="AdvancedProtection"
                packageName="com.google.android.gms"
                packageCertificateHashes="{GMS_CERT}"
                profile="primary_profile_only"
                initialDisplayState="hidden"
                refreshOnPageOpenAllowed="true"/>
'''
    result = xml.replace(marker, addition + marker).encode('utf-8')
    if result.replace(addition.encode('utf-8'), b'', 1) != original:
        raise ValueError('An existing AOSP setting changed')
    ET.fromstring(result)
    tools = sdk / 'build-tools/36.1.0'
    aapt = tools / 'aapt2'
    signer = tools / 'apksigner'
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        config = d / CONFIG
        config.parent.mkdir(parents=True)
        config.write_bytes(result)

        def run(*args):
            subprocess.run(args, cwd=d, check=True)

        run(aapt, 'compile', '--dir', 'res', '-o', 'compiled.zip')
        run(aapt, 'link', '-I', sdk / 'platforms/android-36.1/android.jar', '--manifest',
            ROOT / 'AndroidManifest.xml', '--no-resource-deduping', '--no-resource-removal',
            '-o', 'unsigned.apk', 'compiled.zip')
        run(tools / 'zipalign', '-p', '4', 'unsigned.apk', 'aligned.apk')
        # Disposable build key for a system resource overlay. No executable code.
        (d / 'keypass').write_text(secrets.token_hex(32))
        run('keytool', '-genkeypair', '-alias', 'overlay', '-keystore', 'resources.p12',
            '-keyalg', 'RSA', '-keysize', '3072', '-storetype', 'PKCS12', '-storepass:file',
            'keypass', '-keypass:file', 'keypass', '-dname', 'CN=KILORAY Resources', '-validity', '7300')
        run(signer, 'sign', '--ks', 'resources.p12', '--ks-pass', 'file:keypass',
            '--v4-signing-enabled', 'false', '--out', 'overlay.apk', 'aligned.apk')
        run(signer, 'verify', '--min-sdk-version', '33', '--max-sdk-version', '36', 'overlay.apk')
        # AAPT2 can strip the version qualifier when minSdkVersion is 36.
        # The file path alone is not proof that the overlay outranks the base.
        table = subprocess.check_output([aapt, 'dump', 'resources', 'overlay.apk'], cwd=d, text=True)
        if not re.search(r'raw/safety_center_config\s+\(v36\) \(file\) ' + re.escape(CONFIG), table):
            raise ValueError('Missing v36 qualifier in the resource table')
        with zipfile.ZipFile(d / 'overlay.apk') as apk:
            if any(name.endswith(('.dex', '.so')) for name in apk.namelist()):
                raise ValueError('Overlay contains code')
            if apk.read(CONFIG) != result:
                raise ValueError('Safety Center configuration was modified during packaging')
        blob = (d / 'overlay.apk').read_bytes()
        (ROOT / 'KiloraySafetyCenter.apk').write_bytes(blob)
        print('SHA256', hashlib.sha256(blob).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('sdk', type=Path)
    args = parser.parse_args()
    build(args.source, args.sdk.resolve())
