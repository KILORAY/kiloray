import unittest
from types import SimpleNamespace
from adi_api import expand_partition_identity, identity_key, PARTITIONS
from sim_api import build_sim_identity, _luhn_check_digit
from initialization import Initialization


class RealismHardeningTests(unittest.TestCase):
    def test_partition_identity_expansion_eliminates_test_keys_and_aligns_partitions(self):
        base = {
            'ro.product.brand': 'Xiaomi',
            'ro.product.manufacturer': 'Xiaomi',
            'ro.product.model': '25019PNF3C',
            'ro.product.name': 'xuanyuan',
            'ro.product.device': 'xuanyuan',
            'ro.build.fingerprint': 'Xiaomi/xuanyuan/xuanyuan:16/BP2A.250605.031.A3/OS3.0.3.0.WOACNXM:user/release-keys',
            'ro.build.tags': 'release-keys',
            'ro.build.type': 'user',
            'ro.build.id': 'BP2A.250605.031.A3',
            'ro.build.version.incremental': 'OS3.0.3.0.WOACNXM',
        }
        out = expand_partition_identity(base, 'KILO' + 'A' * 20)
        for part in PARTITIONS:
            self.assertEqual(out[f'ro.{part}.build.fingerprint'], base['ro.build.fingerprint'])
            self.assertEqual(out[f'ro.{part}.build.tags'], 'release-keys')
            self.assertEqual(out[f'ro.{part}.build.type'], 'user')
            self.assertEqual(out[f'ro.product.{part}.model'], '25019PNF3C')
        self.assertEqual(out['ro.product.board'], 'xuanyuan')
        self.assertEqual(out['ro.board.platform'], 'xuanyuan')
        self.assertEqual(out['ro.boot.verifiedbootstate'], 'green')
        self.assertEqual(out['ro.boot.flash.locked'], '1')
        self.assertEqual(out['ro.boot.vbmeta.device_state'], 'locked')
        self.assertEqual(len(out['ro.serialno']), 12)
        self.assertEqual(out['ro.serialno'], out['ro.boot.serialno'])
        self.assertTrue(identity_key('ro.odm.build.fingerprint'))
        self.assertTrue(identity_key('ro.product.board'))
        self.assertTrue(identity_key('ro.board.platform'))
        # Virtual devices without ro.build.fingerprint are untouched
        self.assertEqual(expand_partition_identity({'ro.product.model': 'Test'}, 'KILO' + 'A' * 20),
                         {'ro.product.model': 'Test'})

    def test_sim_identity_uses_real_carriers_and_valid_luhn_digits(self):
        cases = [
            ('+14155550199', '310260', 'us', 'T-Mobile'),
            ('+8613800138000', '46000', 'cn', 'China Mobile'),
            ('+447911123456', '23430', 'gb', 'EE'),
            ('+819012345678', '44010', 'jp', 'NTT DOCOMO'),
        ]
        for phone, mccmnc, iso, alpha in cases:
            fields, profile = build_sim_identity(phone, 987654321012345)
            self.assertEqual(fields[0], phone)
            self.assertEqual(len(fields[1]), 15)
            self.assertTrue(fields[1].startswith(mccmnc))
            self.assertFalse(fields[1].startswith('00101'))
            self.assertEqual(len(fields[2]), 20)
            self.assertEqual(fields[2][-1], _luhn_check_digit(fields[2][:-1]))
            self.assertEqual(len(fields[3]), 15)
            self.assertEqual(fields[3][-1], _luhn_check_digit(fields[3][:-1]))
            self.assertEqual(profile['iso'], iso)
            self.assertEqual(profile['alpha'], alpha)

    def test_realistic_battery_fixes_synthetic_zero_and_12v_defaults(self):
        cmds = []
        bat_raw = {'val': '  present: false\n  level: 0\n  status: 1\n  voltage: 0\n'}
        def fake_text(_id, cmd):
            if cmd == 'dumpsys battery':
                return bat_raw['val']
            cmds.append(cmd)
            return ''
        init = object.__new__(Initialization)
        init.android = SimpleNamespace(text=fake_text)
        init._ensure_realistic_battery('KILO' + 'A' * 20)
        self.assertEqual(len(cmds), 1)
        self.assertIn('dumpsys battery unplug', cmds[0])
        self.assertIn('set present 1', cmds[0])
        self.assertIn('set status 3', cmds[0])

        # Already realistic battery should not be touched
        cmds.clear()
        bat_raw['val'] = '  present: true\n  level: 78\n  status: 3\n  voltage: 4100\n'
        init._ensure_realistic_battery('KILO' + 'A' * 20)
        self.assertEqual(cmds, [])

    def test_ops_api_app_hide_root_app_and_ip_geo(self):
        import tempfile, pathlib
        from ops_api import OpsAPI
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            def fake_text(_id, cmd):
                calls.append(cmd)
                if cmd == 'pm list packages -u --user 0':
                    return 'package:com.a\npackage:com.hidden\n'
                if cmd == 'pm list packages --user 0':
                    return 'package:com.a\n'
                if 'ipinfo.io' in cmd:
                    return '{"ip":"1.2.3.4","country":"US","region":"CA","city":"LA","timezone":"America/Los_Angeles","org":"AS1"}'
                return 'Package com.a new hidden state: true'
            gw = SimpleNamespace(
                identity_file=pathlib.Path(tmp) / 'id',
                legacy=SimpleNamespace(ids=lambda x: x),
                android=SimpleNamespace(
                    text=fake_text,
                    package=lambda p: p,
                    quote=lambda s: f"'{s}'",
                    ensure_network_tools=lambda _id: '/data/local/tmp/curl',
                ),
            )
            ops = OpsAPI(gw)
            did = 'KILO' + 'A' * 20
            r_get = ops.handle('GET', f'/android_api/v1/app_hide/{did}', {}, {}, '127.0.0.1')
            self.assertEqual(r_get['data']['hidden_packages'], ['com.hidden'])
            r_hide = ops.handle('POST', '/android_api/v1/app_hide', {'db_ids': [did], 'packages': ['com.a'], 'hide': True}, {}, '127.0.0.1')
            self.assertEqual(r_hide['code'], 200)
            r_root = ops.handle('POST', '/android_api/v1/root_app', {'db_ids': [did], 'hide_su': True}, {}, '127.0.0.1')
            self.assertEqual(r_root['code'], 200)
            self.assertTrue(r_root['data']['results'][did]['su_hidden_from_apps'])


if __name__ == '__main__':
    unittest.main()
