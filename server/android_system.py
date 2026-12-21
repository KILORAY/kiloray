"""System/device operations: display, power, screenshots, volume, notifications,
HTTP from the guest, wallpaper/toast, base utilities and proxy delegation.

GMS policy is conditional on preinstalled packages. No proprietary packages
are supplied. Media injection still requires a compatible ROM service.
"""
import base64
import json
import random
import subprocess
import re
import threading
import runtime_paths
import time
from android_errors import AndroidError

# Titles observed on the real device (actions.json evidence) plus official doc
# titles for operations added later. Used by base/list_action.
ACTION_TITLES = {
    'google/get_enabled': '查询 Google 服务启用状态', 'google/set_enabled': '设置 Google 服务启用状态',
    'input/click': '点击/长按', 'input/multi_click': '多击', 'input/swipe': '滑动',
    'input/scroll_bezier': '曲线滑动', 'input/motion_event': '发送原始 MotionEvent 事件',
    'input/keyevent': '按键', 'input/text': '输入文本',
    'activity/start': '启动应用', 'activity/start_activity': '启动指定 Activity',
    'activity/launch_app': '启动应用并授权', 'activity/browse': '用浏览器打开 URL',
    'activity/force_stop': '强制停止应用', 'activity/stop_all_apps': '停止所有运行中的应用',
    'activity/processes': '获取正在运行的进程', 'activity/top_activity': '获取当前 Activity',
    'activity/recent_tasks': '获取最近任务列表', 'activity/clear_tasks': '清空任务栈',
    'activity/move_to_front': '切换任务到前台',
    'package/list': '获取已安装应用列表', 'package/info': '查询指定应用信息',
    'package/export': '导出应用 APK', 'package/icon': '获取应用图标', 'package/clear_data': '清除应用数据',
    'permission/get': '获取应用权限', 'permission/set': '设置应用权限',
    'permission/list_permissions': '获取系统权限列表', 'permission/runtime_permissions': '获取应用运行时权限',
    'package/install': '安装 APK（异步）', 'package/install_sync': '安装 APK（同步）',
    'package/install_uri_sync': '安装 APK（URI 同步）', 'package/uninstall': '卸载应用',
    'package/enabled': '设置应用启用状态', 'package/clear': '清除应用数据',
    'file/import': '导入文件', 'file/export': '导出文件', 'file/export_url': '导出文件（URL）',
    'file/list': '列出目录内容', 'file/media_scan': '扫描媒体文件', 'file/download': '下载文件',
    'system/shell': '执行 Shell 命令', 'clipboard/set': '设置剪贴板', 'clipboard/get': '获取剪贴板',
    'clipboard/list': '获取剪贴板历史列表', 'clipboard/clear': '清空剪贴板',
    'display/info': '获取屏幕信息', 'display/rotate': '屏幕旋转',
    'system/wallpaper': '设置壁纸', 'system/set_prop': '设置系统属性', 'system/get_prop': '获取系统属性',
    'system/update_settings': '更新系统设置', 'system/settings_get': '读取 Settings 值',
    'system/settings_put': '设置 Settings 值', 'system/toast': '显示 Toast 提示',
    'http/request': '发送 HTTP 请求', 'notification/list': '获取活跃通知列表',
    'notification/channels': '获取应用通知渠道列表',
    'accessibility/dump': '导出 UI 层次', 'accessibility/dump_compact': '导出紧凑 UI 层次',
    'accessibility/find_node': '查找 UI 节点', 'accessibility/node': '操作 UI 节点',
    'contact/add': '添加联系人', 'contact/add_list': '批量添加联系人', 'contact/delete': '删除联系人',
    'contact/delete_list': '批量删除联系人', 'contact/list': '获取联系人列表',
    'contact/query': '条件查询联系人', 'contact/clear': '清空联系人',
    'sms/add': '添加短信', 'sms/add_list': '批量添加短信', 'sms/receive': '接收短信（模拟发送短信）',
    'sms/list': '获取短信列表', 'sms/delete': '删除短信', 'sms/delete_list': '批量删除短信', 'sms/clear': '清空短信',
    'device/random_model': '随机机型信息', 'account/add': '添加账号', 'account/list': '获取账号列表',
    'account/delete': '删除账号', 'media/set_volume': '设置音量', 'media/mute': '静音 / 取消静音',
    'media/get_volume': '获取音量信息', 'power/status': '获取屏幕与锁屏状态',
    'power/set_screen': '点亮 / 熄灭屏幕', 'power/locked': '锁定 / 解锁屏幕',
    'screenshot/raw': '获取截图', 'screenshot/format': '截图', 'screenshot/data_url': '截图（Data URL）',
    'locale/list': '获取本地化信息', 'base/version_info': '获取 API 版本', 'base/list_action': '查询接口信息',
    'base/sleep': '暂停响应', 'base/api_global_settings': '获取或设置轨迹调试开关', 'logic/sleep': '暂停响应',
    'workflow/execute': '提交工作流', 'workflow/run_step': '执行工作流步骤',
    'workflow/current_execution': '查询当前执行', 'workflow/execution_get': '查询工作流执行信息',
    'workflow/script_list': '获取工作流脚本列表', 'workflow/script_detail': '获取工作流脚本详情',
    'workflow/execution_history': '查询工作流执行历史', 'workflow/cancel': '取消执行',
    'location/set_data': '设置位置信息', 'location/get_data': '获取位置信息',
    'battery/get': '获取电池信息', 'sensor/set_data': '设置传感器数据', 'sensor/list': '获取传感器列表',
    'sensor/get_data': '获取传感器数据',
    'calllog/add': '添加通话记录', 'calllog/add_list': '批量添加通话记录', 'calllog/delete': '删除通话记录',
    'calllog/delete_list': '批量删除通话记录', 'calllog/list': '获取通话记录列表', 'calllog/clear': '清空通话记录',
    'proxy/set_enabled': '设置/关闭代理', 'proxy/get': '查询代理',
    'ai_agent/task_run': 'AI 自动操作', 'ai_agent/stop': '停止 AI 任务', 'ai_agent/task_status': 'AI 任务状态',
    'ai_agent/task_stop': '取消 AI 任务', 'ai_agent/task_list': 'AI 任务列表', 'ai_agent/task_detail': 'AI 任务详情',
    'ai_agent/task_delete': '删除 AI 任务', 'ai_agent/config_set': '设置 AI 配置', 'ai_agent/config_get': '获取 AI 配置',
    'ai/skill_list': '技能列表', 'ai/skill_get': '获取技能详情', 'ai/skill_install': '安装技能',
    'ai/skill_uninstall': '卸载技能',
}

CHINA_BRANDS = {'xiaomi', 'redmi', 'huawei', 'honor', 'oppo', 'oneplus', 'realme', 'vivo', 'iqoo',
                'meizu', 'zte', 'nubia', 'lenovo', 'motorola', 'smartisan', 'blackshark', 'hisense'}


class SystemOps:
    OPS = {
        'system/wallpaper', 'system/toast', 'http/request',
        'display/info', 'display/rotate', 'power/status', 'power/set_screen', 'power/locked',
        'screenshot/raw', 'screenshot/format', 'screenshot/data_url',
        'media/set_volume', 'media/mute', 'media/get_volume',
        'notification/list', 'notification/channels', 'device/random_model',
        'base/sleep', 'base/api_global_settings', 'base/list_action', 'logic/sleep',
        'proxy/set_enabled', 'proxy/get',
    }

    # ---- display / power -----------------------------------------------------
    def display_info(self, identity, body, query, fields=None):
        return self.framework(identity, 'display.info')

    def display_rotate(self, identity, body, query, fields=None):
        rotation = body.get('rotation')
        if type(rotation) is not int or rotation not in (0, 1, 2, 3):
            raise AndroidError('rotation must be 0..3', 400)
        self.text(identity, 'settings put system accelerometer_rotation 0')
        self.text(identity, 'settings put system user_rotation ' + str(rotation))
        actual = self.framework(identity, 'display.info')
        if actual.get('rotation') != rotation:
            raise AndroidError('Display rotation readback mismatch', 502)
        return actual

    def _power_state(self, identity):
        power = self.text(identity, 'dumpsys power')
        wake = re.search(r'mWakefulness=(\w+)', power)
        screen_on = wake.group(1) == 'Awake' if wake else 'Display Power: state=ON' in power
        window = self.text(identity, 'dumpsys window')
        lock = re.search(r'mShowingLockscreen=(true|false)', window)
        if lock:
            locked = lock.group(1) == 'true'
        else:
            locked = 'mDreamingLockscreen=true' in window
        return {'is_screen_on': screen_on, 'is_locked': locked}

    def power_status(self, identity, body, query, fields=None):
        return self._power_state(identity)

    def power_set_screen(self, identity, body, query, fields=None):
        on = body.get('on')
        if type(on) is not bool:
            raise AndroidError('on boolean is required', 400)
        self.text(identity, 'input keyevent ' + ('224' if on else '223'))
        actual = self._power_state(identity)['is_screen_on']
        if actual != on:
            raise AndroidError('Screen state readback mismatch', 502)
        return {'on': actual}

    def power_locked(self, identity, body, query, fields=None):
        locked = body.get('locked')
        if type(locked) is not bool:
            raise AndroidError('locked boolean is required', 400)
        if locked:
            if self._power_state(identity)['is_screen_on']:
                self.text(identity, 'input keyevent 223')
        else:
            self.text(identity, 'input keyevent 224')
            self.text(identity, 'wm dismiss-keyguard')
        actual = self._power_state(identity)['is_locked']
        if actual != locked:
            raise AndroidError('Lock state readback mismatch', 502)
        return {'locked': actual}

    # ---- screenshots -----------------------------------------------------------
    def _screenshot_png(self, identity):
        return self.execute(identity, ['exec-out', 'screencap', '-p'], timeout=60, binary=True)

    def screenshot_raw(self, identity, body, query, fields=None):
        return self._screenshot_png(identity), 'image/png'

    def _screenshot_compressed(self, identity, fmt, quality):
        png = self._screenshot_png(identity)
        if fmt == 'png' and quality == 100:
            return png, 'png'
        data = self.framework(identity, 'image.compress',
                              {'image_base64': base64.b64encode(png).decode(), 'format': fmt, 'quality': quality})
        return base64.b64decode(data['image_base64']), data['format']

    def screenshot_format(self, identity, body, query, fields=None):
        fmt = (body.get('format') or query.get('format', ['jpg'])[0]).lower()
        if fmt in ('jpg', 'jpeg'):
            fmt = 'jpeg'
        if fmt not in ('jpeg', 'png', 'webp'):
            raise AndroidError('format must be png/jpeg/webp', 400)
        quality = body.get('quality', query.get('quality', ['100'])[0])
        try:
            quality = int(quality)
        except (TypeError, ValueError):
            raise AndroidError('Invalid quality', 400)
        if not 1 <= quality <= 100:
            raise AndroidError('Invalid quality', 400)
        data, actual = self._screenshot_compressed(identity, fmt, quality)
        return data, 'image/' + actual

    def screenshot_data_url(self, identity, body, query, fields=None):
        fmt = (body.get('format') or query.get('format', ['png'])[0]).lower()
        if fmt in ('jpg', 'jpeg'):
            fmt = 'jpeg'
        if fmt not in ('jpeg', 'png', 'webp'):
            raise AndroidError('format must be png/jpeg/webp', 400)
        data, actual = self._screenshot_compressed(identity, fmt, 100)
        return 'data:image/%s;base64,%s' % (actual, base64.b64encode(data).decode())

    # ---- volume ------------------------------------------------------------------
    def media_set_volume(self, identity, body, query, fields=None):
        return self.framework(identity, 'media.set_volume', body)

    def media_mute(self, identity, body, query, fields=None):
        return self.framework(identity, 'media.mute', body)

    def media_get_volume(self, identity, body, query, fields=None):
        return self.framework(identity, 'media.get_volume')

    # ---- notifications -------------------------------------------------------------
    def notification_list(self, identity, body, query, fields=None):
        package = body.get('package_name', query.get('package_name', [None])[0])
        if package is not None:
            package = self.package(package)
        text = self.text(identity, 'dumpsys notification --noredact')
        notifications = []
        for block in re.split(r'NotificationRecord', text)[1:]:
            block = block.split('NotificationRecord')[0]
            pkg = re.search(r'pkg=([A-Za-z0-9_.]+)', block)
            if not pkg or (package and pkg.group(1) != package):
                continue
            identifier = re.search(r'\bid=(\d+)', block)
            key = re.search(r'key=([^ ,}\n]+)', block)
            when = re.search(r'(?:when|postTime)=(\d+)', block)
            flags = re.search(r'flags=0x([0-9a-fA-F]+)', block)
            priority = re.search(r'priority=(-?\d+)', block)
            flag_bits = int(flags.group(1), 16) if flags else 0
            title = re.search(r'android\.title=(?:String \(([^)]*)\)|([^\s,}]+))', block)
            content = re.search(r'android\.text=(?:String \(([^)]*)\)|([^\s,}]+))', block)
            notifications.append({
                'package_name': pkg.group(1),
                'id': int(identifier.group(1)) if identifier else 0,
                'key': key.group(1) if key else '',
                'title': (title.group(1) or title.group(2)) if title else None,
                'text': (content.group(1) or content.group(2)) if content else None,
                'post_time': int(when.group(1)) if when else 0,
                'is_ongoing': bool(flag_bits & 0x2),
                'is_clearable': not bool(flag_bits & 0x22),
                'priority': int(priority.group(1)) if priority else 0,
            })
        return {'count': len(notifications), 'notifications': notifications}

    def notification_channels(self, identity, body, query, fields=None):
        package = self.package(body.get('package_name', query.get('package_name', [None])[0]))
        text = self.text(identity, 'dumpsys notification --noredact')
        channels = []
        current = None
        for line in text.splitlines():
            header = re.match(r'\s*(?:Package|pkg)[=: ]+([A-Za-z0-9_.]+)', line)
            if header:
                current = header.group(1)
            if 'NotificationChannel{' not in line or current != package:
                continue
            identifier = re.search(r"mId='([^']*)'", line)
            name = re.search(r'mName=([^,}]*)', line)
            importance = re.search(r'mImportance=(\d+)', line)
            description = re.search(r'mDescription=([^,}]*)', line)
            if identifier:
                channels.append({'id': identifier.group(1),
                                 'name': name.group(1).strip() if name else '',
                                 'importance': int(importance.group(1)) if importance else 0,
                                 'description': description.group(1).strip() if description else ''})
        return {'package_name': package, 'count': len(channels), 'channels': channels}

    # ---- wallpaper / toast -------------------------------------------------------
    def system_wallpaper(self, identity, body, query, fields=None):
        path = body.get('path')
        kind = body.get('type', 'file')
        if kind not in ('file', 'asset'):
            raise AndroidError('type must be file or asset', 400)
        if not isinstance(path, str):
            raise AndroidError('path is required', 400)
        if kind == 'asset':
            if not path.startswith('/assets/'):
                raise AndroidError('asset path must start with /assets/', 400)
            path = path[len('/assets'):]
        path = self.filepath(path)
        image = self.execute(identity, ['exec-out', 'cat', path], timeout=60, binary=True)
        if not image:
            raise AndroidError('Wallpaper image is empty', 400)
        self.framework(identity, 'wallpaper.set', {'image_base64': base64.b64encode(image).decode()})
        return True

    def system_toast(self, identity, body, query, fields=None):
        text = body.get('text')
        duration = body.get('duration', 'short')
        if not isinstance(text, str) or not text or len(text) > 1024:
            raise AndroidError('Invalid toast text', 400)
        if duration not in ('short', 'long'):
            raise AndroidError('duration must be short or long', 400)
        self.framework(identity, 'toast.show', {'text': text, 'duration': duration})
        return True

    def system_settings(self, identity, body, query, fields=None):
        raise AndroidError('system/settings has no published contract; use system/settings_get, system/settings_put or system/update_settings', 501)

    # ---- HTTP from the guest ---------------------------------------------------------
    def http_request(self, identity, body, query, fields=None):
        url = body.get('url')
        if not isinstance(url, str) or not re.fullmatch(r'https?://[^\s]{1,4000}', url):
            raise AndroidError('A http(s) url is required', 400)
        method = body.get('method', 'GET')
        if method not in ('GET', 'POST', 'PUT', 'DELETE', 'HEAD', 'PATCH', 'OPTIONS'):
            raise AndroidError('Unsupported HTTP method', 400)
        headers = body.get('headers', {})
        if not isinstance(headers, dict) or len(headers) > 32:
            raise AndroidError('Invalid headers', 400)
        payload = body.get('body')
        if payload is not None and (not isinstance(payload, str) or len(payload.encode()) > 1024 * 1024):
            raise AndroidError('Invalid request body', 400)
        timeout = body.get('timeout', 30)
        if type(timeout) is not int or not 1 <= timeout <= 120:
            raise AndroidError('Invalid timeout', 400)
        self.ensure_network_tools(identity)
        q = self.quote
        command = ['curl', '-sS', '-i', '-L', '--max-time', str(timeout), '-X', method]
        for key, value in headers.items():
            if (not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9-]{1,128}', key)
                    or not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 32 for c in value)):
                raise AndroidError('Invalid header', 400)
            command += ['-H', q(key + ': ' + value)]
        if payload is not None:
            command += ['--data-raw', q(payload)]
        command.append(q(url))
        result = self.shell(identity, ' '.join(command), checked=False, timeout=timeout + 20)
        if result['exit_code']:
            raise AndroidError('Guest HTTP request failed (curl exit %d)' % result['exit_code'], 502)
        raw = result['stdout']
        blocks = re.split(r'\r?\n\r?\n', raw, maxsplit=1)
        head = blocks[0] if blocks else ''
        content = blocks[1] if len(blocks) > 1 else ''
        # With redirects, curl -i prints one header block per hop; keep the last.
        while re.match(r'HTTP/[\d.]+ \d{3}', content):
            parts = re.split(r'\r?\n\r?\n', content, maxsplit=1)
            head = parts[0]
            content = parts[1] if len(parts) > 1 else ''
        status = re.match(r'HTTP/[\d.]+ (\d{3})', head)
        response_headers = {}
        for line in head.splitlines()[1:]:
            if ':' in line:
                key, value = line.split(':', 1)
                response_headers[key.strip().lower()] = value.strip()
        return {'status_code': int(status.group(1)) if status else 0,
                'headers': response_headers, 'body': content}

    # ---- base utilities ----------------------------------------------------------------
    def base_sleep(self, identity, body, query, fields=None):
        duration = body.get('duration')
        if type(duration) is not int or not 0 <= duration <= 60000:
            raise AndroidError('duration must be 0..60000 ms', 400)
        time.sleep(duration / 1000.0)
        return True

    def logic_sleep(self, identity, body, query, fields=None):
        return self.base_sleep(identity, body, query, fields)

    def _settings_file(self, identity):
        directory = self.state / 'android-api-settings'
        directory.mkdir(exist_ok=True)
        return directory / (identity + '.json')

    def base_api_global_settings(self, identity, body, query, fields=None):
        path = self._settings_file(identity)
        current = json.loads(path.read_text()) if path.exists() else {'debug': False}
        if 'debug' in body:
            if type(body['debug']) is not bool:
                raise AndroidError('debug boolean is required', 400)
            current['debug'] = body['debug']
            path.write_text(json.dumps(current))
        return {'debug': current['debug']}

    def base_list_action(self, identity, body, query, fields=None):
        paths = body.get('paths')
        detail = bool(body.get('detail', False))
        supported = self.available_operations()
        if paths is None or (isinstance(paths, list) and any(str(p).lstrip('/').startswith('google/') for p in paths)):
            if self.gms_state(identity, optional=True):
                supported.update(('google/get_enabled', 'google/set_enabled'))
        if paths is not None:
            if not isinstance(paths, list) or any(not isinstance(p, str) for p in paths):
                raise AndroidError('Invalid paths array', 400)
            supported &= {p.lstrip('/') for p in paths}
        actions = {}
        for operation in sorted(supported):
            entry = {'title': ACTION_TITLES.get(operation, operation)}
            if detail:
                entry['description'] = entry['title']
                entry['content'] = '- **URL**: `/%s`\n- **说明**: %s（KILORAY 接口，详见 version_info）' % (operation, entry['title'])
            actions[operation] = entry
        return actions

    # ---- random model ---------------------------------------------------------------------
    def device_random_model(self, identity, body, query, fields=None):
        is_china = body.get('is_china', False)
        if type(is_china) is not bool:
            raise AndroidError('Invalid is_china', 400)
        android = str(self.target(identity).get('aosp_version') or '')
        if not re.fullmatch(r'[1-9][0-9]?', android):
            raise AndroidError('无法确认云机 Android 版本', 409)
        templates_path = runtime_paths.adi_catalog() / 'template.json'
        if not templates_path.exists():
            raise AndroidError('ADI template catalog is unavailable', 503)
        templates = json.loads(templates_path.read_text())
        candidates = [row for row in templates if str(row.get('asopVersion')) == android
                      and re.fullmatch(r'[A-Za-z0-9_.-]+\.zip', row.get('name', ''))
                      and (templates_path.parent / row['name']).is_file()]
        if is_china:
            candidates = [row for row in candidates if str(row.get('brand', '')).lower() in CHINA_BRANDS]
        if not candidates:
            raise AndroidError('No Android ' + android + ' model templates match the request', 404)
        chosen = random.choice(candidates)
        from adi_api import properties_from_zip  # deferred: avoids import cycle
        path = templates_path.parent / chosen['name']
        version, props, _ = properties_from_zip(path, chosen.get('pwd', ''))
        if version != android:
            raise AndroidError('ADI template Android version mismatch', 502)
        result = self.call('/container_api/v1/replace_devinfo', {
            'db_id': identity, 'properties': props, 'wipe_data': True,
            'user_name': None, 'source': 'device/random_model'})
        if result.get('code') != 200:
            raise AndroidError(result.get('msg', 'Device identity replacement failed'), result.get('code', 503))
        task_id = result['data'].get('task_id')
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            status = self.call('/container_api/v1/tasks/' + str(task_id))
            data = status.get('data') or {}
            if status.get('code') == 200 and data.get('status') == 'completed':
                break
            if status.get('code') == 200 and data.get('status') == 'failed':
                raise AndroidError('Device identity replacement failed: ' + str(data.get('error_code', 'unknown')), 502)
            time.sleep(2)
        else:
            raise AndroidError('Device identity replacement timed out; check task status before retrying', 504)
        def product(key):
            return props.get('ro.product.' + key, props.get('ro.product.system.' + key, ''))
        return {'manufacturer': product('manufacturer'), 'model': product('model'), 'brand': product('brand'),
                'device': product('device'), 'product': product('name'),
                'hardware': props.get('ro.hardware', ''), 'task_id': task_id}

    # ---- proxy delegation ---------------------------------------------------------------------
    def _proxy_call(self, identity, operation, body):
        proxy = getattr(self, 'proxy_api', None)
        if proxy is None:
            raise AndroidError('Proxy runtime is not wired on this gateway', 503)
        with proxy.lock:
            lock = proxy.locks.setdefault(identity, threading.RLock())
        with lock, proxy.device_lock(identity):
            if operation == 'set':
                return proxy.set(identity, body)
            if operation == 'stop':
                return proxy.stop(identity)
            return proxy.get(identity)

    def proxy_set_enabled(self, identity, body, query, fields=None):
        enabled = body.get('enabled')
        if type(enabled) is not bool:
            raise AndroidError('enabled boolean is required', 400)
        return self._proxy_call(identity, 'set' if enabled else 'stop', body)

    def proxy_get(self, identity, body, query, fields=None):
        return self._proxy_call(identity, 'get', body)

    def gms_state(self, identity, optional=False):
        # Only change the same package set as the initial disable_gms policy.
        known = {'com.google.android.gms', 'com.google.android.gsf',
                 'com.google.android.gsf.login', 'com.android.vending'}
        response = self.shell(identity, 'pm list packages -e --user 0 && echo --- && pm list packages -d --user 0',
                              checked=False)
        enabled, marker, disabled = response.get('stdout', '').replace('\r', '').partition('---\n')
        if response['exit_code'] or not marker:
            if optional:
                return None
            raise AndroidError('Could not read Android package policy', 502)
        packages = {}
        for lines, active in ((enabled, True), (disabled, False)):
            for line in lines.splitlines():
                if line.startswith('package:') and line[8:] in known:
                    if line[8:] in packages:
                        raise AndroidError('Conflicting Android package policy', 409)
                    packages[line[8:]] = active
        if 'com.google.android.gms' not in packages:
            if optional:
                return None
            raise AndroidError('Google Play services is not installed on this image', 501)
        return {'enabled': all(packages.values()), 'mixed': len(set(packages.values())) > 1, 'packages': packages}

    def google_set_enabled(self, identity, body, query, fields=None):
        enabled = body.get('enabled')
        if type(enabled) is not bool:
            raise AndroidError('enabled boolean is required', 400)
        before = self.gms_state(identity)
        changed = []

        def switch(name, value):
            self.text(identity, ('pm enable --user 0 ' if value else 'pm disable-user --user 0 ') + self.quote(name))

        try:
            for package, current in before['packages'].items():
                if current != enabled:
                    changed.append(package)
                    switch(package, enabled)
            after = self.gms_state(identity)
            if (after['packages'].keys() != before['packages'].keys() or after['mixed']
                    or after['enabled'] != enabled):
                raise AndroidError('GMS policy readback mismatch', 502)
            return after
        except (AndroidError, OSError, subprocess.SubprocessError):
            for package in reversed(changed):
                try:
                    switch(package, before['packages'][package])
                except (AndroidError, OSError, subprocess.SubprocessError):
                    pass
            if self.gms_state(identity) != before:
                raise AndroidError('GMS policy rollback incomplete', 502)
            raise

    def google_get_enabled(self, identity, body, query, fields=None):
        return self.gms_state(identity)

    def google_reset_gaid(self, identity, body, query, fields=None):
        raise AndroidError('GAID belongs to Google Play services, which this image does not ship', 501)

    def media_inject(self, identity, body, query, fields=None):
        raise AndroidError('Audio/video injection requires the ROM inject service, which the base image lacks', 501)

    def media_inject_status(self, identity, body, query, fields=None):
        raise AndroidError('Audio/video injection requires the ROM inject service, which the base image lacks', 501)
