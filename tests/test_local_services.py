"""Local service orchestration with a simulated process table, HTTP API and VM.

Only temporary files, SQLite and advisory locks are real. No network connections,
process launches, signals, real sleeps, installed tools or project state are used.
"""
from contextlib import ExitStack, closing, redirect_stderr, redirect_stdout
import fcntl
import io
import json
from pathlib import Path
import signal
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import local_services as services


class LocalServicesTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve() / 'KILORAY'
        (root / 'server').mkdir(parents=True)
        (root / 'server/project_layout.py').touch()
        self.state = root / 'state'
        self.runtime = self.state / 'linux-runtime'
        self.runtime.mkdir(parents=True)
        self.logs = self.state / 'logs'
        self.logs.mkdir()
        self.vm = root / 'outputs/kiloray-vm/a'
        self.sock = self.vm / 'sock/docker.sock'
        self.root = root
        self.file = self.state / 'host-services.json'
        stack.enter_context(patch.multiple(services, ROOT=root, STATE=self.state, LOGS=self.logs,
                                           VM=self.vm, DOCKER=self.sock))
        self.commands = {}
        self.ports = {}
        self.sent = []
        self.started = []
        self.vm_ready = False
        self.vm_result = 0
        self.vm_calls = []
        self.missing = set()
        self.now = 0
        self.next_pid = 400
        self.stubborn = set()
        clock = Mock()
        clock.monotonic.side_effect = lambda: self.now
        clock.sleep.side_effect = lambda delay: setattr(self, 'now', self.now + delay)
        stack.enter_context(patch.object(services, 'time', clock))
        self.stage = stack.enter_context(patch.object(services, 'stage'))
        self.kill = stack.enter_context(patch.object(services.os, 'kill', side_effect=self.signal))
        self.run = stack.enter_context(patch.object(services.subprocess, 'run', side_effect=self.command))
        self.launch = stack.enter_context(patch.object(services.subprocess, 'Popen', side_effect=self.spawn))
        self.which = stack.enter_context(patch.object(services.shutil, 'which', return_value='/bin/simulated'))
        self.http = stack.enter_context(patch.object(services.HTTP, 'open', side_effect=self.reply))
        self.socket = stack.enter_context(patch.object(services.socket, 'socket'))
        self.client = self.socket.return_value.__enter__.return_value
        self.client.recv.side_effect = lambda size: b'HTTP/1.1 200 OK\r\n\r\nOK' if self.vm_ready else b''

    def signal(self, pid, sig):
        if pid not in self.commands:
            raise ProcessLookupError()
        if sig:
            self.sent.append((pid, sig))
            if pid not in self.stubborn:
                self.commands.pop(pid)
                for port in self.ports.values():
                    port.discard(pid)

    def command(self, args, **kwargs):
        self.assertFalse(kwargs.get('shell'))
        self.assertGreater(kwargs['timeout'], 0)
        if args[0] == '/bin/bash':
            self.assertEqual(args[1:], [str(self.root / 'deploy/local/start-linux-runtime.sh'), '--vm-only'])
            self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)
            self.vm_calls.append(args)
            self.vm_ready = not self.vm_result
            return subprocess.CompletedProcess(args, self.vm_result)
        if args[0] == '/usr/sbin/lsof' and '-sTCP:LISTEN' in args:
            port = int(next(arg for arg in args if arg.startswith('-iTCP:')).split(':')[1])
            pids = self.ports.get(port, set())
            return subprocess.CompletedProcess(args, 0 if pids else 1, '\n'.join(map(str, pids)))
        pid = int(args[args.index('-p') + 1])
        if pid not in self.commands:
            return subprocess.CompletedProcess(args, 1, '')
        command, cwd = self.commands[pid]
        if args[0] == '/bin/ps':
            return subprocess.CompletedProcess(args, 0, command)
        self.assertEqual(args[0], '/usr/sbin/lsof')
        self.assertIn('cwd', args)
        return subprocess.CompletedProcess(args, 0, f'p{pid}\nn{cwd}\n')

    def reply(self, url, timeout):
        self.assertGreater(timeout, 0)
        if url == 'http://127.0.0.1:18194/v1/heartbeat':
            port, component = 18194, 'control'
        else:
            self.assertEqual(url, 'http://127.0.0.1:18182/replica/version')
            port, component = 18182, 'gateway'
        if port in self.missing or not self.ports.get(port):
            raise ConnectionRefusedError()
        data = {'runtime': {'component': component, 'pid': next(iter(self.ports[port]))},
                'docker_status': self.vm_ready,
                'upstream_runtime': {'component': 'control', 'pid': next(iter(self.ports.get(18194, ())), None)}}
        return io.BytesIO(json.dumps({'code': 200, 'data': data}).encode())

    def spawn(self, args, **kwargs):
        self.assertEqual(args[0], services.PYTHON)
        self.assertFalse(kwargs.get('shell'))
        self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)
        self.assertTrue(kwargs['start_new_session'] and kwargs['close_fds'])
        self.assertEqual(kwargs['cwd'], self.root)
        self.assertEqual(Path(kwargs['stdout'].name).parent, self.logs)
        self.assertIs(kwargs['stdout'], kwargs['stderr'])
        self.next_pid += 1
        pid = self.next_pid
        self.commands[pid] = (' '.join(args), self.root)
        script = Path(args[1]).name
        self.assertEqual(args[1], str(self.root / 'server' / script))
        self.started.append(script)
        if script == 'server.py':
            self.assertEqual(args[2:], ['--android-runtime', '--port', '18194', '--state', str(self.runtime),
                                        '--socket', str(self.sock)])
            self.ports[18194] = {pid}
        else:
            self.assertEqual(script, 'host_services.py')
            self.assertEqual(args[2:], ['--upstream', services.UPSTREAM, '--auto-lan'])
            self.next_pid += 1
            gateway = self.next_pid
            self.commands[gateway] = (f'python3 {self.root}/server/kiloray_gateway.py --upstream {services.UPSTREAM}', self.root)
            self.ports[18182] = {gateway}
            self.file.write_text(json.dumps(dict(pid=pid, upstream=services.UPSTREAM,
                runtime=dict(component='manager', pid=pid), children={'gateway': {'pid': gateway, 'running': True}})))
        return Mock(pid=pid)

    def test_cold_start_then_repeated_start_is_idempotent(self):
        services.start()
        self.assertEqual(services.status(), dict(vm=True, control=True, gateway=True))
        services.start()
        self.assertEqual(self.started, ['server.py', 'host_services.py'])
        self.assertEqual(len(self.vm_calls), 1)
        self.assertFalse(self.sent)

    def test_status_reads_only_and_does_not_create_state_or_start_a_vm(self):
        before = set(self.state.rglob('*'))
        out = io.StringIO()
        with patch.object(services.sys, 'argv', ['local_services.py', 'status']), redirect_stdout(out):
            services.main()
        self.assertEqual(json.loads(out.getvalue()), dict(vm=False, control=False, gateway=False))
        self.client.connect.assert_called_once_with(str(self.sock))
        self.assertTrue(self.client.sendall.call_args.args[0].startswith(b'GET /_ping HTTP/'))
        self.assertFalse(self.started or self.sent or self.vm_calls)
        self.assertEqual(before, set(self.state.rglob('*')))

    def test_already_running_vm_only_starts_project_services(self):
        self.vm_ready = True
        services.start()
        self.assertFalse(self.vm_calls)
        self.assertEqual(self.started, ['server.py', 'host_services.py'])

    def test_missing_control_only_recovers_control(self):
        services.start()
        self.signal(401, signal.SIGTERM)
        self.sent.clear()
        services.start()
        self.assertEqual(self.started, ['server.py', 'host_services.py', 'server.py'])
        self.assertFalse(self.sent)
        self.assertEqual(len(self.vm_calls), 1)

    def test_dead_manager_retires_only_owned_orphan_before_starting_replacement(self):
        services.start()
        self.commands.pop(402)
        record = json.loads(self.file.read_text())
        self.commands[404] = ('node /outside/stream-relay.cjs --url ' + services.UPSTREAM, self.root)
        record['children']['KILO' + '1' * 20] = {'pid': 404, 'running': True}
        self.next_pid = 404
        self.file.write_text(json.dumps(record))
        services.start()
        self.assertEqual(self.sent, [(403, signal.SIGTERM)])
        self.assertIn(404, self.commands)
        self.assertEqual(self.started, ['server.py', 'host_services.py', 'host_services.py'])

    def test_restart_orders_shutdown_and_does_not_restart_the_vm(self):
        services.start()
        services.start(restart=True)
        self.assertEqual(self.sent, [(402, signal.SIGTERM), (403, signal.SIGTERM), (401, signal.SIGINT)])
        self.assertEqual(len(self.vm_calls), 1)
        self.assertEqual(self.started, ['server.py', 'host_services.py'] * 2)

    def test_first_restart_handles_an_uninitialized_runtime(self):
        self.runtime.rmdir()
        services.start(restart=True)
        self.assertEqual(self.started, ['server.py', 'host_services.py'])
        self.assertEqual(len(self.vm_calls), 1)
        self.assertFalse(self.sent)

    def test_relative_script_resolves_only_under_actual_project_process_cwd(self):
        cmd = 'python3 server/server.py --android-runtime --port 18194 --state state/linux-runtime --socket outputs/kiloray-vm/a/sock/docker.sock'
        self.commands[200] = (cmd, self.root)
        self.assertTrue(services.owned(200, 'server.py'))
        self.commands[200] = (cmd, self.root.parent)
        self.assertFalse(services.owned(200, 'server.py'))
        for wrong in (cmd.replace('python3', 'node'), cmd.replace('python3', 'python-helper'),
                      cmd.replace('18194', '18193'), cmd + ' --port=18193',
                      cmd + ' --state=/other', cmd + ' --socket=/other', cmd + ' --sta=/other',
                      cmd.replace('linux-runtime', 'somewhere-else'), cmd.replace('docker.sock', 'other.sock'),
                      cmd + ' --port 18194', cmd + ' --socket', cmd.replace('server.py', 'other.py')):
            with self.subTest(command=wrong):
                self.commands[200] = (wrong, self.root)
                self.assertFalse(services.owned(200, 'server.py'))

    def test_overridden_manager_upstream_and_wrong_relay_runtime_are_refused(self):
        args = 'server/host_services.py --upstream ' + services.UPSTREAM
        self.commands[200] = ('python3.9 ' + args, self.root)
        self.assertTrue(services.owned(200, 'host_services.py'))
        for extra in (' --upstream http://elsewhere.invalid', ' --upstream=http://elsewhere.invalid',
                      ' --up=http://elsewhere.invalid'):
            self.commands[200] = ('python3 ' + args + extra, self.root)
            self.assertFalse(services.owned(200, 'host_services.py'))
        relay = 'server/stream-relay.cjs --url ' + services.UPSTREAM
        self.commands[200] = ('node ' + relay, self.root)
        self.assertTrue(services.owned(200, 'stream-relay.cjs'))
        self.commands[200] = ('node stream-relay.cjs --url ' + services.UPSTREAM, self.root)
        self.assertFalse(services.owned(200, 'stream-relay.cjs'))
        self.commands[200] = ('python3 ' + relay, self.root)
        self.assertFalse(services.owned(200, 'stream-relay.cjs'))

    def test_unknown_signal_targets_ignored_and_foreign_processes_not_stopped(self):
        for pid in (None, 0, 1, -1, '234', False, True):
            services.stop(pid, 'host_services.py')
        self.kill.assert_not_called()
        self.commands[200] = ('python3 server/host_services.py --upstream http://127.0.0.1:12345', self.root)
        with self.assertRaises(services.ServiceError):
            services.stop(200, 'host_services.py')
        self.assertFalse(self.sent)

    def test_foreign_or_ambiguous_listener_refuses_start_and_restart(self):
        self.commands[200] = ('python3 /outside/server.py --port 18194', self.root)
        for port, pids in ((18182, {200}), (18194, {200}), (18194, {200, 201})):
            self.ports = {port: pids}
            for restart in (False, True):
                with self.subTest(port=port, pids=pids, restart=restart), self.assertRaises(services.ServiceError):
                    services.start(restart=restart)
        self.assertFalse(self.vm_calls or self.sent or self.started)

    def test_pid_reuse_cannot_stop_an_unrelated_manager(self):
        services.start()
        self.commands[402] = ('python3 /outside/host_services.py --upstream ' + services.UPSTREAM, self.root)
        self.assertFalse(services.status()['gateway'])
        with self.assertRaises(services.ServiceError):
            services.start(restart=True)
        self.assertFalse(self.sent)
        self.assertEqual(self.launch.call_count, 2)

    def test_restart_refused_during_image_and_backup_operations(self):
        services.start()
        with (self.runtime / 'images.lock').open('a') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(services.ServiceError):
                services.start(restart=True)
        with closing(sqlite3.connect(self.runtime / 'state.sqlite')) as db:
            db.execute('CREATE TABLE tasks (status TEXT)')
            for state in ('pending', 'running'):
                db.execute('DELETE FROM tasks')
                db.execute('INSERT INTO tasks VALUES (?)', (state,))
                db.commit()
                with self.subTest(state=state), self.assertRaises(services.ServiceError):
                    services.start(restart=True)
        self.assertFalse(self.sent)
        self.assertEqual(self.launch.call_count, 2)

    def test_concurrent_maintenance_rejected_and_lock_released_on_failure(self):
        with self.assertRaisesRegex(RuntimeError, 'outer failure'):
            with services.operation():
                with self.assertRaises(services.ServiceError):
                    with services.operation():
                        self.fail('concurrent maintenance entered')
                raise RuntimeError('outer failure')
        with services.operation():
            self.assertFalse(self.sent or self.started)

    def test_invalid_manager_records_and_http_failures_are_not_ready(self):
        for contents in ('not json', 'null', '{}', '{"runtime":null}', '{"upstream":"other","pid":12}'):
            self.file.write_text(contents)
            self.assertEqual(services.manager(), {})
        for body in (b'invalid', b'[]', b'{"code":503,"data":{"docker_status":true}}', b'{"code":200,"data":1}'):
            self.http.side_effect = lambda *a, **kw: io.BytesIO(body)
            self.assertEqual(services.get(18194, '/v1/heartbeat'), {})
        self.client.connect.side_effect = OSError('stale socket')
        self.assertFalse(any(services.status().values()))

    def test_invalid_child_registry_aborts_before_restart(self):
        services.start()
        for children in (None, [], {'gateway': False}):
            with patch.object(services, 'manager', return_value={'children': children}):
                with self.assertRaises(services.ServiceError):
                    services.start(restart=True)
        self.assertFalse(self.sent)

    def test_health_rejects_invalid_runtime_shapes_and_wrong_boolean_types(self):
        for runtime in (None, [], False, 'control', {'component': 'wrong'}):
            value = dict(runtime=runtime, docker_status=True, upstream_runtime=runtime)
            with self.subTest(runtime=runtime), patch.object(services, 'get', return_value=value):
                self.assertFalse(any(services.status().values()))
        for invalid in ('false', 'true', 1, ['true'], None):
            value = dict(runtime={'component': 'control'}, docker_status=invalid)
            with self.subTest(value=invalid), patch.object(services, 'get', return_value=value):
                self.assertEqual(services.status(), dict(vm=False, control=True, gateway=False))

    def test_monitor_does_not_follow_redirects_or_use_environment_proxies(self):
        handlers = services.HTTP.handlers
        redirects = [h for h in handlers if isinstance(h, services.urllib.request.HTTPRedirectHandler)]
        self.assertEqual(len(redirects), 1)
        self.assertIsNone(redirects[0].redirect_request(None, None, 302, '', {}, 'http://other.invalid/'))
        self.assertFalse(any(h.proxies for h in handlers if isinstance(h, services.urllib.request.ProxyHandler)))
        self.http.assert_not_called()

    def test_lsof_errors_are_not_interpreted_as_vacant_ports(self):
        self.run.side_effect = lambda args, **kw: subprocess.CompletedProcess(args, 2, '')
        with self.assertRaises(services.ServiceError):
            services.start(restart=True)
        self.assertFalse(self.started or self.sent or self.vm_calls)

    def test_missing_tools_and_vm_boot_failure_prevent_later_launches(self):
        self.which.return_value = None
        with self.assertRaises(services.ServiceError):
            services.start(restart=True)
        self.assertFalse(self.vm_calls)
        self.which.return_value = '/bin/simulated'
        self.vm_result = 1
        with self.assertRaises(services.ServiceError):
            services.start()
        self.assertEqual(len(self.vm_calls), 1)
        self.assertFalse(self.sent or self.started)

    def test_unready_control_does_not_launch_a_manager_or_duplicate_control(self):
        self.missing.add(18194)
        for _ in range(2):
            with self.assertRaises(services.ServiceError):
                services.start()
        self.assertEqual(self.started, ['server.py'])
        self.assertFalse(self.sent)

    def test_unready_gateway_times_out_without_launching_a_second_manager(self):
        self.missing.add(18182)
        for _ in range(2):
            with self.assertRaises(services.ServiceError):
                services.start()
        self.assertEqual(self.started, ['server.py', 'host_services.py'])
        self.assertFalse(self.sent)

    def test_unresponsive_manager_never_forcibly_killed(self):
        services.start()
        self.stubborn.add(402)
        with self.assertRaises(services.ServiceError):
            services.start(restart=True)
        self.assertEqual(self.sent, [(402, signal.SIGTERM)])
        self.assertEqual(self.launch.call_count, 2)

    def test_cli_refuses_arbitrary_actions_before_maintenance(self):
        with patch.object(services.sys, 'argv', ['local_services.py', 'delete']), redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit):
            services.main()
        self.assertFalse(self.started or self.sent or self.vm_calls)
        self.run.assert_not_called()
