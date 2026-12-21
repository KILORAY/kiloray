#!/usr/bin/env python3
"""Probe a running KILORAY iOS (tiann/iDroid) container on an ARM64 Linux host.

Inspects HTTP web-panel routes, listening ports, in-container binaries, and
filesystem layout to determine whether app management, clipboard, text input,
or UI-tree inspection can be integrated beyond touch/key/snapshot control.

Usage:
    python3 tools/probe-ios-capabilities.py [--container kiloray-ios-IOS...] [--web-port PORT]
"""
import argparse
import http.client
import json
import subprocess
import sys


HTTP_PROBES = [
    ('GET', '/'),
    ('GET', '/api/status'),
    ('GET', '/api/info'),
    ('GET', '/api/apps'),
    ('GET', '/api/clipboard'),
    ('GET', '/api/ui'),
    ('GET', '/api/accessibility'),
    ('GET', '/api/tree'),
    ('GET', '/snapshot.jpg'),
    ('OPTIONS', '/api/launch'),
    ('OPTIONS', '/api/install'),
    ('OPTIONS', '/api/text'),
    ('OPTIONS', '/api/clipboard'),
    ('OPTIONS', '/api/shell'),
]

# Endpoints whose response bodies may contain user/private data (never emit raw content).
REDACTED_PATHS = {'/api/clipboard'}


def run(cmd, timeout=10):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return {'code': proc.returncode, 'stdout': proc.stdout.strip(), 'stderr': proc.stderr.strip()}
    except FileNotFoundError as exc:
        return {'code': 127, 'stdout': '', 'stderr': str(exc), 'not_found': True}
    except Exception as exc:
        return {'code': -1, 'stdout': '', 'stderr': str(exc)}


def classify_docker_error(res):
    stderr = (res.get('stderr') or '').lower()
    if res.get('not_found') or res.get('code') == 127 or 'no such file' in stderr and 'docker' in stderr and 'sock' not in stderr:
        return 'docker_not_installed', 'Docker CLI is not installed or not in PATH'
    if 'permission denied' in stderr or 'got permission denied' in stderr or 'operation not permitted' in stderr:
        return 'docker_permission_denied', 'Insufficient permissions to access Docker daemon (try sudo or docker group)'
    if any(tok in stderr for tok in (
        'cannot connect to the docker daemon',
        'is the docker daemon running',
        'connection refused',
        'error during connect',
        'docker.sock: connect',
        'docker.sock: no such file',
    )):
        return 'docker_daemon_unavailable', 'Docker daemon is not running or socket is unreachable'
    return 'docker_error', res.get('stderr') or f"docker exited with code {res.get('code')}"


def find_container(requested):
    if requested:
        res = run(['docker', 'inspect', '-f', '{{.State.Running}}', requested])
        if res['code'] != 0:
            stderr = (res.get('stderr') or '').lower()
            if 'no such object' in stderr or 'no such container' in stderr:
                return None, ('container_not_found', f'Container not found: {requested}')
            return None, classify_docker_error(res)
        if res['stdout'].strip().lower() != 'true':
            return None, ('container_not_running', f'Container is not running: {requested}')
        return requested, None

    res = run(['docker', 'ps', '--filter', 'name=kiloray-ios-', '--format', '{{.Names}}'])
    if res['code'] != 0:
        return None, classify_docker_error(res)
    names = [line.strip() for line in res['stdout'].splitlines() if line.strip()]
    if not names:
        return None, ('no_running_ios_container', 'No running kiloray-ios-* container found')
    return names[0], None


def find_web_port(container, override):
    if override:
        return override
    res = run(['docker', 'port', container, '8080/tcp'])
    for line in res['stdout'].splitlines():
        if ':' in line:
            try:
                return int(line.rsplit(':', 1)[1].strip())
            except ValueError:
                pass
    return None


def summarize_body(path, content_type, body):
    if path in REDACTED_PATHS:
        info = {'redacted': True, 'body_bytes': len(body)}
        if 'json' in content_type.lower():
            try:
                parsed = json.loads(body.decode('utf-8', errors='replace'))
                if isinstance(parsed, dict):
                    info['json_keys'] = sorted(str(k) for k in parsed.keys())
                else:
                    info['json_type'] = type(parsed).__name__
            except Exception:
                pass
        return info
    if 'image/' in content_type.lower():
        return {'preview': f'<{len(body)}+ bytes {content_type}>'}
    return {'preview': body.decode('utf-8', errors='replace')[:180]}


def probe_http(port):
    results = {}
    for method, path in HTTP_PROBES:
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
        try:
            conn.request(method, path)
            resp = conn.getresponse()
            body = resp.read(512)
            ct = resp.headers.get('Content-Type', '')
            entry = {'status': resp.status, 'content_type': ct}
            entry.update(summarize_body(path, ct, body))
            results[f'{method} {path}'] = entry
        except Exception as exc:
            results[f'{method} {path}'] = {'error': str(exc)}
        finally:
            conn.close()
    return results


def probe_container(container):
    checks = {
        'binaries': ['sh', '-c', 'ls -1 /usr/local/bin /app /opt 2>/dev/null | head -n 80'],
        'tools_in_path': ['sh', '-c', 'for b in ikernel idroid ideviceinstaller ideviceinfo frida frida-server usbmuxd plistutil ldid; do command -v $b 2>/dev/null; done'],
        'listening_ports': ['sh', '-c', 'cat /proc/net/tcp /proc/net/tcp6 2>/dev/null | head -n 40'],
        'unix_sockets': ['sh', '-c', 'cat /proc/net/unix 2>/dev/null | grep -E "idroid|ikernel|usbmux|frida|springboard|lockdown|accessibility" | head -n 40'],
        'data_layout': ['sh', '-c', 'ls -la /data 2>/dev/null | head -n 40'],
        'apps_dirs': ['sh', '-c', 'find /data -maxdepth 4 -name "*.app" 2>/dev/null | head -n 40'],
        'web_server_files': ['sh', '-c', 'find / -maxdepth 4 \\( -name "*web*" -o -name "*panel*" -o -name "*idroid*" \\) 2>/dev/null | head -n 40'],
    }
    return {name: run(['docker', 'exec', container, *cmd]) for name, cmd in checks.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--container', help='Running iOS container name (default: first kiloray-ios-* container)')
    parser.add_argument('--web-port', type=int, help='Override host port mapped to container 8080/tcp')
    args = parser.parse_args()

    container, err = find_container(args.container)
    if err:
        code, message = err
        print(json.dumps({'error_code': code, 'error': message}, indent=2, ensure_ascii=False))
        sys.exit(1)

    web_port = find_web_port(container, args.web_port)
    report = {
        'container': container,
        'web_port': web_port,
        'http': probe_http(web_port) if web_port else {'error': '8080/tcp not published'},
        'exec': probe_container(container),
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
