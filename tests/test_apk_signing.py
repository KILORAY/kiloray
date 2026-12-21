import unittest
from apk_signing import verified_signer


class ApkSigningTests(unittest.TestCase):
    def test_sdk_ranges_select_the_rotated_android16_signer_and_ignore_source_stamp(self):
        old, new, stamp = 'a' * 64, 'b' * 64, 'c' * 64
        output = ('V3.0 Signer: (minSdkVersion=24, maxSdkVersion=32) certificate SHA-256 digest: ' + old + '\n'
                  'V3.1 Signer: (minSdkVersion=33, maxSdkVersion=2147483647) certificate SHA-256 digest: ' + new + '\n'
                  'Source Stamp Signer: certificate SHA-256 digest: ' + stamp)
        self.assertEqual(verified_signer(output, 36), new)
        self.assertEqual(verified_signer(output, 32), old)

    def test_v3_without_a_sdk_range_is_a_valid_verified_signer(self):
        digest = 'd' * 64
        self.assertEqual(verified_signer('V3.0 Signer: certificate SHA-256 digest: ' + digest, 36), digest)
        self.assertEqual(verified_signer('Signer #1 certificate SHA-256 digest: ' + digest, 36), digest)

    def test_unknown_labels_multiple_signers_and_out_of_range_signers_are_rejected(self):
        for output in [
            'Source Stamp Signer: certificate SHA-256 digest: ' + 'a' * 64,
            'Signer #1 certificate SHA-256 digest: ' + 'a' * 64 + '\nSigner #2 certificate SHA-256 digest: ' + 'b' * 64,
            'V3.0 Signer: (minSdkVersion=24, maxSdkVersion=32) certificate SHA-256 digest: ' + 'a' * 64,
            'V3.0 Signer: certificate SHA-256 digest: truncated',
        ]:
            with self.subTest(output=output), self.assertRaises(RuntimeError):
                verified_signer(output, 36)


if __name__ == '__main__':
    unittest.main()
