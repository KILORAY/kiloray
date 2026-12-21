"""Attended device bridge. No live credentials, networks or hardware."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

SDK = Path(__file__).resolve().parents[1] / 'plugin-sdk'
spec = importlib.util.spec_from_file_location('client_bridge', SDK / 'hosted.py')
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class HostBridgeTests(unittest.TestCase):
    def setUp(self):
        self.device = Mock(created='generation')
        self.device.action.return_value = {'level': 82}
        self.job = dict(run='b'*64, seq=1, op='battery', args=[])
        self.manifest = json.loads((SDK / 'examples/battery-check/manifest.json').read_text())

    def execute(self):
        return bridge.execute('a'*64, 'KILO'+'C'*20, self.manifest, self.device, lambda: None)

    def test_result(self):
        with patch.object(bridge,'post',side_effect=[self.job, {'result':82}]) as http:
            self.assertEqual(self.execute(),82)
            self.device.action.assert_called_once_with('battery',[])
            self.device.close.assert_called_once()
            self.assertEqual(http.call_args.kwargs, dict(run='b'*64,seq=1,value={'level':82}))
            self.assertNotIn('KILO',str(http.call_args_list))

    def test_no_replay(self):
        with patch.object(bridge,'post',side_effect=[self.job, self.job, {}]):
            with self.assertRaises(ValueError):
                self.execute()
            self.device.action.assert_called_once()
            self.device.close.assert_called_once()

    def test_permissions_and_shape(self):
        for patch_job in [dict(op='open',args=['com.example']), dict(op='result'), dict(args=['extra'])]:
            with patch.object(bridge,'post',side_effect=[dict(self.job,**patch_job), {}]):
                with self.assertRaises(ValueError):
                    self.execute()
                self.device.action.assert_not_called()

    def test_local_identity(self):
        with self.assertRaises(ValueError):
            bridge.control('/api/instances')
