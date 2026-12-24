import os
import pathlib
import tempfile
import unittest
from host_services import PortRegistry, ios_relay_binary


class PortRegistryTests(unittest.TestCase):
    def test_new_android_slots_avoid_all_three_ios_ranges(self):
        registry = PortRegistry(':memory:')
        self.addCleanup(registry.db.close)
        ports = [p for i in range(400) for p in registry.ports('KILO%020X' % i)]
        self.assertEqual(len(set(ports)), 1200)
        for first in (18400, 19400, 20400):
            self.assertFalse(set(ports).intersection(range(first, first + 600)))

    def test_instance_ports_survive_restart_and_are_never_reassigned(self):
        with tempfile.TemporaryDirectory() as directory:
            file = pathlib.Path(directory) / 'ports.sqlite'
            registry = PortRegistry(file)
            one = 'KILO' + 'A' * 20
            two = 'KILO' + 'B' * 20
            first = registry.ports(one)
            registry.db.close()
            registry = PortRegistry(file)
            self.assertEqual(registry.ports(one), first)
            self.assertFalse(set(registry.ports(two)) & set(first))
            with self.assertRaises(ValueError):
                registry.ports('../../another-device')
            registry.db.close()

    def test_ios_relay_binary_selection_and_node_rollback(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = pathlib.Path(directory) / 'kiloray-relay'
            fake.write_text('#!/bin/sh\nexit 0\n')
            fake.chmod(0o755)
            prev_bin = os.environ.get('KILORAY_RUST_RELAY_BIN')
            prev_eng = os.environ.get('KILORAY_RELAY_ENGINE')
            try:
                os.environ['KILORAY_RUST_RELAY_BIN'] = str(fake)
                os.environ.pop('KILORAY_RELAY_ENGINE', None)
                self.assertEqual(ios_relay_binary(), str(fake))
                os.environ['KILORAY_RELAY_ENGINE'] = 'node'
                self.assertIsNone(ios_relay_binary())
            finally:
                if prev_bin is None:
                    os.environ.pop('KILORAY_RUST_RELAY_BIN', None)
                else:
                    os.environ['KILORAY_RUST_RELAY_BIN'] = prev_bin
                if prev_eng is None:
                    os.environ.pop('KILORAY_RELAY_ENGINE', None)
                else:
                    os.environ['KILORAY_RELAY_ENGINE'] = prev_eng
