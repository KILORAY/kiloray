"""Offline multi-device tests using a Docker process double, no real host required."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from engine import Docker, Fault, Platform
from host_resources import ACTIVE_CPU_SHARES, DEEP_IDLE_CPU_SHARES, IDLE_CPU_SHARES
from test_platform import EngineDouble


class BatchEngine(EngineDouble):
    inspect_states = Docker.inspect_states

    def __init__(self):
        super().__init__()
        self.info_count = 0
        self.before_update = None

    def info(self):
        self.info_count += 1
        return dict(super().info(), NCPU=4)

    def run(self, args, timeout=25):
        if args[0] == 'inspect':
            self.calls.append(args)
            # Return in reverse order to catch association by position.
            return '\n'.join(json.dumps(dict(self.inspect(n), Name='/' + n))
                             for n in reversed(args[args.index('--format') + 2:]))
        if args[0] == 'update':
            self.calls.append(args)
            if self.before_update:
                self.before_update()
            for target in args[5:]:
                c = next(c for c in self.containers.values() if c['Id'] == target)
                c['HostConfig']['CpuShares'] = int(args[4])
            return ''
        if args[0] == 'stop' and len(args) > 4:
            self.calls.append(args)
            for target in args[3:]:
                c = next(c for c in self.containers.values() if c['Id'] == target)
                c['State'] = {'Running': False, 'Status': 'exited'}
            return ''
        result = super().run(args, timeout)
        if args[0] == 'create':
            name = args[args.index('--name') + 1]
            c = self.containers[name]
            c['Id'] = hashlib.sha256(name.encode()).hexdigest()
            c['HostConfig'] = {'CpuShares': ACTIVE_CPU_SHARES}
            return c['Id']
        return result

    def commands(self, operation):
        return [args for args in self.calls if args[0] == operation]


class DensityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.docker = BatchEngine()
        self.app = Platform(folder.name, self.docker, privileged=True)
        self.addCleanup(self.app.db.close)
        self.addCleanup(self.app.ios.db.close)
        self.clock = 100.
        self.app.scheduler.now = lambda: self.clock

    def guests(self, count=2, **spec):
        ids = [self.app.create(spec, f'unit-{n}')['db_id'] for n in range(count)]
        self.docker.calls.clear()
        return ids

    def stream(self, identity, **flags):
        self.app.stream_dir.mkdir(exist_ok=True)
        record = dict(db_id=identity, created=self.app.row(identity)['created'], listening=True,
                      updated_at=time.time() * 1000, control_active=True)
        record.update(flags)
        (self.app.stream_dir / (identity + '.json')).write_text(json.dumps(record))

    def idle_callbacks(self):
        self.app.scheduler.on_deep_idle = sleep = Mock()
        self.app.scheduler.on_wake = wake = Mock()
        return sleep, wake

    def cid(self, identity):
        return self.docker.containers['kiloray-' + identity]['Id']

    def shares(self, identity):
        return self.docker.containers['kiloray-' + identity]['HostConfig']['CpuShares']

    def test_parallel_host_refresh_single_info_without_caching_admission_or_failures(self):
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda i: self.app.host_metrics() if i % 2 else self.app.diagnostics(), range(12)))
        self.assertEqual(self.docker.info_count, 1)
        self.assertEqual(results[1]['active_instances'], 0)
        self.app.scheduler.touch('guest')
        self.assertEqual(self.app.host_metrics()['active_instances'], 1)
        self.docker.unavailable = True
        with self.assertRaises(Fault):
            self.app.create({}, 'must-revalidate')
        self.assertFalse(self.app.diagnostics()['docker']['available'])
        self.docker.unavailable = False
        self.assertTrue(self.app.diagnostics()['docker']['available'])

    def test_32_running_guests_single_preflight_then_two_delete_checks(self):
        ids = self.guests(32)
        self.assertEqual(self.app.action('run', ids)['count'], 32)
        self.assertEqual(len(self.docker.commands('inspect')), 1)
        self.docker.calls.clear()
        self.assertEqual(self.app.action('delete', ids)['count'], 32)
        self.assertEqual(len(self.docker.commands('inspect')), 2)
        self.assertFalse(self.docker.containers)

    def test_delete_reconciles_timed_out_stop_before_removing_exact_containers(self):
        ids = self.guests()
        run = self.docker.run
        def timeout(args, timeout=25):
            result = run(args, timeout)
            if args[0] == 'stop':
                raise Fault('Docker result unknown', 504)
            return result
        self.docker.run = timeout
        self.assertEqual(self.app.action('delete', ids)['count'], 2)
        self.assertEqual(len(self.docker.commands('stop')), 1)
        self.assertEqual(len(self.docker.commands('rm')), 2)
        self.assertFalse(self.docker.containers)

    def test_delete_refuses_unconfirmed_stop_after_timeout(self):
        ids = self.guests()
        run = self.docker.run
        def timeout(args, timeout=25):
            if args[0] == 'stop':
                raise Fault('Docker result unknown', 504)
            return run(args, timeout)
        self.docker.run = timeout
        with self.assertRaisesRegex(Fault, 'did not stop'):
            self.app.action('delete', ids)
        self.assertFalse(self.docker.commands('rm'))
        self.assertEqual(len(self.docker.containers), 2)

    def test_delete_refuses_replaced_container_after_stop_timeout(self):
        ids = self.guests()
        run = self.docker.run
        def timeout(args, timeout=25):
            result = run(args, timeout)
            if args[0] == 'stop':
                self.docker.containers['kiloray-' + ids[-1]]['Id'] = 'c' * 64
                raise Fault('Docker result unknown', 504)
            return result
        self.docker.run = timeout
        with self.assertRaisesRegex(Fault, 'did not stop'):
            self.app.action('delete', ids)
        self.assertFalse(self.docker.commands('rm'))

    def test_batch_rejects_foreign_target_before_side_effects(self):
        ids = self.guests()
        self.docker.containers['kiloray-' + ids[-1]]['Config']['Labels']['kiloray.id'] = ids[0]
        with self.assertRaisesRegex(Fault, 'ownership'):
            self.app.action('delete', ids)
        self.assertEqual([cmd[0] for cmd in self.docker.calls], ['inspect'])

    def test_batch_rejects_malformed_or_incomplete_receipt(self):
        ids = self.guests()
        for fake in ('', '{', '{"Name":""}', 'null'):
            self.docker.run = Mock(return_value=fake)
            with self.assertRaises(Fault) as caught:
                self.app.action('delete', ids)
            self.assertEqual(caught.exception.code, 502)
            self.docker.run.assert_called_once()

    def test_dashboard_screenshots_stay_idle_and_only_current_foreground_gets_restored(self):
        ids = self.guests(32)
        self.app.reconcile_resources()
        self.clock += 120
        self.app.shell(ids[0], 'screencap -p | base64')
        self.clock += 61
        self.stream(ids[1], created='old')
        self.stream(ids[2], updated_at=0)
        self.stream(ids[3], listening=False)
        self.stream(ids[4], control_active=False, main_active=True, preview_active=True)
        self.docker.calls.clear()
        self.app.reconcile_resources()
        self.assertEqual(self.app.scheduler.metrics()['throttled_instances'], 32)
        self.assertEqual([c[0] for c in self.docker.calls], ['inspect', 'update'])
        self.assertEqual(len(self.docker.commands('update')[0][5:]), 32)
        self.docker.calls.clear()
        self.app.reconcile_resources()
        self.assertEqual(self.docker.calls, [])
        self.stream(ids[5])
        self.app.reconcile_resources()
        self.assertEqual(self.app.scheduler.metrics()['throttled_instances'], 31)
        self.assertEqual(self.docker.commands('update')[0][-1], self.docker.inspect('kiloray-' + ids[5])['Id'])
        self.app.shell(ids[0], 'input keyevent 3')
        self.assertEqual(self.app.scheduler.metrics()['throttled_instances'], 30)

    def test_visible_wall_stays_light_for_90_seconds_without_foreground_quota(self):
        sleep, wake = self.idle_callbacks()
        snapshot, preview, main, old, expired, offline, wrong = ids = self.guests(7)
        self.app.reconcile_resources()
        self.clock += 180
        self.app.reconcile_resources()
        self.assertEqual({self.shares(i) for i in ids}, {IDLE_CPU_SHARES})

        self.clock += 119
        self.app.shell(snapshot, 'screencap -p | base64')
        self.stream(preview, control_active=False, preview_active=True)
        self.stream(main, control_active=False, main_active=True)
        self.stream(old, control_active=False, preview_active=True, created='previous')
        self.stream(expired, control_active=False, main_active=True, updated_at=0)
        self.stream(offline, control_active=False, main_active=True, listening=False)
        self.stream(wrong, control_active=False, preview_active=True, db_id=main)
        self.app.reconcile_resources()
        sleep.assert_not_called()
        # The fake monotonic clock does not age wall-clock relay files.
        for identity in (preview, main):
            self.stream(identity, control_active=False)
        self.clock += 2
        self.app.reconcile_resources()
        self.assertEqual({self.shares(i) for i in (snapshot, preview, main)}, {IDLE_CPU_SHARES})
        self.assertEqual({self.shares(i) for i in (old, expired, offline, wrong)}, {DEEP_IDLE_CPU_SHARES})
        self.assertCountEqual([c.args[0] for c in sleep.call_args_list],
                              [self.cid(i) for i in (old, expired, offline, wrong)])
        self.clock += 87
        self.app.reconcile_resources()
        self.assertEqual(sleep.call_count, 4)
        self.clock += 2
        self.app.reconcile_resources()
        self.assertEqual({self.shares(i) for i in ids}, {DEEP_IDLE_CPU_SHARES})
        self.assertCountEqual([c.args[0] for c in sleep.call_args_list], [self.cid(i) for i in ids])
        wake.assert_not_called()

    def test_first_deep_snapshot_wakes_before_capture_without_interactive_promotion(self):
        sleep, wake = self.idle_callbacks()
        identity, = self.guests(1)
        cid = self.cid(identity)
        self.app.reconcile_resources()
        self.clock += 301
        self.app.reconcile_resources()
        sleep.assert_called_once_with(cid)
        self.docker.calls.clear()
        captures_at_wake = []
        wake.side_effect = lambda _: captures_at_wake.append(len(self.docker.commands('exec')))
        self.app.shell(identity, 'screencap -p | base64')
        wake.assert_called_once_with(cid)
        self.assertEqual(captures_at_wake, [0])
        self.assertEqual(self.docker.commands('exec')[0][1], cid)
        self.app.shell(identity, 'screencap -p | base64')
        self.app.reconcile_resources()
        self.assertEqual(self.shares(identity), IDLE_CPU_SHARES)
        self.clock += 75
        self.app.shell(identity, 'screencap -p | base64')
        self.clock += 20
        self.app.reconcile_resources()
        self.assertEqual(self.shares(identity), IDLE_CPU_SHARES)
        self.assertTrue(all(int(c[4]) == IDLE_CPU_SHARES for c in self.docker.commands('update')))
        wake.assert_called_once_with(cid)
        self.clock += 71
        self.app.reconcile_resources()
        self.assertEqual(self.shares(identity), DEEP_IDLE_CPU_SHARES)
        self.assertEqual(sleep.call_count, 2)

    def test_cold_scheduler_wakes_only_verified_preview_and_snapshot_once(self):
        sleep, wake = self.idle_callbacks()
        preview, snapshot, hidden = self.guests(3)
        row = self.app.row(preview)
        for container in self.docker.containers.values():
            container['HostConfig']['CpuShares'] = DEEP_IDLE_CPU_SHARES
        for generation, port in [('previous', row['port']), (row['created'], row['port'] + 1)]:
            with self.assertRaises(Fault):
                self.app.activate_stream(preview, generation, port, preview=True)
        wake.assert_not_called()
        self.assertFalse(self.docker.commands('update'))

        def subscribe():
            self.app.activate_stream(preview, row['created'], row['port'], preview=True)
        subscribe()
        wake.assert_called_once_with(self.cid(preview))
        subscribe()
        self.app.shell(snapshot, 'screencap -p | base64')
        self.assertEqual(wake.call_count, 2)
        self.assertEqual(wake.call_args.args, (self.cid(snapshot),))
        self.app.reconcile_resources()
        subscribe()
        self.app.reconcile_resources()
        self.assertEqual(self.shares(preview), IDLE_CPU_SHARES)
        self.assertEqual(self.shares(snapshot), IDLE_CPU_SHARES)
        self.assertEqual(self.shares(hidden), DEEP_IDLE_CPU_SHARES)
        self.assertTrue(all(int(c[4]) == IDLE_CPU_SHARES for c in self.docker.commands('update')))
        sleep.assert_not_called()
        self.app.activate_stream(preview, row['created'], row['port'])
        self.assertEqual(self.shares(preview), ACTIVE_CPU_SHARES)
        self.assertEqual(wake.call_count, 2)

    def test_current_control_heartbeat_wakes_a_deep_guest_and_restores_full_quota(self):
        sleep, wake = self.idle_callbacks()
        identity, = self.guests(1)
        self.app.reconcile_resources()
        self.clock += 301
        self.app.reconcile_resources()
        sleep.assert_called_once_with(self.cid(identity))
        self.stream(identity, created='previous')
        self.app.reconcile_resources()
        self.assertEqual(self.shares(identity), DEEP_IDLE_CPU_SHARES)
        wake.assert_not_called()
        self.stream(identity)
        self.app.reconcile_resources()
        self.app.reconcile_resources()
        self.assertEqual(self.shares(identity), ACTIVE_CPU_SHARES)
        wake.assert_called_once_with(self.cid(identity))

    def test_first_stream_requests_its_quota_before_next_watchdog_tick(self):
        identity, = self.guests(1)
        view = self.app.inventory()['list'][0]
        self.app.reconcile_resources()
        self.clock += 181
        self.app.reconcile_resources()
        with self.assertRaises(Fault):
            self.app.activate_stream(identity, 'old-generation', view['adb_port'])
        self.assertEqual(self.app.scheduler.metrics()['throttled_instances'], 1)
        current = self.app.activate_stream(identity, view['created'], view['adb_port'])
        self.assertEqual(current['state'], 'running')
        self.assertEqual(self.app.scheduler.metrics()['throttled_instances'], 0)

    def test_stream_burst_gets_bounded_hints_without_blocking_normal_starts(self):
        ids = self.guests(10)
        rows = {row['db_id']: row for row in self.app.inventory()['list']}

        def slot(identity, stagger=True):
            row = rows[identity]
            view = self.app.activate_stream(identity, row['created'], row['adb_port'], stagger=stagger)
            return view.get('start_delay_ms')

        with patch('engine.time.monotonic', return_value=100.) as clock:
            self.assertIsNone(slot(ids[0], False))
            self.assertEqual([slot(i) for i in ids], [0, 0, 500, 1000, 1500, 2000, 2500, 3000, 3000, 3000])
            clock.return_value = 110.
            self.assertEqual(slot(ids[-1]), 0)

    def test_restarted_scheduler_keeps_inactive_guests_idle(self):
        ids = self.guests()
        for c in self.docker.containers.values():
            c['HostConfig']['CpuShares'] = IDLE_CPU_SHARES
        self.stream(ids[0])
        self.app.reconcile_resources()
        self.assertEqual(self.app.scheduler.throttled, {ids[1]})
        self.assertEqual(len(self.docker.commands('update')), 1)

    def test_recreated_guest_does_not_inherit_previous_generation_throttle(self):
        identity, = self.guests(1)
        self.app.reconcile_resources()
        self.clock += 190
        self.app.reconcile_resources()
        self.assertIn(identity, self.app.scheduler.throttled)
        self.app.recreate(identity)
        self.assertNotIn(identity, self.app.scheduler.last_active)
        self.app.reconcile_resources()
        self.assertNotIn(identity, self.app.scheduler.throttled)

    def test_partial_update_is_reconciled_and_touch_wins_idle_race(self):
        ids = self.guests()
        self.app.reconcile_resources()
        self.clock += 190
        self.docker.before_update = Mock(side_effect=Fault('lost receipt'))
        self.app.reconcile_resources()
        self.assertEqual(self.app.scheduler.throttled, set())

        def touch_during_update():
            self.docker.before_update = None
            self.app.shell(ids[0], 'input keyevent 3')
        self.docker.before_update = touch_during_update
        self.app.reconcile_resources()
        self.assertEqual(self.app.scheduler.throttled, {ids[1]})
        self.assertEqual(self.docker.inspect('kiloray-' + ids[0])['HostConfig']['CpuShares'], ACTIVE_CPU_SHARES)

    def test_framework_monitor_batches_due_checks(self):
        ids = self.guests(32, auto_recover=True, framework_recover=True)
        for container in self.docker.containers.values():
            container['State']['StartedAt'] = 'boot'
        self.app.reconcile_resources()
        self.app._framework_status = Mock(return_value='healthy')
        self.docker.calls.clear()
        self.app.recover_exited()
        self.assertEqual(self.app._framework_status.call_count, len(ids))
        self.assertEqual([a[0] for a in self.docker.calls], ['ps', 'inspect'])
        self.app.recover_exited()
        self.assertEqual(len(self.docker.commands('inspect')), 1)


def benchmark_inspect():
    """Time a local Docker CLI against an isolated, read-only Unix socket fixture."""
    import os
    import re
    import socketserver
    import statistics
    import threading
    from http.server import BaseHTTPRequestHandler
    from unittest.mock import patch
    from urllib.parse import urlsplit

    names = [f'kiloray-KILO{i:020d}' for i in range(32)]
    fixtures = {name: dict(Id=hashlib.sha256(name.encode()).hexdigest(), Name='/' + name,
                           State=dict(Running=True, Status='running', StartedAt='2026-12-01T00:00:00Z'),
                           Config=dict(Labels={'kiloray.owner': 'fixture', 'kiloray.id': name}),
                           HostConfig=dict(CpuShares=IDLE_CPU_SHARES)) for name in names}

    class ReadOnlyFixture(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = re.sub(r'^/v[.0-9]+/', '/', urlsplit(self.path).path)
            if path == '/_ping':
                body = b'OK'
            elif path.startswith('/containers/') and path.split('/')[2] in fixtures:
                body = json.dumps(fixtures[path.split('/')[2]]).encode()
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('API-Version', '1.51')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

    with tempfile.TemporaryDirectory() as temp:
        env = {key: value for key, value in os.environ.items() if not key.startswith('DOCKER_')}
        env['DOCKER_CONFIG'] = temp
        socket = os.path.join(temp, 'mock.sock')
        with patch.dict(os.environ, env, clear=True), socketserver.UnixStreamServer(socket, ReadOnlyFixture) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            docker = Docker(socket)
            try:
                assert docker.inspect_states(names) == fixtures
                for label, measure in [('serial', lambda: [docker.inspect(n) for n in names]),
                                       ('batch', lambda: docker.inspect_states(names))]:
                    timings = []
                    for _ in range(3):
                        start = time.perf_counter()
                        response = measure()
                        assert len(response) == len(names)
                        timings.append(round(1000 * (time.perf_counter() - start), 1))
                    print(f'{label} | 32 simulated containers, Docker CLI | ms {timings} | median {statistics.median(timings)}')
            finally:
                server.shutdown()


if __name__ == '__main__':
    import sys
    if sys.argv[1:] == ['--benchmark']:
        benchmark_inspect()
    else:
        unittest.main()
