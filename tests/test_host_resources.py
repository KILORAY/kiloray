"""Offline tests only: synthetic /proc files and isolated Docker doubles."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from engine import Platform, Fault
from host_resources import BootQueue, HostSampler, parse_sample, guest_nameservers
from ops_api import OpsAPI
from test_platform import EngineDouble
from kiloray_gateway import Gateway

COUNTERS = """cpu  10 2 20 300 15 6 8 0 2 0
MemTotal:        8388608 kB
MemAvailable:    3145728 kB
SwapTotal:       4194304 kB
SwapFree:        3145728 kB
0.42 0.43 0.45 1/256 2801
oom_kill 19
cpu  13 2 23 310 19 6 8 0 4 0
"""


class ResourceTests(unittest.TestCase):
    def test_diagnostic_log_reports_admission_failure_without_query_or_credentials(self):
        log = OpsAPI(Mock(identity_file=Path('example/identity.json')))
        reason = '主机内存不足，当前可用 680 MiB，含系统预留需 1536 MiB。'
        log.record_request('POST', '/container_api/v1/run?key=secret', 429, 12, reason)
        log.record_request('POST', '/android_api/v1/proxy_set/device', 502, 14, 'secret')
        log.record_request('GET', '/interface_logs/recent', 200, 2)
        def query(path):
            return log.handle('GET', '/interface_logs/' + path, {}, {}, '127.0.0.1')['data']
        rows = query('recent')['list']
        self.assertEqual(query('stats')['errors'], 2)
        self.assertEqual(len(rows), 2)
        self.assertNotIn('secret', str(rows))
        self.assertEqual(rows[0]['reason'], '代理启动或连接验证失败')
        self.assertEqual(query('detail?id=' + rows[1]['id'])['reason'], reason)

    def test_meter_units_and_two_cpu_samples(self):
        data = parse_sample(COUNTERS, 'linux')
        self.assertEqual(data, dict(metrics_source='linux', cpu_percent=30, load1=.42, oom_kill=19,
            mem_total=8192, mem_available=3072, mem_percent=62.5, swap_total=4096,
            swap_free=3072, swap_percent=25))
        no_swap = COUNTERS.replace('4194304', '0').replace('SwapFree:        3145728', 'SwapFree:        0')
        self.assertIsNone(parse_sample(no_swap, 'linux')['swap_percent'])
        with self.assertRaises(ValueError):
            parse_sample(COUNTERS.replace('8388608', '999'), 'linux')
        self.assertIsNone(parse_sample(COUNTERS.replace('oom_kill 19', ''), 'linux')['oom_kill'])

    def test_mac_uses_only_project_lima_and_caches(self):
        path = Path(__file__).resolve().parents[1] / 'outputs/kiloray-vm/a/sock/docker.sock'
        with patch('host_resources.platform.system', return_value='Darwin'), \
                patch('host_resources.subprocess.run', return_value=Mock(stdout=COUNTERS)) as run:
            sampler = HostSampler(str(path))
            self.assertEqual(sampler.sample()['metrics_source'], 'lima')
            self.assertEqual(sampler.sample()['mem_total'], 8192)
            self.assertEqual(run.call_count, 1)
            self.assertIn('/proc/meminfo', run.call_args.args[0][-1])
            self.assertIn('a', run.call_args.args[0])
            self.assertTrue(run.call_args.kwargs['env']['LIMA_HOME'].endswith('/outputs/kiloray-vm'))
            self.assertEqual(HostSampler('/other/docker.sock').sample(), {})
            self.assertEqual(run.call_count, 1)
            run.side_effect = OSError('vm is off')
            self.assertEqual(sampler.sample(fresh=True), {})

    def test_gateway_keeps_vm_and_storage_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            gw = Gateway('http://127.0.0.1:18194', Path(tmp) / 'id')
            vm = parse_sample(COUNTERS, 'lima')
            vm['architecture'] = 'x86_64'
            storage = dict(total_bytes=100 * 1024 ** 2, used_percent=50)
            gw.call = lambda path: dict(code=200, data=vm if path == '/api/host_metrics' else storage)
            data = gw.handle('GET', '/v1/systeminfo', {}, '127.0.0.1')['data']
            self.assertEqual({k: data[k] for k in vm}, vm)
            self.assertEqual(data['ssd_total'], 100)
            self.assertEqual(data['cpu'], 30)
            self.assertEqual(gw.handle('GET', '/v1/get_hardware_cfg', {}, '127.0.0.1')['data']['architecture'], 'x86_64')

    def test_resolvers_are_reachable_outside_the_host_network_namespace(self):
        upstream = '--upstream--\nnameserver 192.168.5.2\nnameserver 192.168.5.2\n'
        self.assertEqual(guest_nameservers('nameserver 127.0.0.53\n' + upstream), ['192.168.5.2'])
        self.assertEqual(guest_nameservers('nameserver 10.0.0.2 # LAN\n' + upstream), ['10.0.0.2'])
        self.assertEqual(guest_nameservers('nameserver fe80::1\nnameserver localhost\nnameserver 169.254.1.1\n'
                                            'nameserver 0.0.0.0\nnameserver 224.0.0.1\nnameserver 127.0.0.1'), [])

    def test_gms_host_dns_does_not_override_user_dns_or_change_idempotent_intent(self):
        app = Mock()
        app.boots.sampler.nameservers.return_value = ['192.168.5.2']
        default = {'dns': []}
        manual = {'dns': ['10.1.2.3']}
        self.assertEqual(Platform._guest_network(app, default, {}), default)
        with patch('engine.verified_gms_id', return_value='verified'):
            self.assertEqual(Platform._guest_network(app, manual, {}), manual)
            self.assertEqual(Platform._guest_network(app, default, {})['dns'], ['192.168.5.2'])
        self.assertEqual(default, {'dns': []})
        app.boots.sampler.nameservers.assert_called_once()


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.docker = EngineDouble()
        self.app = Platform(folder.name, self.docker, True)
        self.addCleanup(self.app.db.close)
        self.sampler = Mock()
        self.sample = parse_sample(COUNTERS, 'lima')
        self.sampler.sample.side_effect = lambda **kw: self.sample.copy()
        self.app.boots = BootQueue(self.docker, self.sampler, timeout=3)
        self.probing, self.booted = threading.Event(), threading.Event()
        run = self.docker.run
        def execute(args, timeout=25):
            if args[0] == 'exec':
                self.assertEqual(args[-2:], ['/system/bin/getprop', 'sys.boot_completed'])
                self.probing.set()
                return '1\r\n' if self.booted.wait(.25) else '0\n'
            return run(args, timeout)
        self.docker.run = execute

    def create(self, key, **opts):
        return self.app.create(dict(bool_start=False, **opts), key)['db_id']

    def starts(self):
        return [a[-1] for a in self.docker.calls if a[0] in ('start', 'restart')]

    def test_cpu_capacity_is_not_a_low_memory_warning(self):
        self.sample.update(mem_available=1968, cpu_percent=18)
        metrics = self.app.boots.metrics(running_count=8, host_cpus=4)
        self.assertEqual(metrics['recommended_capacity'], 0)
        self.assertEqual(metrics['bottleneck'], 'cpu')
        self.assertEqual(metrics['admission'], 'cpu_limit')

    def test_low_memory_refuses_immediate_or_staged_boot_before_any_creation(self):
        self.sample['mem_available'] = 1024
        self.assertEqual(self.app.host_metrics()['admission'], 'low_memory')
        for params in ({}, {'bool_start': False, 'reserve_start': 1}):
            with self.assertRaises(Fault) as error:
                self.app.create(params, 'low')
            self.assertEqual(error.exception.code, 429)
        self.assertFalse(self.docker.containers)
        identity = self.create('explicitly-stopped')
        with self.assertRaises(Fault):
            self.app.action('run', [identity])
        with self.assertRaises(Fault):
            self.app.recreate(identity, wipe_data=True)
        self.assertFalse(self.starts())
        self.assertFalse(any(a[0] in ('rm', 'volume') for a in self.docker.calls))
        self.assertEqual(self.app.inventory()['list'][0]['state'], 'stopped')

    def test_staged_reservation_is_atomic_and_batch_is_checked_before_first_create(self):
        self.sample.update(mem_available=1800, swap_free=4000)
        with self.assertRaises(Fault):
            self.create('batch', reserve_start=2)
        first = self.create('one', reserve_start=1)
        self.assertEqual(self.app.host_metrics()['reserved_memory'], 896)
        self.assertEqual(self.app.host_metrics()['recommended_capacity'], 0)
        with self.assertRaises(Fault):
            self.create('two', reserve_start=1)
        self.assertEqual(len(self.docker.containers), 1)
        self.app.action('run', [first])
        self.booted.set()
        self.assertEqual(self.app.host_metrics()['reserved_memory'], 0)
        self.assertEqual(self.app.host_metrics()['recommended_capacity'], 1)

    def test_admission_failure_unknown_never_reports_available(self):
        self.sample.clear()
        self.assertEqual(self.app.host_metrics()['admission'], 'unknown')
        self.assertIsNone(self.app.host_metrics()['recommended_capacity'])
        with self.assertRaises(Fault) as error:
            self.app.create({}, 'unknown')
        self.assertEqual(error.exception.code, 503)
        self.assertFalse(self.docker.containers)

    def test_batch_waits_for_real_boot_without_holding_inventory(self):
        first, second = self.create('one'), self.create('two')
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(self.app.action, 'run', [first, second])
            try:
                self.assertTrue(self.probing.wait(1))
                self.assertEqual(len(self.starts()), 1)
                result = pool.submit(self.app.inventory).result(timeout=.5)
                self.assertEqual([r['state'] for r in result['list']], ['running', 'stopped'])
            finally:
                self.booted.set()
            self.assertEqual(pending.result(timeout=2)['count'], 2)
        self.assertEqual(len(self.starts()), 2)

    def test_competing_requests_resample_and_reject_pressure(self):
        first, second = self.create('one'), self.create('two')
        self.app.action('run', [first])
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.app.action, 'run', [second])
            self.assertTrue(self.probing.wait(1))
            self.sample['mem_available'] = 900
            self.booted.set()
            with self.assertRaises(Fault) as caught:
                pending.result(timeout=2)
            self.assertEqual(caught.exception.code, 429)
        self.assertFalse(self.app.busy_instances)
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual(self.app.inventory()['list'][1]['state'], 'stopped')

    def test_cold_boot_wait_budget_covers_lease(self):
        from host_resources import BOOT_LEASE
        self.assertGreater(BootQueue(self.docker, self.sampler).timeout, BOOT_LEASE)

    def test_opt_in_crash_recovery_obeys_intent_pressure_and_cooldown(self):
        self.booted.set()
        identity = self.app.create({'auto_recover': True}, 'watch')['db_id']
        self.app.rename(identity, 'Renamed Guest')
        container = self.docker.containers['kiloray-' + identity]
        def crash(code=137, oom=False):
            container['State'] = dict(Status='exited', Running=False, ExitCode=code, OOMKilled=oom)
            self.app.boots.stopped(identity)
        for code, oom in [(0, False), (143, False), (137, True)]:
            crash(code, oom)
            self.app.recover_exited()
            self.assertEqual(len(self.starts()), 1)
        crash()
        self.sample['mem_available'] = 500
        self.app.recover_exited()
        self.assertEqual(len(self.starts()), 1)
        self.sample['mem_available'] = 3000
        self.app._recover_one(identity, 'old', container['Id'])
        self.app._recover_one(identity, self.app.row(identity)['created'], 'other')
        self.assertEqual(len(self.starts()), 1)
        self.app.recover_exited()
        self.assertEqual(len(self.starts()), 2)
        crash()
        self.app.recover_exited()
        self.assertEqual(len(self.starts()), 2)
        for n in range(3):
            self.app.db.execute("UPDATE events SET at=at-100 WHERE action='auto-recover'")
            self.app.recover_exited()
            crash()
        self.assertEqual(len(self.starts()), 4)
        self.app.action('stop', [identity])
        self.app.db.execute("UPDATE events SET at=at-1000 WHERE action='auto-recover'")
        self.app.recover_exited()
        self.assertEqual(len(self.starts()), 4)
        self.assertFalse(self.app.busy_instances)

    def test_framework_monitor_needs_healthy_boot_repeated_failures_and_final_check(self):
        self.booted.set()
        with self.assertRaises(Fault):
            self.app.create({'framework_recover': True},'unconfirmed')
        i = self.app.create({'auto_recover': True, 'framework_recover': True},'watchdog')['db_id']
        container = self.docker.containers['kiloray-'+i]
        container['State'].update(OOMKilled=False,StartedAt='boot-1')
        self.app.boots.stopped(i)
        self.app._framework_status = Mock()
        def sample(result):
            if i in self.app.framework_checks:
                token, previous, count = self.app.framework_checks[i]
                self.app.framework_checks[i]=(token, previous - 26, count)
            self.app._framework_status.return_value=result
            self.app.recover_exited()
        for value in ['unavailable']*4 + ['healthy','unavailable','unavailable']:
            sample(value)
        self.assertEqual(len(self.starts()),1)
        container['State']['StartedAt']='boot-2'
        sample('unavailable')
        self.assertEqual(len(self.starts()),1)
        for value in ['healthy','unavailable','unavailable','unavailable']:
            sample(value)
        self.assertEqual(len(self.starts()),2)
        self.assertNotIn(i,self.app.framework_checks)

    def test_recovery_disabled_by_default_and_stops_on_uncertain_stop(self):
        self.booted.set()
        for key, opts in [('old', {}), ('new', {'auto_recover': True})]:
            identity = self.app.create(opts, key)['db_id']
            container = self.docker.containers['kiloray-' + identity]
            container['State'] = dict(Status='exited', Running=False, ExitCode=137, OOMKilled=False)
            self.app.boots.stopped(identity)
        self.app.event(identity, 'stop', 'intent-recorded')
        self.app.event(identity, 'rename', 'confirmed')
        self.app.recover_exited()
        self.assertEqual(len(self.starts()), 2)
        self.assertFalse(self.app.busy_instances)

    def test_timeout_retains_boot_guard_and_no_duplicate_create(self):
        first = self.app.create({}, 'one')['db_id']
        self.app.boots.timeout = .08
        with self.assertRaises(Fault) as caught:
            self.app.create({}, 'two')
        self.assertEqual(caught.exception.code, 429)
        self.assertEqual(self.app.create({}, 'one')['db_id'], first)
        self.assertEqual(len(self.docker.containers), 1)
        self.app.action('stop', [first])
        self.assertEqual(self.app.host_metrics()['booting'], 0)
        self.assertEqual(self.app.create({}, 'two')['list'][0]['state'], 'running')

    def test_expired_boot_lease_requires_fresh_memory_without_marking_guest_ready(self):
        first = self.app.create({}, 'slow')['db_id']
        self.app.boots.boot = (first, self.app.boots.boot[1], self.app.boots.boot[2] - 91)
        self.sample['mem_available'] = 640
        with self.assertRaises(Fault) as refused:
            self.app.create({}, 'next')
        self.assertEqual(refused.exception.code, 429)
        self.sampler.sample.assert_called_with(fresh=True)
        self.assertFalse(self.probing.is_set())
        self.assertEqual(len(self.starts()), 1)
        self.sample['mem_available'] = 2300
        self.assertEqual(self.app.create({}, 'next')['list'][0]['state'], 'running')

    def test_legacy_retry_after_explicit_refusal_uses_original_guest(self):
        gw = Gateway('http://127.0.0.1:18194', self.app.root / 'id')
        def call(path, body=None, key=None):
            if path.endswith('/create'):
                self.assertEqual(body['reserve_start'], 1)
                return {'code': 200, 'data': self.app.create(body, key)}
            if path.endswith('/run'):
                if not self.starts() and not self.booted.is_set():
                    return {'code': 429, 'data': {}, 'msg': 'Admission refused'}
                return {'code': 200, 'data': self.app.action('run', body['db_ids'])}
            row = self.app.row(path.rsplit('/', 1)[1])
            return {'code': 200, 'data': self.app.describe(row, self.app.owned(row))}
        gw.call = gw.legacy.call = call
        submit = lambda: gw.creation.create({'initialization_required': True}, {}, None, 1, True, 'same')
        failed = submit()
        self.assertEqual(failed['code'], 429)
        self.booted.set()
        self.assertEqual(submit()['data']['db_ids'], [failed['data']['db_id']])
        self.assertEqual(len(self.docker.containers), 1)

    def test_clone_prioritizes_original_before_autostarting_copy(self):
        self.booted.set()
        source = self.app.create({}, 'original')['db_id']
        original = self.starts()[0]
        run = self.docker.run
        def copy(args, timeout=25):
            if args[0] == 'run':
                self.assertIn('/system/bin/cp', args)
                return ''
            return run(args, timeout)
        with patch.object(self.app, '_probe_image_id', return_value='mock-image'), \
                patch.object(self.docker, 'run', side_effect=copy):
            result = self.app.clone(dict(db_id=source, user_name='copy', bool_start=True))
        self.assertEqual(len(result['list']), 1)
        self.assertEqual(result['list'][0]['state'], 'running')
        self.assertEqual(self.starts()[:2], [original, original])
        self.assertEqual(len(self.starts()), 3)
        self.assertNotEqual(self.starts()[-1], original)

    def test_resource_scheduler_throttles_idle_and_restores_on_touch(self):
        from host_resources import ResourceScheduler, container_resource_flags, android_resource_props
        clock = [100.0]
        updates = []
        docker = Mock()
        docker.run.side_effect = lambda args, timeout=8: updates.append(args) or ''
        sched = ResourceScheduler(docker, idle_timeout=60.0, idle_cpus=0.35, now=lambda: clock[0])
        sched.touch('KILO00000000000000000001', 2.0)
        sched.reconcile({'KILO00000000000000000001': 2.0}, host_cpus=4)
        self.assertEqual(updates, [])
        clock[0] += 65.0
        sched.reconcile({'KILO00000000000000000001': 2.0}, host_cpus=4)
        self.assertEqual(len(updates), 1)
        self.assertIn('0.35', updates[0])
        self.assertEqual(sched.metrics()['throttled_instances'], 1)
        sched.touch('KILO00000000000000000001')
        self.assertEqual(len(updates), 2)
        self.assertIn('2.00', updates[1])
        self.assertEqual(sched.metrics()['throttled_instances'], 0)
        flags = container_resource_flags(2048, None, 4)
        self.assertIn('--cpus', flags)
        self.assertIn('--memory-reservation', flags)
        self.assertIn('--pids-limit', flags)
        self.assertIn('--oom-score-adj', flags)
        props = android_resource_props(2048, 2.0)
        self.assertEqual(props['dalvik.vm.dex2oat-threads'], '2')

    def test_high_cpu_pressure_refuses_cold_boot(self):
        self.sample['cpu_percent'] = 95.0
        with self.assertRaises(Fault) as refused:
            self.app.create({}, 'cpu-busy')
        self.assertEqual(refused.exception.code, 429)
        self.assertIn('CPU', str(refused.exception))

    def test_two_stage_deep_idle_reclaim_and_wake(self):
        from host_resources import ResourceScheduler, DEEP_IDLE_CPU_SHARES, IDLE_CPU_SHARES, ACTIVE_CPU_SHARES
        clock = [100.0]
        updates, deep_calls, wake_calls = [], [], []
        docker = Mock()
        docker.run.side_effect = lambda args, timeout=8: updates.append(args) or ''
        sched = ResourceScheduler(
            docker, idle_timeout=60.0, idle_cpus=0.5,
            deep_idle_timeout=300.0, deep_idle_cpus=0.25,
            on_deep_idle=deep_calls.append, on_wake=wake_calls.append,
            now=lambda: clock[0],
        )
        iid = 'KILO00000000000000000001'
        sched.touch(iid, 2.0)
        sched.reconcile({iid: 2.0}, host_cpus=4)
        self.assertEqual(updates, [])

        # Stage 1: light idle
        clock[0] += 70.0
        sched.reconcile({iid: 2.0}, host_cpus=4)
        self.assertEqual(len(updates), 1)
        self.assertIn(str(IDLE_CPU_SHARES), updates[0])
        self.assertEqual(sched.metrics()['deep_idle_instances'], 0)
        self.assertEqual(deep_calls, [])

        # Stage 2: deep idle -> triggers memory trim + Doze callback
        clock[0] += 250.0
        sched.reconcile({iid: 2.0}, host_cpus=4)
        self.assertEqual(len(updates), 2)
        self.assertIn(str(DEEP_IDLE_CPU_SHARES), updates[1])
        self.assertIn('0.25', updates[1])
        self.assertEqual(sched.metrics()['deep_idle_instances'], 1)
        self.assertEqual(deep_calls, ['kiloray-' + iid])

        # Touch wakes immediately and triggers wake callback
        sched.touch(iid)
        self.assertEqual(len(updates), 3)
        self.assertIn(str(ACTIVE_CPU_SHARES), updates[2])
        self.assertEqual(sched.metrics()['deep_idle_instances'], 0)
        self.assertEqual(wake_calls, ['kiloray-' + iid])

    def test_smart_capacity_estimation_and_bottleneck(self):
        from host_resources import estimate_capacity
        # 8GB host with 6200 MiB available, 4 cores, 0 running -> memory allows 6 (at 896), CPU allows 8 -> 6
        e1 = estimate_capacity({'mem_available': 6200, 'cpu_percent': 15.0}, running_count=0, host_cpus=4)
        self.assertEqual(e1['recommended_capacity'], 6)
        self.assertEqual(e1['estimated_max_instances'], 6)
        self.assertEqual(e1['bottleneck'], 'none')

        # 2-core host with plenty of RAM, 4 already running -> CPU-bound (0 more)
        e2 = estimate_capacity({'mem_available': 10000, 'cpu_percent': 40.0}, running_count=4, host_cpus=2)
        self.assertEqual(e2['recommended_capacity'], 0)
        self.assertEqual(e2['bottleneck'], 'cpu')

        # High CPU load (>= 85%) -> CPU-bound
        e3 = estimate_capacity({'mem_available': 8000, 'cpu_percent': 88.0}, running_count=1, host_cpus=8)
        self.assertEqual(e3['recommended_capacity'], 0)
        self.assertEqual(e3['bottleneck'], 'cpu')

        # Low memory -> memory-bound
        e4 = estimate_capacity({'mem_available': 900, 'cpu_percent': 10.0}, running_count=6, host_cpus=8)
        self.assertEqual(e4['recommended_capacity'], 0)
        self.assertEqual(e4['bottleneck'], 'memory')

    def test_linux_tune_zram_ksm_status_and_planning(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'linux_tune', Path(__file__).resolve().parents[1] / 'deploy/linux/tune.py',
        )
        tune = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tune)

        self.assertEqual(tune.choose_algorithm('lzo [lzo-rle] lz4 zstd'), 'zstd')
        self.assertEqual(tune.choose_algorithm('lzo [lz4]'), 'lz4')
        self.assertEqual(tune.plan_zram_bytes(8 * 1024 * 1024, 50), 4 * 1024 * 1024 * 1024)
        mm = tune.parse_zram_mm_stat('2097152000 734003200 754974720 0 754974720 0 0 0')
        self.assertEqual(mm['orig_mib'], 2000.0)
        self.assertGreater(mm['ratio'], 2.5)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'meminfo').write_text('MemTotal: 8388608 kB\nMemAvailable: 5242880 kB\n')
            (root / 'swaps').write_text('Filename Type Size Used Priority\n/dev/zram0 partition 4194304 102400 100\n')
            z0 = root / 'block/zram0'
            z0.mkdir(parents=True)
            (z0 / 'disksize').write_text(str(4 * 1024**3))
            (z0 / 'comp_algorithm').write_text('lzo [zstd]')
            (z0 / 'mm_stat').write_text('104857600 34952533 36700160 0 0 0 0 0')
            ksm = root / 'ksm'
            ksm.mkdir()
            (ksm / 'run').write_text('1')
            (ksm / 'pages_shared').write_text('1000')
            (ksm / 'pages_sharing').write_text('25600')
            dri = root / 'dri'
            dri.mkdir()
            (dri / 'renderD128').write_text('')

            st = tune.collect_status(
                sys_block=root / 'block', ksm_dir=ksm, proc_meminfo=root / 'meminfo',
                proc_swaps=root / 'swaps', dev_dri=dri, state_file=root / 'missing.json',
            )
            self.assertEqual(st['mem_total_mib'], 8192.0)
            self.assertEqual(len(st['zram']), 1)
            self.assertTrue(st['zram'][0]['active_swap'])
            self.assertTrue(st['ksm']['enabled'])
            self.assertGreater(st['ksm']['saved_mib'], 0)
            self.assertEqual(len(st['hardware_render_nodes']), 1)


class WallPreviewPowerTests(unittest.TestCase):
    """The wall, foreground stream, and the watchdog can all race the same guest."""

    def setUp(self):
        from host_resources import ResourceScheduler, DEEP_IDLE_CPU_SHARES
        self.now = 500.
        self.guest = dict(Id='immutable-cid', HostConfig=dict(CpuShares=DEEP_IDLE_CPU_SHARES))
        self.wake, self.sleep, self.docker = Mock(), Mock(), Mock()
        self.scheduler = ResourceScheduler(self.docker, on_deep_idle=self.sleep, on_wake=self.wake,
                                           now=lambda: self.now)

    def test_simultaneous_snapshot_and_preview_wait_for_one_wake_and_obey_low_quota(self):
        waking, release, waiting = threading.Event(), threading.Event(), threading.Event()

        def slow_wake(target):
            waking.set()
            release.wait(3)

        def preview():
            waiting.set()
            self.scheduler.preview('one', .25, container=self.guest)

        self.wake.side_effect = slow_wake
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.scheduler.preview, 'one', .25, container=self.guest)
            try:
                self.assertTrue(waking.wait(1))
                second = pool.submit(preview)
                self.assertTrue(waiting.wait(1))
                self.assertFalse(second.done())
                self.scheduler.touch('unrelated')
            finally:
                release.set()
            first.result(timeout=1)
            second.result(timeout=1)
        self.wake.assert_called_once_with('immutable-cid')
        self.docker.run.assert_called_once_with(
            ['update', '--cpus', '0.25', '--cpu-shares', '256', 'immutable-cid'], timeout=8)

    def test_failed_wake_retries_only_for_that_container_and_clears_on_success(self):
        self.wake.side_effect = [TimeoutError(), None]
        self.scheduler.preview('one', container=self.guest)
        self.scheduler.preview('one', container={'Id':'new-cid', 'HostConfig':{'CpuShares':256}})
        self.wake.assert_called_once_with('immutable-cid')
        for _ in range(2):
            self.scheduler.preview('one', container=self.guest)
        self.assertEqual(self.wake.call_count, 2)
        self.assertEqual(self.scheduler.retry_wake, {})
        self.scheduler.forget('one')
        self.assertFalse(self.scheduler.preview_until)
        self.assertFalse(self.scheduler.power_locks)

    def test_queued_deep_idle_skips_newly_watched_or_controlled_targets(self):
        guests = {name: 1 for name in ('a', 'b', 'c')}
        self.scheduler.reconcile(guests)
        self.now += 305

        def while_first_sleeps(target):
            if target == 'kiloray-a':
                self.scheduler.touch('b', container={'Id':'kiloray-b'})
                self.scheduler.preview('c', container={'Id':'kiloray-c'})

        self.sleep.side_effect = while_first_sleeps
        self.scheduler.reconcile(guests)
        self.sleep.assert_called_once_with('kiloray-a')
        self.assertEqual(self.scheduler.deep_idle, {'a'})
        self.assertEqual(self.scheduler.throttled, {'a','c'})

    def test_manual_screen_off_is_not_undone_by_automatic_preview(self):
        import subprocess
        # Run the controller shell fragments with fake power services and a
        # private scratch directory, never on a local or real Android device.
        with tempfile.TemporaryDirectory() as directory:
            def run(args, timeout):
                self.assertEqual(args[1], 'immutable-cid')
                script = """
dumpsys() { echo "mWakefulness=$(cat state)"; }
input() { echo "$2" >>keys; if [ "$2" = 224 ]; then echo Awake >state; else echo Asleep >state; fi; }
am() { :; }
sleep() { :; }
""" + args[-1].replace('/dev/.kiloray-auto-idle', './auto-idle')
                subprocess.run(['sh','-c',script], cwd=directory, check=True, timeout=timeout)
            cold, log = Path(directory)/'state', Path(directory)/'keys'
            host = Mock()
            host.docker.run.side_effect = run
            cold.write_text('Asleep')
            Platform._deep_idle_guest(host, 'immutable-cid')
            Platform._wake_guest(host, 'immutable-cid')
            self.assertFalse(log.exists())
            cold.write_text('Awake')
            Platform._deep_idle_guest(host, 'immutable-cid')
            Platform._wake_guest(host, 'immutable-cid')
            Platform._wake_guest(host, 'immutable-cid')
            self.assertEqual(log.read_text().splitlines(), ['223','224'])
