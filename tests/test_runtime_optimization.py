"""Offline unit tests for 4 power modes, task leases, bidirectional streaming install, image capabilities, and Golden /data templates."""
import io
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from android_api import AndroidAPI, AndroidError
from engine import Fault, Platform
from host_resources import (
    ACTIVE_CPU_SHARES,
    DEEP_IDLE_CPU_SHARES,
    FREEZE_TIMEOUT_SECONDS,
    IDLE_CPU_SHARES,
    UNIVERSAL_BOOT_OPTIMIZE_SCRIPT,
    android_resource_props,
)
from image_capabilities import parse_capabilities
from runtime_identity import COMPONENT_FILES
from test_android_density import BatchEngine
from test_android_packages import ID, apk, archive


class FreezeBatchEngine(BatchEngine):
    def __init__(self):
        super().__init__()
        self.fail_unpause = False
        self.fail_clone_run = False
        self.fail_volume_rm = False
        self.fail_memory_update = False
        self.on_pause_hook = None
        self.on_memory_update_hook = None

    def run(self, args, timeout=25):
        if args[0] == 'pause':
            self.calls.append(args)
            if self.on_pause_hook:
                self.on_pause_hook(args[1])
            c = next(c for c in self.containers.values() if c['Id'] == args[1])
            c['State']['Paused'] = True
            c['State']['Status'] = 'paused'
            return ''
        if args[0] == 'unpause':
            self.calls.append(args)
            if self.fail_unpause:
                raise Fault('Docker unpause failed', 502)
            c = next(c for c in self.containers.values() if c['Id'] == args[1])
            c['State']['Paused'] = False
            c['State']['Status'] = 'running'
            return ''
        if args[0] == 'update' and '--cpu-shares' not in args:
            self.calls.append(args)
            if self.on_memory_update_hook:
                self.on_memory_update_hook(args)
            if self.fail_memory_update:
                raise Fault('Docker memory update failed', 502)
            return ''
        if args[0] == 'volume' and args[1] == 'rm':
            self.calls.append(args)
            if self.fail_volume_rm:
                raise Fault('Docker volume rm failed', 502)
            return ''
        if args[0] == 'run' and '--rm' in args:
            self.calls.append(args)
            if self.fail_clone_run:
                raise Fault('Snapshot copy or cleanup failed', 502)
            return ''
        if args[0] == 'exec' and 'sys.boot_completed' in args:
            self.calls.append(args)
            return '1\n'
        return super().run(args, timeout)


class RuntimeOptimizationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.docker = FreezeBatchEngine()
        self.app = Platform(folder.name, self.docker, privileged=True)
        self.addCleanup(self.app.db.close)
        self.addCleanup(self.app.ios.db.close)
        self.clock = 100.0
        self.app.scheduler.now = lambda: self.clock

    def test_four_power_modes_enforce_policy_boundaries(self):
        perf = self.app.create({'power_mode': 'performance'}, 'm-perf')['db_id']
        res = self.app.create({'power_mode': 'resident'}, 'm-res')['db_id']
        bal = self.app.create({'power_mode': 'balanced'}, 'm-bal')['db_id']
        den = self.app.create({'power_mode': 'density'}, 'm-den')['db_id']
        self.app.reconcile_resources()

        # Advance well past freeze timeout.
        self.clock += FREEZE_TIMEOUT_SECONDS + 10
        self.app.reconcile_resources()

        # performance: stays active (1024), never throttled or paused.
        self.assertEqual(self.docker.containers['kiloray-' + perf]['HostConfig']['CpuShares'], ACTIVE_CPU_SHARES)
        self.assertFalse(self.docker.containers['kiloray-' + perf]['State'].get('Paused'))

        # resident: enters light idle (256), never deep_idle or frozen.
        self.assertEqual(self.docker.containers['kiloray-' + res]['HostConfig']['CpuShares'], IDLE_CPU_SHARES)
        self.assertNotIn(res, self.app.scheduler.deep_idle)
        self.assertFalse(self.docker.containers['kiloray-' + res]['State'].get('Paused'))

        # balanced (default): enters deep_idle (128), never auto-freezes.
        self.assertEqual(self.docker.containers['kiloray-' + bal]['HostConfig']['CpuShares'], DEEP_IDLE_CPU_SHARES)
        self.assertIn(bal, self.app.scheduler.deep_idle)
        self.assertFalse(self.docker.containers['kiloray-' + bal]['State'].get('Paused'))

        # density: enters frozen (Paused=True).
        self.assertTrue(self.docker.containers['kiloray-' + den]['State'].get('Paused'))
        self.assertEqual(self.app.scheduler.metrics()['frozen_instances'], 1)

    def test_task_protection_lease_blocks_freeze_and_thaws_frozen_guest(self):
        den = self.app.create({'power_mode': 'density'}, 'lease-test')['db_id']
        cid = self.docker.containers['kiloray-' + den]['Id']
        self.app.reconcile_resources()

        # Acquire a lease before idling -> must stay active even past freeze timeout.
        lease_id = self.app.acquire_task_lease(den, reason='automation', ttl=2000)
        self.assertEqual(self.app.scheduler.metrics()['protected_instances'], 1)
        self.clock += FREEZE_TIMEOUT_SECONDS + 10
        self.app.reconcile_resources()
        self.assertFalse(self.docker.containers['kiloray-' + den]['State'].get('Paused'))
        self.assertEqual(self.docker.containers['kiloray-' + den]['HostConfig']['CpuShares'], ACTIVE_CPU_SHARES)

        # Release lease and advance past freeze timeout -> now freezes cleanly.
        self.app.release_task_lease(den, lease_id)
        self.assertEqual(self.app.scheduler.metrics()['protected_instances'], 0)
        self.clock += FREEZE_TIMEOUT_SECONDS + 10
        self.app.reconcile_resources()
        self.assertTrue(self.docker.containers['kiloray-' + den]['State'].get('Paused'))

        # Acquiring a new lease on a frozen guest must unpause BEFORE updating CPU shares.
        self.docker.calls.clear()
        lease_id2 = self.app.acquire_task_lease(den, reason='install', ttl=300)
        ops = [c[0] for c in self.docker.calls]
        self.assertIn('unpause', ops)
        self.assertIn('update', ops)
        self.assertLess(ops.index('unpause'), ops.index('update'))
        self.assertEqual(self.docker.commands('unpause'), [['unpause', cid]])
        self.assertFalse(self.docker.containers['kiloray-' + den]['State'].get('Paused'))
        self.app.release_task_lease(den, lease_id2)

    def test_preview_thaws_frozen_guest_to_idle_without_active_promotion(self):
        identity = self.app.create({'power_mode': 'density'}, 'preview-thaw')['db_id']
        cid = self.docker.containers['kiloray-' + identity]['Id']
        self.app.reconcile_resources()
        self.clock += FREEZE_TIMEOUT_SECONDS + 1
        self.app.reconcile_resources()
        self.assertIn(identity, self.app.scheduler.frozen)

        self.docker.calls.clear()
        self.app.scheduler.preview(identity, container=self.docker.containers['kiloray-' + identity])
        ops = [c[0] for c in self.docker.calls]
        self.assertIn('unpause', ops)
        self.assertIn('update', ops)
        self.assertLess(ops.index('unpause'), ops.index('update'))
        self.assertNotIn(identity, self.app.scheduler.frozen)
        self.assertEqual(self.docker.containers['kiloray-' + identity]['HostConfig']['CpuShares'], IDLE_CPU_SHARES)
        self.assertEqual(self.docker.commands('unpause'), [['unpause', cid]])

    def test_universal_boot_props_and_script_present(self):
        props = android_resource_props(2048, cpus=2)
        self.assertEqual(props['debug.sf.nobootanimation'], '1')
        self.assertEqual(props['dalvik.vm.background-dex2oat-threads'], '1')
        self.assertEqual(props['dalvik.vm.dex2oat-minidebuginfo'], 'false')
        self.assertIn('window_animation_scale 0', UNIVERSAL_BOOT_OPTIMIZE_SCRIPT)
        self.assertIn('animator_duration_scale 0', UNIVERSAL_BOOT_OPTIMIZE_SCRIPT)

    def test_bidirectional_streaming_apk_install_uses_shell_T_and_falls_back(self):
        api = AndroidAPI.__new__(AndroidAPI)
        api.adb = '/usr/bin/adb'
        api.text = Mock(return_value='x86_64\nx86_64,arm64-v8a\nlib64')
        streamed = []

        def fake_stream(identity, args, stream, timeout=300):
            data = stream.read()
            streamed.append((args, data))
            return dict(exit_code=0, stdout='Success\n', stderr='', truncated=False)

        api.execute_stream = fake_stream
        api.shell = Mock(return_value=dict(exit_code=0, stdout='Success\n', stderr='', truncated=False))
        api.push = Mock()

        payload = apk('portable')
        res = api.install(ID, SimpleNamespace(filename='demo.apk', file=io.BytesIO(payload)))
        self.assertTrue(res['installed'])
        self.assertTrue(res['streamed'])
        api.push.assert_not_called()
        # Must use bidirectional `shell -T`, never one-way `exec-in`.
        self.assertEqual(streamed[0][0][:4], ['shell', '-T', 'pm', 'install'])
        self.assertEqual(streamed[0][1], payload)

        # Uncertain receipt (empty stdout / lost receipt) must NOT blindly fall back or duplicate install.
        api.execute_stream = Mock(return_value=dict(exit_code=0, stdout='', stderr='', truncated=False))
        with self.assertRaises(AndroidError) as caught:
            api.install(ID, SimpleNamespace(filename='demo.apk', file=io.BytesIO(payload)))
        self.assertEqual(caught.exception.code, 502)
        api.push.assert_not_called()

        # Explicit pre-install unsupported `-S` flag safely falls back to staged push.
        api.execute_stream = Mock(return_value=dict(exit_code=1, stdout='', stderr='Error: Unknown option: -S', truncated=False))
        api.shell = Mock(side_effect=[
            dict(exit_code=0, stdout='', stderr='', truncated=False),
            dict(exit_code=0, stdout='Success\n', stderr='', truncated=False),
            dict(exit_code=0, stdout='', stderr='', truncated=False),
        ])
        res2 = api.install(ID, SimpleNamespace(filename='demo.apk', file=io.BytesIO(payload)))
        self.assertTrue(res2['installed'])
        self.assertNotIn('streamed', res2)
        api.push.assert_called_once()

    def test_busy_instance_preserves_active_task_lease_during_reconcile(self):
        den = self.app.create({'power_mode': 'density'}, 'busy-lease')['db_id']
        self.app.reconcile_resources()
        lease_id = self.app.acquire_task_lease(den, reason='backup', ttl=600)
        self.assertEqual(self.app.scheduler.metrics()['protected_instances'], 1)

        # Mark instance busy (e.g., backup/clone in progress) and run reconcile.
        self.app.busy_instances.add(den)
        try:
            self.app.reconcile_resources()
            self.assertTrue(self.app.scheduler.is_protected(den))
            self.assertEqual(self.app.scheduler.metrics()['protected_instances'], 1)
        finally:
            self.app.busy_instances.discard(den)
        self.app.release_task_lease(den, lease_id)

    def test_failed_thaw_keeps_container_frozen_and_blocks_task_lease(self):
        den = self.app.create({'power_mode': 'density'}, 'thaw-fail')['db_id']
        self.app.reconcile_resources()
        self.clock += FREEZE_TIMEOUT_SECONDS + 10
        self.app.reconcile_resources()
        self.assertIn(den, self.app.scheduler.frozen)

        self.docker.fail_unpause = True
        self.docker.calls.clear()
        with self.assertRaises(Fault) as caught:
            self.app.acquire_task_lease(den, reason='install', ttl=300)
        self.assertEqual(caught.exception.code, 503)
        # Must remain frozen, hold no leaked lease, and never call docker update.
        self.assertIn(den, self.app.scheduler.frozen)
        self.assertEqual(self.app.scheduler.metrics()['protected_instances'], 0)
        self.assertEqual(self.docker.commands('update'), [])

        # AndroidAPI.task_lease must also block with 503 on thaw failure.
        api = AndroidAPI.__new__(AndroidAPI)
        api.call = Mock(return_value={'code': 503, 'msg': '容器解冻失败，已阻止任务执行'})
        with self.assertRaises(AndroidError) as api_err:
            with api.task_lease(den, reason='automation'):
                pass
        self.assertEqual(api_err.exception.code, 503)

    def test_lease_renewal_extends_protection_past_initial_ttl(self):
        den = self.app.create({'power_mode': 'density'}, 'renew-test')['db_id']
        self.app.reconcile_resources()
        lease_id = self.app.acquire_task_lease(den, reason='long-job', ttl=600)
        self.clock += 500
        self.assertTrue(self.app.renew_task_lease(den, lease_id, ttl=600))
        self.clock += 500  # 1000s total, still within renewed deadline (1100s)
        self.assertTrue(self.app.scheduler.is_protected(den))
        self.app.reconcile_resources()
        self.assertFalse(self.docker.containers['kiloray-' + den]['State'].get('Paused'))
        # Advance past renewed deadline -> expired lease MUST NOT be renewable.
        self.clock += 601
        self.assertFalse(self.app.renew_task_lease(den, lease_id, ttl=600))
        self.assertFalse(self.app.scheduler.is_protected(den))

    def test_task_lease_blocks_on_409_timeout_and_missing_lease_id(self):
        api = AndroidAPI.__new__(AndroidAPI)
        for bad_resp, expected_code in [
            ({'code': 409, 'msg': 'busy'}, 409),
            ({'code': 200, 'data': {}}, 502),
            ({'code': 504, 'msg': 'timeout'}, 504),
        ]:
            api.call = Mock(return_value=bad_resp)
            with self.assertRaises(AndroidError) as caught:
                with api.task_lease(ID, reason='install'):
                    pass
            self.assertEqual(caught.exception.code, expected_code)
        # Transport exception also blocks execution.
        api.call = Mock(side_effect=TimeoutError('timed out'))
        with self.assertRaises(AndroidError) as caught:
            with api.task_lease(ID, reason='install'):
                pass
        self.assertEqual(caught.exception.code, 503)
        # Only explicit 501 (legacy controller) skips lease enforcement.
        api.call = Mock(return_value={'code': 501, 'msg': 'not implemented'})
        with api.task_lease(ID, reason='install') as lease:
            self.assertIsNone(lease)

    def test_live_update_resources_keeps_swap_enabled_and_blocks_on_thaw_failure(self):
        identity = self.app.create({'memory': 2048, 'cpus': 2.0, 'power_mode': 'balanced'}, 'resize-me')['db_id']
        cid = self.docker.containers['kiloray-' + identity]['Id']
        self.docker.calls.clear()

        view = self.app.update_resources(identity, memory=4096, cpus=3.0, power_mode='performance')
        self.assertEqual(view['db_id'], identity)
        update_cmds = self.docker.commands('update')
        self.assertTrue(any('--memory' in c and '4096m' in c and '--memory-swap' in c and '-1' in c
                            and '--cpus' in c and '3.00' in c and cid in c
                            for c in update_cmds))
        stored = self.app.row(identity)
        self.assertIn('"memory": 4096', stored['spec'])
        self.assertIn('"power_mode": "performance"', stored['spec'])

        # Switching a frozen guest to performance when thaw fails must NOT update spec or container.
        den = self.app.create({'memory': 2048, 'power_mode': 'density'}, 'frozen-resize')['db_id']
        self.app.reconcile_resources()
        self.clock += FREEZE_TIMEOUT_SECONDS + 10
        self.app.reconcile_resources()
        self.assertIn(den, self.app.scheduler.frozen)
        self.docker.fail_unpause = True
        self.docker.calls.clear()
        with self.assertRaises(Fault) as caught:
            self.app.update_resources(den, memory=4096, power_mode='performance')
        self.assertEqual(caught.exception.code, 503)
        self.assertIn('"power_mode": "density"', self.app.row(den)['spec'])
        self.assertIn('"memory": 2048', self.app.row(den)['spec'])
        self.assertIn(den, self.app.scheduler.frozen)
        self.assertEqual(self.docker.commands('update'), [])

    def test_image_capabilities_included_in_control_package_manifest(self):
        self.assertIn('image_capabilities.py', COMPONENT_FILES['control'])

    def test_image_capability_auto_probe_parser(self):
        raw_x86 = """
ANDROID_VERSION=16
API_LEVEL=36
KERNEL_ARCH=x86_64
ABI_LIST=x86_64,arm64-v8a
ABI_LIST_32=
ABI_LIST_64=x86_64,arm64-v8a
NATIVE_BRIDGE=libndk_translation.so
BRIDGE_PRESENT=lib64
GLES_VERSION=196610
EGL_HARDWARE=mesa
GRALLOC_HARDWARE=kiloray
VULKAN_SUPPORTED=0
BINDER_PRESENT=1
MEMFD_BOOT=1
PM_STREAM_INSTALL=1
PM_DEXOPT_SKIP=1
SW_CODECS=14
HW_CODECS=0
"""
        caps = parse_capabilities(raw_x86, host_cgroup_v2=True)
        self.assertEqual(caps['android_version'], '16')
        self.assertEqual(caps['api_level'], 36)
        self.assertEqual(caps['architecture'], 'x86_64')
        self.assertFalse(caps['supports_32bit'])
        self.assertTrue(caps['supports_64bit'])
        self.assertEqual(caps['arm_translation']['mode'], 'ndk')
        self.assertTrue(caps['arm_translation']['verified'])
        self.assertEqual(caps['graphics']['gles_version'], '3.2')
        self.assertEqual(caps['recommended']['gpu_mode'], 'host')
        self.assertEqual(caps['recommended']['power_mode'], 'balanced')
        self.assertTrue(caps['features']['stream_install'])
        self.assertTrue(caps['features']['freeze_supported'])

        raw_arm = """
ANDROID_VERSION=14
API_LEVEL=34
KERNEL_ARCH=aarch64
ABI_LIST=arm64-v8a,armeabi-v7a
EGL_HARDWARE=swiftshader
BINDER_PRESENT=1
PM_STREAM_INSTALL=1
PM_DEXOPT_SKIP=0
"""
        caps_arm = parse_capabilities(raw_arm, host_cgroup_v2=False)
        self.assertEqual(caps_arm['architecture'], 'arm64')
        self.assertEqual(caps_arm['arm_translation']['mode'], 'native')
        self.assertTrue(caps_arm['supports_32bit'])
        self.assertEqual(caps_arm['recommended']['gpu_mode'], 'guest')
        self.assertFalse(caps_arm['features']['freeze_supported'])

    def test_golden_data_template_binds_metadata_and_strips_keys(self):
        result = self.app.prewarm_template('redroid16', boot_timeout=5)
        self.assertTrue(result['ready'])
        vol = result['volume']
        self.assertTrue(vol.startswith('kiloray-tpl-'))
        # Mismatching arch/android must not match the template.
        self.assertIsNone(self.app._template_for_image(result['image_id'], architecture='arm64-mismatch'))
        self.assertIsNone(self.app._template_for_image(result['image_id'], android_version='13'))
        self.assertEqual(self.app._template_for_image(result['image_id'], architecture=result['architecture'],
                                                      android_version=result['android']), vol)

        # Creating a new instance clones the Golden /data template and strips per-device keys/FBE state.
        self.docker.calls.clear()
        created = self.app.create({}, 'fast-phone')
        clone_cmds = [c for c in self.docker.calls if c[0] == 'run' and '--rm' in c]
        self.assertEqual(len(clone_cmds), 1)
        joined = ' '.join(clone_cmds[0])
        self.assertIn('source=' + vol + ',target=/src,readonly', joined)
        self.assertIn('source=kiloray-data-' + created['db_id'] + ',target=/dst', joined)
        self.assertIn('set -e;', joined)
        self.assertNotIn('|| true', joined)
        self.assertIn('/dst/misc/keystore', joined)
        self.assertIn('/dst/misc/vold', joined)
        self.assertIn('settings_ssaid.xml', joined)

        deleted = self.app.delete_template('redroid16')
        self.assertTrue(deleted['deleted'])
        self.assertEqual(self.app.template_status()['templates'], {})

    def test_golden_clone_failure_with_cleanup_failure_aborts_creation(self):
        self.app.prewarm_template('redroid16', boot_timeout=5)
        self.docker.fail_clone_run = True
        self.docker.fail_volume_rm = True
        self.docker.calls.clear()
        with self.assertRaises(Fault) as caught:
            self.app.create({}, 'tainted-abort')
        self.assertEqual(caught.exception.code, 502)
        # Must NOT create or start a container on an uncleaned tainted volume.
        self.assertEqual(self.docker.commands('create'), [])
        self.assertEqual(self.docker.commands('start'), [])

    def test_memory_headroom_rejection_happens_before_thaw_or_update(self):
        den = self.app.create({'memory': 2048, 'power_mode': 'density'}, 'low-ram-reject')['db_id']
        self.app.reconcile_resources()
        self.clock += FREEZE_TIMEOUT_SECONDS + 10
        self.app.reconcile_resources()
        self.assertIn(den, self.app.scheduler.frozen)

        self.app.boots.sampler = Mock()
        self.app.boots.sampler.sample.return_value = {'mem_available': 1024}
        self.docker.calls.clear()
        with self.assertRaises(Fault) as caught:
            self.app.update_resources(den, memory=4096, cpus=3.0, power_mode='performance')
        self.assertEqual(caught.exception.code, 429)
        # Must NOT have unpaused or updated CPU/RAM when headroom check rejected the resize.
        self.assertEqual(self.docker.commands('unpause'), [])
        self.assertEqual(self.docker.commands('update'), [])
        self.assertIn(den, self.app.scheduler.frozen)
        self.assertTrue(self.docker.containers['kiloray-' + den]['State'].get('Paused'))

    def test_split_apk_install_aborts_when_lease_renewal_is_lost(self):
        import threading
        from contextlib import contextmanager

        api = AndroidAPI.__new__(AndroidAPI)
        api.adb = '/usr/bin/adb'
        api.text = Mock(return_value='x86_64\nx86_64,arm64-v8a\nlib64')
        lost = threading.Event()

        @contextmanager
        def fake_lease(identity, reason='install', ttl=600):
            yield {'lease_id': 'lease-1', 'lost': lost}

        api.task_lease = fake_lease
        written = []

        def fake_stream(identity, args, stream, timeout=180):
            data = stream.read()
            written.append(args)
            # Simulate lease renewal failing right after the first split finishes.
            lost.set()
            return dict(exit_code=0, stdout=f'Success: streamed {len(data)} bytes\n', stderr='', truncated=False)

        api.execute_stream = fake_stream
        shell_cmds = []

        def fake_shell(identity, cmd, checked=True, timeout=120):
            shell_cmds.append(cmd)
            if cmd.startswith('pm install-create '):
                return dict(exit_code=0, stdout='Success: created install session [99]\n', stderr='', truncated=False)
            return dict(exit_code=0, stdout='Success\n', stderr='', truncated=False)

        api.shell = fake_shell
        bundle = archive({'base.apk': apk('base'), 'split_config.arm64_v8a.apk': apk('arm', 'arm64-v8a')})
        with self.assertRaises(AndroidError) as caught:
            api.install(ID, SimpleNamespace(filename='app.apks', file=io.BytesIO(bundle)))
        self.assertEqual(caught.exception.code, 503)
        # Only first split ran; second split and install-commit were blocked, and session was abandoned.
        self.assertEqual(len(written), 1)
        self.assertFalse(any(c.startswith('pm install-commit ') for c in shell_cmds))
        self.assertTrue(any(c == 'pm install-abandon 99' for c in shell_cmds))

    def test_frozen_guest_wakes_automatically_on_stream_activation(self):
        den = self.app.create({'power_mode': 'density'}, 'stream-wake')['db_id']
        cid = self.docker.containers['kiloray-' + den]['Id']
        view = self.app.inventory()['list'][0]
        self.app.reconcile_resources()
        self.clock += FREEZE_TIMEOUT_SECONDS + 10
        self.app.reconcile_resources()
        self.assertTrue(self.docker.containers['kiloray-' + den]['State'].get('Paused'))

        # Clicking stream on a frozen guest must unpause before updating quota and return running view.
        self.docker.calls.clear()
        active = self.app.activate_stream(den, view['created'], view['adb_port'])
        self.assertEqual(active['state'], 'running')
        ops = [c[0] for c in self.docker.calls]
        self.assertIn('unpause', ops)
        self.assertIn('update', ops)
        self.assertLess(ops.index('unpause'), ops.index('update'))
        self.assertEqual(self.docker.commands('unpause'), [['unpause', cid]])
        self.assertFalse(self.docker.containers['kiloray-' + den]['State'].get('Paused'))
        self.assertEqual(self.docker.containers['kiloray-' + den]['HostConfig']['CpuShares'], ACTIVE_CPU_SHARES)

    def test_concurrent_freeze_and_task_lease_never_leaves_leased_guest_paused(self):
        import threading

        den = self.app.create({'power_mode': 'density'}, 'race-freeze')['db_id']
        self.app.reconcile_resources()
        self.clock += FREEZE_TIMEOUT_SECONDS + 10

        in_pause = threading.Event()
        allow_pause_finish = threading.Event()

        def pause_hook(_cid):
            in_pause.set()
            allow_pause_finish.wait(timeout=3.0)

        self.docker.on_pause_hook = pause_hook
        t_reconcile = threading.Thread(target=self.app.reconcile_resources)
        t_reconcile.start()
        self.assertTrue(in_pause.wait(timeout=3.0))

        lease_holder = []

        def take_lease():
            lease_holder.append(self.app.acquire_task_lease(den, reason='install', ttl=600))

        t_lease = threading.Thread(target=take_lease)
        t_lease.start()
        # Let acquire_lease register its lease and block on the per-guest power guard, then let pause finish.
        allow_pause_finish.set()
        t_reconcile.join(timeout=3.0)
        t_lease.join(timeout=3.0)

        self.assertEqual(len(lease_holder), 1)
        self.assertFalse(self.docker.containers['kiloray-' + den]['State'].get('Paused'))
        self.assertNotIn(den, self.app.scheduler.frozen)
        self.assertTrue(self.app.scheduler.is_protected(den))
        self.app.release_task_lease(den, lease_holder[0])

    def test_golden_repeat_prewarm_allocates_fresh_volume_even_if_old_rm_fails(self):
        first = self.app.prewarm_template('redroid16', boot_timeout=5)
        self.docker.fail_volume_rm = True
        second = self.app.prewarm_template('redroid16', boot_timeout=5)
        self.assertTrue(second['ready'])
        self.assertNotEqual(first['volume'], second['volume'])
        self.assertEqual(self.app.template_status()['templates'][second['image_id']]['volume'], second['volume'])

    def test_update_resources_failure_restores_frozen_shares_and_last_active(self):
        den = self.app.create({'memory': 2048, 'power_mode': 'density'}, 'rollback-full')['db_id']
        self.app.reconcile_resources()
        self.clock += FREEZE_TIMEOUT_SECONDS + 10
        self.app.reconcile_resources()
        self.assertTrue(self.docker.containers['kiloray-' + den]['State'].get('Paused'))

        self.docker.fail_memory_update = True
        with self.assertRaises(Fault):
            self.app.update_resources(den, memory=4096)

        # Must be re-frozen with deep-idle shares AND next reconcile must NOT auto-unfreeze it.
        self.assertTrue(self.docker.containers['kiloray-' + den]['State'].get('Paused'))
        self.assertEqual(self.docker.containers['kiloray-' + den]['HostConfig']['CpuShares'], DEEP_IDLE_CPU_SHARES)
        self.assertIn(den, self.app.scheduler.frozen)
        self.docker.calls.clear()
        self.app.reconcile_resources()
        self.assertEqual(self.docker.commands('unpause'), [])
        self.assertTrue(self.docker.containers['kiloray-' + den]['State'].get('Paused'))

    def test_wake_instance_thaws_paused_guest_to_running_state(self):
        den = self.app.create({'power_mode': 'density'}, 'wake-api')['db_id']
        self.app.reconcile_resources()
        self.clock += FREEZE_TIMEOUT_SECONDS + 10
        self.app.reconcile_resources()
        self.assertEqual(self.docker.containers['kiloray-' + den]['State']['Status'], 'paused')

        view = self.app.wake_instance(den)
        self.assertEqual(view['state'], 'running')
        self.assertFalse(self.docker.containers['kiloray-' + den]['State'].get('Paused'))
        self.assertEqual(self.docker.containers['kiloray-' + den]['HostConfig']['CpuShares'], ACTIVE_CPU_SHARES)
        self.assertNotIn(den, self.app.scheduler.frozen)

    def test_failed_resize_rollback_preserves_original_cpu_quota_and_respects_concurrent_lease(self):
        den = self.app.create({'memory': 2048, 'cpus': 1.5, 'power_mode': 'density'}, 'race-rollback')['db_id']
        self.app.reconcile_resources()
        self.clock += FREEZE_TIMEOUT_SECONDS + 10
        self.app.reconcile_resources()
        self.assertTrue(self.docker.containers['kiloray-' + den]['State'].get('Paused'))

        lease_ids = []

        def hook_during_update(_args):
            # Simulate an install task acquiring a lease while docker update is in flight.
            lease_ids.append(self.app.acquire_task_lease(den, reason='install', ttl=600))

        self.docker.on_memory_update_hook = hook_during_update
        self.docker.fail_memory_update = True
        with self.assertRaises(Fault):
            self.app.update_resources(den, memory=4096, cpus=3.0)

        # Must NOT re-freeze while lease is active, and active_quota must remain original 1.5 (not 3.0).
        self.assertEqual(len(lease_ids), 1)
        self.assertTrue(self.app.scheduler.is_protected(den))
        self.assertFalse(self.docker.containers['kiloray-' + den]['State'].get('Paused'))
        self.assertNotIn(den, self.app.scheduler.frozen)
        self.assertEqual(self.app.scheduler.active_quota[den], 1.5)
        self.app.release_task_lease(den, lease_ids[0])

    def test_concurrent_freeze_and_preview_thaw_failure_returns_503(self):
        import threading

        den = self.app.create({'power_mode': 'density'}, 'race-preview')['db_id']
        view = self.app.inventory()['list'][0]
        self.app.reconcile_resources()
        self.clock += FREEZE_TIMEOUT_SECONDS + 10

        in_pause = threading.Event()
        allow_pause_finish = threading.Event()

        def pause_hook(_cid):
            in_pause.set()
            allow_pause_finish.wait(timeout=3.0)

        self.docker.on_pause_hook = pause_hook
        self.docker.fail_unpause = True
        t_reconcile = threading.Thread(target=self.app.reconcile_resources)
        t_reconcile.start()
        self.assertTrue(in_pause.wait(timeout=3.0))

        preview_errors = []

        def run_preview():
            try:
                self.app.activate_stream(den, view['created'], view['adb_port'], preview=True)
            except Fault as exc:
                preview_errors.append(exc.code)

        t_preview = threading.Thread(target=run_preview)
        t_preview.start()
        # Let preview enter guard wait, then allow pause to finish.
        allow_pause_finish.set()
        t_reconcile.join(timeout=3.0)
        t_preview.join(timeout=3.0)

        self.assertEqual(preview_errors, [503])
        self.assertTrue(self.docker.containers['kiloray-' + den]['State'].get('Paused'))


if __name__ == '__main__':
    unittest.main()
