import base64
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('stability', Path(__file__).resolve().parents[1] / 'tools' / 'verify-android-stability.py')
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)


class StabilityTest(unittest.TestCase):
    def test_host_mismatch_is_rejected_before_connecting(self):
        code = 'kiloray1.' + base64.urlsafe_b64encode(b'{"host":"test.invalid"}').decode().rstrip('=')
        with self.assertRaisesRegex(ValueError, 'host mismatch'):
            monitor.client(code, 'different.invalid')

    def samples(self, change=None):
        frame = -1

        def read(path, payload=None):
            nonlocal frame
            if path == '/v1/systeminfo':
                frame += 1
                if frame == 1 and change == 'timeout':
                    raise TimeoutError('private')
                return dict(mem_available=2000, oom_kill=int(change == 'oom' and frame == 1))
            affected = change if frame == 1 else None
            if path.endswith('get_db'):
                return dict(list=[dict(db_id='a', created='2' if affected == 'generation' else '1',
                                       state='running', stream_ready=affected != 'stream')])
            if path.endswith('rom_status/a'):
                return dict(ready=True, db_id='a')
            self.assertEqual(path, '/android_api/v2/a/system/shell')
            self.assertEqual(payload, dict(command=monitor.PROBE))
            if affected == 'empty':
                return None
            return dict(exit_code=0, stdout='1\r\n10-21\r\n12-23\r\n13-' + ('25' if affected == 'pid' else '24'))

        buf = io.StringIO()
        with patch.object(monitor.time, 'monotonic', side_effect=[0, 0, 0, 5, 5, 10, 10]), \
                patch.object(monitor.time, 'sleep'), redirect_stdout(buf):
            rc = monitor.run(read, ['a'], 10, 5)
        self.assertNotIn('private', buf.getvalue())
        first, second, last, summary = map(json.loads, buf.getvalue().splitlines())
        self.assertEqual(summary['samples'], 3)
        self.assertEqual(summary['failed_samples'], int(bool(change)))
        self.assertEqual(rc, int(bool(change)))
        self.assertEqual(summary['passed'], not change)
        self.assertEqual(first['errors'], [])
        self.assertEqual(last['errors'], [])
        return second['errors']

    def test_stable_processes(self):
        self.assertEqual(self.samples(), [])

    def test_passive_sampling_never_probes_the_guest_or_substitutes_unknown_as_zero(self):
        counter = iter(range(1, 21))
        def read(path, payload=None):
            if path == '/v1/systeminfo':
                return dict(cpu_percent=next(counter), mem_available=2000, oom_kill=0)
            self.assertEqual(path, '/container_api/v1/get_db')
            return dict(list=[dict(db_id='a', created='1', state='running', relay_ready=True,
                                   stream_ready=False, main_active=False, preview_active=True)])
        buf = io.StringIO()
        ticks = [0] + [v for i in range(20) for v in [i * 5, i * 5]]
        with patch.object(monitor.time, 'monotonic', side_effect=ticks), patch.object(monitor.time, 'sleep'), redirect_stdout(buf):
            self.assertEqual(monitor.run(read, ['a'], 95, 5, passive=True), 0)
        summary = json.loads(buf.getvalue().splitlines()[-1])
        self.assertEqual(summary['scope'], 'inventory_only')
        metrics = summary['host_metrics']
        self.assertEqual(metrics['cpu_percent'], dict(n=20, min=1, p95=19, max=20))
        self.assertEqual(metrics['preview_sessions']['max'], 1)
        self.assertEqual(metrics['main_streams']['max'], 0)
        self.assertNotIn('swap_free', metrics)

    def test_detects_single_sample_failure_even_after_recovery(self):
        for change, error in [('timeout', 'host_unavailable'), ('empty', 'guest1_unavailable'),
                              ('pid', 'guest1_radio_restarted'), ('oom', 'memory_or_oom'),
                              ('generation', 'guest1_generation_or_state'), ('stream', 'guest1_stream')]:
            with self.subTest(change=change):
                self.assertEqual(self.samples(change), [error])
