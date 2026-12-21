#!/usr/bin/env python3
"""Coordinate the two project-local APIs. No shell commands supplied by the renderer."""
import argparse
import contextlib
import fcntl
import json
import os
import pathlib
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from project_layout import PROJECT, source_path

ROOT = PROJECT
STATE = ROOT / 'state'
LOGS = STATE / 'logs'
VM = ROOT / 'outputs/kiloray-vm/a'
DOCKER = VM / 'sock/docker.sock'
UPSTREAM = 'http://127.0.0.1:18194'
PYTHON = '/usr/bin/python3'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


class ServiceError(RuntimeError):
    pass


def stage(message):
    print(json.dumps({'stage': message}, ensure_ascii=False), flush=True)


def get(port, path):
    try:
        with HTTP.open(f'http://127.0.0.1:{port}' + path, timeout=3) as response:
            result = json.load(response)
        data = result.get('data')
        if result.get('code') == 200 and isinstance(data, dict):
            return data
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def manager():
    try:
        record = json.loads((STATE / 'host-services.json').read_text())
        if record.get('upstream') == UPSTREAM and record.get('runtime', {}).get('component') == 'manager':
            return record
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def alive(pid):
    if type(pid) is not int or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def status():
    heartbeat = get(18194, '/v1/heartbeat')
    version = get(18182, '/replica/version')
    record = manager()
    def component(value):
        return value.get('component') if isinstance(value, dict) else None

    control = component(heartbeat.get('runtime')) == 'control'
    gateway = (component(version.get('runtime')) == 'gateway'
               and component(version.get('upstream_runtime')) == 'control'
               and owned(record.get('pid'), 'host_services.py'))
    # A stale socket or a sleeping VM is not a functioning Docker service.
    vm = control and heartbeat.get('docker_status') is True
    if not control:
        try:
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(2)
                client.connect(str(DOCKER))
                client.sendall(b'GET /_ping HTTP/1.0\r\nHost: localhost\r\n\r\n')
                vm = client.recv(256).startswith((b'HTTP/1.1 200', b'HTTP/1.0 200'))
        except OSError:
            pass
    return dict(vm=vm, control=control, gateway=gateway)


def listeners(port):
    result = subprocess.run(['/usr/sbin/lsof', '-nP', '-t', '-iTCP:' + str(port), '-sTCP:LISTEN'],
                            text=True, capture_output=True, timeout=6)
    if result.returncode not in (0, 1):
        raise ServiceError('无法检查本机端口')
    return {int(pid) for pid in result.stdout.split()}


def owned(pid, name):
    """Require the exact script and runtime, including relative launch paths."""
    if not alive(pid):
        return False
    proc = subprocess.run(['/bin/ps', '-ww', '-p', str(pid), '-o', 'command='],
                          capture_output=True, text=True, timeout=5)
    args = shlex.split(proc.stdout.strip())
    if len(args) < 2:
        return False
    if name.endswith('.py') and not re.fullmatch(r'python(?:3(?:\.\d+)?)?', pathlib.Path(args[0]).name.lower()):
        return False
    if name.endswith('.cjs') and pathlib.Path(args[0]).name != 'node':
        return False
    info = subprocess.run(['/usr/sbin/lsof', '-a', '-p', str(pid), '-d', 'cwd', '-Fn'],
                          text=True, capture_output=True, timeout=6)
    paths = [pathlib.Path(x[1:]) for x in info.stdout.splitlines() if x.startswith('n/')]
    if len(paths) != 1 or (paths[0] / args[1]).resolve() != source_path(name, ROOT):
        return False

    def option(flag):
        # argparse also accepts abbreviated options and --name=value. Refuse
        # ambiguous invocations rather than trusting the first value.
        for item in args[2:]:
            key = item.partition('=')[0]
            if key.startswith('--') and flag.startswith(key) and item != flag:
                return ''
        return args[args.index(flag) + 1] if args.count(flag) == 1 and args[-1] != flag else ''
    if name == 'server.py':
        state, sock = option('--state'), option('--socket')
        return (option('--port') == '18194' and bool(state and sock)
                and (paths[0] / state).resolve() == STATE / 'linux-runtime'
                and (paths[0] / sock).resolve() == DOCKER.resolve())
    if name in ('host_services.py', 'kiloray_gateway.py'):
        return option('--upstream') == UPSTREAM
    return option('--url') == UPSTREAM or option('--upstream') == UPSTREAM


def wait_for(predicate, seconds, error):
    end = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= end:
            raise ServiceError(error)
        time.sleep(.4)


def stop(pid, script):
    if not alive(pid):
        return
    if not owned(pid, script):
        raise ServiceError('服务归属无法确认，已停止操作')
    os.kill(pid, signal.SIGINT if script == 'server.py' else signal.SIGTERM)
    wait_for(lambda: not alive(pid), 120, '服务正在处理请求，请稍后重试')


def ensure_idle():
    db = STATE / 'linux-runtime/state.sqlite'
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        with contextlib.closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as connection:
            if connection.execute("SELECT 1 FROM tasks WHERE status IN ('pending','running') LIMIT 1").fetchone():
                raise ServiceError('备份或恢复正在进行，请稍后重启')
    with (db.parent / 'images.lock').open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ServiceError('镜像操作正在进行，请稍后重启')


def preflight():
    control = listeners(18194)
    gateway = listeners(18182)
    for port, pids, script in [(18194, control, 'server.py'), (18182, gateway, 'kiloray_gateway.py')]:
        if len(pids) > 1 or any(not owned(p, script) for p in pids):
            raise ServiceError(f'端口 {port} 由其他程序使用')
    record = manager()
    children = record.get('children', {})
    if not isinstance(children, dict) or any(not isinstance(child, dict) for child in children.values()):
        raise ServiceError('本机服务记录不完整，请检查运行日志')
    pid = record.get('pid')
    if alive(pid) and not owned(pid, 'host_services.py'):
        if gateway:
            raise ServiceError('无法确认本机服务归属')
        record = {}
    return next(iter(control), None), record


def stop_orphans(record):
    # A crashed manager can leave its last gateway/relays alive. Only retire its
    # recorded children when their exact project paths still match.
    for key, child in record.get('children', {}).items():
        name = ('kiloray_gateway.py' if key == 'gateway' else 'proxy_keeper.py' if key.startswith('proxy-')
                else 'initialization_keeper.py' if key.startswith(('init-', 'sim-')) else 'stream-relay.cjs')
        if owned(child.get('pid'), name):
            stop(child['pid'], name)


def shutdown(control, record):
    ensure_idle()
    stage('正在断开本机管理连接')
    stop(record.get('pid'), 'host_services.py')
    stop_orphans(record)
    if listeners(18182):
        raise ServiceError('网关仍在使用中')
    stop(control, 'server.py')


def launch(script, args, log):
    with (LOGS / log).open('ab', buffering=0) as output:
        return subprocess.Popen([PYTHON, str(source_path(script, ROOT)), *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                                stdout=output, stderr=output, start_new_session=True, close_fds=True)


def start(restart=False):
    control, record = preflight()
    if not shutil.which('node') or not (shutil.which('docker') or pathlib.Path('/Applications/Docker.app/Contents/Resources/bin/docker').is_file()):
        raise ServiceError('缺少 Node.js 或 Docker 命令行工具')
    if restart:
        shutdown(control, record)
        control, record = None, {}
    if not status()['vm']:
        stage('启动 Lima，检查 Android 设备与交换空间')
        with (LOGS / 'lima-start.log').open('ab') as log:
            result = subprocess.run(['/bin/bash', str(ROOT / 'deploy/local/start-linux-runtime.sh'), '--vm-only'],
                                    stdout=log, stderr=log, timeout=720, stdin=subprocess.DEVNULL)
        if result.returncode:
            raise ServiceError('Lima 启动或运行环境检查失败，请检查 lima-start.log')
    if not alive(control):
        stage('启动控制服务 · 18194')
        launch('server.py', ['--android-runtime', '--port', '18194', '--state', str(STATE / 'linux-runtime'),
                             '--socket', str(DOCKER)], 'control-api.log')
    wait_for(lambda: get(18194, '/v1/heartbeat').get('docker_status') is True, 35, '控制服务无法连接 Docker')
    if not alive(record.get('pid')):
        stop_orphans(record)
        if listeners(18182):
            raise ServiceError('本机网关端口已被占用')
        stage('启动网关与投屏守护进程 · 18182')
        launch('host_services.py', ['--upstream', UPSTREAM, '--auto-lan'], 'host-services.log')
    wait_for(lambda: all(status().values()), 40, '本机网关未就绪，请检查网关端口和网络')
    stage('本机服务已就绪')


@contextlib.contextmanager
def operation():
    STATE.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(exist_ok=True)
    with (STATE / 'services-control.lock').open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ServiceError('正在维护本机服务') from error
        yield


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('status', 'start', 'restart'))
    args = parser.parse_args()
    if args.action != 'status':
        with operation():
            start(args.action == 'restart')
    print(json.dumps(status()), flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError, sqlite3.Error) as exc:
        message = str(exc) if isinstance(exc, ServiceError) else '无法连接本机运行环境，请检查运行日志'
        print(json.dumps({'error': message}, ensure_ascii=False), flush=True)
        raise SystemExit(1)
