"""Unit tests for RK3588 hardware passthrough, 72-hour self-healing watchdog, thaw backoff, and two-tier swap tuning."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'server'))
sys.path.insert(0, str(ROOT))

from image_capabilities import detect_host_hw_accel, parse_capabilities
from host_resources import ResourceScheduler
from watchdog import SelfHealingWatchdog


def _load_module(name, rel_path):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Rk3588HwAccelTests(unittest.TestCase):
    def test_detect_host_hw_accel_rk3588_vs_software(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev = Path(tmp)
            # Empty /dev -> software
            sw = detect_host_hw_accel(dev)
            self.assertEqual(sw['platform'], 'software')
            self.assertFalse(sw['mali'])
            self.assertFalse(sw['mpp'])
            self.assertEqual(sw['passthrough_devices'], [])

            # Populate RK3588 device nodes
            (dev / 'mali0').touch()
            (dev / 'mpp_service').touch()
            (dev / 'rga').touch()
            (dev / 'dma_heap').mkdir()
            (dev / 'dma_heap' / 'system').touch()
            (dev / 'dri').mkdir()
            (dev / 'dri' / 'renderD128').touch()

            rk = detect_host_hw_accel(dev)
            self.assertEqual(rk['platform'], 'rk3588')
            self.assertTrue(rk['mali'])
            self.assertTrue(rk['mpp'])
            self.assertTrue(rk['rga'])
            self.assertTrue(rk['dma_heap'])
            self.assertEqual(len(rk['dri_render_nodes']), 1)
            self.assertIn(str(dev / 'mali0'), rk['passthrough_devices'])
            self.assertIn(str(dev / 'mpp_service'), rk['passthrough_devices'])
            self.assertIn(str(dev / 'rga'), rk['passthrough_devices'])
            self.assertIn(str(dev / 'dma_heap' / 'system'), rk['passthrough_devices'])

    def test_parse_capabilities_rk3588_recommendations(self):
        # Passthrough nodes present without active Mali EGL or RK MPP codecs -> not verified
        raw_unverified = '\n'.join([
            'ANDROID_VERSION=16',
            'API_LEVEL=36',
            'KERNEL_ARCH=aarch64',
            'ABI_LIST=arm64-v8a,armeabi-v7a',
            'EGL_HARDWARE=angle',
            'GLES_RENDERER=GLES: Google Inc. (ANGLE), SwiftShader',
            'BINDER_PRESENT=1',
            'PM_STREAM_INSTALL=1',
            'HW_MALI=1',
            'HW_MPP=1',
            'HW_RGA=1',
            'RK_HW_CODECS=0',
            'RK_RGA_LIB=0',
            'HW_CODECS=0',
            'SW_CODECS=12',
        ])
        caps_u = parse_capabilities(raw_unverified, host_cgroup_v2=True)
        self.assertTrue(caps_u['features']['rk3588_accel'])
        self.assertFalse(caps_u['features']['rk3588_verified'])
        self.assertEqual(caps_u['recommended']['gpu_mode'], 'guest')
        self.assertFalse(caps_u['recommended']['hw_codec'])
        self.assertEqual(caps_u['recommended']['stream_encoder'], 'android_sw')

        # EGL=mali but actual renderer is SwiftShader software -> NOT verified (no false positive)
        raw_spoofed = '\n'.join([
            'ANDROID_VERSION=16',
            'API_LEVEL=36',
            'KERNEL_ARCH=aarch64',
            'ABI_LIST=arm64-v8a,armeabi-v7a',
            'EGL_HARDWARE=mali',
            'GLES_RENDERER=GLES: Google Inc., Android Emulator OpenGL ES Translator (SwiftShader)',
            'BINDER_PRESENT=1',
            'PM_STREAM_INSTALL=1',
            'HW_MALI=1',
            'HW_MPP=1',
            'HW_RGA=1',
            'RK_HW_CODECS=2',
            'RK_HW_ENCODERS=0',
            'HW_ENCODERS=0',
            'HW_CODECS=2',
            'SW_CODECS=12',
        ])
        caps_s = parse_capabilities(raw_spoofed, host_cgroup_v2=True)
        self.assertFalse(caps_s['graphics']['mali_active'])
        self.assertFalse(caps_s['features']['rk3588_verified'])
        self.assertEqual(caps_s['recommended']['gpu_mode'], 'guest')
        self.assertFalse(caps_s['recommended']['hw_codec'])

        # Active Mali EGL + registered Rockchip MPP ENCODERS + RGA userspace lib -> verified
        raw_verified = '\n'.join([
            'ANDROID_VERSION=16',
            'API_LEVEL=36',
            'KERNEL_ARCH=aarch64',
            'ABI_LIST=arm64-v8a,armeabi-v7a',
            'EGL_HARDWARE=mali',
            'GLES_RENDERER=GLES: ARM, Mali-G610, OpenGL ES 3.2',
            'BINDER_PRESENT=1',
            'PM_STREAM_INSTALL=1',
            'HW_MALI=1',
            'HW_MPP=1',
            'HW_RGA=1',
            'RK_HW_CODECS=4',
            'RK_HW_ENCODERS=2',
            'HW_ENCODERS=2',
            'RK_RGA_LIB=1',
            'HW_CODECS=4',
            'SW_CODECS=12',
        ])
        caps = parse_capabilities(raw_verified, host_cgroup_v2=True)
        self.assertTrue(caps['features']['rk3588_accel'])
        self.assertTrue(caps['features']['rk3588_verified'])
        self.assertTrue(caps['graphics']['mali'])
        self.assertTrue(caps['graphics']['mali_active'])
        self.assertTrue(caps['graphics']['rga'])
        self.assertTrue(caps['graphics']['rga_userspace'])
        self.assertTrue(caps['media']['mpp'])
        self.assertEqual(caps['media']['rk_mpp_codec_count'], 4)
        self.assertEqual(caps['media']['rk_mpp_encoder_count'], 2)
        self.assertEqual(caps['recommended']['gpu_mode'], 'host')
        self.assertTrue(caps['recommended']['hw_codec'])
        self.assertEqual(caps['recommended']['stream_encoder'], 'android_hw')

    def test_engine_create_args_includes_rk3588_devices(self):
        import engine
        with tempfile.TemporaryDirectory() as tmp:
            docker = MagicMock()
            docker.info.return_value = {'NCPU': 8, 'Architecture': 'aarch64', 'OSType': 'linux'}
            plat = engine.Platform(tmp, docker, privileged=True)
            plat._detect_hw_accel = lambda: {
                'platform': 'rk3588',
                'mali': True,
                'mpp': True,
                'rga': True,
                'dma_heap': True,
                'dri_render_nodes': ['/dev/dri/renderD128'],
                'passthrough_devices': ['/dev/mali0', '/dev/mpp_service', '/dev/rga'],
            }
            spec = {'memory': 3072, 'cpus': 2.0, 'cpuset': '', 'width': 720, 'height': 1280,
                    'fps': 30, 'dpi': 320, 'dns': [], 'properties': {}}
            with patch.object(engine.platform, 'system', return_value='Linux'), \
                 patch.object(engine, 'android_mounts', return_value=[]):
                args = plat._create_args('KILO00000000000000000001', spec, 'redroid/redroid:16', 'host', 15555, {})
                self.assertIn('/dev/mali0:/dev/mali0', args)
                self.assertIn('/dev/mpp_service:/dev/mpp_service', args)
                self.assertIn('/dev/rga:/dev/rga', args)
                self.assertIn('/dev/dri/renderD128:/dev/dri/renderD128', args)

                args_off = plat._create_args('KILO00000000000000000001', spec, 'redroid/redroid:16', 'host', 15555,
                                             {'hw_accel': 'off'})
                self.assertNotIn('/dev/mali0:/dev/mali0', args_off)


class SelfHealingWatchdogTests(unittest.TestCase):
    def test_tier1_soft_recovery_avoids_container_restart(self):
        clock = [1000.0]
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'watchdog.jsonl'
            wd = SelfHealingWatchdog(log_path=log, now=lambda: clock[0])
            t1 = MagicMock(return_value=True)
            t2 = MagicMock(return_value=True)

            res = wd.handle_anomaly('KILO00000000000000000001', 'framework_hung', on_tier1=t1, on_tier2=t2)
            self.assertEqual(res, {'handled': True, 'tier': 1, 'outcome': 'recovered'})
            t1.assert_called_once()
            t2.assert_not_called()
            self.assertEqual(wd.status()['stats']['tier1_recoveries'], 1)
            lines = log.read_text(encoding='utf-8').strip().splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0])['outcome'], 'recovered')

    def test_tier1_failure_escalates_to_tier2_and_quarantines_after_cap(self):
        clock = [1000.0]
        wd = SelfHealingWatchdog(max_retries=3, base_backoff=30.0, window_seconds=1800.0, now=lambda: clock[0])

        # Attempt 1: Tier 1 fails -> Tier 2 fails
        res1 = wd.handle_anomaly('KILO00000000000000000001', 'framework_hung',
                                 on_tier1=lambda *_: False, on_tier2=lambda *_: False)
        self.assertEqual(res1['tier'], 2)
        self.assertEqual(res1['outcome'], 'failed')

        # Immediate retry blocked by backoff (30s)
        res_bo = wd.handle_anomaly('KILO00000000000000000001', 'framework_hung', on_tier2=lambda *_: True)
        self.assertFalse(res_bo['handled'])
        self.assertTrue(res_bo['skipped'].startswith('backoff:'))

        # Attempt 2 after 35s
        clock[0] += 35.0
        res2 = wd.handle_anomaly('KILO00000000000000000001', 'container_exited', on_tier2=lambda *_: False)
        self.assertEqual(res2['outcome'], 'failed')

        # Backoff is now 60s; 40s should still be blocked
        clock[0] += 40.0
        self.assertFalse(wd.can_recover('KILO00000000000000000001')[0])

        # Attempt 3 after another 30s (total 70s) -> fails and triggers quarantine
        clock[0] += 30.0
        res3 = wd.handle_anomaly('KILO00000000000000000001', 'container_exited', on_tier2=lambda *_: False)
        self.assertEqual(res3['outcome'], 'failed')
        self.assertTrue(wd.is_quarantined('KILO00000000000000000001'))

        # Further attempts are blocked indefinitely until reset
        clock[0] += 500.0
        res4 = wd.handle_anomaly('KILO00000000000000000001', 'container_exited', on_tier2=lambda *_: True)
        self.assertEqual(res4, {'handled': False, 'skipped': 'quarantined'})

        # Operator resets quarantine -> allowed again
        wd.reset('KILO00000000000000000001')
        self.assertFalse(wd.is_quarantined('KILO00000000000000000001'))
        res5 = wd.handle_anomaly('KILO00000000000000000001', 'container_exited', on_tier2=lambda *_: True)
        self.assertEqual(res5, {'handled': True, 'tier': 2, 'outcome': 'recovered'})

    def test_guards_skip_frozen_busy_and_protected(self):
        wd = SelfHealingWatchdog()
        t2 = MagicMock(return_value=True)
        self.assertEqual(wd.handle_anomaly('id1', 'container_exited', is_frozen=True, on_tier2=t2)['skipped'], 'frozen')
        self.assertEqual(wd.handle_anomaly('id1', 'container_exited', is_busy=True, on_tier2=t2)['skipped'], 'busy')
        self.assertEqual(wd.handle_anomaly('id1', 'container_exited', is_protected=True, on_tier2=t2)['skipped'], 'protected')
        t2.assert_not_called()

    def test_tier1_soft_recovery_respects_retry_cap_even_with_bypass_backoff(self):
        clock = [1000.0]
        wd = SelfHealingWatchdog(max_retries=3, base_backoff=30.0, window_seconds=1800.0, now=lambda: clock[0])
        for i in range(3):
            res = wd.handle_anomaly('KILO00000000000000000001', 'framework_hung',
                                    bypass_backoff=True, on_tier1=lambda *_: True, on_tier2=lambda *_: True)
            self.assertEqual(res, {'handled': True, 'tier': 1, 'outcome': 'recovered'}, f'attempt {i+1}')
        # 4th soft recovery in same window must be blocked and quarantined.
        res4 = wd.handle_anomaly('KILO00000000000000000001', 'framework_hung',
                                 bypass_backoff=True, on_tier1=lambda *_: True, on_tier2=lambda *_: True)
        self.assertEqual(res4, {'handled': False, 'skipped': 'quarantined'})
        self.assertTrue(wd.is_quarantined('KILO00000000000000000001'))

    def test_adbd_down_triggers_tier1_adbd_recovery(self):
        import engine
        with tempfile.TemporaryDirectory() as tmp:
            docker = MagicMock()
            docker.info.return_value = {'NCPU': 4, 'Architecture': 'aarch64', 'OSType': 'linux'}
            plat = engine.Platform(tmp, docker, privileged=True)
            ident = 'KILO00000000000000000002'
            spec = {'memory': 2048, 'cpus': 2.0, 'auto_recover': True, 'framework_recover': True}
            plat.db.execute(
                "INSERT INTO instances(id,name,image,port,state,created,spec) VALUES(?,?,?,?,?,?,?)",
                (ident, 'adbd-test', 'redroid16', 15556, 'running', '2026-01-01', json.dumps(spec)),
            )
            plat.db.execute("INSERT INTO events VALUES(?,?,?,?)", (1.0, ident, 'run', 'confirmed'))
            plat.db.commit()
            detail = {
                'Id': 'cid-adbd',
                'Config': {'Labels': {'kiloray.owner': plat.owner, 'kiloray.id': ident}},
                'State': {'Status': 'running', 'Running': True, 'Paused': False, 'OOMKilled': False, 'StartedAt': 'boot-1'},
            }
            docker.inspect.return_value = detail
            statuses = iter(['healthy', 'adbd_down', 'adbd_down', 'adbd_down'])
            plat._framework_status = lambda cid: next(statuses)
            recovered = []
            plat._soft_recover_service = lambda cid, anom: (recovered.append((cid, anom)) or True)

            # 1st probe: healthy (arms watchdog)
            plat._probe_framework(ident, '2026-01-01', 'cid-adbd', detail)
            # 2nd probe: adbd_down (strike 1)
            tok, ts, cnt = plat.framework_checks[ident]
            plat.framework_checks[ident] = (tok, ts - 30, cnt)
            plat._probe_framework(ident, '2026-01-01', 'cid-adbd', detail)
            self.assertEqual(recovered, [])
            # 3rd probe: adbd_down (strike 2 -> triggers Tier-1 adbd_unresponsive recovery)
            tok, ts, cnt = plat.framework_checks[ident]
            plat.framework_checks[ident] = (tok, ts - 30, cnt)
            plat._probe_framework(ident, '2026-01-01', 'cid-adbd', detail)
            self.assertEqual(recovered, [('cid-adbd', 'adbd_unresponsive')])
            attempts = plat.db.execute(
                "SELECT count(*) FROM events WHERE id=? AND action='auto-recover' AND result='attempt'", (ident,)
            ).fetchone()[0]
            self.assertEqual(attempts, 1)

    def test_mixed_framework_and_adbd_anomalies_count_independently(self):
        import engine
        with tempfile.TemporaryDirectory() as tmp:
            docker = MagicMock()
            docker.info.return_value = {'NCPU': 4, 'Architecture': 'aarch64', 'OSType': 'linux'}
            plat = engine.Platform(tmp, docker, privileged=True)
            ident = 'KILO00000000000000000003'
            spec = {'memory': 2048, 'cpus': 2.0, 'auto_recover': True, 'framework_recover': True}
            plat.db.execute(
                "INSERT INTO instances(id,name,image,port,state,created,spec) VALUES(?,?,?,?,?,?,?)",
                (ident, 'mixed-test', 'redroid16', 15557, 'running', '2026-01-01', json.dumps(spec)),
            )
            plat.db.commit()
            detail = {
                'Id': 'cid-mix',
                'Config': {'Labels': {'kiloray.owner': plat.owner, 'kiloray.id': ident}},
                'State': {'Status': 'running', 'Running': True, 'Paused': False, 'OOMKilled': False, 'StartedAt': 'boot-1'},
            }
            statuses = iter(['healthy', 'unavailable', 'adbd_down'])
            plat._framework_status = lambda cid: next(statuses)
            recovered = []
            plat._recover_one = lambda *a, **kw: recovered.append((a, kw))

            plat._probe_framework(ident, '2026-01-01', 'cid-mix', detail)
            for _ in range(2):
                tok, ts, cnt = plat.framework_checks[ident]
                plat.framework_checks[ident] = (tok, ts - 30, cnt)
                plat._probe_framework(ident, '2026-01-01', 'cid-mix', detail)
            # healthy -> unavailable (1) -> adbd_down (resets to 1) must NOT trigger recovery!
            self.assertEqual(recovered, [])
            self.assertEqual(plat.framework_checks[ident][2], 1)
            self.assertEqual(plat.framework_anomaly_kind[ident], 'adbd_down')


class ThawBackoffTests(unittest.TestCase):
    def test_failed_thaw_backoff_prevents_reconcile_hammering(self):
        clock = [100.0]
        docker = MagicMock()
        thaw_calls = []

        def failing_thaw(cid):
            thaw_calls.append((clock[0], cid))
            raise RuntimeError('docker unpause failed')

        sched = ResourceScheduler(docker, on_freeze=lambda cid: None, on_thaw=failing_thaw, now=lambda: clock[0])
        sched.freeze('guest1', container={'Id': 'cid1'})
        # Switch to performance so reconcile wants to thaw it.
        sched.set_power_mode('guest1', 'performance')

        # First reconcile attempts thaw and fails -> sets 30s backoff.
        sched.reconcile({'guest1': 2.0}, power_modes={'guest1': 'performance'},
                        resolve=lambda ids: {'guest1': ('cid1', 'frozen')})
        self.assertEqual(len(thaw_calls), 1)

        # Next tick 6s later: must NOT hammer on_thaw.
        clock[0] += 6.0
        sched.reconcile({'guest1': 2.0}, power_modes={'guest1': 'performance'},
                        resolve=lambda ids: {'guest1': ('cid1', 'frozen')})
        self.assertEqual(len(thaw_calls), 1)

        # After 31s backoff expires -> retries once.
        clock[0] += 26.0
        sched.reconcile({'guest1': 2.0}, power_modes={'guest1': 'performance'},
                        resolve=lambda ids: {'guest1': ('cid1', 'frozen')})
        self.assertEqual(len(thaw_calls), 2)


class TwoTierSwapAndKsmPackagingTests(unittest.TestCase):
    def test_tune_two_tier_swapfile_and_overcommit_roundtrip(self):
        tune = _load_module('kiloray_tune_test', 'deploy/linux/tune.py')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'tune-state.json'
            swaps = root / 'swaps'
            swaps.write_text('Filename Type Size Used Priority\n/dev/zram0 partition 4194304 0 100\n')
            meminfo = root / 'meminfo'
            meminfo.write_text('MemTotal: 16777216 kB\n')
            swapfile = root / 'swapfile'
            sysctl = {
                '/proc/sys/vm/swappiness': 60,
                '/proc/sys/vm/page-cluster': 3,
                '/proc/sys/vm/overcommit_memory': 0,
            }

            def fake_run(cmd, **kwargs):
                if cmd[0] == 'fallocate':
                    swapfile.write_bytes(b'\0' * 16)
                elif cmd[0] == 'swapon' and cmd[-1] == str(swapfile):
                    swaps.write_text(swaps.read_text() + f'{swapfile} file 8388608 0 10\n')
                elif cmd[0] == 'swapoff' and cmd[-1] == str(swapfile):
                    lines = [l for l in swaps.read_text().splitlines() if not l.startswith(str(swapfile))]
                    swaps.write_text('\n'.join(lines) + '\n')

            def fake_write(path, val, dry_run=False):
                if not dry_run and path in sysctl:
                    sysctl[path] = int(val)

            with patch.multiple(tune, PROC_MEMINFO=meminfo, PROC_SWAPS=swaps,
                                KSM_DIR=root / 'ksm', SYS_BLOCK=root / 'block'), \
                 patch.object(tune.os, 'geteuid', return_value=0), \
                 patch.object(tune.subprocess, 'run', side_effect=fake_run), \
                 patch.object(tune, '_read_int', side_effect=lambda p: sysctl.get(p)), \
                 patch.object(tune, '_write_text', side_effect=fake_write):
                res = tune.apply_tuning(enable_ksm=False, swapfile_gb=8, swapfile_path=swapfile,
                                        overcommit=True, state_file=state)
                self.assertTrue(res['applied'])
                self.assertEqual(res['target_swapfile_gib'], 8)
                self.assertEqual(sysctl['/proc/sys/vm/overcommit_memory'], 1)
                self.assertTrue(swapfile.exists())

                tune.reset_tuning(state_file=state)
                self.assertEqual(sysctl['/proc/sys/vm/overcommit_memory'], 0)
                self.assertFalse(swapfile.exists())

    def test_tune_refuses_existing_swapfile_and_replaced_file_on_reset(self):
        tune = _load_module('kiloray_tune_safety_test', 'deploy/linux/tune.py')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'tune-state.json'
            swaps = root / 'swaps'
            swaps.write_text('Filename Type Size Used Priority\n/dev/zram0 partition 4194304 0 100\n')
            meminfo = root / 'meminfo'
            meminfo.write_text('MemTotal: 16777216 kB\n')
            existing = root / 'user-important-file'
            existing.write_text('keep me')
            sysctl = {'/proc/sys/vm/swappiness': 60, '/proc/sys/vm/page-cluster': 3, '/proc/sys/vm/overcommit_memory': 0}

            with patch.multiple(tune, PROC_MEMINFO=meminfo, PROC_SWAPS=swaps,
                                KSM_DIR=root / 'ksm', SYS_BLOCK=root / 'block'), \
                 patch.object(tune.os, 'geteuid', return_value=0), \
                 patch.object(tune.subprocess, 'run'), \
                 patch.object(tune, '_read_int', side_effect=lambda p: sysctl.get(p)), \
                 patch.object(tune, '_write_text'):
                # Must refuse to overwrite an existing file
                with self.assertRaises(FileExistsError):
                    tune.apply_tuning(enable_ksm=False, swapfile_gb=4, swapfile_path=existing, state_file=state)
                self.assertEqual(existing.read_text(), 'keep me')

            # Create legitimate swapfile, then replace it with a different file (different inode)
            sf = root / 'managed-swap'
            def fake_run(cmd, **kwargs):
                if cmd[0] == 'swapon' and cmd[-1] == str(sf):
                    swaps.write_text(swaps.read_text() + f'{sf} file 4194304 0 10\n')

            with patch.multiple(tune, PROC_MEMINFO=meminfo, PROC_SWAPS=swaps,
                                KSM_DIR=root / 'ksm', SYS_BLOCK=root / 'block'), \
                 patch.object(tune.os, 'geteuid', return_value=0), \
                 patch.object(tune.subprocess, 'run', side_effect=fake_run), \
                 patch.object(tune, '_read_int', side_effect=lambda p: sysctl.get(p)), \
                 patch.object(tune, '_write_text'):
                tune.apply_tuning(enable_ksm=False, swapfile_gb=4, swapfile_path=sf, state_file=state)
                sf.unlink()
                sf.write_text('operator replaced file')
                out = tune.reset_tuning(state_file=state)
                self.assertTrue(sf.exists())
                self.assertEqual(sf.read_text(), 'operator replaced file')
                self.assertTrue(any('refusing to remove' in a for a in out['actions']))

    def test_tune_repeat_apply_merges_new_settings_for_full_rollback(self):
        tune = _load_module('kiloray_tune_merge_test', 'deploy/linux/tune.py')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'tune-state.json'
            swaps = root / 'swaps'
            swaps.write_text('Filename Type Size Used Priority\n/dev/zram0 partition 4194304 0 100\n')
            meminfo = root / 'meminfo'
            meminfo.write_text('MemTotal: 16777216 kB\n')
            sf = root / 'swapfile'
            sysctl = {'/proc/sys/vm/swappiness': 60, '/proc/sys/vm/page-cluster': 3, '/proc/sys/vm/overcommit_memory': 0}

            def fake_run(cmd, **kwargs):
                if cmd[0] == 'swapon' and cmd[-1] == str(sf):
                    swaps.write_text(swaps.read_text() + f'{sf} file 4194304 0 10\n')
                elif cmd[0] == 'swapoff' and cmd[-1] == str(sf):
                    lines = [l for l in swaps.read_text().splitlines() if not l.startswith(str(sf))]
                    swaps.write_text('\n'.join(lines) + '\n')

            def fake_write(path, val, dry_run=False):
                if not dry_run and path in sysctl:
                    sysctl[path] = int(val)

            with patch.multiple(tune, PROC_MEMINFO=meminfo, PROC_SWAPS=swaps,
                                KSM_DIR=root / 'ksm', SYS_BLOCK=root / 'block'), \
                 patch.object(tune.os, 'geteuid', return_value=0), \
                 patch.object(tune.subprocess, 'run', side_effect=fake_run), \
                 patch.object(tune, '_read_int', side_effect=lambda p: sysctl.get(p)), \
                 patch.object(tune, '_write_text', side_effect=fake_write):
                # 1st apply: only swappiness/page-cluster (no swapfile, no overcommit)
                tune.apply_tuning(enable_ksm=False, state_file=state)
                self.assertEqual(sysctl['/proc/sys/vm/swappiness'], 100)
                # 2nd apply: adds swapfile + overcommit
                tune.apply_tuning(enable_ksm=False, swapfile_gb=4, swapfile_path=sf, overcommit=True, state_file=state)
                self.assertTrue(sf.exists())
                self.assertEqual(sysctl['/proc/sys/vm/overcommit_memory'], 1)
                # Reset must roll back BOTH 1st-apply and 2nd-apply changes
                tune.reset_tuning(state_file=state)
                self.assertEqual(sysctl['/proc/sys/vm/swappiness'], 60)
                self.assertEqual(sysctl['/proc/sys/vm/page-cluster'], 3)
                self.assertEqual(sysctl['/proc/sys/vm/overcommit_memory'], 0)
                self.assertFalse(sf.exists())

    def test_tune_persists_zram_on_swapfile_conflict_cleans_multiple_swapfiles_and_restores_ksm(self):
        tune = _load_module('kiloray_tune_edge_test', 'deploy/linux/tune.py')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'tune-state.json'
            swaps = root / 'swaps'
            swaps.write_text('Filename Type Size Used Priority\n')
            meminfo = root / 'meminfo'
            meminfo.write_text('MemTotal: 16777216 kB\n')
            zram = root / 'block/zram0'
            zram.mkdir(parents=True)
            (zram / 'disksize').write_text('0')
            (zram / 'comp_algorithm').write_text('[lzo] zstd')
            ksm = root / 'ksm'
            ksm.mkdir()
            (ksm / 'run').write_text('0')
            (ksm / 'pages_to_scan').write_text('100')
            (ksm / 'sleep_millisecs').write_text('50')
            conflict = root / 'already-exists'
            conflict.write_text('do not touch')
            sf1 = root / 'swap1'
            sf2 = root / 'swap2'
            sysctl = {'/proc/sys/vm/swappiness': 60, '/proc/sys/vm/page-cluster': 3}

            def fake_run(cmd, **kwargs):
                if cmd[0] == 'swapon':
                    swaps.write_text(swaps.read_text() + f'{cmd[-1]} file 4194304 0 10\n')
                elif cmd[0] == 'swapoff':
                    lines = [l for l in swaps.read_text().splitlines() if not l.startswith(cmd[-1])]
                    swaps.write_text('\n'.join(lines) + '\n')

            def fake_write(path, val, dry_run=False):
                if dry_run:
                    return
                if path in sysctl:
                    sysctl[path] = int(val)
                else:
                    Path(path).write_text(str(val))

            with patch.multiple(tune, PROC_MEMINFO=meminfo, PROC_SWAPS=swaps,
                                KSM_DIR=ksm, SYS_BLOCK=root / 'block'), \
                 patch.object(tune.os, 'geteuid', return_value=0), \
                 patch.object(tune.subprocess, 'run', side_effect=fake_run), \
                 patch.object(tune, '_read_int', side_effect=lambda p: sysctl[p] if p in sysctl else int(Path(p).read_text().strip())), \
                 patch.object(tune, '_write_text', side_effect=fake_write):
                # 1. ZRAM succeeds, then swapfile conflicts -> state_file MUST still record zram0
                with self.assertRaises(FileExistsError):
                    tune.apply_tuning(enable_ksm=True, swapfile_gb=2, swapfile_path=conflict, state_file=state)
                self.assertTrue(state.exists())
                self.assertEqual(json.loads(state.read_text())['zram_device'], '/dev/zram0')

                # 2. Apply two different swapfiles + KSM -> both swapfiles & original KSM params restored on reset
                tune.apply_tuning(enable_ksm=True, ksm_pages_to_scan=2000, ksm_sleep_ms=10,
                                  swapfile_gb=2, swapfile_path=sf1, state_file=state)
                tune.apply_tuning(enable_ksm=True, ksm_pages_to_scan=4000, ksm_sleep_ms=5,
                                  swapfile_gb=2, swapfile_path=sf2, state_file=state)
                self.assertTrue(sf1.exists() and sf2.exists())
                self.assertEqual((ksm / 'pages_to_scan').read_text(), '4000')
                self.assertEqual((ksm / 'sleep_millisecs').read_text(), '5')

                tune.reset_tuning(state_file=state)
                self.assertFalse(sf1.exists())
                self.assertFalse(sf2.exists())
                self.assertEqual((ksm / 'run').read_text(), '0')
                self.assertEqual((ksm / 'pages_to_scan').read_text(), '100')
                self.assertEqual((ksm / 'sleep_millisecs').read_text(), '50')

    def test_source_files_manifest_includes_new_files(self):
        listed = set((ROOT / 'tools/source-files.txt').read_text(encoding='utf-8').splitlines())
        for rel in ('deploy/linux/ksm_init.c', 'server/watchdog.py', 'tests/test_watchdog_and_hw_accel.py'):
            self.assertIn(rel, listed)

    def test_package_includes_ksm_init_and_watchdog(self):
        pkg = _load_module('kiloray_package_test', 'deploy/linux/package.py')
        payload = pkg.files()
        self.assertIn('deploy/linux/ksm_init.c', payload)
        self.assertIn('watchdog.py', payload)

    def test_installer_ksm_init_handles_missing_compiler_gracefully(self):
        inst = _load_module('kiloray_installer_test', 'deploy/linux/installer.py')
        with tempfile.TemporaryDirectory() as tmp:
            rel = Path(tmp) / 'rel'
            (rel / 'deploy/linux').mkdir(parents=True)
            (rel / 'deploy/linux/ksm_init.c').write_text('int main(void){return 0;}\n')
            with patch.object(inst.shutil, 'which', return_value=None):
                self.assertFalse(inst.install_ksm_init(rel, target=Path(tmp) / 'kiloray-ksm-init'))

    def test_engine_ensure_guest_adb_auth_injects_pubkey_via_env(self):
        import engine as eng_mod
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            adb_dir = state / 'adb' / '.android'
            adb_dir.mkdir(parents=True)
            (adb_dir / 'adbkey.pub').write_text('QAAAAFakeKeyForTest root@rk3588\n', encoding='utf-8')
            calls = []

            class FakeDocker:
                def run(self, args, timeout=25):
                    calls.append(args)
                    return ''

            eng = eng_mod.Platform.__new__(eng_mod.Platform)
            eng.stream_dir = state / 'streams'
            eng.docker = FakeDocker()
            self.assertTrue(eng._ensure_guest_adb_auth('kiloray-TEST123'))
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][:3], ['exec', '-e', 'KILORAY_ADB_PUB=QAAAAFakeKeyForTest root@rk3588'])
            self.assertEqual(calls[0][3], 'kiloray-TEST123')


if __name__ == '__main__':
    unittest.main()
