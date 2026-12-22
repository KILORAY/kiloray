"""Desktop client host contracts built on the independent lifecycle and Android APIs."""
import json
import pathlib
import re
import threading
import subprocess
import time
import uuid
import zipfile
from distribution import download, export_apks
from urllib.parse import urlsplit, unquote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from android_api import AndroidError
from guest_network import diagnose_network
from gms_runtime import gms_status
from camera_api import camera_request
from image_profiles import client_repository, selectable_profile
from image_defaults import validate_defaults


class LegacyAPI:
    def __init__(self, gateway):
        self.gateway = gateway
        self.call = gateway.call
        self.android = gateway.android
        self.state = gateway.identity_file.parent
        self.config_dir = self.state / 'scd'
        self.config_dir.mkdir(exist_ok=True)
        self.lock = threading.RLock()

    @staticmethod
    def _parse_prop_map(raw):
        if not raw:
            return {}
        if isinstance(raw, str):
            raw = json.loads(raw)
        if not isinstance(raw, dict):
            raise AndroidError('Property map must be a JSON object', 400)
        return {str(k): str(v) for k, v in raw.items()}

    def detail(self, identity):
        if not re.fullmatch(r'KILO[A-F0-9]{20}', identity):
            raise AndroidError('Invalid instance ID', 400)
        result = self.call('/container_api/v1/get_android_detail/' + identity)
        if result.get('code') != 200:
            raise AndroidError(result.get('msg', 'Instance unavailable'), result.get('code', 503))
        if result['data'].get('db_id') != identity:
            raise AndroidError('Instance identity mismatch', 502)
        return result['data']

    def ids(self, value):
        if isinstance(value, str):
            value = value.replace('，', ',').split(',')
        if (not isinstance(value, list) or not 1 <= len(value) <= 32 or
                any(not isinstance(i, str) or not re.fullmatch(r'KILO[A-F0-9]{20}', i) for i in value)
                or len(set(value)) != len(value)):
            raise AndroidError('Invalid db_ids', 400)
        for identity in value:
            self.detail(identity)
        return value

    def scd(self, identity, values=None, restart=False):
        row = self.detail(identity)
        file = self.config_dir / (identity + '.json')
        with self.lock:
            record = json.loads(file.read_text()) if file.exists() else {}
            if record.get('created') != row['created']:
                record = {'db_id': identity, 'created': row['created'], 'revision': 0,
                          'config': {'audio': 'true', 'max_fps': '30', 'video_bit_rate': '2097152'}}
            if values is not None:
                record['config'].update(self.normalize_scd(values))
            if values is not None or restart:
                record['revision'] += 1
                temporary = file.with_suffix('.tmp')
                temporary.write_text(json.dumps(record))
                temporary.replace(file)
            return {'db_id': identity, 'config': record['config'], 'revision': record['revision'],
                    'restart_required': values is not None, 'restarting': restart}

    @staticmethod
    def normalize_scd(values):
        if isinstance(values, str):
            values = json.loads(values)
        if not isinstance(values, dict) or not values:
            raise AndroidError('scdArgs must be a non-empty JSON object', 400)
        allowed = {'audio', 'max_fps', 'video_bit_rate', 'max_size'}
        if set(values) - allowed:
            raise AndroidError('Unsupported SCD options: ' + ','.join(sorted(set(values) - allowed)), 503)
        normalized = {}
        for key, value in values.items():
            if key == 'audio':
                value = str(value).lower()
                if value not in ('true', 'false'):
                    raise AndroidError('Invalid SCD audio flag', 400)
            else:
                low, high = {'max_fps': (1, 120), 'video_bit_rate': (64000, 50000000), 'max_size': (128, 4096)}[key]
                if not re.fullmatch(r'\d+', str(value)) or not low <= int(value) <= high:
                    raise AndroidError('Invalid SCD numeric option', 400)
                value = str(value)
            normalized[key] = value
        return normalized

    def create(self, body, request_key=None):
        allowed = {'adiID', 'adiName', 'adiPass', 'require_gms', 'bool_gms_disabled', 'bool_gms_upgrade_enable',
            'bool_macvlan', 'bool_start', 'cert_content', 'cert_hash', 'count', 'country', 'device_type',
            'dns', 'image_repository', 'image', 'locale', 'proxy', 'remark', 'resolution', 'selinux',
            'timezone', 'userProp', 'user_name', 'name', 'width', 'height', 'dpi', 'fps', 'memory',
            'cpus', 'power_mode',
            'cpuset', 'scdArgs', 'bool_language_country_timezone', 'bool_custom_cert', 'bool_custom_properties',
            'resolutionStr', 'customResolution', 'dnsType', 'macvlan_start_ip', 'bool_ping_disabled',
            'lat', 'lon', 'macvlan_network', 'auto_recover','framework_recover'}
        if set(body) - allowed:
            raise AndroidError('Unsupported creation fields: ' + ','.join(sorted(set(body) - allowed)), 503)
        for key in ('bool_gms_disabled', 'bool_gms_upgrade_enable', 'bool_macvlan', 'bool_start',
                    'selinux', 'bool_language_country_timezone', 'bool_custom_cert',
                    'bool_custom_properties', 'bool_ping_disabled', 'auto_recover','framework_recover'):
            if key in body and type(body[key]) is not bool:
                raise AndroidError('Invalid boolean creation field: ' + key, 400)
        if body.get('scdArgs'):
            self.normalize_scd(body['scdArgs'])
        initialization = self.gateway.initialization.normalize(body)
        profiles = self.call('/v1/get_img_list')
        if profiles.get('code') != 200:
            return profiles
        profile = next((p for p in profiles['data']['list'] if selectable_profile(p) and
                        body.get('image_repository', body.get('image')) in
                        (p['name'], p['reference'], client_repository(p))), None)
        if profile is None:
            raise AndroidError('Selected image is not configured on this host', 400)
        if 'kiloray_defaults' in profile:
            defaults = validate_defaults(profile['kiloray_defaults'], profile['android'])
            if body.get('bool_language_country_timezone', True):
                for field in ('locale', 'country', 'timezone'):
                    if field in defaults and field not in body:
                        initialization[field] = defaults[field]
            for field in ('launcher', 'wallpaper'):
                if defaults.get(field):
                    initialization[field] = defaults[field]
            initialization['expected_android'] = str(profile['android'])
        # The ROM-dependent settings must be implemented before accepting them.
        unavailable = []
        template_properties, template = self.gateway.adi.resolve(body, profile['android'], seed=request_key)
        for key in ('cert_hash', 'cert_content', 'bool_macvlan', 'bool_gms_upgrade_enable'):
            if body.get(key):
                unavailable.append(key)
        if body.get('selinux'):
            unavailable.append('SELinux enforcing image')
        if body.get('bool_ping_disabled'):
            raise AndroidError('bool_ping_disabled requires supported macvlan networking', 400)
        if unavailable:
            raise AndroidError('Image/runtime support is required for: ' + ', '.join(unavailable), 503)
        count = body.get('count', 1)
        if type(count) is not int or not 1 <= count <= 12:
            raise AndroidError('count must be 1..12', 400)
        resolution = body.get('resolution', {})
        if not isinstance(resolution, dict):
            raise AndroidError('resolution must be an object', 400)
        start = body.get('bool_start', True)
        if type(start) is not bool:
            raise AndroidError('bool_start must be boolean', 400)
        translated = {'image': profile['name'], 'name': body.get('user_name', body.get('name', 'Android')),
                      'initialization_required': True}
        if body.get('framework_recover'):
            translated['framework_recover']=True
        if body.get('auto_recover'):
            translated['auto_recover'] = True
        if body.get('require_gms'):
            from image_profiles import verified_gms_id
            image_id = verified_gms_id(profile)
            if not image_id:
                raise AndroidError('请先核验所选镜像的 Google 组件，确认三项系统 APK 齐全', 409)
            translated['expected_gms_image_id'] = image_id
            initialization['expected_android'] = str(profile['android'])
        for key in ('width', 'height', 'dpi', 'fps'):
            if key in resolution or key in body:
                translated[key] = resolution.get(key, body.get(key))
        for key in ('memory', 'cpus', 'power_mode', 'cpuset'):
            if key in body:
                translated[key] = body[key]
        if body.get('dns'):
            translated['dns'] = body['dns']
        properties = dict(template_properties)
        if body.get('userProp') and body.get('bool_custom_properties', True):
            user_properties = json.loads(body['userProp']) if isinstance(body['userProp'], str) else body['userProp']
            if not isinstance(user_properties, dict) or len(user_properties) > 128:
                raise AndroidError('Invalid userProp object', 400)
            for key, value in user_properties.items():
                if (not isinstance(key, str) or not re.fullmatch(r'(?:ro|persist)\.[A-Za-z0-9_.-]{1,120}', key)
                        or not isinstance(value, str) or len(value.encode()) > 1024 or any(ord(c) < 32 for c in value)):
                    raise AndroidError('Initial userProp requires valid ro.* or persist.* string properties', 400)
            properties.update({k: v for k, v in user_properties.items() if k.startswith('ro.')})
            persistent = {k: v for k, v in user_properties.items() if k.startswith('persist.')}
            if persistent:
                initialization['persistent_properties'] = persistent
        if properties:
            translated['properties'] = properties
            initialization['initial_properties'] = properties
        if template:
            translated['template'] = template
            if template.get('model'):
                initialization.setdefault('device_model', str(template['model']))
        if body.get('remark'):
            translated['remark'] = body['remark']
        intent = request_key or 'legacy-' + uuid.uuid4().hex
        return self.gateway.creation.create(translated, initialization, body.get('scdArgs'), count, start, intent)

    def handle(self, method, raw_path, body, host, fields=None, request_key=None):
        path = urlsplit(raw_path).path
        try:
            diagnostic = re.fullmatch(r'/android_api/v1/(ip_geo|https_latency)/(KILO[A-F0-9]{20})', path)
            camera = re.fullmatch(r'/android_api/v1/test_camera/(KILO[A-F0-9]{20})', path)
            gms = re.fullmatch(r'/android_api/v1/gms_status/(KILO[A-F0-9]{20})', path)
            if gms:
                if method != 'GET':
                    raise AndroidError('GMS 检查仅支持 GET', 405)
                if raw_path != path or body or fields is not None:
                    raise AndroidError('GMS 检查不接受额外参数', 400)
                data = gms_status(self.android, gms[1], include_crashes=True)
            elif camera:
                if raw_path != path or fields is not None:
                    raise AndroidError('测试相机不接受文件或额外参数', 400)
                data = camera_request(self.android, camera[1], method, body)
            elif diagnostic:
                if method != 'GET':
                    raise AndroidError('网络检测仅支持 GET', 405)
                if raw_path != path or body or fields is not None:
                    raise AndroidError('网络检测不接受额外参数', 400)
                operation, identity = diagnostic.groups()
                data = diagnose_network(self.android, identity, location=operation == 'ip_geo')
            else:
                data = self.dispatch(method, path, body, fields, request_key)
            if isinstance(data, tuple):
                return data
            if data is None:
                return None
            if isinstance(data, dict) and 'code' in data:
                result = data
            else:
                result = {'code': 200, 'data': data, 'msg': 'success'}
            if isinstance(result.get('data'), dict):
                result['data'].setdefault('host_ip', host)
                for row in result['data'].get('list', []):
                    if isinstance(row, dict) and row.get('db_id'):
                        row.update(host_ip=host, id=row['db_id'])
            return result
        except AndroidError as error:
            return {'code': error.code, 'data': {}, 'msg': str(error)}
        except (ValueError, TypeError, KeyError, ZoneInfoNotFoundError):
            return {'code': 400, 'data': {}, 'msg': 'Invalid API parameters'}
        except subprocess.SubprocessError:
            return {'code': 503, 'data': {}, 'msg': 'Android transport unavailable'}

    def dispatch(self, method, path, body, fields, request_key):
        q = self.android.quote
        if path == '/container_api/v1/create' and method == 'POST':
            return self.create(body, request_key)
        rebuild = re.fullmatch(r'/container_api/v1/recreate_container/(KILO[A-F0-9]{20})', path)
        if rebuild and method == 'POST':
            identity = rebuild.group(1)
            if set(body) - {'bool_start', 'created'} or type(body.get('bool_start', False)) is not bool:
                raise AndroidError('Preserving rebuild accepts only bool_start and created', 400)
            row = self.detail(identity)
            if (row.get('state') not in ('stopped', 'exited', 'created') or not row.get('created')
                    or body.get('created', row['created']) != row['created']):
                raise AndroidError('Stop the original instance before rebuilding', 409)
            status = self.gateway.initialization.status(identity, row)['status']
            if status != 'ready' and (row.get('initialization_required') or status != 'not_requested'):
                raise AndroidError('Resolve pending initialization before rebuilding', 409)
            with self.gateway.proxy.device_lock(identity):
                record = self.gateway.proxy.record(identity, row)
                if record and record.get('enabled') is not False:
                    raise AndroidError('Disable the instance proxy before rebuilding', 409)
                config = self.scd(identity)['config']
                result = self.call('/container_api/v1/recreate', {
                    'db_id': identity, 'wipe_data': False, 'start': body.get('bool_start', False),
                    'expected_stopped_generation': row['created']})
                if result.get('code') != 200:
                    return result
                fresh = self.detail(identity)
                if (not fresh.get('created') or fresh['created'] == row['created']
                        or result['data'].get('created') != fresh['created']
                        or any(fresh.get(k) != row.get(k) for k in ('adb_port', 'image'))):
                    raise AndroidError('Rebuild returned an unexpected generation or image', 502)
                if record:
                    self.gateway.proxy.save(identity, dict(record, created=fresh['created']))
                self.gateway.initialization.clear(identity)
                self.scd(identity, config)
                return fresh
        if path in ('/container_api/v1/gms_start', '/container_api/v1/gms_stop') and method == 'GET':
            inventory = self.call('/container_api/v1/get_db', {})
            if inventory.get('code') != 200:
                return inventory
            rows = inventory['data']['list']
            if not rows:
                raise AndroidError('No instances available', 409)
            if any(r.get('state') != 'running' or not r.get('created') for r in rows):
                raise AndroidError('Host-wide GMS policy requires all instances running', 409)
            # Preflight every guest before the first write. No auto-start or GMS installation.
            for row in rows:
                self.android.v2(row['db_id'], 'google/get_enabled', {}, {})
            results = {}
            for row in rows:
                identity = row['db_id']
                if self.detail(identity).get('created') != row['created']:
                    results[identity] = {'code': 409, 'msg': 'Instance changed'}
                    continue
                results[identity] = self.android.handle('POST', '/android_api/v2/' + identity + '/google/set_enabled',
                                                       {'enabled': path.endswith('start')}, '127.0.0.1')
            success = all(r.get('code') == 200 for r in results.values())
            return {'code': 200 if success else 502, 'data': {'results': results},
                    'msg': 'success' if success else 'GMS policy incomplete'}
        if path == '/container_api/v1/list_names' and method == 'GET':
            result = self.call('/container_api/v1/get_db', {})
            if result.get('code') != 200:
                return result
            return {'list': [dict(db_id=r['db_id'], user_name=r['user_name'], adb=r['adb_port']) for r in result['data']['list']]}
        if path == '/container_api/v1/sync_status' and method == 'GET':
            result = self.call('/container_api/v1/get_db', {})
            if result.get('code') != 200:
                return result
            return result['data']
        adb_match = re.fullmatch(r'/container_api/v1/adb_start/(KILO[A-F0-9]{20})', path)
        if adb_match and method == 'GET':
            identity = adb_match.group(1)
            row = self.detail(identity)
            if row.get('state') != 'running':
                raise AndroidError('Instance is not running', 409)
            port = row.get('adb_port')
            return {'db_id': identity, 'adb_port': port, 'adb': '127.0.0.1:%d' % port,
                    'command': 'adb connect 127.0.0.1:%d' % port}
        if path == '/container_api/v1/replace_devinfo' and method == 'POST':
            ids = self.ids(body.get('db_ids'))
            wipe = bool(body.get('wipeData', False))
            user_props = self._parse_prop_map(body.get('userProp'))
            results = []
            for identity in ids:
                row = self.detail(identity)
                aosp = str(row.get('aosp_version') or '')
                if not re.fullmatch(r'[1-9][0-9]?', aosp):
                    raise AndroidError('无法确认云机 Android 版本', 409)
                if body.get('adiID') is not None or body.get('adiName'):
                    props, profile = self.gateway.adi.resolve(dict(body, device_type='real'), aosp)
                else:
                    templates = self.gateway.adi.listing({'aosp_version': [aosp]})['list']
                    if not templates:
                        raise AndroidError('No ADI template available for Android ' + aosp, 503)
                    import random
                    chosen = random.choice(templates)
                    props, profile = self.gateway.adi.resolve({'device_type': 'real', 'adiID': chosen['adiID']}, aosp)
                if body.get('scdArgs'):
                    self.scd(identity, body['scdArgs'])
                recreated = self.call('/container_api/v1/recreate', {
                    'db_id': identity, 'properties': props,
                    'template': profile, 'wipe_data': wipe, 'start': True})
                if recreated.get('code') != 200:
                    return recreated
                new_row = recreated['data']
                init_cfg = {'initial_properties': props, 'network_tools': True}
                if user_props:
                    init_cfg['persistent_properties'] = user_props
                self.gateway.initialization.clear(identity)
                self.gateway.initialization.queue(new_row, init_cfg)
                results.append(new_row)
            return {'list': results, 'db_ids': [r['db_id'] for r in results]}
        if path == '/container_api/v1/update_user_prop' and method == 'POST':
            ids = self.ids(body.get('db_ids'))
            is_restart = bool(body.get('isRestart', True))
            props = self._parse_prop_map(body.get('user_prop'))
            props.update(self._parse_prop_map(body.get('preset_prop')))
            ro_props = {k: v for k, v in props.items() if k.startswith('ro.')}
            rt_props = {k: v for k, v in props.items() if not k.startswith('ro.')}
            results = []
            for identity in ids:
                row = self.detail(identity)
                if ro_props:
                    recreated = self.call('/container_api/v1/recreate', {
                        'db_id': identity, 'properties': ro_props, 'wipe_data': False, 'start': is_restart})
                    if recreated.get('code') != 200:
                        return recreated
                    row = recreated['data']
                    if rt_props:
                        self.gateway.initialization.queue(row, {'persistent_properties': rt_props})
                else:
                    if rt_props and row.get('state') == 'running':
                        self.android.v2(identity, 'system/set_prop', {'properties': rt_props}, {})
                    elif rt_props:
                        self.gateway.initialization.queue(row, {'persistent_properties': rt_props})
                    if is_restart and row.get('state') == 'running':
                        self.call('/container_api/v1/reboot', {'db_ids': [identity]})
                results.append(row)
            return {'list': results, 'db_ids': [r['db_id'] for r in results]}
        if path == '/container_api/v1/upgrade_image' and method == 'POST':
            ids = self.ids(body.get('db_ids'))
            repo = body.get('repository') or body.get('image_repository') or body.get('image')
            if not isinstance(repo, str) or not repo.strip():
                raise AndroidError('repository is required', 400)
            profiles_res = self.call('/v1/get_img_list')
            if profiles_res.get('code') != 200:
                return profiles_res
            target = next((p for p in profiles_res['data']['list']
                           if selectable_profile(p) and repo in (p['name'], p['reference'], client_repository(p))), None)
            if target is None:
                raise AndroidError('Image profile not found: ' + repo, 404)
            results = []
            for identity in ids:
                if body.get('scdArgs'):
                    self.scd(identity, body['scdArgs'])
                recreated = self.call('/container_api/v1/recreate', {
                    'db_id': identity, 'image': target['name'], 'wipe_data': False, 'start': True})
                if recreated.get('code') != 200:
                    return recreated
                self.gateway.initialization.clear(identity)
                results.append(recreated['data'])
            return {'list': results, 'db_ids': [r['db_id'] for r in results]}
        match = re.fullmatch(r'/container_api/v1/(scd_config|scd_restart|rom_status)/(KILO[A-F0-9]{20})', path)
        if match:
            operation, identity = match.groups()
            if operation == 'rom_status' and method == 'GET':
                ready = self.android.text(identity, 'getprop sys.boot_completed') == '1'
                if not ready:
                    raise AndroidError('ROM is not ready', 409)
                status = self.gateway.initialization.status(identity, self.detail(identity))
                if (status['status'] not in ('ready', 'not_requested') or
                        status['status'] == 'not_requested' and self.detail(identity).get('initialization_required')):
                    detail = {key: status[key] for key in ('status', 'stage', 'failed_stage',
                              'attempts', 'error_code', 'gms_failures') if key in status}
                    return {'code': 422 if status['status'] == 'failed' else 409,
                            'data': dict(detail, db_id=identity, ready=False),
                            'msg': 'GMS 组件检查未通过' if status.get('gms_failures')
                                   else 'ROM initialization ' + status['status']}
                return {'db_id': identity, 'ready': True}
            if operation == 'scd_config' and method in ('GET', 'POST'):
                return self.scd(identity, body.get('scdArgs') if method == 'POST' else None)
            if operation == 'scd_restart' and method == 'POST':
                return self.scd(identity, restart=True)
            raise AndroidError('Incorrect HTTP method', 405)
        if path in ('/android_api/v1/app_start', '/android_api/v1/app_stop') and method == 'POST':
            ids = self.ids(body.get('db_ids'))
            package = self.android.package(body.get('app'))
            operation = 'activity/start' if path.endswith('app_start') else 'activity/stop'
            results = {}
            for identity in ids:
                try:
                    self.android.v2(identity, operation, {'package_name': package}, {})
                    results[identity] = 'success'
                except AndroidError as error:
                    results[identity] = str(error)
            if any(value != 'success' for value in results.values()):
                return {'code': 207, 'data': {'results': results}, 'msg': 'Some app operations failed'}
            return {'results': results}
        match = re.fullmatch(r'/android_api/v1/(app_get|get_timezone_locale|timezone_set|country_set|language_set)/(KILO[A-F0-9]{20})', path)
        if match:
            operation, identity = match.groups()
            if method != ('GET' if operation in ('app_get', 'get_timezone_locale') else 'POST'):
                raise AndroidError('Incorrect HTTP method', 405)
            if operation == 'app_get':
                return {'db_id': identity, 'app': [p['package_name'] for p in self.android.v2(identity, 'package/list', {}, {})]}
            if operation == 'timezone_set':
                zone = body.get('timeZone', body.get('timezone'))
                if not isinstance(zone, str) or len(zone) > 100:
                    raise AndroidError('Invalid time zone', 400)
                ZoneInfo(zone)
                self.android.text(identity, 'cmd alarm set-timezone ' + q(zone))
                if self.android.text(identity, 'getprop persist.sys.timezone') != zone:
                    raise AndroidError('Time zone readback mismatch', 502)
                return {'db_id': identity, 'timezone': zone}
            if operation in ('country_set', 'language_set'):
                payload = {'country': body.get('country')}
                if operation == 'language_set':
                    payload['language'] = body.get('language')
                if not isinstance(payload.get('country'), str) or (operation == 'language_set' and not isinstance(payload.get('language'), str)):
                    raise AndroidError('Country/language parameters are required', 400)
                actual = self.android.framework(identity, 'locale.set', payload)
                return dict(actual, db_id=identity)
            props = self.android.properties(identity)
            actual = self.android.framework(identity, 'locale.get')
            return {'db_id': identity, 'timezone': props.get('persist.sys.timezone', ''),
                    'locale': actual['locale'], 'country': actual['country'], 'language': actual['language']}
        match = re.fullmatch(r'/android_api/v1/gps_inject/(KILO[A-F0-9]{20})', path)
        if match and method == 'POST':
            identity = match.group(1)
            payload = dict(body)
            for old, new in [('lat', 'latitude'), ('lon', 'longitude')]:
                if old in payload:
                    payload[new] = payload.pop(old)
            return dict(self.android.v2(identity, 'location/set_data', payload, {}), db_id=identity)
        if path == '/android_api/v1/export_phone_apk' and method == 'POST':
            identity = body.get('db_id')
            if not isinstance(identity, str):
                raise AndroidError('db_id required', 400)
            self.detail(identity)
            return export_apks(self.android, identity, body.get('package_name', body.get('app')))
        if path in ('/android_api/v1/install_apk_from_url_batch', '/android_api/v1/upload_file_from_url_batch') and method == 'POST':
            ids = self.ids(body.get('db_ids'))
            initial = {identity: self.detail(identity) for identity in ids}
            if any(row.get('state') != 'running' or not row.get('created') for row in initial.values()):
                raise AndroidError('All selected instances must be running', 409)
            install = path.endswith('/install_apk_from_url_batch')
            results = {}
            with download(body, install) as upload:
                for identity in ids:
                    try:
                        row = self.detail(identity)
                        if row.get('created') != initial[identity]['created'] or row.get('state') != 'running':
                            raise AndroidError('Instance changed during download', 409)
                        upload.file.seek(0)
                        if install:
                            data = self.android.install(identity, upload)
                        else:
                            dest = '/sdcard/Download/' + upload.filename
                            self.android.text(identity, 'mkdir -p /sdcard/Download')
                            if self.android.push(identity, upload, dest) != upload.size:
                                raise AndroidError('Incomplete upload', 502)
                            actual = self.android.text(identity, 'sha256sum ' + q(dest)).split()
                            if not actual or actual[0].lower() != upload.sha256:
                                raise AndroidError('Uploaded file checksum mismatch', 502)
                            self.android.text(identity, 'am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d ' + q('file://' + dest))
                            data = {'path': dest, 'size': upload.size}
                        results[identity] = {'code': 200, 'data': data}
                    except AndroidError as error:
                        results[identity] = {'code': error.code, 'msg': str(error)}
                    except (OSError, subprocess.SubprocessError, zipfile.BadZipFile, NotImplementedError):
                        results[identity] = {'code': 502, 'msg': 'Invalid archive or Android transfer failed'}
                success = all(r['code'] == 200 for r in results.values())
                return {'code': 200 if success else 502, 'msg': 'success' if success else 'Distribution incomplete',
                        'data': {'results': results, 'db_ids': ids, 'sha256': upload.sha256, 'filename': upload.filename}}
        if path in ('/android_api/v1/upload_file_android_batch', '/android_api/v1/upload_file_android_upload') and method == 'POST':
            if fields is None or 'file' not in fields:
                raise AndroidError('Multipart upload is required', 400)
            ids = self.ids(fields.getfirst('db_ids', ''))
            uploads = fields['file']
            if not isinstance(uploads, list):
                uploads = [uploads]
            if not 1 <= len(uploads) <= 32:
                raise AndroidError('Upload must contain 1..32 files', 400)
            results = {}
            for identity in ids:
                results[identity] = []
                for upload in uploads:
                    upload.file.seek(0)
                    if path.endswith('_batch'):
                        result = self.android.install(identity, upload)
                    else:
                        name = pathlib.PurePosixPath(upload.filename or '').name
                        if name != upload.filename or not name:
                            raise AndroidError('Invalid upload filename', 400)
                        destination = '/sdcard/Download/' + name
                        self.android.text(identity, 'mkdir -p /sdcard/Download')
                        result = {'path': destination, 'size': self.android.push(identity, upload, destination)}
                        self.android.text(identity, 'am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d ' + q('file://' + destination))
                    results[identity].append(result)
            return {'results': results, 'db_ids': ids}
        return None
