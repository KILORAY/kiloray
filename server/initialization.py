"""Durable, generation-bound Android initialization with real readback."""
import fcntl
import hashlib
import json
import math
import os
import pathlib
import re
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from android_errors import AndroidError, MissingNetworkRuntime
from gms_runtime import gms_status
from proxy_api import ProxyAPI
from image_defaults import apply_desktop


class Initialization:
    def __init__(self, gateway):
        self.gateway = gateway
        self.android = gateway.android
        self.state = gateway.identity_file.parent / 'initialization'
        self.state.mkdir(mode=0o700, exist_ok=True)

    @staticmethod
    def normalize(body):
        result = {'network_tools': True}
        if 'bool_gms_disabled' in body:
            if type(body['bool_gms_disabled']) is not bool:
                raise AndroidError('Invalid GMS disable flag', 400)
            if body['bool_gms_disabled']:
                result['disable_gms'] = True
        if type(body.get('require_gms', False)) is not bool:
            raise AndroidError('GMS 检查选项无效', 400)
        if body.get('require_gms'):
            if result.get('disable_gms'):
                raise AndroidError('不能同时要求使用和停用 GMS', 400)
            result['require_gms'] = True
        enabled = body.get('bool_language_country_timezone', True)
        if type(enabled) is not bool:
            raise AndroidError('Invalid locale initialization flag', 400)
        if enabled:
            locale, country, zone = (body.get(key) for key in ['locale', 'country', 'timezone'])
            if locale:
                if not isinstance(locale, str) or not re.fullmatch(r'[a-zA-Z]{2,3}(?:[-_][a-zA-Z0-9]{2,8})*', locale):
                    raise AndroidError('Invalid initial locale', 400)
                result['locale'] = locale.replace('_', '-')
            if country:
                if not isinstance(country, str) or not re.fullmatch(r'[A-Za-z]{2}', country):
                    raise AndroidError('Invalid initial country', 400)
                result['country'] = country.upper()
            if zone:
                try:
                    if not isinstance(zone, str):
                        raise ValueError()
                    ZoneInfo(zone)
                except (ZoneInfoNotFoundError, ValueError, TypeError):
                    raise AndroidError('Invalid initial time zone', 400)
                result['timezone'] = zone
        if body.get('proxy'):
            ProxyAPI.translate(body['proxy'])
            result['proxy'] = body['proxy']
        if 'lat' in body or 'lon' in body:
            latitude, longitude = body.get('lat'), body.get('lon')
            if (type(latitude) not in (float, int) or type(longitude) not in (float, int)
                    or not math.isfinite(latitude) or not math.isfinite(longitude)
                    or not -90 <= latitude <= 90 or not -180 <= longitude <= 180):
                raise AndroidError('Initial location requires valid lat and lon', 400)
            result['location'] = {'latitude': latitude, 'longitude': longitude}
        return result

    def file(self, identity):
        if not re.fullmatch(r'KILO[A-F0-9]{20}', identity):
            raise AndroidError('Invalid instance ID', 400)
        return self.state / (identity + '.json')

    def load(self, identity, row):
        path = self.file(identity)
        if not path.exists():
            return None
        record = json.loads(path.read_text())
        if record.get('db_id') != identity or record.get('created') != row.get('created'):
            raise AndroidError('Initialization belongs to another guest generation', 409)
        return record

    def save(self, record):
        path = self.file(record['db_id'])
        temporary = path.with_suffix('.new')
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as stream:
            json.dump(record, stream)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)

    def clear(self, identity):
        with self.file(identity).with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            path = self.file(identity)
            if path.exists():
                path.unlink()

    def queue(self, row, config):
        identity = row['db_id']
        fingerprint = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
        with self.file(identity).with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            previous = self.load(identity, row)
            if previous:
                if previous['fingerprint'] != fingerprint:
                    raise AndroidError('Repeated creation changed initialization parameters', 409)
                return self.public(previous)
            record = {'db_id': identity, 'created': row['created'], 'config': config,
                      'fingerprint': fingerprint, 'status': 'pending' if config else 'ready',
                      'attempts': 0, 'updated_at': time.time()}
            self.save(record)
            return self.public(record)

    @staticmethod
    def public(record):
        return {key: record[key] for key in ['db_id', 'created', 'status', 'attempts', 'updated_at',
                'stage', 'error_code', 'failed_stage', 'mismatched_properties', 'network_tools',
                'gms_failures'] if key in record}

    def status(self, identity, row):
        record = self.load(identity, row)
        return self.public(record) if record else {'db_id': identity, 'status': 'not_requested'}

    def apply(self, identity):
        """One bounded attempt; no re-creation, reassignment, or guest reboot."""
        with self.file(identity).with_suffix('.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 'busy'
            row = self.android.target(identity)
            record = self.load(identity, row)
            if not record:
                return 'not_requested'
            if record['status'] in ('ready', 'failed'):
                return record['status']
            if self.android.text(identity, 'getprop sys.boot_completed') != '1':
                return 'booting'
            record.update(status='applying', attempts=record['attempts'] + 1, updated_at=time.time())
            record.pop('gms_failures', None)
            self.save(record)
            try:
                config = record['config']
                if config.get('expected_android'):
                    record['stage'] = 'android_release'
                    release = self.android.text(identity, 'getprop ro.build.version.release').strip()
                    if release.split('.')[0] != config['expected_android']:
                        raise AndroidError('Image Android release mismatch', 409)
                record['stage'] = 'initial_properties'
                if config.get('initial_properties'):
                    actual = self.android.properties(identity)
                    mismatch = [key for key, value in config['initial_properties'].items() if actual.get(key) != value]
                    if mismatch:
                        record['mismatched_properties'] = sorted(mismatch)
                        raise AndroidError('Initial Android property readback mismatch', 502)
                    record.pop('mismatched_properties', None)
                record['stage'] = 'network_tools'
                if config.get('network_tools'):
                    try:
                        self.android.ensure_network_tools(identity)
                        record.pop('network_tools', None)
                    except MissingNetworkRuntime as error:
                        record['network_tools'] = {'available': False, 'abi': error.abi, 'reason': 'not_packaged'}
                record['stage'] = 'gms_policy'
                if config.get('disable_gms'):
                    # Provider contract: false means "do not disable", not "install GMS".
                    # true disables only the actual installed GMS packages and verifies PM state.
                    names = {entry['package_name'] for entry in
                             self.android.v2(identity, 'package/list', {}, {})}
                    targets = names & {'com.google.android.gms', 'com.google.android.gsf',
                                       'com.google.android.gsf.login', 'com.android.vending'}
                    for package in sorted(targets):
                        self.android.text(identity, 'pm disable-user --user 0 ' + self.android.quote(package))
                    disabled = {line[8:] for line in self.android.text(
                        identity, 'pm list packages -d --user 0').splitlines() if line.startswith('package:')}
                    if not targets.issubset(disabled):
                        raise AndroidError('GMS disabled-state readback mismatch', 502)
                record['stage'] = 'timezone'
                if config.get('timezone'):
                    self.android.v2(identity, 'system/update_settings', {'timezone': config['timezone']}, {})
                record['stage'] = 'locale'
                if config.get('locale') or config.get('country'):
                    payload = {}
                    if config.get('locale'):
                        actual = self.android.framework(identity, 'locale.set', {'locales': config['locale']})
                    if config.get('country'):
                        actual = self.android.framework(identity, 'locale.set', {'country': config['country']})
                        if actual['country'] != config['country']:
                            raise AndroidError('Initial country readback mismatch', 502)
                    if config.get('locale') and actual['language'] != config['locale'].split('-')[0].lower():
                        raise AndroidError('Initial language readback mismatch', 502)
                record['stage'] = 'proxy'
                if config.get('proxy'):
                    proxy = self.gateway.proxy
                    with proxy.device_lock(identity):
                        previous = proxy.record(identity, row)
                        if (previous and previous.get('enabled') is True and
                                previous.get('parameters') == config['proxy']):
                            proxy.start_existing(identity, previous)
                        else:
                            proxy.set(identity, config['proxy'])
                record['stage'] = 'persistent_properties'
                if config.get('persistent_properties'):
                    self.android.v2(identity, 'system/set_prop', {'properties': config['persistent_properties']}, {})
                record['stage'] = 'location'
                if config.get('location'):
                    self.android.v2(identity, 'location/set_data', config['location'], {})
                apply_desktop(self.android, identity, config, record)
                if config.get('require_gms'):
                    record['stage'] = 'gms_verification'
                    self.save(record)
                    try:
                        status = gms_status(self.android, identity, include_crashes=True)
                        if self.android.target(identity).get('created') != record['created']:
                            raise AndroidError('云机实例已变化', 409)
                    except AndroidError:
                        record['gms_failures'] = ['未能确认当前云机的 GMS 状态']
                        raise
                    failures = self.gms_failures(status)
                    if failures:
                        record['gms_failures'] = failures
                        raise AndroidError('GMS 组件检查未通过', 502)
                self._ensure_realistic_battery(identity)
                self._ensure_default_radios(identity, config)
                self._ensure_realistic_device_settings(identity, config)
                self._ensure_low_overhead_runtime(identity)
                record.update(status='ready', stage='ready', updated_at=time.time())
                record.pop('error_code', None)
                record.pop('failed_stage', None)
            except Exception as error:
                # Never persist exception strings, commands or proxy credentials.
                code = error.code if isinstance(error, AndroidError) else 503
                record.update(status='failed' if code in (400, 409) or record['attempts'] >= 5 else 'pending',
                              error_code=code, failed_stage=record.get('stage'), updated_at=time.time())
                self.save(record)
                raise
            self.save(record)
            return 'ready'

    def _ensure_realistic_battery(self, identity):
        """Replace synthetic 0%/absent/12V battery defaults with realistic phone battery values."""
        try:
            raw = self.android.text(identity, 'dumpsys battery')
        except Exception:
            return
        if not isinstance(raw, str) or 'level:' not in raw:
            return
        values = {k.strip().lower(): v.strip() for k, v in re.findall(r'^\s*([A-Za-z ]+):\s*(.*?)$', raw, re.M)}
        level = int(values['level']) if values.get('level', '').isdigit() else 0
        present = values.get('present') == 'true'
        status = int(values['status']) if values.get('status', '').isdigit() else 1
        voltage = int(values['voltage']) if values.get('voltage', '').isdigit() else 0
        needs_fix = (not present or level == 0 or status == 1
                     or (status == 5 and level < 100) or voltage == 0 or voltage > 5000)
        if not needs_fix:
            return
        seed = int(hashlib.sha256(('kiloray-bat:' + identity).encode()).hexdigest()[:8], 16)
        target_level = 72 + (seed % 18)
        target_temp = 290 + ((seed >> 8) % 30)
        try:
            self.android.text(
                identity,
                f'dumpsys battery unplug && dumpsys battery set present 1 && '
                f'dumpsys battery set level {target_level} && '
                f'dumpsys battery set status 3 && dumpsys battery set temp {target_temp}'
            )
        except Exception:
            return

    def _ensure_default_radios(self, identity, config):
        """Enable default Bluetooth/Wi-Fi state and provision a realistic virtual SIM when Radio HAL is active."""
        try:
            self.android.text(identity, 'settings put global bluetooth_on 1; settings put global wifi_on 1; settings put global captive_portal_mode 0')
        except Exception:
            pass
        try:
            has_wlan = (self.android.text(identity, 'ip link show wlan0 2>/dev/null | head -n 1') or '').strip()
            if 'wlan0' in has_wlan:
                self.android.text(
                    identity,
                    'cmd wifi set-wifi-enabled enabled >/dev/null 2>&1; '
                    'cmd wifi connect-network KILORAY-5G open >/dev/null 2>&1 || true',
                )
        except Exception:
            pass
        sim = getattr(self.gateway, 'sim', None)
        if not sim:
            return
        try:
            op = (self.android.text(identity, 'getprop gsm.sim.operator.numeric') or '').strip()
            noril = (self.android.text(identity, 'getprop ro.radio.noril') or '').strip()
        except Exception:
            return
        if noril == 'yes' or (op and op != '00101'):
            return
        country = str((config or {}).get('country') or 'US').upper()
        seed = int(hashlib.sha256(('kiloray-sim:' + identity).encode()).hexdigest()[:10], 16)
        if country == 'CN':
            phone = f'+86138{seed % 100000000:08d}'
        elif country == 'GB':
            phone = f'+4477{seed % 100000000:08d}'
        elif country == 'JP':
            phone = f'+8190{seed % 100000000:08d}'
        else:
            phone = f'+1415{seed % 10000000:07d}'
        try:
            sim.set(identity, {'phone_number': phone})
        except Exception:
            return

    def _ensure_realistic_device_settings(self, identity, config):
        """Apply realistic phone device name, non-dev flags, and sensor baselines on every creation."""
        model = str((config or {}).get('device_model') or '').strip()
        q = self.android.quote
        cmds = [
            'settings put secure mock_location 0',
            'settings put global development_settings_enabled 0',
        ]
        if model:
            cmds.append('settings put global device_name ' + q(model))
            cmds.append('settings put secure bluetooth_name ' + q(model))
        try:
            self.android.text(identity, '; '.join(cmds))
        except Exception:
            pass
        # Populate realistic idle handheld sensor baselines when sensor HAL is active.
        try:
            has_sensor_hal = (self.android.text(identity, 'ls /vendor/bin/hw/*sensor* 2>/dev/null | head -n 1') or '').strip()
            if '/vendor/' in has_sensor_hal:
                seed = int(hashlib.sha256(('kiloray-sensor:' + identity).encode()).hexdigest()[:8], 16)
                ax = round(((seed % 21) - 10) * 0.01, 2)
                ay = round((((seed >> 5) % 21) - 10) * 0.01, 2)
                az = round(9.78 + (((seed >> 10) % 7) * 0.01), 2)
                lux = 180 + ((seed >> 13) % 140)
                self.android.v2(identity, 'sensor/set_data', {
                    'accelerometer': [ax, ay, az],
                    'gyroscope': [0.0, 0.0, 0.0],
                    'light': [float(lux)],
                    'proximity': [5.0],
                }, {})
        except Exception:
            pass

    def _ensure_low_overhead_runtime(self, identity):
        """Reduce Android guest CPU/RAM overhead while keeping the screen awake and responsive."""
        try:
            self.android.text(
                identity,
                'settings put global window_animation_scale 0; '
                'settings put global transition_animation_scale 0; '
                'settings put global animator_duration_scale 0; '
                'settings put global cached_apps_freezer enabled; '
                'settings put global stay_on_while_plugged_in 3; '
                'settings put system screen_off_timeout 2147483647'
            )
        except Exception:
            return

    @staticmethod
    def gms_failures(status):
        # Only fixed descriptions can reach the public initialization receipt.
        failures = [] if status['booted'] else ['Android 尚未完成启动']
        for name, label in (('com.google.android.gms', 'Google Play 服务'),
                            ('com.google.android.gsf', 'Google 服务框架'),
                            ('com.android.vending', 'Play 商店')):
            package = status['packages'][name]
            if not package['installed']:
                failures.append(label + '未安装')
                continue
            if not package['enabled']:
                failures.append(label + '已停用')
            if not package['system']:
                failures.append(label + '未作为系统应用安装')
        if not status['store_launchable'] and status['packages']['com.android.vending']['enabled']:
            failures.append('Play 商店缺少启动入口')
        # Require a usable crash sample on a new GMS guest. A repeated failure
        # in the same component is a boot loop even if pm reports it enabled.
        if not failures:
            crashes = status.get('crashes', {})
            if not crashes.get('readable'):
                failures.append('无法读取 Google 组件崩溃计数')
            else:
                for pkg, label in (('com.google.android.gms', 'Google Play 服务'),
                                   ('com.google.android.gsf', 'Google 服务框架'),
                                   ('com.android.vending', 'Play 商店')):
                    if crashes['packages'][pkg] >= 2:
                        failures.append(label + '启动期间重复崩溃')
        return failures
