import pathlib
import tempfile
import unittest
from host_services import PortRegistry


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
