"""Linux VM telemetry and FIFO boot admission. All public memory values are MiB."""
import collections
import ipaddress
import os
import platform
import re
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from project_layout import PROJECT

RESERVE_MIB = 640
BOOT_MIB = 896
BOOT_LEASE = 90
DEFAULT_ACTIVE_CPUS = 2.0
DEFAULT_IDLE_CPUS = 0.5
DEFAULT_DEEP_IDLE_CPUS = 0.25
IDLE_TIMEOUT_SECONDS = 180.0
DEEP_IDLE_TIMEOUT_SECONDS = 300.0
FREEZE_TIMEOUT_SECONDS = 900.0
POWER_MODES = ('performance', 'resident', 'balanced', 'density')
DEFAULT_POWER_MODE = 'balanced'
# The wall can request one PNG per minute. Allow for queue and network delays.
PREVIEW_GRACE_SECONDS = 90.0
ACTIVE_CPU_SHARES = 1024
BACKGROUND_CPU_SHARES = 512
IDLE_CPU_SHARES = 256
DEEP_IDLE_CPU_SHARES = 128
DEFAULT_PIDS_LIMIT = 4096
GUEST_OOM_SCORE_ADJ = 300
MAX_CPU_PRESSURE_PERCENT = 92.0
METRIC_FIELDS = ('cpu_percent', 'mem_percent', 'mem_available', 'mem_total', 'swap_total',
                 'swap_percent', 'swap_free', 'oom_kill', 'load1', 'metrics_source')
ADMISSION_FIELDS = ('memory_headroom', 'recommended_capacity', 'estimated_max_instances', 'bottleneck',
                    'per_instance_mib', 'boot_limit', 'booting', 'launch_queue', 'admission',
                    'memory_reserve', 'boot_memory', 'reserved_memory', 'scheduler_enabled',
                    'active_instances', 'idle_instances', 'deep_idle_instances', 'frozen_instances',
                    'protected_instances', 'throttled_instances')
UNIVERSAL_BOOT_OPTIMIZE_SCRIPT = (
    'settings put global window_animation_scale 0 >/dev/null 2>&1 || true; '
    'settings put global transition_animation_scale 0 >/dev/null 2>&1 || true; '
    'settings put global animator_duration_scale 0 >/dev/null 2>&1 || true; '
    'settings put global stay_on_while_plugged_in 0 >/dev/null 2>&1 || true; '
    'settings put secure screensaver_enabled 0 >/dev/null 2>&1 || true; '
    'for pkg in com.android.bluetooth com.android.devicelockcontroller com.android.rkpdapp '
    'com.android.statementservice com.android.printspooler com.android.bips '
    'com.android.dreams.basic com.android.wallpaper.livepicker '
    'com.android.ondevicepersonalization.services com.android.federatedcompute.services '
    'com.android.devicediagnostics com.android.adservices.api com.android.traceur '
    'com.android.managedprovisioning com.android.dynsystem; do '
    'pm disable-user --user 0 "$pkg" >/dev/null 2>&1 || true; '
    'am force-stop "$pkg" >/dev/null 2>&1 || true; done'
)
# Two counters give a real interval sample even on the first request after service restart.
PROC_SAMPLE = """set -e
head -n 1 /proc/stat
cat /proc/meminfo /proc/loadavg
grep '^oom_kill ' /proc/vmstat || true
sleep 0.12
head -n 1 /proc/stat"""

# Query the Linux host actually running Android. Its loopback resolver belongs
# to a different network namespace and must never be given to a guest.
RESOLVERS = """cat /etc/resolv.conf 2>/dev/null || true
echo
echo '--upstream--'
cat /run/systemd/resolve/resolv.conf 2>/dev/null || true"""


def guest_nameservers(text):
    for section in text.split('--upstream--', 1):
        servers = []
        for line in section.splitlines():
            fields = line.split()
            if len(fields) < 2 or fields[0] != 'nameserver':
                continue
            try:
                ip = ipaddress.IPv4Address(fields[1])
            except ValueError:
                continue
            if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or int(ip) < 2**24:
                continue
            if str(ip) not in servers:
                servers.append(str(ip))
        if servers:
            return servers[:3]
    return []


def parse_sample(text, source):
    counters = []
    data = {}
    for line in text.splitlines():
        fields = line.split()
        if line.startswith('cpu '):
            counters.append([int(value) for value in fields[1:9]])
        elif fields and fields[0] in ('MemTotal:', 'MemAvailable:', 'SwapTotal:', 'SwapFree:'):
            if len(fields) != 3 or fields[2] != 'kB':
                raise ValueError('Missing memory units')
            data[fields[0][:-1]] = int(fields[1])
        elif line.startswith('oom_kill '):
            data['oom'] = int(fields[1])
        elif re.match(r'^\d+\.\d+\s+\d+\.\d+\s+\d+\.\d+\s+\d+/\d+\s+\d+$', line):
            data['load'] = float(fields[0])
    total, available = data['MemTotal'], data['MemAvailable']
    swap, free = data['SwapTotal'], data['SwapFree']
    if not (total > 0 and 0 <= available <= total and 0 <= free <= swap):
        raise ValueError('Inconsistent memory counters')
    cpu = None
    if len(counters) == 2 and all(len(values) == 8 for values in counters):
        delta = [b - a for a, b in zip(*counters)]
        ticks = sum(delta)  # guest and guest_nice are already counted in user and nice
        if ticks > 0 and min(delta) >= 0:
            cpu = round(100 * (ticks - delta[3] - delta[4]) / ticks, 1)
    return dict(metrics_source=source, cpu_percent=cpu, load1=data.get('load'), oom_kill=data.get('oom'),
                mem_percent=round(100 * (total - available) / total, 1),
                mem_total=round(total / 1024, 1), mem_available=round(available / 1024, 1),
                swap_total=round(swap / 1024, 1), swap_free=round(free / 1024, 1),
                swap_percent=round(100 * (swap - free) / swap, 1) if swap else None)


class HostSampler:
    def __init__(self, socket):
        self.socket = socket
        self.lock = threading.Lock()
        self.last = None
        self.until = 0

    def _linux_read(self, command):
        env = os.environ.copy()
        outputs = PROJECT / 'outputs'
        home = outputs / 'kiloray-vm'
        if platform.system() == 'Linux':
            source = 'linux'
            args = ['/bin/sh', '-c', command]
        elif platform.system() == 'Darwin' and Path(self.socket).resolve() == (home / 'a/sock/docker.sock').resolve():
            source = 'lima'
            binary = outputs / 'lima/bin/limactl'
            executable = str(binary) if binary.is_file() else (shutil.which('limactl') or '/opt/homebrew/bin/limactl')
            env.update(LIMA_HOME=str(home), XDG_CACHE_HOME=str(outputs / 'kiloray-cache'))
            args = [executable, 'shell', '--workdir=/', 'a', '/bin/sh', '-c', command]
        else:
            raise OSError('No trusted Linux memory source for this Docker socket')
        result = subprocess.run(args, timeout=4, env=env, check=True, text=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return result.stdout, source

    def read(self):
        return parse_sample(*self._linux_read(PROC_SAMPLE))

    def nameservers(self):
        try:
            return guest_nameservers(self._linux_read(RESOLVERS)[0])
        except (OSError, ValueError, subprocess.SubprocessError):
            return []

    def sample(self, fresh=False):
        with self.lock:
            if fresh or time.monotonic() >= self.until:
                try:
                    self.last = self.read()
                except (KeyError, IndexError, ValueError, OSError, subprocess.SubprocessError):
                    self.last = {}
                self.until = time.monotonic() + 2
            return self.last.copy()


def estimate_capacity(data, *, running_count=0, host_cpus=None, per_instance_mib=None,
                      reserve_mib=RESERVE_MIB, reserved_mib=0, booting=0):
    """Estimate additional and maximum stable instances from RAM headroom and CPU cores."""
    effective_mib = BOOT_MIB if per_instance_mib is None else max(384, min(1536, int(per_instance_mib)))
    if data.get('mem_available') is None:
        return dict(memory_headroom=None, recommended_capacity=None, estimated_max_instances=None,
                    bottleneck='unknown', per_instance_mib=effective_mib)
    headroom = max(0, int(data['mem_available']) - reserve_mib - reserved_mib - booting * BOOT_MIB)
    mem_cap = headroom // effective_mib
    cpu_cap = None
    cpu_pct = data.get('cpu_percent')
    if isinstance(host_cpus, int) and host_cpus > 0:
        if cpu_pct is not None and cpu_pct >= 85.0:
            cpu_cap = 0
        else:
            cpu_cap = max(0, int(host_cpus * 2) - running_count - booting)
    capacity = min(mem_cap, cpu_cap) if cpu_cap is not None else mem_cap
    max_total = running_count + booting + capacity
    if capacity > 0:
        bottleneck = 'none'
    elif cpu_cap is not None and cpu_cap < mem_cap:
        bottleneck = 'cpu'
    else:
        bottleneck = 'memory'
    return dict(memory_headroom=headroom, recommended_capacity=capacity,
                estimated_max_instances=max_total, bottleneck=bottleneck,
                per_instance_mib=effective_mib)


class BootQueue:
    """Single controller process, one in-flight Android boot. Never holds the inventory lock."""
    # The next cold boot must be able to wait through one whole boot lease.
    def __init__(self, docker, sampler=None, timeout=BOOT_LEASE + 5, on_boot_complete=None):
        self.docker, self.sampler, self.timeout = docker, sampler, timeout
        self.on_boot_complete = on_boot_complete
        self.condition = threading.Condition()
        self.tickets = collections.deque()
        self.active = None
        self.pending = {}
        self.boot = None
        self.probe_lock = threading.Lock()
        self.last_probe = 0

    def _reserved(self, exclude=None):
        with self.condition:
            now = time.monotonic()
            self.pending = {key: pair for key, pair in self.pending.items() if pair[1] > now}
            return sum(pair[0] for key, pair in self.pending.items() if key != exclude)

    def reserve(self, identity, memory):
        # The original gateway commits SCD/initialization between stopped create and run.
        # A failed gateway must not leak the provisional reservation.
        if self.sampler:
            with self.condition:
                self.pending[identity] = (min(memory, BOOT_MIB), time.monotonic() + 30)

    def starting(self, identity, container):
        if self.sampler:
            with self.condition:
                self.pending.pop(identity, None)
                self.boot = (identity, container, time.monotonic())
                self.last_probe = 0

    def stopped(self, identity):
        with self.condition:
            self.pending.pop(identity, None)
            if self.boot and self.boot[0] == identity:
                self.boot = None
            self.condition.notify_all()

    def _reap(self):
        from engine import Fault
        if not self.probe_lock.acquire(blocking=False):
            return
        try:
            with self.condition:
                item = self.boot
                # This is only a concurrency lease. Expiry never marks Android or
                # initialization ready. The next launch must still sample fresh RAM.
                if item and time.monotonic() - item[2] >= BOOT_LEASE:
                    self.boot = None
                    self.condition.notify_all()
                    return
                if not item or time.monotonic() - self.last_probe < .7:
                    return
                self.last_probe = time.monotonic()
            try:
                # Probe only the immutable ID captured after ownership was checked.
                info = self.docker.inspect(item[1])
                if info['Id'] != item[1]:
                    return
                if info['State']['Running']:
                    if self.docker.run(['exec', item[1], '/system/bin/getprop', 'sys.boot_completed'], 3).strip() != '1':
                        return
            except (Fault, OSError, KeyError, ValueError):
                return
            with self.condition:
                if self.boot == item:
                    self.boot = None
                    self.condition.notify_all()
            if self.on_boot_complete and info['State'].get('Running'):
                try:
                    self.on_boot_complete(item[0], item[1])
                except Exception:
                    pass
        finally:
            self.probe_lock.release()

    def metrics(self, *, running_count=0, host_cpus=None, per_instance_mib=None):
        data = self.sampler.sample() if self.sampler else {}
        self._reap()
        with self.condition:
            reserved = self._reserved()
            booting = int(self.boot is not None)
            est = estimate_capacity(data, running_count=running_count, host_cpus=host_cpus,
                                    per_instance_mib=per_instance_mib, reserve_mib=RESERVE_MIB,
                                    reserved_mib=reserved, booting=booting)
            headroom = est['memory_headroom']
            capacity = est['recommended_capacity']
            state = ('unknown' if headroom is None else 'busy' if booting or self.tickets else
                     'cpu_limit' if est['bottleneck'] == 'cpu' else
                     'low_memory' if capacity == 0 else 'ready')
            return dict(data, **est, boot_limit=1,
                        booting=booting, launch_queue=len(self.tickets) - int(self.active is not None), admission=state,
                        memory_reserve=RESERVE_MIB, boot_memory=BOOT_MIB, reserved_memory=reserved)

    @contextmanager
    def admit(self, memory, identity=None, count=1, *, background=False):
        from engine import Fault
        if not self.sampler:
            yield
            return
        ticket = object()
        end = time.monotonic() + self.timeout
        with self.condition:
            if background and (self.tickets or self.boot):
                raise Fault('有前台启动任务，延后自动恢复。', 429)
            self.tickets.append(ticket)
        try:
            while True:
                with self.condition:
                    remaining = end - time.monotonic()
                    if remaining <= 0:
                        raise Fault('启动队列等待超时，本次未启动。', 429)
                    if self.tickets[0] != ticket:
                        self.condition.wait(remaining)
                        continue
                    if self.boot is None:
                        self.active = ticket
                        break
                self._reap()
                with self.condition:
                    if self.boot:
                        self.condition.wait(min(.8, remaining))
            sample = self.sampler.sample(fresh=True)
            if sample.get('mem_available') is None:
                raise Fault('无法核对 Linux 主机可用内存，未提交启动。', 503)
            available = int(sample['mem_available']) - self._reserved(identity)
            required = RESERVE_MIB + count * min(BOOT_MIB, memory)
            if available < required:
                raise Fault(f'主机内存不足，当前可用 {max(0, available)} MiB，含系统预留需 {required} MiB。', 429)
            cpu_pct = sample.get('cpu_percent')
            if cpu_pct is not None and cpu_pct >= MAX_CPU_PRESSURE_PERCENT:
                raise Fault(f'主机 CPU 负载过高（当前 {cpu_pct}%），请稍后再启动云机。', 429)
            yield
        finally:
            with self.condition:
                self.tickets.remove(ticket)
                if self.active is ticket:
                    self.active = None
                self.condition.notify_all()


def resolve_active_cpus(cpus=None, host_cpus=None):
    """Choose a fair per-container active CPU quota that prevents host starvation."""
    if cpus is not None:
        return round(max(0.25, min(16.0, float(cpus))), 2)
    if isinstance(host_cpus, int) and host_cpus > 0:
        if host_cpus <= 2:
            return 1.0
        return round(min(DEFAULT_ACTIVE_CPUS, max(1.0, host_cpus * 0.5)), 2)
    return DEFAULT_ACTIVE_CPUS


def container_resource_flags(memory_mib, cpus=None, host_cpus=None, *, pids_limit=DEFAULT_PIDS_LIMIT):
    """Build Docker cgroup flags to bound each guest and protect the host."""
    active_cpus = resolve_active_cpus(cpus, host_cpus)
    soft_mem = max(256, int(memory_mib * 0.5))
    return [
        '--cpus', f'{active_cpus:.2f}',
        '--cpu-shares', str(ACTIVE_CPU_SHARES),
        '--memory-swap', '-1',
        '--memory-reservation', f'{soft_mem}m',
        '--pids-limit', str(pids_limit),
        '--oom-score-adj', str(GUEST_OOM_SCORE_ADJ),
    ]


def android_resource_props(memory_mib, cpus=None):
    """Tuned ART/dex2oat/SurfaceFlinger properties to lower host CPU and RAM overhead."""
    heap_growth = max(96, min(256, int(memory_mib // 10)))
    heap_max = max(192, min(512, int(memory_mib // 5)))
    dex_threads = '1' if (cpus is not None and float(cpus) <= 1.0) else '2'
    return {
        'dalvik.vm.heapstartsize': '8m',
        'dalvik.vm.heapgrowthlimit': f'{heap_growth}m',
        'dalvik.vm.heapsize': f'{heap_max}m',
        'dalvik.vm.dex2oat-threads': dex_threads,
        'dalvik.vm.boot-dex2oat-threads': dex_threads,
        'dalvik.vm.background-dex2oat-threads': '1',
        'dalvik.vm.dex2oat-minidebuginfo': 'false',
        'debug.sf.nobootanimation': '1',
        'ro.surface_flinger.max_frame_buffer_acquired_buffers': '2',
        'debug.sf.latch_unsignaled': '1',
    }


class ResourceScheduler:
    """Dynamically throttles and freezes idle Android containers via cgroups (active -> idle -> deep_idle -> frozen)."""

    def __init__(self, docker, *, idle_timeout=IDLE_TIMEOUT_SECONDS, idle_cpus=DEFAULT_IDLE_CPUS,
                 deep_idle_timeout=DEEP_IDLE_TIMEOUT_SECONDS, deep_idle_cpus=DEFAULT_DEEP_IDLE_CPUS,
                 freeze_timeout=None, on_deep_idle=None, on_wake=None,
                 on_freeze=None, on_thaw=None, now=time.monotonic):
        self.docker = docker
        self.idle_timeout = float(idle_timeout)
        self.idle_cpus = float(idle_cpus)
        self.deep_idle_timeout = max(self.idle_timeout, float(deep_idle_timeout))
        self.deep_idle_cpus = float(deep_idle_cpus)
        self.freeze_timeout = (max(self.deep_idle_timeout, float(freeze_timeout))
                               if freeze_timeout is not None else None)
        self.on_deep_idle = on_deep_idle
        self.on_wake = on_wake
        self.on_freeze = on_freeze
        self.on_thaw = on_thaw
        self.now = now
        self.lock = threading.Lock()
        self.last_active = {}   # identity -> monotonic timestamp
        self.throttled = set()  # identities currently throttled (light, deep idle, or frozen)
        self.deep_idle = set()  # subset of throttled in deep idle (Doze + memory trim)
        self.frozen = set()     # subset of deep_idle frozen via cgroup.freeze (0% CPU)
        self.active_quota = {}  # identity -> float active cpus
        self.observed = set()   # actual CPU shares seen since startup
        self.preview_until = {}  # observation keeps the display on, never the foreground CPU quota
        self.retry_wake = {}     # retry only for the same immutable target
        self.thaw_backoff = {}   # identity -> monotonic timestamp after a failed thaw
        self.power_locks = {}    # serialize sleep/wake/freeze/thaw per guest, outside the scheduler lock
        self.power_modes = {}    # identity -> 'performance' | 'resident' | 'balanced' | 'density'
        self.leases = {}         # identity -> {lease_id: (reason, monotonic_deadline)}
        self._lease_seq = 0

    def _update_containers(self, targets, cpus, shares):
        try:
            self.docker.run(
                ['update', '--cpus', f'{cpus:.2f}', '--cpu-shares', str(shares),
                 *targets],
                timeout=8,
            )
            return True
        except Exception:
            return False

    def _power(self, identity, target, *, sleep):
        callback = self.on_deep_idle if sleep else self.on_wake
        if not callback:
            return
        with self.lock:
            guard = self.power_locks.setdefault(identity, threading.RLock())
        with guard:
            # A batch can take seconds. A later member may already be in use.
            with self.lock:
                if self.power_locks.get(identity) is not guard or identity not in self.last_active:
                    return
                if sleep and (identity not in self.deep_idle or
                              self._desired_tier(identity, self.now()) != 'deep_idle'):
                    return
            try:
                callback(target)
            except Exception:
                if not sleep:
                    with self.lock:
                        if self.power_locks.get(identity) is guard:
                            self.retry_wake[identity] = target
            else:
                with self.lock:
                    if self.retry_wake.get(identity) == target:
                        self.retry_wake.pop(identity)

    def _freeze(self, identity, target):
        if not self.on_freeze:
            return False
        with self.lock:
            guard = self.power_locks.setdefault(identity, threading.RLock())
        with guard:
            with self.lock:
                if self.power_locks.get(identity) is not guard or identity not in self.last_active:
                    return False
                if self._desired_tier(identity, self.now()) != 'frozen':
                    return False
            try:
                self.on_freeze(target)
            except Exception:
                return False
            # Re-verify under lock: a concurrent acquire_lease/touch may have raced on_freeze.
            # If the guest should no longer be frozen, immediately thaw while still holding guard.
            need_abort_thaw = False
            with self.lock:
                if self.power_locks.get(identity) is guard and identity in self.last_active:
                    if self._desired_tier(identity, self.now()) != 'frozen':
                        need_abort_thaw = True
                    else:
                        self.throttled.add(identity)
                        self.deep_idle.add(identity)
                        self.frozen.add(identity)
                        return True
                else:
                    need_abort_thaw = True
            if need_abort_thaw and self.on_thaw:
                try:
                    self.on_thaw(target)
                except Exception:
                    with self.lock:
                        self.throttled.add(identity)
                        self.deep_idle.add(identity)
                        self.frozen.add(identity)
                        self.observed.discard(identity)
            return False

    def _thaw(self, identity, target):
        if not self.on_thaw:
            with self.lock:
                self.frozen.discard(identity)
                self.thaw_backoff.pop(identity, None)
            return True
        with self.lock:
            guard = self.power_locks.setdefault(identity, threading.RLock())
        with guard:
            try:
                self.on_thaw(target)
            except Exception:
                with self.lock:
                    self.observed.discard(identity)
                    self.thaw_backoff[identity] = self.now() + 30.0
                return False
            with self.lock:
                self.frozen.discard(identity)
                self.thaw_backoff.pop(identity, None)
            return True

    def freeze(self, identity, *, container):
        """Explicitly freeze a guest container via cgroup.freeze (0% CPU)."""
        if not self.on_freeze:
            return False
        target = container['Id']
        with self.lock:
            guard = self.power_locks.setdefault(identity, threading.RLock())
        with guard:
            try:
                self.on_freeze(target)
            except Exception:
                return False
            with self.lock:
                self.last_active.setdefault(identity, self.now() - (self.freeze_timeout or self.deep_idle_timeout))
                self.throttled.add(identity)
                self.deep_idle.add(identity)
                self.frozen.add(identity)
                self.observed.add(identity)
            return True

    def thaw(self, identity, *, container):
        """Explicitly thaw a frozen guest container and mark it active."""
        target = container['Id']
        if not self._thaw(identity, target):
            return False
        self.touch(identity, container=container)
        return True

    def preview(self, identity, active_cpus=None, *, container):
        """Wake an automatically sleeping or frozen display before the first PNG or preview frame."""
        target = container['Id']
        with self.lock:
            self.preview_until[identity] = self.now() + PREVIEW_GRACE_SECONDS
            guard = self.power_locks.setdefault(identity, threading.RLock())
        # A live preview and a PNG can arrive together, or race an in-flight _freeze().
        # Always check frozen state inside the per-guest guard so a concurrent pause is seen.
        with guard:
            with self.lock:
                was_frozen = identity in self.frozen or bool(container.get('State', {}).get('Paused'))
            if was_frozen:
                if not self._thaw(identity, target):
                    return False
            with self.lock:
                if self.power_locks.get(identity) is not guard:
                    return True
                shares = container.get('HostConfig', {}).get('CpuShares')
                cold = identity not in self.observed and identity not in self.throttled
                deep = was_frozen or identity in self.deep_idle or (cold and shares == DEEP_IDLE_CPU_SHARES)
                retry = self.retry_wake.get(identity) == target
                if deep:
                    self.last_active.setdefault(identity, self.now() - self.deep_idle_timeout)
                    quota = min(self.idle_cpus, active_cpus or self.active_quota.get(identity, DEFAULT_ACTIVE_CPUS))
            if not deep:
                if retry:
                    self._power(identity, target, sleep=False)
                return True
            success = self._update_containers([target], quota, IDLE_CPU_SHARES)
            with self.lock:
                if identity not in self.last_active or self.power_locks.get(identity) is not guard:
                    return True
                if success:
                    self.throttled.add(identity)
                    self.deep_idle.discard(identity)
                    self.frozen.discard(identity)
                else:
                    self.observed.discard(identity)
                restore = self._desired_tier(identity, self.now()) == 'active'
            self._power(identity, target, sleep=False)
            if restore:
                self.touch(identity, container={'Id': target})
            return True

    def restore_frozen(self, identity, *, container, prev_last_active=None, prev_active_quota=None):
        """Roll back a failed live operation by restoring original CPU quota, shares, and frozen state.
        If a task lease became active concurrently, restore the original active CPU quota without re-freezing."""
        target = container['Id']
        with self.lock:
            guard = self.power_locks.setdefault(identity, threading.RLock())
            if prev_active_quota is not None:
                self.active_quota[identity] = float(prev_active_quota)
            active_quota = self.active_quota.get(identity, DEFAULT_ACTIVE_CPUS)
            deep_quota = min(self.deep_idle_cpus, active_quota)
        with guard:
            with self.lock:
                if self._prune_leases_locked(identity, self.now()):
                    # A task acquired protection concurrently; never freeze a protected guest.
                    protected = True
                else:
                    protected = False
            if protected:
                self._update_containers([target], active_quota, ACTIVE_CPU_SHARES)
                return False
            self._update_containers([target], deep_quota, DEEP_IDLE_CPU_SHARES)
            frozen_ok = False
            if self.on_freeze:
                try:
                    self.on_freeze(target)
                    frozen_ok = True
                except Exception:
                    frozen_ok = False
            with self.lock:
                if frozen_ok and self._prune_leases_locked(identity, self.now()):
                    # Lease raced on_freeze: thaw immediately and keep active with original quota.
                    need_abort_thaw = True
                else:
                    need_abort_thaw = False
                    fallback_ts = self.now() - (self.freeze_timeout or self.deep_idle_timeout) - 1.0
                    self.last_active[identity] = prev_last_active if prev_last_active is not None else fallback_ts
                    self.throttled.add(identity)
                    self.deep_idle.add(identity)
                    if frozen_ok:
                        self.frozen.add(identity)
                    else:
                        self.observed.discard(identity)
            if need_abort_thaw and self.on_thaw:
                try:
                    self.on_thaw(target)
                    self._update_containers([target], active_quota, ACTIVE_CPU_SHARES)
                except Exception:
                    with self.lock:
                        self.frozen.add(identity)
                        self.observed.discard(identity)
                return False
            return frozen_ok

    def touch(self, identity, active_cpus=None, *, container=None):
        """Mark an instance active and immediately thaw/restore its active CPU quota if needed.
        Returns False if the container was frozen and thawing failed."""
        with self.lock:
            self.last_active[identity] = self.now()
            if active_cpus is not None:
                self.active_quota[identity] = float(active_cpus)
            guard = self.power_locks.setdefault(identity, threading.RLock())
        # Serialize with any in-flight _freeze() so touch/acquire_lease never returns while
        # a concurrent docker pause is still completing.
        with guard:
            need_restore = None
            was_deep = False
            was_frozen = False
            with self.lock:
                shares = container.get('HostConfig', {}).get('CpuShares') if container else None
                paused = bool(container.get('State', {}).get('Paused')) if container else False
                was_frozen = identity in self.frozen or paused
                was_deep = was_frozen or identity in self.deep_idle or shares == DEEP_IDLE_CPU_SHARES
                if was_frozen or identity in self.throttled or shares in (IDLE_CPU_SHARES, DEEP_IDLE_CPU_SHARES):
                    need_restore = self.active_quota.get(identity, DEFAULT_ACTIVE_CPUS)
            if need_restore is not None:
                target = container['Id'] if container else 'kiloray-' + identity
                if was_frozen:
                    if not self._thaw(identity, target):
                        return False
                success = self._update_containers([target], need_restore, ACTIVE_CPU_SHARES)
                with self.lock:
                    if success:
                        self.throttled.discard(identity)
                        self.deep_idle.discard(identity)
                        self.frozen.discard(identity)
                    else:
                        self.observed.discard(identity)
                if was_deep:
                    self._power(identity, target, sleep=False)
            return True

    def set_power_mode(self, identity, mode):
        if mode not in POWER_MODES:
            raise ValueError(f'Unsupported power mode: {mode}')
        with self.lock:
            self.power_modes[identity] = mode

    def _prune_leases_locked(self, identity, now):
        active = self.leases.get(identity)
        if not active:
            return False
        expired = [lid for lid, (_, deadline) in active.items() if deadline <= now]
        for lid in expired:
            active.pop(lid, None)
        if not active:
            self.leases.pop(identity, None)
            return False
        return True

    def is_protected(self, identity, now=None):
        ts = self.now() if now is None else now
        with self.lock:
            return self._prune_leases_locked(identity, ts)

    def acquire_lease(self, identity, reason='task', ttl=600.0, *, container=None):
        """Protect an instance from idle/deep_idle/freeze while a task is running, waking it if needed.
        Raises RuntimeError if the container is frozen and thawing fails."""
        now = self.now()
        with self.lock:
            self._lease_seq += 1
            lease_id = f'lease-{self._lease_seq}'
            self.leases.setdefault(identity, {})[lease_id] = (str(reason), now + max(1.0, float(ttl)))
        if not self.touch(identity, container=container):
            self.release_lease(identity, lease_id)
            raise RuntimeError('Failed to thaw frozen container')
        return lease_id

    def renew_lease(self, identity, lease_id, ttl=600.0):
        """Extend an active (non-expired) task lease deadline. Returns False if missing or already expired."""
        now = self.now()
        with self.lock:
            if not self._prune_leases_locked(identity, now):
                return False
            active = self.leases.get(identity)
            if not active or lease_id not in active:
                return False
            reason, _ = active[lease_id]
            active[lease_id] = (reason, now + max(1.0, float(ttl)))
            if identity in self.last_active:
                self.last_active[identity] = now
            return True

    def release_lease(self, identity, lease_id):
        with self.lock:
            active = self.leases.get(identity)
            if active:
                active.pop(lease_id, None)
                if not active:
                    self.leases.pop(identity, None)
            if identity in self.last_active:
                self.last_active[identity] = self.now()

    @contextmanager
    def protect(self, identity, reason='task', ttl=600.0, *, container=None, auto_renew=True):
        lease_id = self.acquire_lease(identity, reason=reason, ttl=ttl, container=container)
        stop = threading.Event()
        renewer = None
        if auto_renew and ttl >= 2.0:
            interval = max(1.0, min(float(ttl) * 0.5, 120.0))
            def _keep_alive():
                while not stop.wait(interval):
                    if not self.renew_lease(identity, lease_id, ttl=ttl):
                        break
            renewer = threading.Thread(target=_keep_alive, daemon=True)
            renewer.start()
        try:
            yield lease_id
        finally:
            stop.set()
            if renewer is not None:
                renewer.join(timeout=1.0)
            self.release_lease(identity, lease_id)

    def forget(self, identity):
        with self.lock:
            self.last_active.pop(identity, None)
            self.preview_until.pop(identity, None)
            self.power_locks.pop(identity, None)
            self.retry_wake.pop(identity, None)
            self.thaw_backoff.pop(identity, None)
            self.power_modes.pop(identity, None)
            self.leases.pop(identity, None)
            self.throttled.discard(identity)
            self.deep_idle.discard(identity)
            self.frozen.discard(identity)
            self.active_quota.pop(identity, None)
            self.observed.discard(identity)

    def _desired_tier(self, identity, now):
        if self._prune_leases_locked(identity, now):
            return 'active'
        mode = self.power_modes.get(identity, DEFAULT_POWER_MODE)
        if mode == 'performance':
            return 'active'
        elapsed = now - self.last_active[identity]
        if (mode == 'density' and self.freeze_timeout is not None and self.on_freeze
                and elapsed >= self.freeze_timeout and now >= self.preview_until.get(identity, 0)):
            return 'frozen'
        if (mode in ('balanced', 'density') and elapsed >= self.deep_idle_timeout
                and self.deep_idle_timeout > self.idle_timeout
                and now >= self.preview_until.get(identity, 0)):
            return 'deep_idle'
        if elapsed >= self.idle_timeout:
            return 'idle'
        return 'active'

    def _current_tier(self, identity):
        if identity in self.frozen:
            return 'frozen'
        if identity in self.deep_idle:
            return 'deep_idle'
        if identity in self.throttled:
            return 'idle'
        return 'active'

    def reconcile(self, running_instances, host_cpus=None, *, foreground=(), previews=(),
                  power_modes=None, preserve=(), resolve=None):
        """Inspect only new guests or pending transitions, then batch equal quotas."""
        now = self.now()
        check = []
        new_background = set()
        running_ids = set(running_instances)
        keep_ids = running_ids | set(preserve)
        with self.lock:
            for stale in self.last_active.keys() | self.preview_until.keys() | self.power_locks.keys():
                if stale not in keep_ids:
                    self.last_active.pop(stale, None)
                    self.preview_until.pop(stale, None)
                    self.power_locks.pop(stale, None)
                    self.retry_wake.pop(stale, None)
                    self.thaw_backoff.pop(stale, None)
                    self.power_modes.pop(stale, None)
                    self.leases.pop(stale, None)
                    self.throttled.discard(stale)
                    self.deep_idle.discard(stale)
                    self.frozen.discard(stale)
                    self.active_quota.pop(stale, None)
                    self.observed.discard(stale)
            for identity, spec_cpus in running_instances.items():
                quota = resolve_active_cpus(spec_cpus, host_cpus)
                self.active_quota[identity] = quota
                if power_modes and identity in power_modes and power_modes[identity] in POWER_MODES:
                    self.power_modes[identity] = power_modes[identity]
                if identity in previews:
                    self.preview_until[identity] = now + PREVIEW_GRACE_SECONDS
                if identity in foreground or self._prune_leases_locked(identity, now):
                    self.last_active[identity] = now
                elif identity not in self.last_active:
                    new_background.add(identity)
                self.last_active.setdefault(identity, now)
                if (identity not in self.observed or
                        self._desired_tier(identity, now) != self._current_tier(identity)):
                    check.append(identity)
        if not check:
            return
        # Docker queries and updates can take seconds. Never hold the scheduler
        # lock while calling them, so input for an unrelated guest stays responsive.
        states = resolve(check) if resolve else None
        groups = collections.defaultdict(list)
        with self.lock:
            for identity in check:
                if identity not in self.last_active:
                    continue
                target = 'kiloray-' + identity
                if states is not None:
                    if identity not in states:
                        continue
                    target, was_idle = states[identity]
                    if was_idle == 'frozen':
                        self.throttled.add(identity)
                        self.deep_idle.add(identity)
                        self.frozen.add(identity)
                        if identity in new_background and self.last_active[identity] == now:
                            self.last_active[identity] = now - (self.freeze_timeout or self.deep_idle_timeout)
                    elif was_idle == 'deep_idle':
                        self.throttled.add(identity)
                        self.deep_idle.add(identity)
                        self.frozen.discard(identity)
                        if identity in new_background and self.last_active[identity] == now:
                            self.last_active[identity] = now - self.deep_idle_timeout
                    elif was_idle:
                        self.throttled.add(identity)
                        self.deep_idle.discard(identity)
                        self.frozen.discard(identity)
                        # A controller restart must not wake every idle guest.
                        if identity in new_background and self.last_active[identity] == now:
                            self.last_active[identity] = now - self.idle_timeout
                    else:
                        self.throttled.discard(identity)
                        self.deep_idle.discard(identity)
                        self.frozen.discard(identity)
                self.observed.add(identity)
                desired = self._desired_tier(identity, self.now())
                if desired != self._current_tier(identity):
                    quota = self.active_quota[identity]
                    if desired in ('deep_idle', 'frozen'):
                        target_cpus = min(self.deep_idle_cpus, quota)
                    elif desired == 'idle':
                        target_cpus = min(self.idle_cpus, quota)
                    else:
                        target_cpus = quota
                    groups[(desired, target_cpus)].append((identity, target))
        tier_shares = {
            'active': ACTIVE_CPU_SHARES,
            'idle': IDLE_CPU_SHARES,
            'deep_idle': DEEP_IDLE_CPU_SHARES,
            'frozen': DEEP_IDLE_CPU_SHARES,
        }
        for (desired, quota), members in groups.items():
            for offset in range(0, len(members), 32):
                batch = members[offset:offset + 32]
                # Thaw any frozen members before updating cgroup shares or waking Android.
                # If thawing fails for a member, leave it frozen and skip quota/wake updates for it.
                if desired != 'frozen':
                    ready_batch = []
                    now_ts = self.now()
                    for identity, target in batch:
                        if identity in self.frozen:
                            with self.lock:
                                until = self.thaw_backoff.get(identity, 0.0)
                            if now_ts < until:
                                continue
                            if not self._thaw(identity, target):
                                continue
                        ready_batch.append((identity, target))
                    batch = ready_batch
                    if not batch:
                        continue
                success = self._update_containers([target for _, target in batch], quota, tier_shares[desired])
                restore = []
                entered_deep = []
                entered_frozen = []
                left_deep = []
                with self.lock:
                    for identity, target in batch:
                        if not success:
                            # Multi-target update may have partially succeeded.
                            # Reinspect before retry instead of assuming any result.
                            self.observed.discard(identity)
                        elif identity in self.last_active:
                            if desired not in ('deep_idle', 'frozen') and identity in self.deep_idle:
                                left_deep.append((identity, target))
                            if desired == 'frozen':
                                was_already_deep = identity in self.deep_idle
                                self.throttled.add(identity)
                                self.deep_idle.add(identity)
                                if self.now() - self.last_active[identity] < self.idle_timeout:
                                    restore.append((identity, target))
                                else:
                                    if not was_already_deep:
                                        entered_deep.append((identity, target))
                                    entered_frozen.append((identity, target))
                            elif desired == 'deep_idle':
                                self.throttled.add(identity)
                                self.deep_idle.add(identity)
                                self.frozen.discard(identity)
                                if self.now() - self.last_active[identity] < self.idle_timeout:
                                    restore.append((identity, target))
                                else:
                                    entered_deep.append((identity, target))
                            elif desired == 'idle':
                                self.throttled.add(identity)
                                self.deep_idle.discard(identity)
                                self.frozen.discard(identity)
                                if self.now() - self.last_active[identity] < self.idle_timeout:
                                    restore.append((identity, target))
                            else:
                                self.throttled.discard(identity)
                                self.deep_idle.discard(identity)
                                self.frozen.discard(identity)
                # Trigger best-effort Android memory reclaim outside the scheduler lock.
                for identity, target in entered_deep:
                    self._power(identity, target, sleep=True)
                for identity, target in entered_frozen:
                    self._freeze(identity, target)
                for identity, target in left_deep:
                    self._power(identity, target, sleep=False)
                # A touch may have raced the idle update while Docker was busy.
                for identity, target in restore:
                    self.touch(identity, container={'Id': target})

    def metrics(self):
        now = self.now()
        with self.lock:
            total = len(self.last_active)
            throttled = len(self.throttled)
            deep = len(self.deep_idle)
            frozen = len(self.frozen)
            protected = sum(1 for i in list(self.leases) if self._prune_leases_locked(i, now))
            return {
                'scheduler_enabled': True,
                'active_instances': max(0, total - throttled),
                'idle_instances': throttled,
                'deep_idle_instances': deep,
                'frozen_instances': frozen,
                'protected_instances': protected,
                'throttled_instances': throttled,
            }
