"""Persist virtual SIM identities and confirm the actual Android subscription."""
import fcntl
import hashlib
import io
import json
import os
import pathlib
import re
import secrets
import subprocess
import threading
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
from android_api import AndroidError

CONFIG = '/data/vendor/kiloray/radio.conf'
BINARY = '/vendor/bin/hw/kiloray-radio-aidl-service'

CARRIER_PROFILES = (
    ('+86', {'mccmnc': '46000', 'iccid': '898600', 'tac': '86910005', 'alpha': 'China Mobile', 'iso': 'cn'}),
    ('+44', {'mccmnc': '23430', 'iccid': '894430', 'tac': '35461209', 'alpha': 'EE', 'iso': 'gb'}),
    ('+81', {'mccmnc': '44010', 'iccid': '898110', 'tac': '35291810', 'alpha': 'NTT DOCOMO', 'iso': 'jp'}),
    ('+1', {'mccmnc': '310260', 'iccid': '8901260', 'tac': '35693803', 'alpha': 'T-Mobile', 'iso': 'us'}),
)


def _luhn_check_digit(digits):
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        n = int(ch)
        if idx % 2 == 0:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return str((10 - (total % 10)) % 10)


def carrier_profile_for_phone(phone):
    normalized = str(phone or '').strip()
    for prefix, profile in CARRIER_PROFILES:
        if normalized.startswith(prefix):
            return profile
    return CARRIER_PROFILES[-1][1]


def build_sim_identity(phone, seed):
    profile = carrier_profile_for_phone(phone)
    mccmnc = profile['mccmnc']
    imsi = (mccmnc + str(seed % 10**10).zfill(10))[:15]
    iccid_body = (profile['iccid'] + str((seed // 7) % 10**14).zfill(14))[:19]
    iccid = iccid_body + _luhn_check_digit(iccid_body)
    imei_body = (profile['tac'] + str((seed // 13) % 10**6).zfill(6))[:14]
    imei = imei_body + _luhn_check_digit(imei_body)
    return [phone, imsi, iccid, imei], profile


class SimAPI:
    def __init__(self, gateway):
        self.gateway, self.android = gateway, gateway.android
        self.state = gateway.identity_file.parent / 'sim-jobs'
        self.state.mkdir(mode=0o700, exist_ok=True)
        self.threads, self.lock = {}, threading.Lock()

    def file(self, identity):
        if not re.fullmatch(r'KILO[A-F0-9]{20}', identity):
            raise AndroidError('Invalid instance ID', 400)
        return self.state / (identity + '.json')

    def root(self, identity, command):
        return self.android.shell(identity, 'su 0 sh -c ' + self.android.quote('set -e\n' + command))['stdout']

    def load(self, identity, row):
        path = self.file(identity)
        if not path.exists():
            return None
        record = json.loads(path.read_text())
        if record.get('db_id') != identity or record.get('created') != row.get('created'):
            raise AndroidError('SIM update belongs to another guest generation', 409)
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

    def boot(self, identity):
        text = self.android.text(identity, 'p=$(pidof system_server); test -n "$p" && cat /proc/$p/stat')
        match = re.fullmatch(r'(\d+) \(system_server\) (.+)', text)
        if not match or len(match[2].split()) < 20:
            raise AndroidError('Android system generation is unavailable', 409)
        return match[1] + ':' + match[2].split()[19]

    def stage(self, row, phone, restart):
        identity = row['db_id']
        with self.file(identity).with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                previous = self.load(identity, row)
            except AndroidError as err:
                if err.code == 409:
                    previous = None
                else:
                    raise
            if (previous and previous.get('phone_number') == phone and previous.get('status') in
                    ('pending', 'awaiting_boot') and restart):
                return previous
            q = self.android.quote
            original = self.root(identity, 'if [ -f ' + q(CONFIG) + ' ]; then cat ' + q(CONFIG) + '; fi').splitlines()
            if original and (len(original) != 4 or not re.fullmatch(r'\d{15}', original[1]) or
                             not re.fullmatch(r'\d{19,20}', original[2]) or not re.fullmatch(r'\d{15}', original[3])):
                raise AndroidError('Existing virtual SIM identity is invalid; replacement refused', 409)
            if not original or original[1].startswith('00101'):
                seed = int(hashlib.sha256((identity + row['created']).encode()).hexdigest(), 16)
                original, profile = build_sim_identity(phone, seed)
            else:
                profile = carrier_profile_for_phone(phone)
            original[0] = phone
            content = ('\n'.join(original) + '\n').encode()
            before = self.boot(identity)
            staging = '/data/local/tmp/kiloray-sim-' + secrets.token_hex(12)
            self.android.text(identity, 'mkdir -m 700 ' + q(staging))
            try:
                self.android.push(identity, SimpleNamespace(file=io.BytesIO(content)), staging + '/radio.conf')
                self.root(identity, 'mkdir -p /data/vendor/kiloray\n' +
                    'chown 1001:1001 /data/vendor/kiloray\nchmod 700 /data/vendor/kiloray\n' +
                    'cp ' + q(staging + '/radio.conf') + ' ' + q(CONFIG + '.new') + '\n' +
                    'chown 1001:1001 ' + q(CONFIG + '.new') + '\nchmod 600 ' + q(CONFIG + '.new') +
                    '\nmv ' + q(CONFIG + '.new') + ' ' + q(CONFIG) +
                    '\nsetprop persist.sys.cloud.phonenum ' + q(phone) +
                    '\nsetprop gsm.operator.alpha ' + q(profile['alpha']) +
                    '\nsetprop gsm.operator.numeric ' + q(profile['mccmnc']) +
                    '\nsetprop gsm.operator.iso-country ' + q(profile['iso']) +
                    '\nsetprop gsm.sim.operator.alpha ' + q(profile['alpha']) +
                    '\nsetprop gsm.sim.operator.numeric ' + q(profile['mccmnc']) +
                    '\nsetprop gsm.sim.operator.iso-country ' + q(profile['iso']))
                if self.root(identity, 'sha256sum ' + q(CONFIG)).split()[:1] != [hashlib.sha256(content).hexdigest()]:
                    raise AndroidError('Persistent virtual SIM readback mismatch', 502)
                if self.android.text(identity, 'getprop persist.sys.cloud.phonenum') != phone:
                    raise AndroidError('SIM workflow property readback mismatch', 502)
            finally:
                self.android.shell(identity, 'rm -rf ' + q(staging), checked=False)
            record = {'db_id': identity, 'created': row['created'], 'phone_number': phone,
                      'before_boot': before, 'status': 'pending' if restart else 'staged',
                      'requested_at': time.time(), 'updated_at': time.time()}
            self.save(record)
            return record

    def reconcile(self, identity):
        with self.file(identity).with_suffix('.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 'busy'
            row = self.android.target(identity)
            record = self.load(identity, row)
            if not record:
                return 'not_requested'
            if record['status'] in ('ready', 'failed', 'staged'):
                return record['status']
            boot = self.boot(identity)
            if boot != record['before_boot']:
                actual = self.android.framework(identity, 'sim.get')
                number = (actual.get('number') or '').lstrip('+')
                if actual.get('sim_ready') and number == record['phone_number'].lstrip('+'):
                    record.update(status='ready', updated_at=time.time())
                    self.save(record)
                    return 'ready'
            if time.time() - record['requested_at'] > 180:
                record.update(status='failed', error_code=504, updated_at=time.time())
                self.save(record)
                return 'failed'
            if record['status'] == 'pending' and boot == record['before_boot']:
                record.update(status='awaiting_boot', updated_at=time.time())
                self.save(record)  # Do not submit a second restart after an uncertain receipt.
                result = self.gateway.call('/container_api/v1/reboot', {'db_ids': [identity]})
                if result.get('code') != 200:
                    raise AndroidError('Guest restart receipt is uncertain; observing the original guest', 504)
            return 'awaiting_boot'

    def start(self, identity):
        def worker():
            for _ in range(100):
                try:
                    if self.reconcile(identity) in ('ready', 'failed', 'staged', 'not_requested'):
                        return
                except (AndroidError, OSError, ValueError, KeyError):
                    pass
                time.sleep(2)
        with self.lock:
            if identity in self.threads and self.threads[identity].is_alive():
                return
            self.threads[identity] = threading.Thread(target=worker, daemon=True)
            self.threads[identity].start()

    def handle(self, method, path, body, host):
        if urlsplit(path).path != '/container_api/v1/update_sim_phone':
            return None
        if method != 'POST':
            return {'code': 405, 'data': {}, 'msg': 'Incorrect HTTP method'}
        completed, identities = [], []
        try:
            if set(body) - {'db_ids', 'phone_number', 'isRestart'}:
                raise AndroidError('Unsupported SIM parameters', 400)
            phone, restart = body.get('phone_number'), body.get('isRestart', False)
            if not isinstance(phone, str) or not re.fullmatch(r'\+?\d{6,15}', phone) or type(restart) is not bool:
                raise AndroidError('Invalid SIM phone number or restart flag', 400)
            identities = self.gateway.legacy.ids(body.get('db_ids'))
            rows = [self.android.target(identity) for identity in identities]
            for row in rows:
                abi = self.android.text(row['db_id'], 'getprop ro.product.cpu.abi')
                directory = {'arm64-v8a': 'radio-aidl', 'x86_64': 'radio-aidl-x86_64'}.get(abi)
                if not directory:
                    raise AndroidError('Unsupported virtual SIM architecture', 503)
                manifest_file = self.android.resources / directory / 'manifest.json'
                if not manifest_file.is_file():
                    raise AndroidError('Host has no AIDL virtual SIM manifest', 503)
                manifest = json.loads(manifest_file.read_text())
                if manifest.get('abi') != abi:
                    raise AndroidError('Virtual SIM architecture mismatch', 503)
                result = self.android.shell(row['db_id'], 'sha256sum ' + self.android.quote(BINARY), checked=False)
                if result['exit_code'] or result['stdout'].split()[:1] != [manifest['sha256']]:
                    raise AndroidError('The selected guest has no verified AIDL virtual SIM runtime', 503)
            for row in rows:
                self.stage(row, phone, restart)
                completed.append(row['db_id'])
                if restart:
                    self.start(row['db_id'])
            return {'code': 200, 'data': {'db_ids': completed, 'phone_number': phone,
                    'is_restart': restart, 'host_ip': host}, 'msg': 'SIM persisted; restart queued' if restart else 'SIM persisted for next boot'}
        except AndroidError as error:
            return {'code': 500 if completed else error.code,
                    'data': {'host_ip': host, 'success_db_ids': completed,
                             'failed_db_ids': [i for i in identities if i not in completed]}, 'msg': str(error)}
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return {'code': 503, 'data': {'host_ip': host, 'success_db_ids': completed,
                    'failed_db_ids': [i for i in identities if i not in completed]},
                    'msg': 'SIM transport or persistent state unavailable'}
