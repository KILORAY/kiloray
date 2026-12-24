"""Offline tests. Deployment targets are always temporary directories."""
import contextlib
import errno
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'server'), str(ROOT)]

spec = importlib.util.spec_from_file_location('linux_installer', Path(__file__).with_name('installer.py'))
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

spec = importlib.util.spec_from_file_location('linux_tune', Path(__file__).with_name('tune.py'))
tune = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tune)


class PackageLayoutTest(unittest.TestCase):
    def test_isolated_cli_imports_from_checkout_and_flat_release(self):
        from deploy.linux.package import files

        payload = files()
        self.assertNotIn('test_camera_api.py', payload)
        self.assertFalse(any(name.startswith('server/') for name in payload))
        for name in ('server.py', 'camera_api.py', 'project_layout.py'):
            self.assertEqual(payload[name], (ROOT / 'server' / name).read_bytes())
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp)
            for name, data in payload.items():
                target = release / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            # Match the installed CLI's isolated interpreter, from an unrelated cwd.
            for name in ('deploy/linux/image.py', 'deploy/linux/relay.py',
                         'build-x86-arm-image.py', 'verify-x86-translation.py'):
                source = ROOT / name if '/' in name else ROOT / 'tools' / name
                for entry in (source, release / name):
                    with self.subTest(entry=entry):
                        result = subprocess.run([sys.executable, '-IBu', str(entry), '--help'],
                                                cwd=release.parent, capture_output=True, timeout=15)
                        self.assertEqual(result.returncode, 0, result.stderr)


class TuneTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.state = self.root / 'state.json'
        self.zram = self.root / 'block/zram0'
        self.swaps = self.root / 'swaps'
        self.swaps.write_text('Filename Type Size Used Priority\n')
        (self.root / 'meminfo').write_text('MemTotal: 8388608 kB\n')
        stack.enter_context(patch.multiple(tune, PROC_MEMINFO=self.root / 'meminfo', PROC_SWAPS=self.swaps,
                                           KSM_DIR=self.root / 'ksm', SYS_BLOCK=self.zram.parent))
        stack.enter_context(patch.object(tune.os, 'geteuid', return_value=0))
        self.sleep = stack.enter_context(patch.object(tune.time, 'sleep'))
        self.run = stack.enter_context(patch.object(tune.subprocess, 'run', side_effect=self.command))
        self.sysctl = {'/proc/sys/vm/swappiness': 60, '/proc/sys/vm/page-cluster': 3}
        read_int = tune._read_int
        stack.enter_context(patch.object(tune, '_read_int',
            side_effect=lambda p: self.sysctl[p] if p in self.sysctl else read_int(p)))
        self.write = stack.enter_context(patch.object(tune, '_write_text', side_effect=self.write_setting))

    def write_setting(self, path, value, dry_run=False):
        if dry_run:
            return
        if path in self.sysctl:
            self.sysctl[path] = int(value)
            return
        self.assertEqual(path.parent, self.zram)
        path.write_text(value)

    def command(self, args, **kwargs):
        if args == ['modprobe', 'zram']:
            self.zram.mkdir(parents=True)
            (self.zram / 'disksize').write_text('0')
            (self.zram / 'comp_algorithm').write_text('[lzo] zstd')
        elif args[0] == 'swapon':
            self.swaps.write_text(self.swaps.read_text() + '/dev/zram0 partition 4194304 0 100\n')
        elif args[0] not in ('udevadm', 'mkswap', 'swapoff'):
            raise AssertionError(args)

    def apply(self, dry_run=False):
        return tune.apply_tuning(enable_ksm=False, state_file=self.state, dry_run=dry_run)

    def test_fresh_device_busy_retries_without_reset_and_preserves_first_state(self):
        def busy_once(path, value, dry_run=False):
            if path == self.zram / 'disksize' and not self.sleep.called:
                raise OSError(errno.EBUSY, 'opening device')
            self.write_setting(path, value, dry_run)
        self.write.side_effect = busy_once
        self.apply()
        self.sleep.assert_called_once()
        self.assertEqual([c.args[0][0] for c in self.run.call_args_list], ['modprobe', 'udevadm', 'mkswap', 'swapon'])
        self.assertEqual((self.zram / 'disksize').read_text(), str(4 * 1024**3))
        self.assertFalse((self.zram / 'reset').exists())
        original = self.state.read_bytes()
        self.assertEqual(json.loads(original), dict(swappiness=60, page_cluster=3, ksm_run=None, zram_device='/dev/zram0'))
        self.run.reset_mock()
        self.apply()
        self.run.assert_not_called()
        self.assertEqual(self.state.read_bytes(), original)
        tune.reset_tuning(state_file=self.state)
        self.assertEqual(self.sysctl, {'/proc/sys/vm/swappiness': 60, '/proc/sys/vm/page-cluster': 3})

    def test_occupied_non_swap_device_is_never_reset_or_formatted(self):
        self.zram.mkdir(parents=True)
        (self.zram / 'disksize').write_text('1048576')
        with self.assertRaisesRegex(RuntimeError, 'empty'):
            self.apply()
        self.assertFalse(self.state.exists())
        self.run.assert_not_called()
        self.write.assert_not_called()
        self.state.write_text(json.dumps({'zram_device': '/dev/zram0'}))
        tune.reset_tuning(state_file=self.state)
        self.run.assert_not_called()
        self.write.assert_not_called()

    def test_new_device_claimed_during_retry_is_left_alone(self):
        def claimed(*_):
            (self.zram / 'disksize').write_text('1048576')
            raise OSError(errno.EBUSY, 'already initialized')
        self.write.side_effect = claimed
        with self.assertRaisesRegex(RuntimeError, 'empty'):
            self.apply()
        self.write.assert_called_once()
        self.assertEqual(self.run.call_count, 2)
        self.assertFalse(self.state.exists())

    def test_busy_wait_is_bounded_and_never_retries_an_existing_device(self):
        self.write.side_effect = OSError(errno.EBUSY, 'busy')
        with self.assertRaises(OSError):
            self.apply()
        self.assertGreater(self.sleep.call_count, 0)
        self.assertLess(self.sleep.call_count, 10)
        self.sleep.reset_mock()
        with self.assertRaises(OSError):
            self.apply()
        self.sleep.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_udev_claiming_swap_during_settle_preserves_external_ownership(self):
        def claim(args, **kwargs):
            self.command(args, **kwargs)
            if args[0] == 'udevadm':
                (self.zram / 'disksize').write_text('1048576')
                self.swaps.write_text(self.swaps.read_text() + '/dev/zram0 partition 1024 0 5\n')
        self.run.side_effect = claim
        self.apply()
        self.assertIsNone(json.loads(self.state.read_text())['zram_device'])
        self.apply()
        tune.reset_tuning(state_file=self.state)
        self.assertEqual([c.args[0][0] for c in self.run.call_args_list], ['modprobe', 'udevadm'])
        self.assertFalse((self.zram / 'reset').exists())

    def test_dry_run_never_loads_modules_or_changes_host_settings(self):
        self.apply(dry_run=True)
        self.run.assert_not_called()
        self.assertFalse(self.state.exists())
        self.assertFalse(self.zram.exists())
        self.assertEqual(self.sysctl['/proc/sys/vm/swappiness'], 60)


class WifiTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.radio_root = self.root / 'sys/devices/virtual/mac80211_hwsim'
        self.phys = self.root / 'sys/class/ieee80211'
        self.state = self.root / 'run/kiloray-wifi'
        self.state.mkdir(parents=True)
        self.radios = self.state / 'radios'
        forward = self.root / 'proc/sys/net/ipv4/ip_forward'
        forward.parent.mkdir(parents=True)
        forward.write_text('1\n')
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        for tool in ('readlink', 'cat', 'mv'):
            (self.bin / tool).symlink_to(shutil.which(tool))
        for tool in ('modprobe', 'ip', 'iptables', 'hostapd', 'dnsmasq'):
            stub = self.bin / tool
            stub.write_text('#!/bin/bash\necho "${0##*/} $*" >> commands\n')
            stub.chmod(0o755)
        self.add_device(0, self.root / 'sys/devices/pci0', 'iwlwifi')
        for i in range(16):
            self.add_device(i+1, self.radio_root / f'hwsim{i}', 'mac80211_hwsim')

    def add_device(self, n, device, driver):
        phy = device / 'ieee80211' / f'phy{n}'
        phy.mkdir(parents=True)
        (phy / 'device').symlink_to(device)
        (self.root / driver).mkdir(exist_ok=True)
        (device / 'driver').symlink_to(self.root / driver)
        port = device / 'net' / f'wlan{n}'
        port.mkdir(parents=True)
        (port / 'phy80211').symlink_to(phy)
        self.phys.mkdir(parents=True, exist_ok=True)
        (self.phys / phy.name).symlink_to(phy)
        net = self.root / 'sys/class/net'
        net.mkdir(parents=True, exist_ok=True)
        (net / port.name).symlink_to(port)

    def launch(self):
        script = re.sub(r'/(?:sys|run|proc/sys)/', lambda m: '"$LAB"' + m[0], installer.WIFI_AP)
        return subprocess.run(['/bin/bash', '-c', script], env={'LAB': str(self.root), 'PATH': str(self.bin)},
                              cwd=self.root, capture_output=True, timeout=10)

    def test_no_preexisting_simulation_or_physical_radio_is_claimed(self):
        module = self.root / 'sys/module/mac80211_hwsim'
        module.mkdir(parents=True)
        self.assertNotEqual(self.launch().returncode, 0)
        self.assertFalse((self.root / 'commands').exists())
        module.rmdir()
        (self.radio_root / 'hwsim0/driver').unlink()
        self.assertNotEqual(self.launch().returncode, 0)
        self.assertFalse(self.radios.exists())
        self.assertNotIn('ip link', (self.root / 'commands').read_text())

    def test_only_new_verified_guest_radios_are_handed_to_the_engine(self):
        import engine
        with patch.multiple(engine, WIFI_RADIOS=self.radios, IEEE80211=self.phys, HWSIM_ROOT=self.radio_root):
            result = self.launch()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('interface=wlan1\n', (self.state / 'hostapd.conf').read_text())
            self.assertEqual(len(list(engine._guest_radios())), 15)
            self.radios.write_text('phy0 hwsim1\nphy1 hwsim0\nphy2 hwsim1\nphy3 hwsim2\n')
            (self.radio_root / 'hwsim1/driver').unlink()
            self.assertEqual(list(engine._guest_radios()), [('phy3', 'wlan3')])


class InstallerTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.package = self.root / 'package'
        prefix = self.root / 'opt/kiloray'
        state = self.root / 'var/lib/kiloray'
        stack.enter_context(patch.multiple(installer, PACKAGE=self.package, PREFIX=prefix,
            CURRENT=prefix / 'current', STATE=state, CLI=self.root / 'bin/kiloray',
            CREDENTIAL=self.root / 'etc/kiloray/public.json', UNITS=self.root / 'units',
            MODULES_LOAD=self.root / 'etc/modules-load.d', DOCKER_CONFIG=self.root / 'etc/docker/daemon.json',
            WIFI_SCRIPT=self.root / 'lib/wifi-ap.sh', WIFI_RADIOS=self.root / 'radios'))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        installer.UNITS.mkdir()
        self.images = state / 'linux-runtime/images.json'
        self.run = stack.enter_context(patch.object(installer, 'run', side_effect=self.command))
        self.probe = stack.enter_context(patch.object(installer, 'available', return_value=False))
        self.wait = stack.enter_context(patch.object(installer, 'wait_ready'))
        stack.enter_context(patch.object(installer, 'output', return_value='28'))
        # Any unexpected network/command path must fail the test before taking effect.
        stack.enter_context(patch.object(installer.socket, 'create_connection', side_effect=AssertionError))
        stack.enter_context(patch.object(installer.subprocess, 'run', side_effect=AssertionError))
        self.files = ('KILORAY-RELEASE', 'project_layout.py', 'camera_api.py', 'server.py', 'host_services.py', 'public-gateway.cjs',
                      'plugin_format.py', 'plugin_registry.py', 'plugin-sdk/signature.cjs', 'deploy/linux/plugin_cli.py',
                      'resources/hal-x86_64/kiloray-sensors-service',
                      'resources/radio-aidl-x86_64/kiloray-radio-aidl-service',
                      'resources/camera-x86_64/kiloray-camera-service',
                      'resources/camera-x86_64/kiloray-camera.rc',
                      'resources/health-x86_64/kiloray-health-service',
                      'resources/wifi-x86_64/kiloray-supplicant-service',
                      'deploy/linux/kiloray', 'deploy/linux/kernel.py', 'deploy/linux/pair.py',
                      'deploy/linux/image.py', 'deploy/linux/installer.py', 'resources/scrcpy/scrcpy-server',
                      'android_images.py', 'digitalis.py', 'resources/redroid-images.json',
                      'build-x86-arm-image.py', 'verify-x86-translation.py',
                      'resources/translation-probe/Arm64Probe.apk',
                      'resources/translation/com.android.runtime-15581820.apex',
                      'resources/translation/digitalis-prebuilts-android16-2026-11-23-246557a3.tar.gz',
                      'node_modules/ws/package.json', *('deploy/linux/' + f for f in (*installer.SERVICES, installer.KERNEL, installer.RELAY)))
        for name in self.files:
            f = self.package / name
            f.parent.mkdir(exist_ok=True, parents=True)
            f.write_text('release 1')
        self.manifest()

    def manifest(self):
        (self.package / 'SHA256SUMS').write_text(''.join(
            hashlib.sha256((self.package / name).read_bytes()).hexdigest() + '  ' + name + '\n'
            for name in self.files))

    def command(self, *args, **kwargs):
        if 'deploy/linux/image.py' in args:
            self.images.write_text('candidate')
        if 'deploy/linux/pair.py' in args and 'init' in args:
            installer.CREDENTIAL.write_text('credential')

    @patch.object(installer.platform, 'machine', return_value='x86_64')
    def test_el9_requires_verified_arm_and_scoped_reboot(self, _):
        args = installer.parse(['--el9', '--host', '192.0.2.1', '--allow-client', '192.0.2.2',
                                '--reboot-if-needed'])
        self.assertEqual(args.arm_translation, 'required')
        for bad in (['--el9', '--arm-translation', 'off'], ['--el9', '--android', '15'],
                    ['--reboot-if-needed'], ['--el9', '--check', '--reboot-if-needed'],
                    ['--el9', '--no-deps', '--reboot-if-needed'], ['--allow-client', '192.0.2.2'],
                    ['--host', 'example.test', '--allow-client', '0.0.0.0/0'],
                    ['--host', 'example.test', '--allow-client', '192.0.2.2', '--relay-only']):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                installer.parse(bad)
        installer.open_client(args)
        self.assertEqual(self.run.call_count, 2)
        for call in self.run.call_args_list:
            self.assertIn('source address="192.0.2.2/32" port port="17443"', call.args[-1])
        self.probe.return_value = True
        installer.open_client(args)
        self.assertEqual(self.run.call_count, 2)

    def test_discovery_rules_stay_scoped_to_selected_client_and_are_idempotent(self):
        installer.CREDENTIAL.parent.mkdir(parents=True)
        installer.CREDENTIAL.write_text(json.dumps({'host': '192.168.50.207', 'lan_network': '192.168.50.0/24'}))
        args = installer.parse(['--host', '192.168.50.207', '--allow-client', '192.168.50.101'])
        installer.open_client(args)
        rules = [entry.args[-1] for entry in self.run.call_args_list]
        self.assertEqual(len(rules), 4)
        self.assertEqual(sum('port="7678" protocol="udp"' in rule for rule in rules), 2)
        self.assertTrue(all('source address="192.168.50.101/32"' in rule for rule in rules))
        self.probe.return_value = True
        installer.open_client(args)
        self.assertEqual(self.run.call_count, 4)

    def test_only_advertise_private_direct_interface_addresses(self):
        from deploy.linux.pair import lan_network
        with patch.object(installer.subprocess, 'check_output') as output:
            for host in ['127.0.0.1', '203.0.113.42', 'example.org']:
                self.assertIsNone(lan_network(host, False))
            self.assertIsNone(lan_network('192.168.50.207', True))
            output.assert_not_called()
            output.return_value = json.dumps([{'flags': ['BROADCAST'], 'addr_info': [
                {'local': '192.168.50.207', 'prefixlen': 26}]}])
            self.assertEqual(lan_network('192.168.50.207', False), '192.168.50.192/26')
            self.assertIsNone(lan_network('192.168.50.217', False))
            output.return_value = '[]'
            self.assertIsNone(lan_network('192.168.50.207', False))

    def test_resume_only_once_without_pair_in_journal(self):
        release = installer.stage()
        installer.output.side_effect = ['/boot/vmlinuz-' + installer.platform.release(), '']
        installer.schedule_resume(release, ['--el9', '--host', 'test.example', '--reboot-if-needed'])
        script = (installer.STATE / 'resume.sh').read_text()
        self.assertNotIn('--reboot-if-needed', script)
        self.assertIn('--host test.example', script)
        self.assertIn('KILORAY_HIDE_PAIR=1', (installer.UNITS / 'kiloray-resume.service').read_text())
        self.run.assert_called_with('systemctl', 'reboot')
        with self.assertRaises(RuntimeError):
            installer.schedule_resume(release, [])

    def test_address_and_port_validation(self):
        self.assertIsNone(installer.parse([]).host)
        self.assertEqual(installer.parse(['--host', 'kiloray.example']).port, 17443)
        for host in ['0.0.0.0', 'host/invalid', 'server:8080', '', '1.2.3.300', 'a .b', 'x\n']:
            with self.subTest(host=host), self.assertRaises(SystemExit):
                installer.parse(['--host', host])
        for port in [0, 80, 5038, 18182, 18194, 18200, 31001, 49999, 65536]:
            with self.subTest(port=port), self.assertRaises(SystemExit):
                installer.parse(['--host', '192.0.2.3', '--port', str(port)])
        with self.assertRaises(SystemExit):
            installer.parse(['--port', '17443'])

    def test_version_selection_and_translation_flags(self):
        with patch.object(installer.platform, 'machine', return_value='x86_64'):
            options = installer.parse(['--android', '16', '--arm-translation', 'required'])
            release = installer.stage()
            installer.activate(release, options)
            self.run.assert_any_call(installer.PYTHON, '-B', 'deploy/linux/image.py',
                                     '--android', '16', '--arm-translation', 'required', cwd=release)
            with self.assertRaises(SystemExit):
                installer.parse(['--android', '15', '--arm-translation', 'required'])
            with self.assertRaises(SystemExit):
                installer.parse(['--android', '17'])
        with patch.object(installer.platform, 'machine', return_value='aarch64'), self.assertRaises(SystemExit):
            installer.parse(['--arm-translation', 'required'])

    def test_check_does_not_stage_or_install(self):
        with patch.object(installer.sys, 'platform', 'linux'), \
                patch.object(installer.platform, 'machine', return_value='aarch64'), \
                patch.object(installer.sys, 'version_info', (3, 12)), \
                patch.object(installer.shutil, 'which', return_value=None), \
                patch.object(installer, 'binder_available', return_value=False), self.assertRaises(RuntimeError):
            installer.main(['--check', '--with-ashmem'])
        self.run.assert_not_called()
        self.assertFalse(installer.STATE.exists())

    def test_network_defaults_preserve_docker_and_skip_wifi(self):
        config = installer.DOCKER_CONFIG
        config.parent.mkdir(parents=True)
        with patch.object(installer.platform, 'system', return_value='Linux'), \
                patch.object(installer.os, 'geteuid', return_value=0), \
                patch.object(installer.subprocess, 'run') as probe:
            for contents in (b'{', b'invalid', b'{"log-level":"debug"}', b'{}'):
                config.write_bytes(contents)
                installer.configure_docker_environment()
                self.assertEqual(config.read_bytes(), contents)
            config.unlink()
            installer.configure_docker_environment(no_pull=True)
            config.symlink_to(self.root / 'missing')
            installer.configure_docker_environment()
            self.assertTrue(config.is_symlink())
            self.assertFalse(config.exists())
            self.assertNotIn('mac80211_hwsim', str(probe.call_args_list))
        installer.socket.create_connection.assert_not_called()
        installer.setup_virtual_wifi(installer.parse([]).with_virtual_wifi)
        self.run.assert_not_called()
        self.assertFalse(installer.WIFI_SCRIPT.exists())

    def test_docker_mirrors_only_create_absent_config(self):
        with patch.object(installer.platform, 'system', return_value='Linux'), \
                patch.object(installer.os, 'geteuid', return_value=0), \
                patch.object(installer.subprocess, 'run'), \
                patch.object(installer.socket, 'create_connection', side_effect=TimeoutError):
            installer.output.side_effect = ['active-container', '']
            installer.configure_docker_environment()
            self.run.assert_not_called()
            self.assertFalse(installer.DOCKER_CONFIG.exists())
            installer.configure_docker_environment()
            installer.configure_docker_environment()
        self.run.assert_called_once_with('systemctl', 'restart', 'docker.service')
        self.assertEqual(json.loads(installer.DOCKER_CONFIG.read_text()), {'registry-mirrors': installer.DOCKER_MIRRORS})

    def test_wifi_requires_explicit_request_and_preinstalled_tools(self):
        args = installer.parse(['--with-virtual-wifi', '--no-deps'])
        self.assertTrue(args.with_virtual_wifi)
        with patch.object(installer.sys, 'version_info', (3, 12)), \
                patch.object(installer.shutil, 'which', return_value=None), self.assertRaisesRegex(RuntimeError, 'hostapd'):
            installer.dependencies(args)
        self.run.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, '专用虚拟网卡'):
            installer.setup_virtual_wifi(True)
        self.assertFalse(any('enable' in call.args for call in self.run.call_args_list))
        installer.WIFI_RADIOS.write_text('phy1 hwsim1\n')
        installer.setup_virtual_wifi(True)
        self.run.assert_called_with('systemctl', 'enable', installer.WIFI_UNIT)
        installer.WIFI_SCRIPT.write_text('custom')
        with self.assertRaisesRegex(RuntimeError, '未覆盖'):
            installer.setup_virtual_wifi(True)
        self.assertEqual(installer.WIFI_SCRIPT.read_text(), 'custom')

    def test_only_unchanged_legacy_wifi_is_retired_without_stopping_services(self):
        unit = installer.UNITS / installer.WIFI_UNIT
        unit.write_text('old unit')
        installer.WIFI_SCRIPT.parent.mkdir()
        installer.WIFI_SCRIPT.write_text('custom')
        installer.MODULES_LOAD.mkdir(parents=True)
        entry = installer.MODULES_LOAD / 'kiloray-wifi.conf'
        entry.write_text('mac80211_hwsim\n')
        hashes = tuple(hashlib.sha256(data).hexdigest() for data in (b'old unit', b'old script'))
        with patch.object(installer, 'LEGACY_WIFI_HASHES', hashes):
            installer.setup_virtual_wifi(False)
            self.run.assert_not_called()
            self.assertTrue(entry.exists())
            installer.WIFI_SCRIPT.write_text('old script')
            installer.setup_virtual_wifi(False)
        self.run.assert_called_once_with('systemctl', 'disable', installer.WIFI_UNIT)
        self.assertFalse(entry.exists())

    def test_image_failure_without_with_ashmem_does_not_auto_install_ashmem(self):
        release = installer.stage()
        (release / 'deploy/linux/ashmem.sh').write_text('fixture')
        attempts = []
        def fail_image(*args, **kwargs):
            if 'deploy/linux/image.py' in args:
                attempts.append(args)
                raise subprocess.CalledProcessError(1, args)
            self.command(*args, **kwargs)
        self.run.side_effect = fail_image
        with patch.object(installer, 'Path', side_effect=lambda path: self.root / path.lstrip('/')):
            with self.assertRaises(subprocess.CalledProcessError):
                installer.activate(release, installer.parse(['--no-deps']))
        self.assertEqual(len(attempts), 1)
        self.assertFalse(any('deploy/linux/ashmem.sh' in c.args for c in self.run.call_args_list))

    def test_ashmem_is_opt_in_and_skips_existing_device(self):
        for flags, present, expected in (([], False, False), (['--with-ashmem'], True, False),
                                         (['--with-ashmem'], False, True),
                                         (['--with-ashmem', '--no-deps'], False, True)):
            with self.subTest(flags=flags, present=present), patch.object(Path, 'is_char_device', return_value=present):
                self.run.reset_mock()
                installer.prepare_kernel(self.package, installer.parse(flags))
                self.assertEqual(self.run.call_args_list[0].args, (installer.PYTHON, '-IBu', 'deploy/linux/kernel.py'))
                self.assertEqual(self.run.call_count, 2 if expected else 1)
                if expected:
                    extra = ['--no-deps'] if '--no-deps' in flags else []
                    self.run.assert_called_with('/bin/bash', 'deploy/linux/ashmem.sh', *extra, cwd=self.package)

    def test_ashmem_check_never_invokes_kernel_setup(self):
        with patch.object(installer.sys, 'platform', 'linux'), \
                patch.object(installer.platform, 'machine', return_value='aarch64'), \
                patch.object(installer, 'dependencies'):
            installer.main(['--check', '--with-ashmem'])
        self.run.assert_not_called()

    def test_debian_installs_running_kernel_extra_packages(self):
        def which(binary):
            return None if binary in ('adb', 'docker', installer.NODE) else '/usr/bin/' + binary
        with patch.object(installer.sys, 'version_info', (3, 12)), \
                patch.object(installer.platform, 'release', return_value='6.8.0-test'), \
                patch.object(installer.shutil, 'which', side_effect=which), \
                patch.object(installer, 'binder_available', side_effect=[False, True]), patch.dict(installer.os.environ):
            self.probe.return_value = True
            installer.dependencies(installer.parse([]))
        self.run.assert_any_call('apt-get', 'install', '-y', '--no-install-recommends', 'docker.io',
                                 'nodejs', 'adb', 'linux-modules-extra-6.8.0-test')

    def test_stage_ignores_unlisted_content_and_preserves_existing_state(self):
        (self.package / 'secret').write_text('excluded')
        release = installer.stage()
        self.assertFalse((release / 'secret').exists())
        self.assertTrue((release / 'deploy/linux/kiloray').stat().st_mode & 0o001)
        self.assertTrue((release / 'resources/hal-x86_64/kiloray-sensors-service').stat().st_mode & 0o001)
        self.assertTrue((release / 'resources/radio-aidl-x86_64/kiloray-radio-aidl-service').stat().st_mode & 0o001)
        self.assertTrue((release / 'public-gateway.cjs').stat().st_mode & 0o004)
        self.assertTrue((release / 'state/tmp').is_dir())
        self.images.write_text('old')
        self.assertEqual(installer.stage(), release)
        self.assertEqual(self.images.read_text(), 'old')
        self.assertEqual(list(release.parent.iterdir()), [release])

    def test_all_mounted_hal_programs_are_executable_but_configs_are_not(self):
        from runtime_paths import X86_HAL
        release = installer.stage()
        for src, target in X86_HAL.items():
            if target.startswith('bin/hw/'):
                with self.subTest(service=src):
                    self.assertEqual((release / 'resources' / src).stat().st_mode & 0o777, 0o755)
        self.assertEqual((release / 'resources/camera-x86_64/kiloray-camera.rc').stat().st_mode & 0o777, 0o644)
        program = release / 'resources/health-x86_64/kiloray-health-service'
        program.chmod(0o644)
        self.assertEqual(installer.stage(), release)
        self.assertEqual(program.stat().st_mode & 0o777, 0o755)

    def test_missing_program_fails_before_activation_even_with_new_checksums(self):
        complete = self.files
        for missing in ('kiloray-camera-service', 'camera_api.py', 'project_layout.py'):
            with self.subTest(missing=missing):
                self.files = tuple(f for f in complete if not f.endswith(missing))
                self.manifest()
                with self.assertRaisesRegex(RuntimeError, missing):
                    installer.stage()
                self.assertFalse(installer.CURRENT.exists())

    def test_corrupt_manifest_does_not_activate_or_overwrite_state(self):
        (self.package / 'server.py').write_text('corrupt')
        with self.assertRaises(RuntimeError):
            installer.stage()
        for name in ('../escape', '/tmp/x', 'state/file', 'SHA256SUMS'):
            (self.package / 'SHA256SUMS').write_text('a' * 64 + '  ' + name + '\n')
            with self.subTest(path=name), self.assertRaises(RuntimeError):
                installer.stage()
        self.assertFalse(installer.CURRENT.exists())
        self.assertFalse(self.images.exists())

    def test_local_only_default(self):
        release = installer.stage()
        installer.activate(release, installer.parse(['--no-pull']))
        self.run.assert_any_call(installer.PYTHON, '-B', 'deploy/linux/image.py', '--no-pull', cwd=release)
        self.wait.assert_called_once_with(False)
        self.run.assert_any_call('systemctl', 'enable', *installer.SERVICES[:2])
        self.assertFalse(installer.CREDENTIAL.exists())
        self.assertEqual(installer.CLI.resolve(), release / 'deploy/linux/kiloray')

    def test_public_is_opt_in_and_preserved_on_upgrade(self):
        release = installer.stage()
        installer.activate(release, installer.parse(['--host', 'server.test']))
        self.wait.assert_called_once_with(True)
        self.assertEqual(installer.CREDENTIAL.read_text(), 'credential')
        self.run.reset_mock()
        self.wait.reset_mock()
        self.probe.return_value = True
        installer.activate(release, installer.parse([]))
        self.wait.assert_called_once_with(True)
        self.run.assert_any_call('systemctl', 'enable', *installer.SERVICES)
        self.assertFalse(any('deploy/linux/pair.py' in c.args for c in self.run.call_args_list))

    def test_failed_upgrade_restores_service_versions_catalog_and_credentials(self):
        old = installer.stage()
        installer.activate(old, installer.parse(['--host', 'server.test']))
        self.images.write_text('known good')
        installer.CREDENTIAL.write_text('trusted')
        (self.package / 'server.py').write_text('release 2')
        (self.package / 'deploy/linux/kiloray-host.service').write_text('different')
        self.manifest()
        new = installer.stage()
        self.probe.return_value = True
        self.wait.side_effect = RuntimeError('probe failure')
        with self.assertRaisesRegex(RuntimeError, 'probe failure'):
            installer.activate(new, installer.parse(['--host', 'changed.test']))
        self.assertEqual(installer.CURRENT.resolve(), old)
        self.assertEqual(self.images.read_text(), 'known good')
        self.assertEqual(installer.CREDENTIAL.read_text(), 'trusted')
        self.assertEqual((installer.UNITS / 'kiloray-host.service').read_text(), 'release 1')
        self.assertEqual(self.run.call_args.args, ('systemctl', 'start', *installer.SERVICES))

    def test_active_backup_blocks_service_changes(self):
        release = installer.stage()
        with contextlib.closing(sqlite3.connect(installer.STATE / 'linux-runtime/state.sqlite')) as conn:
            conn.execute('CREATE TABLE tasks (status TEXT)')
            conn.execute("INSERT INTO tasks VALUES('running')")
            conn.commit()
        with self.assertRaises(RuntimeError):
            installer.activate(release, installer.parse([]))
        self.run.assert_not_called()

    def test_health_rejects_unrelated_gateway_and_controller(self):
        installer.stage()
        state = installer.STATE / 'host-services.json'
        state.write_text(json.dumps(dict(pid=2, children={'gateway': {'pid': 3}})))
        hb = {'docker_status': True, 'runtime': {'pid': 1}}
        version = {'runtime': {'pid': 3}, 'upstream_runtime': {'pid': 1}}
        with patch.object(installer, 'mainpid', side_effect=lambda n: installer.SERVICES.index(n) + 1), \
                patch.object(installer, 'api', side_effect=lambda p, _: hb if p == 18194 else version):
            installer.ready(False)
            version['runtime']['pid'] = 99
            with self.assertRaises(RuntimeError):
                installer.ready(False)
            version['runtime']['pid'] = 3
            hb['docker_status'] = 'false'
            with self.assertRaises(RuntimeError):
                installer.ready(False)

    def test_tls_probe_refuses_certificate_mismatch_before_any_credentials(self):
        installer.CREDENTIAL.parent.mkdir(parents=True)
        installer.CREDENTIAL.write_text(json.dumps(dict(host='example.test', port=17443, cert='PEM', token='private')))
        with patch.object(installer.socket, 'create_connection'), \
                patch.object(installer.ssl, 'create_default_context') as context, \
                patch.object(installer.ssl, 'PEM_cert_to_DER_cert', return_value=b'expected'):
            tls = context.return_value.wrap_socket.return_value.__enter__.return_value
            tls.getpeercert.return_value = b'other'
            with self.assertRaises(RuntimeError):
                installer.public_ready()
            tls.sendall.assert_not_called()

    def test_tls_probe_checks_rejection_and_actual_pairing(self):
        installer.CREDENTIAL.parent.mkdir(parents=True)
        installer.CREDENTIAL.write_text(json.dumps(dict(host='example.test', port=17443, cert='PEM', token='private')))
        with patch.object(installer.socket, 'create_connection') as connect, \
                patch.object(installer.ssl, 'create_default_context') as context, \
                patch.object(installer.ssl, 'PEM_cert_to_DER_cert', return_value=b'expected'), \
                patch.object(installer.http.client, 'HTTPResponse') as response:
            tls = context.return_value.wrap_socket.return_value.__enter__.return_value
            tls.getpeercert.return_value = b'expected'
            blocked, accepted = MagicMock(status=401), MagicMock(status=200)
            accepted.read.return_value = b'{"code":200}'
            response.side_effect = [blocked, accepted]
            installer.public_ready()
            self.assertEqual(connect.call_count, 2)
            self.assertTrue(all(c.args[0] == ('127.0.0.1', 17443) for c in connect.call_args_list))
            requests = [c.args[0] for c in tls.sendall.call_args_list]
            self.assertNotIn(b'Authorization', requests[0])
            self.assertIn(b'Authorization: Bearer private', requests[1])
            response.side_effect = [accepted]
            with self.assertRaises(RuntimeError):
                installer.public_ready()

    def test_systemd_units_isolate_the_public_listener(self):
        root = Path(__file__).parent
        control, host, public = [(root / f).read_text() for f in installer.SERVICES]
        self.assertIn('--bind 127.0.0.1 --port 18194', control)
        self.assertNotIn('--auto-lan', host)
        self.assertNotIn('--lan-cidr', host)
        for unit in (control, host):
            self.assertIn('Environment=TMPDIR=/var/lib/kiloray/tmp', unit)
        self.assertIn('LoadCredential=public.json:/etc/kiloray/public.json', public)
        self.assertIn('DynamicUser=yes', public)
        self.assertNotIn('docker.sock', public)
        self.assertNotIn('ReadWritePaths', public)

    def test_apply_detected_gpu_revalidates_host_and_falls_back_to_guest(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('kiloray_linux_image_test', Path(__file__).parent / 'image.py')
        img_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(img_mod)
        class FakeStore:
            def __init__(self):
                self._profiles = {
                    'a16': {'reference': 'redroid/redroid:16', 'architecture': 'amd64', 'android': '16', 'gpu': 'guest'},
                }
            def profiles(self):
                return json.loads(json.dumps(self._profiles))
            def _write_profiles(self, data):
                self._profiles = data

        store = FakeStore()
        with patch.object(img_mod, 'detect_host_gpu_node', return_value='/dev/dri/renderD128'), \
             patch.object(img_mod, 'boot_check', side_effect=RuntimeError('host GPU failed')) as bc:
            img_mod._apply_detected_gpu(store, 'a16')
            bc.assert_called_once_with('redroid/redroid:16', 'amd64', '16', gpu_mode='host', gpu_node='/dev/dri/renderD128')
            self.assertEqual(store._profiles['a16']['gpu'], 'guest')
            self.assertNotIn('gpu_node', store._profiles['a16'])

        with patch.object(img_mod, 'detect_host_gpu_node', return_value='/dev/dri/renderD128'), \
             patch.object(img_mod, 'boot_check', return_value='x86_64') as bc:
            img_mod._apply_detected_gpu(store, 'a16')
            bc.assert_called_once_with('redroid/redroid:16', 'amd64', '16', gpu_mode='host', gpu_node='/dev/dri/renderD128')
            self.assertEqual(store._profiles['a16']['gpu'], 'host')
            self.assertEqual(store._profiles['a16']['gpu_node'], '/dev/dri/renderD128')


if __name__ == '__main__':
    unittest.main()
