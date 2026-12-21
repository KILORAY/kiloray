"""Opt-in HTTPS diagnostics. Only the selected Android instance contacts the provider."""
import ipaddress
import json
import math
import re
import subprocess

from android_errors import AndroidError


_PROVIDER = 'ipwho.is'
_MAX_BYTES = 16 * 1024
_MISSING = '云机缺少已验证的网络检测组件'
_INVALID = '检测站点返回的数据无效'

# Match the kernel, not the extra Android app ABIs exposed by a translator.
# The final field is the little-endian ELF e_machine value.
NETWORK_TARGETS = (
    ('net', 'arm64-v8a', ('aarch64', 'arm64'), 183),
    ('net-x86_64', 'x86_64', ('x86_64', 'amd64'), 62),
)
# Already-running Android ARM64 guests may still have the previous pinned
# binary. An on-demand diagnostic must not overwrite that binary or its CA.
_LEGACY_CA = 'a3aa1fa1ea9b934de842d60f357bfdc76d805d7cf48a2667afe65cb105117627'
_LEGACY_ARM_PAIR = '8d25305c98dbef8bda9759cb6c29c84c2e98b885c5641b73a6157f8878ef3df3:' + _LEGACY_CA


def network_target(arch):
    for folder, abi, aliases, machine in NETWORK_TARGETS:
        if arch in aliases:
            return folder, abi, machine
    raise AndroidError('Cannot identify Android kernel architecture', 503)


def _trusted_pairs(resources):
    # The bootstrap and the native image both ship the same pinned curl and CA.
    # Never install or repair guest files as part of a read-only diagnostic.
    pairs = []
    for folder, abi, aliases, _ in NETWORK_TARGETS:
        try:
            manifest = json.loads((resources / folder / 'manifest.json').read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(manifest, dict) or manifest.get('abi') != abi:
            continue
        pair = '%s:%s' % (manifest.get('sha256'), manifest.get('ca_bundle_sha256'))
        if re.fullmatch(r'[0-9a-f]{64}:[0-9a-f]{64}', pair):
            pairs.extend(arch + ':' + pair for arch in aliases)
            if abi == 'arm64-v8a' and pair != _LEGACY_ARM_PAIR and manifest['ca_bundle_sha256'] == _LEGACY_CA:
                pairs.extend(arch + ':' + _LEGACY_ARM_PAIR for arch in aliases)
    if not pairs:
        raise AndroidError(_MISSING, 501)
    return '|'.join(pairs)


def _command(resources, location):
    # For latency alone request only the success flag. curl's own clock excludes
    # ADB setup, Android startup and the time to verify the runtime's hashes.
    fields = 'success,ip,country,country_code,region,city,latitude,longitude' if location else 'success'
    return rf"""
binary=/data/local/tmp/kiloray-net/curl
ca=/data/local/tmp/kiloray-net/cacert.pem
if [ ! -x "$binary" ] || [ ! -r "$ca" ]; then
    binary=/system/bin/kiloray-curl
    ca=/system/etc/kiloray/cacert.pem
fi
[ -x "$binary" ] && [ -r "$ca" ] || exit 126
digest=$(/system/bin/sha256sum "$binary") || exit 125
bundle=$(/system/bin/sha256sum "$ca") || exit 125
arch=$(/system/bin/uname -m) || exit 125
case "$arch:${{digest%% *}}:${{bundle%% *}}" in
    {_trusted_pairs(resources)}) ;;
    *) exit 125 ;;
esac
unset SSLKEYLOGFILE
exec "$binary" -q --silent --proto '=https' --tlsv1.2 --cacert "$ca" --max-redirs 0 \
    --connect-timeout 4 --max-time 9 --max-filesize {_MAX_BYTES} \
    --write-out '\n%{{http_code}} %{{ssl_verify_result}} %{{time_total}}\n' \
    'https://{_PROVIDER}/?fields={fields}'
"""


def _location(payload):
    ip = payload.get('ip')
    if not isinstance(ip, str) or '%' in ip:
        raise ValueError
    address = ipaddress.ip_address(ip)
    if not address.is_global or address.is_multicast:
        raise ValueError
    data = {'ip': str(address)}
    for key in ('country', 'country_code', 'region', 'city'):
        value = payload.get(key)
        if value is None:
            value = ''
        if not isinstance(value, str) or len(value) > 128 or not value.isprintable():
            raise ValueError
        data[key] = value.strip()
    if data['country_code'] and not re.fullmatch('[A-Z]{2}', data['country_code']):
        raise ValueError
    for key, alias, limit in (('latitude', 'lat', 90), ('longitude', 'lon', 180)):
        value = payload.get(key)
        if value is not None and (type(value) not in (int, float) or not -limit <= value <= limit):
            raise ValueError
        data[key] = data[alias] = value
    return data


def _receipt(result, location):
    code = result['exit_code']
    if code in (126, 127):
        raise AndroidError(_MISSING, 501)
    if code == 125:
        raise AndroidError('云机网络检测组件校验失败', 502)
    if code == 28:
        raise AndroidError('云机连接检测站点超时', 504)
    if code in (35, 51, 60, 77):
        raise AndroidError('云机无法建立可信的 HTTPS 连接', 502)
    if code == 6:
        raise AndroidError('云机无法解析检测站点域名', 502)
    if code or result.get('truncated'):
        raise AndroidError('云机未能完成 HTTPS 检测', 502)

    try:
        body, _, trailer = result['stdout'].rstrip('\r\n').rpartition('\n')
        status, verify, elapsed = trailer.split()
        if verify != '0' or len(body.encode()) > _MAX_BYTES:
            raise ValueError
        if status == '429':
            raise AndroidError('检测站点请求过于频繁，请稍后再试', 429)
        if status != '200':
            raise AndroidError('检测站点暂时不可用', 502)
        seconds = float(elapsed)
        if not math.isfinite(seconds) or not 0 <= seconds <= 10:
            raise ValueError
        payload = json.loads(body)
        if not isinstance(payload, dict) or payload.get('success') is not True:
            raise ValueError
        data = {'provider': _PROVIDER, 'latency_ms': round(seconds * 1000, 1)}
        if location:
            data.update(_location(payload))
        return data
    except (ValueError, RecursionError):
        # Never forward the provider body, request headers or curl stderr.
        raise AndroidError(_INVALID, 502) from None


def diagnose_network(android, identity, *, location):
    command = _command(android.resources, location)
    try:
        # AndroidAPI.shell checks the owner, running state, ADB port and
        # generation across the entire operation. Never retry from the host.
        result = android.shell(identity, command, checked=False, timeout=14)
    except subprocess.TimeoutExpired:
        raise AndroidError('连接云机超时', 504) from None
    except (OSError, subprocess.SubprocessError):
        raise AndroidError('无法连接云机', 503) from None
    except AndroidError as error:
        if error.code in (201, 409):
            raise AndroidError('云机未运行或实例已变更', 409) from None
        if error.code == 504:
            raise AndroidError('连接云机超时', 504) from None
        raise AndroidError('无法连接云机', error.code if error.code in (400, 404, 502) else 503) from None
    return _receipt(result, location)
