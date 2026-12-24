import pathlib
import re
import tempfile
import unittest

from adi_api import BUILTIN_REAL_PROFILES, _builtin_entry_to_props, expand_partition_identity
from device_authenticity import (
    DeviceAuthenticityManager,
    add_attestation_layer,
    build_ios_hardware_profile,
    build_pif_json,
    generate_brand_mac,
    validate_keybox_xml,
)


_EC_BEGIN = '-----BEGIN ' + 'EC PRIVATE KEY-----'
_EC_END = '-----END ' + 'EC PRIVATE KEY-----'
_RSA_BEGIN = '-----BEGIN ' + 'RSA PRIVATE KEY-----'
_RSA_END = '-----END ' + 'RSA PRIVATE KEY-----'

SAMPLE_KEYBOX = f"""<?xml version="1.0"?>
<AndroidAttestation>
  <NumberOfKeyboxes>1</NumberOfKeyboxes>
  <Keybox DeviceID="TEST_DEVICE_001">
    <Key algorithm="ecdsa">
      <PrivateKey format="pem">{_EC_BEGIN}
MHcCAQEEIA==
{_EC_END}</PrivateKey>
      <CertificateChain>
        <NumberOfCertificates>3</NumberOfCertificates>
        <Certificate format="pem">-----BEGIN CERTIFICATE-----
MIIB1
-----END CERTIFICATE-----</Certificate>
        <Certificate format="pem">-----BEGIN CERTIFICATE-----
MIIB2
-----END CERTIFICATE-----</Certificate>
        <Certificate format="pem">-----BEGIN CERTIFICATE-----
MIIB3
-----END CERTIFICATE-----</Certificate>
      </CertificateChain>
    </Key>
    <Key algorithm="rsa">
      <PrivateKey format="pem">{_RSA_BEGIN}
MIIE1
{_RSA_END}</PrivateKey>
      <CertificateChain>
        <NumberOfCertificates>3</NumberOfCertificates>
        <Certificate format="pem">-----BEGIN CERTIFICATE-----
MIIC1
-----END CERTIFICATE-----</Certificate>
        <Certificate format="pem">-----BEGIN CERTIFICATE-----
MIIC2
-----END CERTIFICATE-----</Certificate>
        <Certificate format="pem">-----BEGIN CERTIFICATE-----
MIIC3
-----END CERTIFICATE-----</Certificate>
      </CertificateChain>
    </Key>
  </Keybox>
</AndroidAttestation>
"""


class DeviceAuthenticityTests(unittest.TestCase):
    def test_expand_partition_identity_sets_verified_boot_and_vbmeta_digest(self):
        props, _ = _builtin_entry_to_props(BUILTIN_REAL_PROFILES['15'][0], '15')
        expanded = expand_partition_identity(props, 'KILO' + 'A' * 20)
        self.assertEqual(expanded['ro.boot.verifiedbootstate'], 'green')
        self.assertEqual(expanded['ro.boot.flash.locked'], '1')
        self.assertEqual(expanded['ro.boot.vbmeta.device_state'], 'locked')
        self.assertEqual(expanded['ro.product.first_api_level'], '35')
        self.assertRegex(expanded['ro.build.version.security_patch'], r'^\d{4}-\d{2}-\d{2}$')
        self.assertRegex(expanded['ro.boot.vbmeta.digest'], r'^[0-9a-f]{64}$')
        self.assertEqual(expanded['ro.system.build.fingerprint'], expanded['ro.build.fingerprint'])
        self.assertEqual(expanded['ro.vendor.build.fingerprint'], expanded['ro.build.fingerprint'])

    def test_keybox_validation_and_storage(self):
        meta = validate_keybox_xml(SAMPLE_KEYBOX)
        self.assertTrue(meta['valid'])
        self.assertTrue(meta['strong_capable'])
        self.assertEqual(meta['ecdsa']['certificates'], 3)
        self.assertEqual(meta['rsa']['certificates'], 3)

        with tempfile.TemporaryDirectory() as tmp:
            mgr = DeviceAuthenticityManager(pathlib.Path(tmp))
            self.assertFalse(mgr.keybox_status()['installed'])
            saved = mgr.save_keybox(SAMPLE_KEYBOX)
            self.assertTrue(saved['installed'])
            self.assertTrue(mgr.keybox_status()['strong_capable'])
            mgr.delete_keybox()
            self.assertFalse(mgr.keybox_status()['installed'])

        with self.assertRaises(ValueError):
            validate_keybox_xml('<NotAttestation/>')

    def test_pif_and_brand_mac(self):
        props, _ = _builtin_entry_to_props(BUILTIN_REAL_PROFILES['16'][0], '16')
        expanded = expand_partition_identity(props, 'KILO' + 'B' * 20)
        pif = build_pif_json(expanded)
        self.assertEqual(pif['FINGERPRINT'], expanded['ro.build.fingerprint'])
        self.assertEqual(pif['DEVICE_INITIAL_SDK_INT'], '35')
        mac = generate_brand_mac('apple', 'IOS1234567890ABCDEF1234')
        self.assertRegex(mac, r'^[0-9A-F]{2}(:[0-9A-F]{2}){5}$')

    def test_ios_hardware_profile_and_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = DeviceAuthenticityManager(pathlib.Path(tmp))
            iid = 'IOS' + '1' * 20
            before = mgr.audit_ios(iid)
            self.assertEqual(before['score'], 0)
            applied = mgr.apply_ios_hardening(iid, model='iPhone15,2', country='US')
            hw = applied['profile']
            self.assertRegex(hw['serial'], r'^[A-Z0-9]{12}$')
            self.assertRegex(hw['imei'], r'^\d{15}$')
            self.assertEqual(hw['carrier']['mcc'], '310')
            after = mgr.audit_ios(iid)
            self.assertEqual(after['score'], 100)
            self.assertEqual(after['passed'], after['total'])

    def test_add_attestation_layer_all_android_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / 'root'
            mgr = DeviceAuthenticityManager(root)
            mgr.save_keybox(SAMPLE_KEYBOX)
            for ver in ('8', '9', '10', '11', '12', '13', '14', '15', '16'):
                ctx = pathlib.Path(tmp) / f'ctx_{ver}'
                ctx.mkdir()
                (ctx / 'Dockerfile').write_text('FROM redroid/redroid:latest\n', encoding='utf-8')
                meta = add_attestation_layer(root, ctx, android=ver)
                self.assertTrue(meta['enabled'])
                self.assertTrue(meta['has_keybox'])
                self.assertEqual(meta['android'], ver)
                self.assertTrue((ctx / 'kiloray_attest/files/keybox.xml').is_file())
                self.assertTrue((ctx / 'kiloray_attest/files/pif.json').is_file())
                self.assertIn('init.kiloray.attest.rc', (ctx / 'Dockerfile').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
