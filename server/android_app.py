"""Activity, package and permission operations on the owned guest.

Everything goes through real am/pm/appops commands or the framework bridge;
readbacks confirm mutations instead of echoing requested values.
"""
import base64
import re
import uuid
from types import SimpleNamespace
from android_errors import AndroidError
from android_packages import install_flags, install_receipt

SPECIAL_APPOPS = {'SYSTEM_ALERT_WINDOW': 'allow', 'MANAGE_EXTERNAL_STORAGE': 'allow', 'PROJECT_MEDIA': 'allow'}


# Keep resolution and launch in the same generation-checked ADB session.
# Query the ordered entries directly: resolve-activity may return the system
# chooser when a package has more than one launcher icon.
_LAUNCH_PACKAGE = r"""
PATH=/system/bin
target=
for kind in LAUNCHER LEANBACK_LAUNCHER; do
    category="android.intent.category.$kind"
    entries=$(cmd package query-activities --components --user current \
        -a android.intent.action.MAIN -c "$category" -p "$pkg") || exit 1
    [ "$entries" != 'No activities found' ] || continue
    target=$(printf '%s\n' "$entries" | awk -F/ -v pkg="$pkg" '
        NF == 2 && $1 == pkg && $2 ~ /^\.?[A-Za-z_$][A-Za-z0-9_$]*(\.[A-Za-z_$][A-Za-z0-9_$]*)*$/ { print; exit }')
    [ -n "$target" ] || exit 1
    break
done
[ -n "$target" ] || exit 44
since=$(date +%s.%N 2>/dev/null)
cmd activity start-activity -W --user current -a android.intent.action.MAIN \
    -c "$category" -f 0x10200000 -n "$target"
rc=$?
# Only positive evidence of a fresh failure counts. Redirects, a custom
# process name or a restricted event buffer are not failures. Never return
# log records, which may contain exception strings or unrelated user data.
if [ -n "$since" ]; then
    timeout 1 logcat -b events -d -T "$since" -v brief am_crash:I am_anr:I '*:S' 2>/dev/null |
        awk -F, -v pkg="$pkg" '
            $3 != pkg { next }
            /^I\/am_crash *\(/ && $0 !~ /,1\]$/ { print "@crash"; exit }
            /^I\/am_anr *\(/ { print "@anr"; exit }'
fi
exit "$rc"
"""


class AppOps:
    OPS = {
        'activity/start_activity', 'activity/launch_app', 'activity/browse', 'activity/force_stop',
        'activity/stop_all_apps', 'activity/processes', 'activity/recent_tasks', 'activity/clear_tasks',
        'activity/move_to_front',
        'package/icon', 'package/export', 'package/clear_data', 'package/install', 'package/install_uri_sync',
        'package/enabled',
        'permission/get', 'permission/set', 'permission/list_permissions', 'permission/runtime_permissions',
    }

    def launch_package(self, identity, package):
        command = 'pkg=' + self.quote(self.package(package)) + '\n' + _LAUNCH_PACKAGE
        result = self.shell(identity, command, checked=False, timeout=25)
        lines = result['stdout'].splitlines()
        if result['exit_code'] == 44:
            raise AndroidError('Package has no launchable activity', 404)
        if '@crash' in lines:
            raise AndroidError('Application crashed during startup', 502)
        if '@anr' in lines:
            raise AndroidError('Application stopped responding during startup', 504)
        statuses = [line[7:].strip().lower() for line in lines if line.startswith('Status:')]
        if 'timeout' in statuses:
            raise AndroidError('Application startup timed out', 504)
        # Android also reports Status: ok when it keeps the previous app.
        # Other warnings (task brought to front or intent delivered) are normal.
        diagnostic = result['stdout'] + '\n' + result['stderr']
        if (result['exit_code'] or result.get('truncated') or statuses != ['ok']
                or re.search(r'^[ \t]*(?:Error\b|[\w.]*Exception\b|Security exception\b|Permission Denial\b|'
                             r'Warning: Activity not started because\b)', diagnostic, re.M | re.I)):
            raise AndroidError('Application startup was not confirmed by Android', 502)
        return True

    def _extras_flags(self, extras):
        flags = []
        if extras is None:
            return flags
        if not isinstance(extras, dict) or len(extras) > 64:
            raise AndroidError('Invalid intent extras', 400)
        for key, value in extras.items():
            if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', key):
                raise AndroidError('Invalid intent extra key', 400)
            if isinstance(value, bool):
                flags += ['--ez', key, 'true' if value else 'false']
            elif type(value) is int:
                flags += ['--ei', key, str(value)]
            elif isinstance(value, float):
                flags += ['--ef', key, str(value)]
            elif isinstance(value, str):
                if len(value) > 4096 or any(ord(c) < 32 for c in value):
                    raise AndroidError('Invalid intent extra value', 400)
                flags += ['--es', key, value]
            else:
                raise AndroidError('Intent extras support string/bool/int/float values only', 400)
        return flags

    def _start_intent(self, identity, package=None, component=None, action=None, data=None, extras=None):
        q = self.quote
        command = ['am', 'start', '-W']
        if component:
            command += ['-n', q(component)]
        elif package:
            command += ['-p', q(package)]
        if action:
            if not isinstance(action, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,256}', action):
                raise AndroidError('Invalid intent action', 400)
            command += ['-a', q(action)]
        if data:
            if not isinstance(data, str) or len(data) > 4096 or any(ord(c) < 32 for c in data):
                raise AndroidError('Invalid intent data', 400)
            command += ['-d', q(data)]
        command += [q(flag) if not flag.startswith('--') else flag for flag in self._extras_flags(extras)]
        output = self.text(identity, ' '.join(command))
        if 'Error:' in output or 'Exception' in output:
            raise AndroidError('Activity start was rejected by Android', 502)
        return output

    def activity_start_activity(self, identity, body, query, fields=None):
        package = body.get('package_name')
        class_name = body.get('class_name')
        action, data = body.get('action'), body.get('data')
        if package is not None:
            package = self.package(package)
        component = None
        if class_name is not None:
            if not isinstance(class_name, str) or not re.fullmatch(r'[A-Za-z0-9_.$]{1,256}', class_name):
                raise AndroidError('Invalid activity class name', 400)
            if not package:
                raise AndroidError('package_name is required with class_name', 400)
            component = package + '/' + (class_name if class_name.startswith('.') else '.' + class_name if '.' not in class_name else class_name)
        if not component and not action:
            raise AndroidError('class_name or action is required', 400)
        self._start_intent(identity, package=package, component=component, action=action, data=data, extras=body.get('extras'))
        return True

    def _requested_permissions(self, identity, package):
        text = self.text(identity, 'dumpsys package ' + self.quote(package))
        if 'Unable to find package' in text:
            raise AndroidError('Package is not installed', 404)
        requested = re.search(r'requested permissions:\n(.*?)(?:\n\s*\n|\n\s*[a-z])', text, re.S)
        names = re.findall(r'^\s+(android\.permission\.[A-Z0-9_]+|com\.[A-Za-z0-9_.]+permission[A-Za-z0-9_.]*)\s*$',
                           requested.group(1), re.M) if requested else []
        runtime = {}
        for name, granted in re.findall(r'^\s+([A-Za-z0-9_.]+): granted=(true|false)', text, re.M):
            runtime[name] = granted == 'true'
        return text, names, runtime

    def activity_launch_app(self, identity, body, query, fields=None):
        package = self.package(body.get('package_name'))
        if body.get('grant_all_permissions'):
            _, names, _ = self._requested_permissions(identity, package)
            for name in names:
                self.shell(identity, 'pm grant ' + self.quote(package) + ' ' + self.quote(name), checked=False)
        return self.v2(identity, 'activity/start', {'package_name': package}, {})

    def activity_browse(self, identity, body, query, fields=None):
        url = body.get('url')
        if not isinstance(url, str) or not re.fullmatch(r'https?://[^\s]{1,4000}', url):
            raise AndroidError('A http(s) url is required', 400)
        installed = {row['package_name'] for row in self.v2(identity, 'package/list', {}, {})}
        browser = 'mark.via' if 'mark.via' in installed else 'com.android.chrome' if 'com.android.chrome' in installed else None
        self._start_intent(identity, package=browser, action='android.intent.action.VIEW', data=url)
        return True

    def activity_force_stop(self, identity, body, query, fields=None):
        package = self.package(body.get('package_name'))
        self.text(identity, 'am force-stop ' + self.quote(package))
        return True

    def activity_stop_all_apps(self, identity, body, query, fields=None):
        exclude = body.get('exclude_packages', [])
        if not isinstance(exclude, list) or any(not isinstance(p, str) for p in exclude):
            raise AndroidError('Invalid exclude_packages', 400)
        excluded = {self.package(p) for p in exclude}
        names = self.text(identity, 'pm list packages -3').splitlines()
        stopped = []
        for line in names:
            if not line.startswith('package:'):
                continue
            package = line[8:]
            if package in excluded:
                continue
            self.text(identity, 'am force-stop ' + self.quote(package))
            stopped.append(package)
        if body.get('back_home', True):
            self.text(identity, 'input keyevent 3')
        return stopped

    def activity_processes(self, identity, body, query, fields=None):
        return self.framework(identity, 'process.list')

    def activity_recent_tasks(self, identity, body, query, fields=None):
        max_num = body.get('max_num', query.get('max_num', ['20'])[0])
        try:
            max_num = int(max_num)
        except (TypeError, ValueError):
            raise AndroidError('Invalid max_num', 400)
        return self.framework(identity, 'task.list', {'max_num': max_num})

    def activity_clear_tasks(self, identity, body, query, fields=None):
        tasks = self.framework(identity, 'task.list', {'max_num': 200})
        removed = []
        for task in tasks:
            if self.framework(identity, 'task.remove', {'task_id': task['task_id']}):
                removed.append(task)
        return removed

    def activity_move_to_front(self, identity, body, query, fields=None):
        task_id = body.get('task_id')
        if type(task_id) is not int or task_id < 0:
            raise AndroidError('Invalid task_id', 400)
        self.framework(identity, 'task.move_to_front', {'task_id': task_id})
        return True

    def package_icon(self, identity, body, query, fields=None):
        package = self.package(body.get('package_name', query.get('package_name', [None])[0]))
        data = self.framework(identity, 'package.icon', {'package_name': package})
        return base64.b64decode(data['image_base64']), 'image/png'

    def package_export(self, identity, body, query, fields=None):
        package = self.package(body.get('package_name', query.get('package_name', [None])[0]))
        paths = self.text(identity, 'pm path ' + self.quote(package)).splitlines()
        base = [line[8:] for line in paths if line.startswith('package:') and line.endswith('base.apk')]
        if not base:
            raise AndroidError('Package APK path was not reported', 404)
        return self.execute(identity, ['exec-out', 'cat', base[0]], timeout=180, binary=True), 'application/vnd.android.package-archive'

    def package_clear_data(self, identity, body, query, fields=None):
        return self.v2(identity, 'package/clear', body, query)

    def package_install(self, identity, body, query, fields=None):
        # The official contract is asynchronous; this implementation performs
        # the real install and only reports success after pm confirms it.
        if fields is None or 'file' not in fields:
            raise AndroidError('Multipart APK file is required', 400)
        return self.install(identity, fields['file'])

    def _download_to_guest(self, identity, url, destination, timeout=300):
        if not isinstance(url, str) or not re.fullmatch(r'https?://[^\s]{1,4000}', url):
            raise AndroidError('A http(s) url is required', 400)
        self.ensure_network_tools(identity)
        q = self.quote
        self.shell(identity, 'curl -fL --max-time %d --max-filesize 536870912 -o %s %s' %
                   (timeout, q(destination), q(url)), timeout=timeout + 30)

    def package_install_uri_sync(self, identity, body, query, fields=None):
        url = body.get('uri')
        staging = '/data/local/tmp/kiloray-uri-install-' + uuid.uuid4().hex + '.apk'
        q = self.quote
        try:
            self._download_to_guest(identity, url, staging)
            size = self.text(identity, 'stat -c %s ' + q(staging))
            if not size.isdecimal():
                raise AndroidError('Downloaded APK size unavailable', 502)
            flags = install_flags(self, identity, int(size))
            output = install_receipt(self, identity, 'pm install -r -g' + flags + ' ' + q(staging))
            return {'android.content.pm.extra.STATUS': 0, 'android.content.pm.extra.LEGACY_STATUS': 1,
                    'android.content.pm.extra.STATUS_MESSAGE': output.strip(), 'installed': True}
        finally:
            self.shell(identity, 'rm -f ' + q(staging), checked=False)

    def package_enabled(self, identity, body, query, fields=None):
        package = self.package(body.get('package_name'))
        enabled = body.get('enabled')
        if type(enabled) is not bool:
            raise AndroidError('enabled boolean is required', 400)
        q = self.quote
        self.text(identity, ('pm enable ' if enabled else 'pm disable-user --user 0 ') + q(package))
        disabled = {line[8:] for line in self.text(identity, 'pm list packages -d').splitlines() if line.startswith('package:')}
        if (package in disabled) == enabled:
            raise AndroidError('Package enabled-state readback mismatch', 502)
        return True

    def permission_get(self, identity, body, query, fields=None):
        package = self.package(body.get('package_name', query.get('package_name', [None])[0]))
        _, names, runtime = self._requested_permissions(identity, package)
        permissions = [{'permission': name, 'granted': runtime.get(name, True)} for name in names]
        return {'package_name': package, 'count': len(permissions), 'permissions': permissions}

    def permission_set(self, identity, body, query, fields=None):
        package = self.package(body.get('package_name'))
        grant = body.get('grant')
        if type(grant) is not bool:
            raise AndroidError('grant boolean is required', 400)
        q = self.quote
        _, names, _ = self._requested_permissions(identity, package)
        if body.get('special_permission'):
            for op, mode in SPECIAL_APPOPS.items():
                self.text(identity, 'appops set ' + q(package) + ' ' + op + ' ' + ('allow' if grant else 'deny'))
            for op in SPECIAL_APPOPS:
                actual = self.text(identity, 'appops get ' + q(package) + ' ' + op)
                if ('allow' if grant else 'deny') not in actual:
                    raise AndroidError('Special permission readback mismatch', 502)
        wanted = body.get('permissions')
        if body.get('grant_all'):
            wanted = names
        if wanted is not None:
            if not isinstance(wanted, list) or len(wanted) > 256 or any(not isinstance(p, str) or not re.fullmatch(r'[A-Za-z0-9_.]{1,256}', p) for p in wanted):
                raise AndroidError('Invalid permissions list', 400)
            for name in wanted:
                result = self.shell(identity, ('pm grant ' if grant else 'pm revoke ') + q(package) + ' ' + q(name), checked=False)
                if result['exit_code']:
                    raise AndroidError('Permission change was rejected for ' + name, 502)
        _, _, runtime = self._requested_permissions(identity, package)
        success = sum(1 for name in (wanted or []) if runtime.get(name) == grant)
        if wanted and success != len(wanted):
            raise AndroidError('Permission readback mismatch', 502)
        return {'package_name': package, 'grant': grant, 'success_count': success}

    def permission_list_permissions(self, identity, body, query, fields=None):
        lines = self.text(identity, 'pm list permissions').splitlines()
        names = [line[11:] for line in lines if line.startswith('permission:')]
        return {'count': len(names), 'permissions': [{'permission': name} for name in names]}

    def permission_runtime_permissions(self, identity, body, query, fields=None):
        package = self.package(body.get('package_name', query.get('package_name', [None])[0]))
        dangerous = set()
        for line in self.text(identity, 'pm list permissions -d').splitlines():
            if line.startswith('permission:'):
                dangerous.add(line[11:])
        data = self.permission_get(identity, {'package_name': package}, {})
        permissions = [row for row in data['permissions'] if row['permission'] in dangerous]
        return {'package_name': package, 'count': len(permissions), 'permissions': permissions}
