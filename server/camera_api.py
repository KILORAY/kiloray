"""Opt-in Android virtual_camera test pattern. No media files, application or device settings."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time

from android_errors import AndroidError

_HELP = '/system/bin/timeout 8 /system/bin/cmd -w virtual_camera help'
_ENABLE = ('/system/bin/timeout 8 /system/bin/cmd -w virtual_camera enable_test_camera '
           '--camera_id=97 --lens_facing=front --input_fps=15')
_DISABLE = '/system/bin/timeout 8 /system/bin/cmd -w virtual_camera disable_test_camera'

# Filter dumpsys on the guest. Never collect client details, active applications
# or arbitrary logs. "Number of camera devices" and the live HAL/dynamic headers
# refer to current devices. ADD events alone can describe a removed camera.
_SESSION = r"""
PATH=/system/bin
session() {
  pid=$(pidof virtual_camera) || return 1
  case "$pid" in ''|*[!0-9]*) return 1 ;; esac
  ticks=$(cut -d ' ' -f22 "/proc/$pid/stat") || return 1
  printf '%s:%s' "$pid" "$ticks"
}
"""
_DUMP = 'dumpsys -t 5 media.camera'
_ADD = r'^[[:space:]]*[0-9:. /-]+ : ADD device 97, reason: \(Device added\)$'
_INVENTORY = _DUMP + " | grep -E '^(Number of camera devices: |== Camera (HAL device |device ))|" + _ADD + "'"
_PROBE = _SESSION + """
printf 'Session=%s\\n' "$(session)"
""" + _INVENTORY
_START = _SESSION + """
since=$(date '+%m-%d %H:%M:%S.000')
result=$(""" + _ENABLE + """ 2>&1)
rc=$?
printf '%s\\n' "$result"
printf 'RegisteredBy=%s\\n' "$(session)"
case "$result" in
  *"Failed to create test camera"*)
    pid=$(pidof virtual_camera)
    if [ -n "$pid" ] && [ -n "$since" ] &&
       timeout 2 logcat -d -v raw -T "$since" --pid="$pid" VirtualCameraService:E '*:S' 2>/dev/null |
       grep -Fq 'GL_EXT_YUV_target not supported'; then
      echo 'Missing=GL_EXT_YUV_target'
    fi ;;
esac
exit "$rc"
"""
_UNAVAILABLE = '当前镜像不支持 Android 原生测试相机'
_GRAPHICS = '云机图形驱动缺少 GL_EXT_YUV_target，无法启用测试相机'
_OCCUPIED = '测试相机已被其他来源占用或无法核实归属'
_CHANGED = '云机或相机服务已更换，请刷新状态'


def _stop(session, event):
    # disable_test_camera has no camera-id parameter. Recheck ownership on
    # the guest immediately before invoking it. Only numeric fields enter sh.
    digest = hashlib.sha256((event + '\n').encode()).hexdigest()
    return (_SESSION + f"""
[ "$(session)" = "{session}" ] || exit 79
inventory=$({_INVENTORY}) || exit 79
virtual=$(printf '%s\\n' "$inventory" | grep -E '^== Camera HAL device [^ ]+/virtual/[^ ]+ .* static information: ==$' | cut -d ' ' -f5)
[ "$virtual" = "device@1.1/virtual/97" ] || exit 79
current=$(printf '%s\\n' "$inventory" | grep -E '{_ADD}' | head -n 2 | sha256sum)
[ "${{current%% *}}" = "{digest}" ] || exit 79
[ "$(session)" = "{session}" ] || exit 79
""" + _DISABLE)


def _snapshot(output):
    count = re.search(r'^Number of camera devices: (\d+)\s*$', output, re.M)
    if not count:
        raise AndroidError('无法读取 Android 相机清单', 502)
    session = re.search(r'^Session=(\d+:\d+)$', output, re.M)
    # Android dates events to whole seconds. Include the preceding event to
    # distinguish two rapid registrations with the same ID and timestamp.
    registrations = re.findall(r'^[ \t]*[0-9:. /-]+ : ADD device 97, reason: \(Device added\)$', output, re.M)
    names = re.findall(r'^== Camera HAL device (\S+) \(v[\d.]+\) static information: ==$', output, re.M)
    devices = re.findall(r'^== Camera device (\S+) dynamic info: ==$', output, re.M)
    live = int(count[1]) > 0
    virtual = [name for name in names if '/virtual/' in name]
    active = live and '97' in devices and 'device@1.1/virtual/97' in virtual
    busy = bool(virtual) or any(name.endswith('/97') for name in names) or '97' in devices
    # A partial inventory cannot prove absence, e.g. during camera service startup.
    if (live and (not names or not devices)) or (not live and (names or devices)):
        raise AndroidError('相机清单尚未就绪', 502)
    return dict(active=active, busy=busy, unique=len(virtual) == 1,
                session=session[1] if session else '', event='\n'.join(registrations[:2]))


def _save(path, record):
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as target:
        try:
            json.dump(record, target)
            target.flush()
            os.fsync(target.fileno())
            os.replace(target.name, path)
        finally:
            if os.path.exists(target.name):
                os.unlink(target.name)


def _result(enabled, reason=''):
    return {'supported': not reason, 'enabled': enabled, 'reason': reason}


def _run(android, identity, enabled):
    def generation():
        row = android.target(identity)
        if not row.get('created') or row.get('db_id') != identity:
            raise AndroidError(_CHANGED, 409)
        return {k: row.get(k) for k in ('db_id', 'created', 'adb_port', 'image')}

    original = generation()

    def shell(command, timeout=12):
        if generation() != original:
            raise AndroidError(_CHANGED, 409)
        result = android.shell(identity, command, checked=False, timeout=timeout)
        if generation() != original:
            raise AndroidError(_CHANGED, 409)
        text = (result['stdout'] + '\n' + result.get('stderr', '')).replace('\r', '')
        if result.get('truncated') or len(text) > 64 * 1024:
            raise AndroidError('测试相机响应异常', 502)
        if result['exit_code'] in (124, 137):
            raise AndroidError('测试相机响应超时，请刷新状态', 504)
        return result['exit_code'], text

    def snapshot():
        rc, output = shell(_PROBE)
        if rc:
            raise AndroidError('无法读取 Android 相机清单', 502)
        return _snapshot(output)

    rc, help_text = shell('test -x /system/bin/virtual_camera && ' + _HELP)
    if rc or not all(k in help_text for k in ('enable_test_camera', 'disable_test_camera', '--camera_id')):
        if enabled is not None:
            raise AndroidError(_UNAVAILABLE, 501)
        return _result(False, _UNAVAILABLE)

    path = android.state / 'test-camera' / (identity + '.json')
    record = {}
    if path.is_file():
        try:
            stored = json.loads(path.read_text())
            if isinstance(stored, dict):
                record = stored
        except ValueError:
            pass  # Never infer ownership from a corrupt or incomplete record.
    current = snapshot()
    session = current['session']
    owner = dict(original, session=session, event=current['event'])
    active = current['active']
    if current['busy'] and not (active and current['unique'] and session and current['event'] and record == owner):
        if enabled is not None:
            raise AndroidError(_OCCUPIED, 409)
        return _result(active, _OCCUPIED)
    if not active and record == dict(original, session=session, graphics=False) and enabled is None:
        return _result(False, _GRAPHICS)
    if enabled is None or active == enabled:
        return _result(active)

    if enabled:
        # A stale record cannot confer ownership of a new registration.
        path.parent.mkdir(mode=0o700, exist_ok=True)
        path.unlink(missing_ok=True)
        rc, text = shell(_START, 15)
        registered = not rc and re.search(r'^Successfully registered test camera device@1\.1/virtual/97$', text, re.M)
        if not registered:
            fresh = snapshot()
            if fresh['busy'] or 'already enabled' in text:
                raise AndroidError(_OCCUPIED, 409)
            if 'Missing=GL_EXT_YUV_target' in text:
                _save(path, dict(original, session=fresh['session'], graphics=False))
                raise AndroidError(_GRAPHICS, 501)
            if 'Failed to create test camera' in text:
                raise AndroidError('Android 未能创建测试相机，请检查图形驱动和虚拟相机支持', 501)
            raise AndroidError('未收到 Android 测试相机注册回执', 502)
        source = re.search(r'^RegisteredBy=(\d+:\d+)$', text, re.M)
        if not source:
            raise AndroidError('无法核实测试相机服务进程', 502)
        session = source[1]
    else:
        rc, text = shell(_stop(session, current['event']), 16)
        if rc or 'not registered' in text:
            raise AndroidError(_CHANGED, 409)

    for attempt in range(4):
        if attempt:
            time.sleep(.25)
        fresh = snapshot()
        if fresh['session'] and fresh['session'] != session:
            raise AndroidError(_CHANGED, 409)
        if (enabled and fresh['active'] and fresh['unique'] and fresh['session']
                and fresh['event'] and fresh['event'] != current['event']):
            _save(path, dict(original, session=fresh['session'], event=fresh['event']))
            return _result(True)
        if not enabled and not fresh['busy']:
            path.unlink(missing_ok=True)
            return _result(False)
    raise AndroidError('无法核实相机 97 的实际状态，请刷新后重试', 502)


def camera_request(android, identity, method, body):
    if method not in ('GET', 'POST'):
        raise AndroidError('测试相机仅支持 GET 和 POST', 405)
    if (method == 'GET' and body) or (method == 'POST' and
            (not isinstance(body, dict) or set(body) != {'enabled'} or type(body['enabled']) is not bool)):
        raise AndroidError('测试相机仅接受 enabled 开关', 400)
    with android.lock:
        lock = android.locks.setdefault(identity, threading.RLock())
    try:
        with lock:
            return _run(android, identity, None if method == 'GET' else body['enabled'])
    except AndroidError as error:
        if error.code == 201:
            raise AndroidError('云机未运行', 409) from None
        raise
    except subprocess.TimeoutExpired:
        raise AndroidError('连接云机超时', 504) from None
    except (OSError, subprocess.SubprocessError):
        raise AndroidError('无法连接云机或保存测试相机状态', 503) from None
