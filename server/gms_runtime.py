"""Read the Android owner user's GMS inventory without launching any apps."""
import re
import subprocess

from android_errors import AndroidError


PACKAGES = ('com.google.android.gms', 'com.google.android.gsf', 'com.android.vending')
_STORE = 'com.android.vending'
_CHANGED = '云机或应用状态已变化，请重新检查'
_INVALID = '未能完整读取 GMS 组件状态'

# A single ADB shell keeps all checks under AndroidAPI's generation guard.
# Keep unrelated packages and the rest of the dumpsys output on the device.
# The framework package is a positive control for the package manager queries.
_INVENTORY = r"""
set -e
set -o pipefail
PATH=/system/bin
owner() {
    echo "@$1"
    am get-current-user
    getprop sys.boot_completed 0
}
inventory() {
    pm list packages --show-versioncode --user 0 "$@" | sed -n -E '
        /^package:(android|com\.google\.android\.(gsf|gms)|com\.android\.vending) /p
        /^package:[^ ]+ versionCode:[0-9]+$/!p'
}
owner begin
installed=$(inventory)
echo @all
printf '%s\n' "$installed"
echo @enabled
inventory -e
echo @disabled
inventory -d
echo @system
inventory -s
echo @third
inventory -3
for pkg in com.google.android.gms com.google.android.gsf com.android.vending; do
    if printf '%s\n' "$installed" | grep -Fq "package:$pkg versionCode:"; then
        echo "@$pkg"
        dumpsys package "$pkg" | sed -n '/^Packages:$/,/^[^ ]/{
            /^  Package \[/p
            /^    versionCode=/p
            /^    versionName=/p
        }'
    fi
done
echo @launcher
cmd package resolve-activity --components --user 0 -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p com.android.vending
"""
_FINISH = r"""
echo @final
inventory
owner end
echo @done
"""

# Explicit status queries and GMS-required initialization read these counters.
# The crash buffer is circular. A zero only means no matching retained entries.
# Reduce log records on Android so only four counters ever cross the ADB link.
# Match private :process names and the pinned APKs' declared global processes,
# not every package with the same prefix. Associate Java exceptions by PID.
_CRASHES = r"""
echo @crashes
if summary=$(timeout 2 logcat -d -b crash -v brief AndroidRuntime:E DEBUG:F '*:S' 2>&1 | awk '
    function component(proc) {
        sub(/:.*/, "", proc)
        if (proc ~ /^com\.google\.android\.gms(\.(persistent|ui|unstable|feedback|learning|remapping1|room))?$/) return 1
        if (proc ~ /^com\.google\.(android\.gsf|process\.(gapps|gservices))$/) return 2
        if (proc == "com.android.vending") return 3
        return 0
    }
    /^-+ (beginning of|switch to) crash$/ { next }
    {
        if (!match($0, /^[EF]\/(AndroidRuntime|DEBUG) *\( *[0-9]+\): /)) exit 1
        prefix = substr($0, 1, RLENGTH)
        $0 = substr($0, RLENGTH + 1)
        if (prefix ~ /^F\/DEBUG/) {
            # Native tombstones include both Cmdline and pid lines. Count once.
            if (/^pid: [0-9]+, tid: [0-9]+, name: .* >>> [^ ]+ <<<$/) count[component($(NF-1))]++
            next
        }
        pid = prefix
        gsub(/[^0-9]/, "", pid)
        if (/^FATAL EXCEPTION:/) owner[pid] = 0
        if (/^Process: [^ ,]+, PID: [0-9]+$/ && $4 == pid) {
            sub(/,$/, "", $2)
            owner[pid] = component($2)
            count[owner[pid]]++
        }
        if (owner[pid] == 1 && /^(Caused by: )?java\.lang\.IllegalArgumentException: Unexpected safety source: AdvancedProtection$/) {
            advanced++
            owner[pid] = 0
        }
    }
    END { printf "%d %d %d %d\n", count[1], count[2], count[3], advanced }
' 2>/dev/null); then
    printf '%s\n' "$summary"
else
    echo unavailable
fi
"""
_COMMAND = _INVENTORY + _FINISH
_STATUS_COMMAND = _INVENTORY + _CRASHES + _FINISH


def _crash_summary(rows):
    if len(rows) == 1 and re.fullmatch(r'[0-9]{1,8}(?: [0-9]{1,8}){3}', rows[0]):
        gms, gsf, store, advanced = map(int, rows[0].split())
        if advanced <= gms:
            return dict(readable=True, total=gms + gsf + store, packages=dict(zip(PACKAGES, (gms, gsf, store))),
                        advanced_protection=advanced)
    return dict(readable=False, total=None, packages=None, advanced_protection=None)


def _inventory(rows):
    result = {}
    for row in rows:
        match = re.fullmatch(r'package:([^ ]+) versionCode:([0-9]+)', row)
        if (not match or match[1] not in (*PACKAGES, 'android') or match[1] in result):
            raise ValueError
        result[match[1]] = match[2]
    return result


def _version(rows, package, code):
    # Only the active Packages section is emitted, excluding the factory copy
    # of a system application updated in /data.
    header, version_code, version_name = rows
    if not header.startswith('  Package [' + package + '] '):
        raise ValueError
    match = re.fullmatch(r'    versionCode=([0-9]+)(?: .*)?', version_code)
    if not match or not version_name.startswith('    versionName='):
        raise ValueError
    if match[1] != code:
        raise AndroidError(_CHANGED, 409)
    name = version_name.split('=', 1)[1].strip()
    if len(name) > 256 or not name.isprintable() or '\ufffd' in name:
        raise ValueError
    return code if name in ('', 'null') else name


def _parse(text, include_crashes=False):
    sections = {}
    for line in text.splitlines():
        if line.startswith('@'):
            section = line[1:]
            if section in sections:
                raise ValueError
            sections[section] = []
        elif sections:
            sections[section].append(line)
        else:
            raise ValueError
    user, boot = sections['begin']
    if user != '0':
        raise AndroidError('GMS 检查要求 Android 当前用户为 0', 409)
    if boot not in ('0', '1'):
        raise ValueError
    if sections['begin'] != sections['end']:
        raise AndroidError(_CHANGED, 409)

    installed = _inventory(sections['all'])
    if 'android' not in installed or sections['done']:
        raise ValueError
    if installed != _inventory(sections['final']):
        raise AndroidError(_CHANGED, 409)
    # Each installed package must occur on exactly one side of both partitions,
    # with the same version. Empty or failed filters cannot imply "disabled".
    enabled, disabled, system, third = (_inventory(sections[k]) for k in ('enabled', 'disabled', 'system', 'third'))
    for left, right in ((enabled, disabled), (system, third)):
        if left.keys() & right.keys() or {**left, **right} != installed:
            raise AndroidError(_CHANGED, 409)
    if 'android' not in enabled or 'android' not in system:
        raise ValueError

    if include_crashes:
        crashes = _crash_summary(sections.pop('crashes', []))
    expected = {'begin', 'all', 'enabled', 'disabled', 'system', 'third', 'launcher', 'final', 'end', 'done'}
    if set(sections) != expected | (set(PACKAGES) & installed.keys()):
        raise ValueError
    packages = {}
    for pkg in PACKAGES:
        version = _version(sections[pkg], pkg, installed[pkg]) if pkg in installed else ''
        packages[pkg] = dict(installed=pkg in installed, enabled=pkg in enabled, system=pkg in system, version=version)

    activity, = sections['launcher']
    launchable = bool(re.fullmatch(r'com\.android\.vending/\.?[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*',
                                   activity))
    if not launchable and activity != 'No activity found':
        raise ValueError
    if launchable and _STORE not in enabled:
        raise AndroidError(_CHANGED, 409)
    status = dict(booted=boot == '1', packages=packages, store_launchable=launchable)
    if include_crashes:
        status['crashes'] = crashes
    return status


def gms_status(android, identity, *, include_crashes=False):
    def generation():
        row = android.target(identity)
        if (row.get('db_id') != identity or row.get('state') != 'running'
                or not row.get('created') or not row.get('adb_port')):
            raise AndroidError(_CHANGED, 409)
        return row['created'], row['adb_port'], row.get('image')

    try:
        original = generation()
        result = android.shell(identity, _STATUS_COMMAND if include_crashes else _COMMAND, checked=False, timeout=18)
        if generation() != original:
            raise AndroidError(_CHANGED, 409)
    except AndroidError as error:
        if error.code in (201, 409):
            raise AndroidError(_CHANGED, 409) from None
        raise AndroidError(_INVALID, error.code if error.code in (400, 404, 502, 504) else 503) from None
    except subprocess.TimeoutExpired:
        raise AndroidError('GMS 检查超时', 504) from None
    except (OSError, subprocess.SubprocessError):
        raise AndroidError('无法连接云机', 503) from None

    try:
        text = result['stdout']
        if (result['exit_code'] or result.get('truncated') or result.get('stderr')
                or not isinstance(text, str) or len(text) > 16384):
            raise ValueError
        return _parse(text, include_crashes)
    except (KeyError, ValueError, TypeError):
        raise AndroidError(_INVALID, 502) from None
