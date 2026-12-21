"""Host governance, telemetry, tunnel, share, network config, and extra container ops."""
import ipaddress
import json
import pathlib
import random
import re
import threading
import time
import uuid
from urllib.parse import parse_qs, urlsplit
from android_errors import AndroidError
import relay_control
from image_profiles import client_repository


def diagnostic_reason(path, code, detail):
    """Describe a failure without storing request bodies, proxy URLs or shell output."""
    text = detail if isinstance(detail, str) else ''
    if re.fullmatch(r'主机内存不足，当前可用 \d+ MiB，含系统预留需 \d+ MiB。', text):
        return text
    if '启动队列等待超时' in text:
        return '启动队列等待超时，上一台云机仍在开机'
    if '无法核对 Linux 主机可用内存' in text:
        return '主机内存读数不可用，启动已暂停'
    if 'ROM initialization' in text:
        return '初始化失败' if code == 422 else '正在应用开机配置'
    if 'ROM is not ready' in text:
        return 'Android 尚未启动完成'
    if '/proxy' in path:
        return {400: '代理参数无效', 409: '代理状态冲突', 502: '代理启动或连接验证失败'}.get(code, '代理服务未确认操作')
    if 'install' in path or 'apk' in path:
        return {400: '安装参数或应用包格式无效', 413: '安装包超出上传上限', 415: '不支持此安装包格式'}.get(code, 'Android 未确认安装结果')
    if 'image' in path and code == 409:
        return '镜像名称、版本或当前操作冲突'
    return {400: '请求参数无效', 401: '需要身份验证', 403: '没有操作权限', 404: '找不到目标资源',
            409: '当前状态不允许此操作', 413: '上传内容超过限制', 422: '云机配置未通过验证',
            429: '资源不足或队列繁忙', 501: '当前主机不支持该功能', 502: '没有收到有效的执行回执',
            503: '本机服务或设备暂时不可用', 504: '操作超时，请先核对实际状态'}.get(code, '请求未完成')


class OpsAPI:
    def __init__(self, gateway):
        self.gateway = gateway
        self.state = gateway.identity_file.parent
        self.lock = threading.Lock()
        self.logs = []  # Ring buffer of sanitized interface call records
        self.jitter_tasks = {}  # db_id -> {'stop': Event, 'interval_ms': int, 'ticks': int}

    def record_request(self, method, path, status_code, duration_ms, error=''):
        path = urlsplit(path).path
        if path.startswith('/interface_logs/'):
            return
        entry = {
            'id': uuid.uuid4().hex[:12],
            'timestamp': int(time.time() * 1000),
            'method': method,
            'path': path,
            'code': status_code,
            'duration_ms': round(duration_ms, 2),
        }
        if status_code >= 400:
            entry['reason'] = diagnostic_reason(path, status_code, error)
        with self.lock:
            self.logs.insert(0, entry)
            del self.logs[500:]

    def _json_path(self, name):
        return self.state / name

    def _read_json(self, name, default):
        p = self._json_path(name)
        if not p.is_file():
            return dict(default)
        try:
            data = json.loads(p.read_text())
            return data if isinstance(data, dict) else dict(default)
        except (ValueError, OSError):
            return dict(default)

    def _write_json(self, name, data):
        p = self._json_path(name)
        tmp = p.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
        tmp.chmod(0o600)
        tmp.replace(p)
        return data

    @staticmethod
    def draft(data):
        # No system network manager, SSH forwarder or public sharing provider
        # is connected. Keep requested settings separate from confirmed state.
        data = dict(data, applied=False, configuration_only=True)
        for field in ('enabled', 'isShare'):
            if field in data:
                data['requested_' + field] = data[field]
                data[field] = False
        return {'code': 200, 'data': data, 'msg': 'Configuration only, not applied to the host'}

    def handle(self, method, raw_path, body, fields, host):
        parsed = urlsplit(raw_path)
        path = parsed.path
        query = parse_qs(parsed.query)
        body = body if isinstance(body, dict) else {}

        # ---- Interface logs -------------------------------------------------
        if path == '/interface_logs/recent' and method == 'GET':
            limit = max(1, min(500, int((query.get('limit') or ['50'])[0])))
            with self.lock:
                rows = list(self.logs[:limit])
            return {'code': 200, 'data': {'list': rows, 'total': len(self.logs)}, 'msg': 'success'}
        if path == '/interface_logs/stats' and method == 'GET':
            with self.lock:
                rows = list(self.logs)
            by_path = {}
            errors = 0
            for r in rows:
                by_path[r['path']] = by_path.get(r['path'], 0) + 1
                if r['code'] >= 400:
                    errors += 1
            return {'code': 200, 'data': {'total': len(rows), 'errors': errors, 'by_path': by_path}, 'msg': 'success'}
        if path == '/interface_logs/detail' and method == 'GET':
            log_id = (query.get('id') or [''])[0]
            with self.lock:
                found = next((r for r in self.logs if r['id'] == log_id), None)
            if not found:
                return {'code': 404, 'data': {}, 'msg': 'Log entry not found'}
            return {'code': 200, 'data': found, 'msg': 'success'}

        # ---- Share ----------------------------------------------------------
        if path == '/v1/share/open' and method == 'POST':
            url = str(body.get('url') or '').strip()
            if not url or len(url) > 512:
                return {'code': 400, 'data': {}, 'msg': 'url is required'}
            rec = self._write_json('share.json', {'isShare': True, 'url': url, 'updated_at': int(time.time())})
            return self.draft(rec)
        if path == '/v1/share/close' and method == 'POST':
            rec = self._write_json('share.json', {'isShare': False, 'url': '', 'updated_at': int(time.time())})
            return self.draft(rec)

        # ---- Tunnel ---------------------------------------------------------
        if (path == '/tunnel/status' and method == 'GET') or (path in relay_control.ACTIONS and method == 'POST'):
            if query or fields is not None:
                return {'code': 400, 'data': {}, 'msg': '无需传入连接参数'}
            return relay_control.handle(path, body, host)
        if path == '/tunnel/unlock' and method == 'POST':
            return {'code': 501, 'data': {}, 'msg': 'FRP 仅支持主机管理员预设的配对连接'}

        # ---- Host network config --------------------------------------------
        if path == '/sys/network/config' and method == 'GET':
            try:
                net = ipaddress.ip_network(host + '/24', strict=False)
                default_gw, default_sub = str(net.network_address + 1), str(net)
            except ValueError:
                default_gw, default_sub = '', ''
            cfg = self._read_json('network-config.json', {
                'mode': 'dhcp', 'host_ip': host, 'netmask': '255.255.255.0',
                'gateway': default_gw, 'subnet': default_sub, 'dns': ['8.8.8.8', '1.1.1.1']})
            return self.draft(cfg)
        if path == '/sys/network/config' and method == 'POST':
            cfg = self._read_json('network-config.json', {'mode': 'dhcp', 'host_ip': host})
            for k in ('mode', 'host_ip', 'netmask', 'gateway', 'subnet', 'dns'):
                if k in body:
                    cfg[k] = body[k]
            cfg['updated_at'] = int(time.time())
            return self.draft(self._write_json('network-config.json', cfg))
        if path == '/sys/network/config/reset' and method == 'POST':
            p = self._json_path('network-config.json')
            if p.exists():
                p.unlink()
            return self.draft({'mode': 'dhcp', 'host_ip': host, 'reset': True})

        # ---- Storage status -------------------------------------------------
        if path == '/storage/status' and method == 'GET':
            st = self.gateway.call('/api/storage')
            if st.get('code') != 200:
                return st
            return {'code': 200, 'data': dict(st['data'], host_ip=host, ready=True), 'msg': 'success'}

        # ---- Extra container & Android v1 ops -------------------------------
        if path == '/container_api/v1/update_stopped_image' and method == 'POST':
            try:
                ids = self.gateway.legacy.ids(body.get('db_ids'))
                repo = body.get('repository') or body.get('image_repository') or body.get('image')
                if not isinstance(repo, str) or not repo.strip():
                    raise AndroidError('repository is required', 400)
                profiles_res = self.gateway.call('/v1/get_img_list')
                if profiles_res.get('code') != 200:
                    return profiles_res
                target = next((p for p in profiles_res['data']['list']
                               if not p.get('disabled') and repo in (p['name'], p['reference'], client_repository(p))), None)
                if target is None:
                    raise AndroidError('Image profile not found: ' + repo, 404)
                results = []
                for identity in ids:
                    row = self.gateway.legacy.detail(identity)
                    if row.get('state') == 'running':
                        raise AndroidError('Instance must be stopped before update_stopped_image: ' + identity, 409)
                    rec = self.gateway.call('/container_api/v1/recreate', {
                        'db_id': identity, 'image': target['name'], 'wipe_data': False, 'start': False})
                    if rec.get('code') != 200:
                        return rec
                    self.gateway.initialization.clear(identity)
                    results.append(rec['data'])
                return {'code': 200, 'data': {'list': results, 'db_ids': [r['db_id'] for r in results]}, 'msg': 'success'}
            except AndroidError as e:
                return {'code': e.code, 'data': {}, 'msg': str(e)}

        if path == '/container_api/v1/refreshScreenService' and method == 'POST':
            try:
                gdb = self.gateway.call('/container_api/v1/get_db', {})
                if gdb.get('code') != 200:
                    return gdb
                refreshed = []
                for row in gdb['data'].get('list', []):
                    if row.get('state') == 'running':
                        self.gateway.legacy.scd(row['db_id'], restart=True)
                        refreshed.append(row['db_id'])
                return {'code': 200, 'data': {'refreshed': refreshed, 'count': len(refreshed)}, 'msg': 'success'}
            except AndroidError as e:
                return {'code': e.code, 'data': {}, 'msg': str(e)}

        stop_front = re.fullmatch(r'/android_api/v1/stop_front_app/(KILO[A-F0-9]{20})', path)
        if stop_front and method in ('GET', 'POST'):
            identity = stop_front.group(1)
            try:
                top = self.gateway.android.v2(identity, 'activity/top_activity', {}, {})
                pkg = (top or {}).get('package_name')
                if not pkg or pkg.startswith('com.android.launcher'):
                    return {'code': 200, 'data': {'db_id': identity, 'stopped': False, 'package_name': pkg or ''}, 'msg': 'success'}
                self.gateway.android.v2(identity, 'activity/force_stop', {'package_name': pkg}, {})
                return {'code': 200, 'data': {'db_id': identity, 'stopped': True, 'package_name': pkg}, 'msg': 'success'}
            except AndroidError as e:
                return {'code': e.code, 'data': {}, 'msg': str(e)}

        if path == '/android_api/v1/add_show_other_app_over_permission' and method == 'POST':
            try:
                ids = self.gateway.legacy.ids(body.get('db_ids'))
                pkg = self.gateway.android.package(body.get('package_name') or body.get('app'))
                results = {}
                for identity in ids:
                    self.gateway.android.text(identity, 'appops set ' + self.gateway.android.quote(pkg) + ' SYSTEM_ALERT_WINDOW allow')
                    results[identity] = 'allowed'
                return {'code': 200, 'data': {'package_name': pkg, 'results': results}, 'msg': 'success'}
            except AndroidError as e:
                return {'code': e.code, 'data': {}, 'msg': str(e)}

        app_hide_get = re.fullmatch(r'/android_api/v1/app_hide/(KILO[A-F0-9]{20})', path)
        if app_hide_get and method == 'GET':
            identity = app_hide_get.group(1)
            try:
                all_pkgs = {l[8:] for l in self.gateway.android.text(identity, 'pm list packages -u --user 0').splitlines() if l.startswith('package:')}
                vis_pkgs = {l[8:] for l in self.gateway.android.text(identity, 'pm list packages --user 0').splitlines() if l.startswith('package:')}
                hidden = sorted(all_pkgs - vis_pkgs)
                return {'code': 200, 'data': {'db_id': identity, 'hidden_packages': hidden, 'count': len(hidden)}, 'msg': 'success'}
            except AndroidError as e:
                return {'code': e.code, 'data': {}, 'msg': str(e)}

        if path == '/android_api/v1/app_hide' and method == 'POST':
            try:
                ids = self.gateway.legacy.ids(body.get('db_ids'))
                raw_pkgs = body.get('packages') or ([body.get('package_name')] if body.get('package_name') else [])
                if not isinstance(raw_pkgs, list) or not raw_pkgs:
                    raise AndroidError('packages or package_name is required', 400)
                pkgs = [self.gateway.android.package(p) for p in raw_pkgs[:64]]
                hide = bool(body.get('hide', body.get('hidden', True)))
                subcmd = 'hide' if hide else 'unhide'
                q = self.gateway.android.quote
                results = {}
                for identity in ids:
                    out = {}
                    for pkg in pkgs:
                        res = self.gateway.android.text(identity, 'su 0 pm ' + subcmd + ' --user 0 ' + q(pkg))
                        out[pkg] = res.strip() or subcmd
                    results[identity] = out
                return {'code': 200, 'data': {'action': subcmd, 'results': results}, 'msg': 'success'}
            except AndroidError as e:
                return {'code': e.code, 'data': {}, 'msg': str(e)}

        if path == '/android_api/v1/root_app' and method == 'POST':
            try:
                ids = self.gateway.legacy.ids(body.get('db_ids'))
                hide_su = bool(body.get('hide_su', not body.get('enabled', False)))
                mode = '0750' if hide_su else '0755'
                results = {}
                for identity in ids:
                    self.gateway.android.text(
                        identity,
                        f'su 0 sh -c "chown root:shell /system/xbin && chmod {mode} /system/xbin"'
                    )
                    results[identity] = {'su_hidden_from_apps': hide_su, 'xbin_mode': mode}
                return {'code': 200, 'data': {'results': results}, 'msg': 'success'}
            except AndroidError as e:
                return {'code': e.code, 'data': {}, 'msg': str(e)}

        jitter = re.fullmatch(r'/android_api/v1/sensor_jitter/(KILO[A-F0-9]{20})', path)
        if jitter and method in ('GET', 'POST'):
            identity = jitter.group(1)
            if method == 'GET':
                with self.lock:
                    task = self.jitter_tasks.get(identity)
                    running = bool(task and not task['stop'].is_set())
                    return {'code': 200, 'data': {
                        'db_id': identity, 'enabled': running,
                        'interval_ms': task['interval_ms'] if task else 0,
                        'ticks': task['ticks'] if task else 0,
                    }, 'msg': 'success'}
            enabled = bool((body or {}).get('enabled', True))
            interval_ms = int((body or {}).get('interval_ms', 1500))
            if not 300 <= interval_ms <= 60000:
                return {'code': 400, 'data': {}, 'msg': 'interval_ms must be 300..60000'}
            with self.lock:
                old = self.jitter_tasks.pop(identity, None)
                if old:
                    old['stop'].set()
                if not enabled:
                    return {'code': 200, 'data': {'db_id': identity, 'enabled': False}, 'msg': 'success'}
                stop_ev = threading.Event()
                state = {'stop': stop_ev, 'interval_ms': interval_ms, 'ticks': 0}
                self.jitter_tasks[identity] = state

            def _jitter_loop():
                bases = {1: [0.05, 0.2, 9.81], 4: [0.0, 0.0, 0.0], 2: [22.0, -5.0, -40.0]}
                sigmas = {1: 0.025, 4: 0.006, 2: 0.25}
                while not stop_ev.is_set():
                    try:
                        batch = []
                        for stype, base in bases.items():
                            sigma = sigmas[stype]
                            batch.append({'type': stype, 'values': [round(v + random.gauss(0.0, sigma), 4) for v in base]})
                        self.gateway.android.v2(identity, 'sensor/set_data', {'sensors': batch}, {})
                        state['ticks'] += 1
                    except Exception:
                        pass
                    stop_ev.wait(interval_ms / 1000.0)

            threading.Thread(target=_jitter_loop, daemon=True).start()
            return {'code': 200, 'data': {'db_id': identity, 'enabled': True, 'interval_ms': interval_ms}, 'msg': 'success'}

        return None
