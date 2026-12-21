"""Install a verified KILORAY Linux release or manage an installed host."""
import argparse
import contextlib
import fcntl
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shlex
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time

PACKAGE = Path(__file__).resolve().parents[2]
PREFIX = Path('/opt/kiloray')
CURRENT = PREFIX / 'current'
STATE = Path('/var/lib/kiloray')
CREDENTIAL = Path('/etc/kiloray/public.json')
CLI = Path('/usr/local/bin/kiloray')
UNITS = Path('/etc/systemd/system')
SERVICES = ('kiloray-control.service', 'kiloray-host.service', 'kiloray-public.service')
KERNEL = 'kiloray-kernel.service'
RELAY = 'kiloray-relay.service'
HAL_PROGRAMS = (
    'resources/hal-x86_64/kiloray-sensors-service',
    'resources/radio-aidl-x86_64/kiloray-radio-aidl-service',
    'resources/camera-x86_64/kiloray-camera-service',
    'resources/health-x86_64/kiloray-health-service',
    'resources/wifi-x86_64/kiloray-supplicant-service',
)
ARM64_HAL_PROGRAMS = (
    'resources/hal/kiloray-sensors-service',
    'resources/radio-aidl/kiloray-radio-aidl-service',
    'resources/camera-arm64/kiloray-camera-service',
    'resources/health-arm64/kiloray-health-service',
    'resources/wifi-arm64/kiloray-supplicant-service',
)
DOCKER_MIRRORS = [
    'https://docker.m.daocloud.io',
    'https://docker.1ms.run',
    'https://docker.xuanyuan.me',
    'https://hub.rat.dev',
]
PYTHON = sys.executable
NODE = '/usr/bin/node'
DOCKER = ('docker', '--host', 'unix:///var/run/docker.sock')


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def output(*args):
    return run(*args, capture_output=True, timeout=25).stdout.strip()


def available(*args):
    try:
        return subprocess.run(args, capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def parse(argv):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--host')
    parser.add_argument('--port', type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--relay-only', action='store_true')
    mode.add_argument('--direct', action='store_true')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--el9', action='store_true')
    parser.add_argument('--allow-client', type=ipaddress.IPv4Address)
    parser.add_argument('--reboot-if-needed', action='store_true')
    parser.add_argument('--with-ashmem', action='store_true')
    parser.add_argument('--no-deps', action='store_true')
    parser.add_argument('--no-pull', action='store_true')
    parser.add_argument('--android', choices=('8', '8.1', '9', '10', '11', '12', '13', '14', '15', '16'))
    parser.add_argument('--arm-translation', choices=('auto', 'off', 'required'), default='auto')
    parser.add_argument('--admin', choices=['status', 'restart', 'pair', 'rotate'], help=argparse.SUPPRESS)
    a = parser.parse_args(argv)
    if a.reboot_if_needed and (not a.el9 or a.no_deps or a.check):
        parser.error('--reboot-if-needed 仅适用于 --el9 首次安装依赖')
    if a.allow_client and (not a.host or a.relay_only or a.allow_client.is_multicast
                           or a.allow_client.is_reserved or a.allow_client.is_unspecified or a.allow_client.is_loopback):
        parser.error('--allow-client 需要直连地址与有效的客户端 IPv4')
    if a.el9:
        if a.arm_translation == 'off':
            parser.error('EL9 专用方案需要 Android 16 纯 64 位转译镜像')
        a.arm_translation = 'required'
    if a.arm_translation == 'required' and (a.android not in (None, '16') or platform.machine() != 'x86_64'):
        parser.error('内置 ARM64 转译需要 x86_64 Linux 和 Android 16')
    if a.admin and len(argv) != 2:
        parser.error('管理命令不可与部署参数组合')
    if (a.port is not None or a.relay_only or a.direct) and not a.host:
        parser.error('需同时指定 --host')
    if a.host is not None:
        try:
            ip = ipaddress.IPv4Address(a.host)
            if ip.is_multicast or ip.is_unspecified or ip.is_reserved:
                parser.error('需要有效的主机地址')
        except ValueError:
            if not (1 <= len(a.host) <= 253 and not re.fullmatch('[.0-9]+', a.host)
                    and all(re.fullmatch('[a-zA-Z0-9](?:[-a-zA-Z0-9]{0,61}[a-zA-Z0-9])?', part)
                            for part in a.host.split('.'))):
                parser.error('需要 IPv4 地址或域名')
        if a.port is None:
            a.port = 17443
        if not 1024 <= a.port <= 65535 or a.port in (5037, 5038, 18182, 18194) or 18200 <= a.port <= 49999:
            parser.error('请使用可用的非特权端口，例如 17443')
    return a


def binder_available():
    return (Path('/dev/binder').is_char_device() or Path('/sys/module/binder_linux').exists()
            or 'binder' in Path('/proc/filesystems').read_text().split()
            or available('modinfo', 'binder_linux'))


def dependencies(args):
    check(sys.version_info >= (3, 10), '需要系统 Python 3.10 或更高版本')
    if args.host or CREDENTIAL.exists():
        check(int(output('systemctl', '--version').split()[1]) >= 247, '公网服务需要 systemd 247 或更高版本')
    apt = shutil.which('apt-get')
    packages = []
    for cmd, pkg in [('docker', 'docker.io' if apt else 'moby-engine'), (NODE, 'nodejs'),
                     ('adb', 'adb' if apt else 'android-tools'), ('openssl', 'openssl'),
                     ('modprobe', 'kmod'), ('mount', 'mount' if apt else 'util-linux')]:
        if not shutil.which(cmd):
            packages.append(pkg)
    missing_binder = not binder_available()
    if args.host and not args.relay_only and not shutil.which('ip'):
        packages.append('iproute2' if apt else 'iproute')
    extra = 'linux-modules-extra-' + platform.release() if apt else 'kernel-modules-extra-' + platform.release()
    if (packages or missing_binder) and not args.no_deps and not args.check:
        if apt:
            os.environ['DEBIAN_FRONTEND'] = 'noninteractive'
            run('apt-get', 'update')
            if missing_binder and available('apt-cache', 'show', extra):
                packages.append(extra)
            if packages:
                run('apt-get', 'install', '-y', '--no-install-recommends', *packages)
        elif shutil.which('dnf'):
            if missing_binder and available('dnf', 'list', '--available', extra):
                packages.append(extra)
            if packages:
                run('dnf', 'install', '-y', *packages)
        else:
            raise RuntimeError('当前发行版需预装依赖和 Binder。缺少 ' + ', '.join(packages))
    else:
        if missing_binder:
            packages.append(extra + ' 或带有 Binder 的内核')
        check(not packages, '缺少依赖 ' + ', '.join(packages))
    check(binder_available(), '当前内核不支持 Binder，请使用含 binder_linux 的内核或安装 ' + extra)
    check(int(output(NODE, '-p', 'process.versions.node.split(".")[0]')) >= 18,
          '需要 Node.js 18 或更高版本，请在 /usr/bin/node 安装受支持的版本')
    check(available('adb', 'version'), '无法运行 Android platform-tools 中的 adb')
    if args.check:
        check(available(*DOCKER, 'info'), 'Docker 未启动或当前用户无权访问 /var/run/docker.sock')
        return
    if not available(*DOCKER, 'info'):
        run('systemctl', 'start', 'docker.service')
    configure_docker_environment()
    version = output(*DOCKER, 'version', '--format', '{{.Server.Version}}')
    check(available(*DOCKER, 'info'), '请检查本机 Docker Engine')
    if int(version.split('.')[0]) < 28:
        print('建议升级到 Docker 28 以上，旧版本在同一二层网络可能暴露映射到回环地址的端口。')


def configure_docker_environment():
    """Load netfilter modules needed by Docker 29 on Linux 7+ and add China mirrors if Hub is unreachable."""
    if platform.system() != 'Linux' or os.geteuid() != 0:
        return
    need_restart = False
    # 1. On Linux 7.x + Docker 29 (e.g. Ubuntu 26.04), ensure xt_tcpudp / nft_compat / nat modules
    #    are loaded so Docker bridge port-forwarding rules succeed on first container start.
    netfilter_mods = ('xt_tcpudp', 'xt_nat', 'xt_MASQUERADE', 'xt_addrtype', 'xt_conntrack',
                      'nf_nat', 'nf_conntrack', 'nf_tables', 'nft_compat', 'nft_chain_nat', 'nft_fib_ipv4')
    loaded_mods = []
    for mod in netfilter_mods:
        if subprocess.run(['modprobe', mod], capture_output=True).returncode == 0:
            loaded_mods.append(mod)
    if loaded_mods and Path('/etc/modules-load.d').is_dir():
        try:
            Path('/etc/modules-load.d/kiloray-netfilter.conf').write_text('\n'.join(loaded_mods) + '\n')
        except OSError:
            pass
    subprocess.run(['modprobe', 'mac80211_hwsim', 'radios=16'], capture_output=True)
    # 2. If Docker Hub is unreachable from this host, configure fallback registry mirrors.
    daemon_path = Path('/etc/docker/daemon.json')
    try:
        cfg = json.loads(daemon_path.read_text()) if daemon_path.is_file() else {}
    except (OSError, ValueError):
        cfg = {}
    if isinstance(cfg, dict) and not cfg.get('registry-mirrors'):
        reachable = False
        try:
            with socket.create_connection(('registry-1.docker.io', 443), timeout=3):
                reachable = True
        except OSError:
            reachable = False
        if not reachable:
            cfg['registry-mirrors'] = list(DOCKER_MIRRORS)
            daemon_path.parent.mkdir(parents=True, exist_ok=True)
            daemon_path.write_text(json.dumps(cfg, indent=2) + '\n')
            print('检测到直连 Docker Hub 超时，已自动配置国内镜像加速源。', flush=True)
            need_restart = True
    if need_restart:
        run('systemctl', 'restart', 'docker.service')
    setup_virtual_wifi()


def setup_virtual_wifi():
    """Best-effort setup of host mac80211_hwsim virtual AP (KILORAY-5G) + DHCP for cloud phones."""
    if platform.system() != 'Linux' or os.geteuid() != 0:
        return
    try:
        if Path('/etc/modprobe.d').is_dir():
            Path('/etc/modprobe.d/kiloray-wifi.conf').write_text('options mac80211_hwsim radios=16\n')
        if Path('/etc/modules-load.d').is_dir():
            Path('/etc/modules-load.d/kiloray-wifi.conf').write_text('mac80211_hwsim\n')
    except OSError:
        pass
    if not any(Path('/sys/class/ieee80211').glob('phy*')):
        if subprocess.run(['modprobe', 'mac80211_hwsim', 'radios=16'], capture_output=True).returncode != 0:
            return
    if not any(Path('/sys/class/ieee80211').glob('phy*')):
        return
    missing = [pkg for pkg in ('iw', 'hostapd', 'dnsmasq') if not shutil.which(pkg)]
    if missing:
        if shutil.which('apt-get'):
            subprocess.run(['apt-get', 'install', '-y', '-qq', *missing],
                           env={**os.environ, 'DEBIAN_FRONTEND': 'noninteractive'},
                           capture_output=True)
        elif shutil.which('dnf'):
            subprocess.run(['dnf', 'install', '-y', '-q', *missing], capture_output=True)
    if not (shutil.which('iw') and shutil.which('hostapd') and shutil.which('dnsmasq')):
        return
    lib_dir = Path('/usr/local/lib/kiloray')
    lib_dir.mkdir(parents=True, exist_ok=True)
    ap_script = lib_dir / 'wifi-ap.sh'
    ap_script.write_text('''#!/usr/bin/env bash
set -euo pipefail
modprobe mac80211_hwsim radios=16 2>/dev/null || true
AP_PHY=$(ls /sys/class/ieee80211 2>/dev/null | sort -V | head -n1 || true)
if [[ -z "$AP_PHY" || ! -d "/sys/class/ieee80211/$AP_PHY/device/net" ]]; then
  exit 0
fi
for pidf in /run/kiloray-wifi-hostapd.pid /run/kiloray-wifi-dnsmasq.pid; do
  if [[ -f "$pidf" ]]; then
    kill "$(cat "$pidf")" 2>/dev/null || true
    rm -f "$pidf"
  fi
done
systemctl stop hostapd dnsmasq 2>/dev/null || true
AP_IF=$(ls "/sys/class/ieee80211/$AP_PHY/device/net" 2>/dev/null | head -n1 || true)
[[ -n "$AP_IF" ]] || exit 0
echo "$AP_PHY" > /run/kiloray-wifi-ap.phy
ip link show kiloray-wifi0 >/dev/null 2>&1 || ip link add name kiloray-wifi0 type bridge
ip addr replace 10.188.0.1/24 dev kiloray-wifi0
ip link set kiloray-wifi0 up
sysctl -w net.ipv4.ip_forward=1 >/dev/null 2>&1 || true
iptables -t nat -C POSTROUTING -s 10.188.0.0/24 ! -o kiloray-wifi0 -j MASQUERADE 2>/dev/null || \\
  iptables -t nat -A POSTROUTING -s 10.188.0.0/24 ! -o kiloray-wifi0 -j MASQUERADE
iptables -C FORWARD -i kiloray-wifi0 -j ACCEPT 2>/dev/null || iptables -A FORWARD -i kiloray-wifi0 -j ACCEPT
iptables -C FORWARD -o kiloray-wifi0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || \\
  iptables -A FORWARD -o kiloray-wifi0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
ip link set "$AP_IF" down 2>/dev/null || true
cat > /run/kiloray-wifi-hostapd.conf <<EOF
interface=$AP_IF
bridge=kiloray-wifi0
driver=nl80211
ssid=KILORAY-5G
hw_mode=g
channel=6
wmm_enabled=1
auth_algs=1
ignore_broadcast_ssid=0
EOF
hostapd -B -P /run/kiloray-wifi-hostapd.pid /run/kiloray-wifi-hostapd.conf
sleep 1
dnsmasq --port=0 --interface=kiloray-wifi0 --bind-interfaces \\
  --dhcp-range=10.188.0.10,10.188.0.250,255.255.255.0,12h \\
  --dhcp-option=option:router,10.188.0.1 \\
  --dhcp-option=option:dns-server,223.5.5.5,8.8.8.8 \\
  --pid-file=/run/kiloray-wifi-dnsmasq.pid \\
  --dhcp-leasefile=/run/kiloray-wifi.leases
''')
    ap_script.chmod(0o755)
    unit = Path('/etc/systemd/system/kiloray-wifi.service')
    unit.write_text('''[Unit]
Description=KILORAY Virtual Wi-Fi AP (mac80211_hwsim)
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/lib/kiloray/wifi-ap.sh

[Install]
WantedBy=multi-user.target
''')
    subprocess.run(['systemctl', 'daemon-reload'], capture_output=True)
    subprocess.run(['systemctl', 'enable', '--now', 'kiloray-wifi.service'], capture_output=True)
    print('已启用宿主机虚拟 Wi-Fi 热点（KILORAY-5G）。', flush=True)


def install_dir(path, mode):
    path.mkdir(mode=mode, exist_ok=True, parents=True)
    check(not path.is_symlink() and path.stat().st_uid == os.geteuid()
          and not (path.stat().st_mode & 0o022), '目录所有权或权限异常 ' + str(path))


def stage():
    # Copy only checksummed files, never the caller's state, secrets or symlinks.
    manifest = (PACKAGE / 'SHA256SUMS').read_bytes()
    for path in (STATE, STATE / 'linux-runtime', STATE / 'tmp'):
        install_dir(path, 0o700)
    releases = PREFIX / 'releases'
    for path in (PREFIX, releases):
        install_dir(path, 0o755)
    release = releases / hashlib.sha256(manifest).hexdigest()[:24]
    with tempfile.TemporaryDirectory(dir=releases, prefix='.staging-') as tmp:
        root = Path(tmp)
        for line in manifest.decode().splitlines():
            entry = re.fullmatch(r'([a-f0-9]{64}) [ *](.+)', line)
            check(entry, '文件校验清单格式错误')
            name = Path(entry[2])
            check(name.parts and not name.is_absolute() and '..' not in name.parts
                  and name.parts[0] not in ('state', '.git', 'SHA256SUMS'), '无效的发布包路径')
            src, dst = PACKAGE / name, root / name
            check(src.resolve() == src and src.is_file() and not dst.exists(), '无效或重复的发布包文件')
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            check(hashlib.sha256(dst.read_bytes()).hexdigest() == entry[1], '文件校验失败 ' + str(name))
            executable = (name.suffix == '.sh' or name.name in ('kiloray', 'curl')
                          or str(name) in HAL_PROGRAMS or str(name) in ARM64_HAL_PROGRAMS)
            dst.chmod(0o755 if executable else 0o644)
        for required in (*HAL_PROGRAMS, 'KILORAY-RELEASE', 'project_layout.py', 'camera_api.py', 'server.py', 'host_services.py', 'public-gateway.cjs',
                         'plugin_format.py', 'plugin_registry.py', 'plugin-sdk/signature.cjs', 'deploy/linux/plugin_cli.py',
                         'deploy/linux/kiloray', 'deploy/linux/kernel.py', 'deploy/linux/pair.py',
                         'deploy/linux/image.py', 'deploy/linux/installer.py', 'resources/scrcpy/scrcpy-server',
                         'android_images.py', 'digitalis.py', 'resources/redroid-images.json',
                         'build-x86-arm-image.py', 'verify-x86-translation.py',
                         'resources/translation-probe/Arm64Probe.apk',
                         'resources/translation/com.android.runtime-15581820.apex',
                         'resources/translation/digitalis-prebuilts-android16-2026-11-23-246557a3.tar.gz',
                         'node_modules/ws/package.json', *('deploy/linux/' + f for f in (*SERVICES, KERNEL, RELAY))):
            check((root / required).is_file(), '发布包缺少 ' + required)
        (root / 'SHA256SUMS').write_bytes(manifest)
        (root / 'state').symlink_to(STATE, target_is_directory=True)
        root.chmod(0o755)
        if release.exists():
            check(not release.is_symlink() and (release / 'SHA256SUMS').read_bytes() == manifest
                  and (release / 'state').resolve() == STATE, '既有部署目录冲突')
            run('sha256sum', '--check', '--status', 'SHA256SUMS', cwd=release)
            # Checksums alone cannot detect lost executable bits on a repeat install.
            for name in (*HAL_PROGRAMS, *ARM64_HAL_PROGRAMS):
                program = release / name
                if name in ARM64_HAL_PROGRAMS and not program.exists():
                    continue
                check(program.resolve() == program and program.is_file(), '既有服务路径异常 ' + name)
                if program.stat().st_mode & 0o7777 != 0o755:
                    program.chmod(0o755)
        else:
            root.rename(release)
    return release


def link(path, target):
    new = path.with_name('.' + path.name + '.next')
    new.unlink(missing_ok=True)
    new.symlink_to(target)
    os.replace(new, path)


def pair(action, *args):
    run(PYTHON, '-IB', 'deploy/linux/pair.py', action, *args, cwd=CURRENT)


def api(port, path):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=6)
    try:
        conn.request('GET', path)
        result = json.load(conn.getresponse())
        check(result['code'] == 200, '本机管理服务响应异常')
        return result['data']
    finally:
        conn.close()


def public_ready():
    credential = json.loads(CREDENTIAL.read_text())
    context = ssl.create_default_context(cadata=credential['cert'])
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    # Check both paths locally. Never trust DNS or send credentials to an unverified peer.
    for authenticated in (False, True):
        with socket.create_connection(('127.0.0.1', credential['port']), timeout=8) as raw:
            with context.wrap_socket(raw, server_hostname=credential['host']) as conn:
                check(conn.getpeercert(binary_form=True) == ssl.PEM_cert_to_DER_cert(credential['cert']),
                      '服务证书不匹配')
                auth = 'Authorization: Bearer ' + credential['token'] + '\r\n' if authenticated else ''
                conn.sendall(('GET /replica/version HTTP/1.1\r\nHost: localhost\r\n' +
                              auth + 'Connection: close\r\n\r\n').encode('ascii'))
                response = http.client.HTTPResponse(conn)
                response.begin()
                if authenticated:
                    check(response.status == 200 and json.load(response)['code'] == 200, '配对凭据无法访问服务')
                else:
                    check(response.status == 401, '公网入口未拒绝未认证连接')
    if credential.get('lan_network') and not credential.get('relay_only'):
        discovery_ready(credential)


def discovery_ready(credential):
    nonce = secrets.token_hex(16)
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(credential['cert'])).hexdigest()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.settimeout(2)
        probe.connect((credential['host'], 7678))
        probe.send(f'KILORAY/1? {nonce}'.encode())
        check(probe.recv(256) == f"KILORAY/1! {nonce} {credential['port']} {digest}".encode(),
              'UDP 7678 发现应答与 HTTPS 配置不符')


def ready(public):
    heartbeat = api(18194, '/v1/heartbeat')
    detail = api(18182, '/replica/version')
    manager = json.loads((STATE / 'host-services.json').read_text())
    check(heartbeat['docker_status'] is True, 'Docker 尚未就绪')
    check(heartbeat['runtime']['pid'] == detail['upstream_runtime']['pid'] == mainpid(SERVICES[0])
          and manager['pid'] == mainpid(SERVICES[1])
          and detail['runtime']['pid'] == manager['children']['gateway']['pid'], '服务身份不符')
    if public:
        check(mainpid(SERVICES[2]) > 0, '公网服务未启动')
        public_ready()


def mainpid(service):
    return int(output('systemctl', 'show', '--value', '-p', 'MainPID', service))


def wait_ready(public):
    deadline = time.monotonic() + 45
    while True:
        try:
            ready(public)
            return
        except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, http.client.HTTPException):
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)


def idle():
    db = STATE / 'linux-runtime/state.sqlite'
    if db.exists():
        with contextlib.closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as conn:
            check(not conn.execute("SELECT 1 FROM tasks WHERE status IN ('pending','running') LIMIT 1").fetchone(),
                  '请等待备份或恢复任务结束')
    images_lock = db.parent / 'images.lock'
    if images_lock.exists():
        with images_lock.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)


def write_atomic(path, data, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        os.fchmod(f.fileno(), mode)
    os.replace(f.name, path)


def activate(release, args):
    old = CURRENT.resolve() if CURRENT.is_symlink() else None
    check((old is None and not CURRENT.exists()) or (old and old.parent == PREFIX / 'releases' and old.is_dir()),
          '安装目录冲突，无法确认原有版本')
    cli_target = CURRENT / 'deploy/linux/kiloray'
    check(not os.path.lexists(CLI) or (CLI.is_symlink() and CLI.readlink() == cli_target), 'kiloray 命令已被占用')
    unit_paths = [UNITS / unit for unit in (*SERVICES, KERNEL, RELAY)]
    check(all(not p.is_symlink() and (not p.exists() or old) for p in unit_paths), '同名服务已存在')
    if args.host and (CREDENTIAL.parent / 'relay.json').exists():
        meta = json.loads((CREDENTIAL.parent / 'relay.json').read_text())
        if (meta['host'], meta['local_port']) != (args.host, args.port):
            check(not available('systemctl', 'is-active', '--quiet', RELAY)
                  and not available('systemctl', 'is-enabled', '--quiet', RELAY),
                  '变更配对地址前请先关闭 FRP 连接')
    enabled = [s for s in SERVICES if old and available('systemctl', 'is-enabled', '--quiet', s)]
    active = [s for s in SERVICES if old and available('systemctl', 'is-active', '--quiet', s)]
    public = bool(args.host or SERVICES[2] in enabled or SERVICES[2] in active)
    services = SERVICES if public else SERVICES[:2]
    idle()
    saved = {}
    try:
        if old and active:
            run('systemctl', 'stop', *reversed(active))
        for path in [*unit_paths, CREDENTIAL, STATE / 'linux-runtime/images.json']:
            check(not path.is_symlink(), '配置文件不能是符号链接')
            saved[path] = path.read_bytes() if path.exists() else None
        options = ['--no-pull'] if args.no_pull else []
        if args.android:
            options.extend(['--android', args.android])
        if args.arm_translation != 'auto':
            options.extend(['--arm-translation', args.arm_translation])
        try:
            run(PYTHON, '-B', 'deploy/linux/image.py', *options, cwd=release)
        except subprocess.CalledProcessError:
            if not args.with_ashmem and not Path('/dev/ashmem').exists() and (release / 'deploy/linux/ashmem.sh').is_file():
                print('检测到镜像需要 /dev/ashmem，正在自动安装 DKMS 兼容模块并重试…', flush=True)
                run('bash', str(release / 'deploy/linux/ashmem.sh'), cwd=release)
                run(PYTHON, '-B', 'deploy/linux/image.py', *options, cwd=release)
            else:
                raise
        for path in unit_paths:
            unit = (release / 'deploy/linux' / path.name).read_bytes()
            write_atomic(path, unit.replace(b'/usr/bin/python3 ', os.fsencode(PYTHON) + b' '), 0o644)
        link(CURRENT, release)
        if args.host:
            install_dir(CREDENTIAL.parent, 0o700)
            mode = ['--relay-only'] if args.relay_only else ['--direct'] if args.direct else []
            pair('init', '--host', args.host, '--port', str(args.port), *mode)
        run('systemctl', 'daemon-reload')
        run('systemctl', 'enable', *services)
        run('systemctl', 'start', *services)
        wait_ready(public)
        CLI.parent.mkdir(exist_ok=True, parents=True)
        link(CLI, cli_target)
    except BaseException:
        print('部署未完成，恢复原服务和配置。')
        if CURRENT.is_symlink() and CURRENT.resolve() == release:
            available('systemctl', 'stop', *reversed(services))
            for s in services:
                if s not in enabled:
                    available('systemctl', 'disable', s)
            if old:
                link(CURRENT, old)
            else:
                CURRENT.unlink()
        for path, previous in saved.items():
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                write_atomic(path, previous, 0o644 if path in unit_paths else 0o600)
        run('systemctl', 'daemon-reload')
        if active:
            run('systemctl', 'start', *active)
        raise
    print('KILORAY 部署完成。使用 sudo kiloray status 查看本机运行状态。')
    if args.host:
        print('直连时仅放行配对端口。仅中继模式无需开放本机端口。配对码仅供可信管理员使用。')
        if not os.getenv('KILORAY_HIDE_PAIR'):
            pair('show')
        else:
            print('请通过 sudo kiloray pair 查看配对码。')


def admin(action):
    check(PACKAGE == CURRENT.resolve(), '请使用安装后的 kiloray 命令')
    public = available('systemctl', 'is-enabled', '--quiet', SERVICES[2])
    if action in ('rotate', 'pair'):
        check(public, '尚未开启公网服务，请使用 --host 安装')
        if action == 'rotate':
            pair('rotate')
            run('systemctl', 'restart', SERVICES[2])
            wait_ready(True)
        pair('show')
    else:
        if action == 'restart':
            idle()
            run('systemctl', 'restart', *(SERVICES if public else SERVICES[:2]))
            wait_ready(public)
        else:
            ready(public)
        print('本机服务正常。' + ('公网入口已通过本地 TLS 检查。' if public else '未启用公网入口。'))


def prepare_kernel(release, args):
    run(PYTHON, '-IBu', 'deploy/linux/kernel.py', cwd=release)
    if args.with_ashmem and not Path('/dev/ashmem').is_char_device():
        run('/bin/bash', 'deploy/linux/ashmem.sh', *(['--no-deps'] if args.no_deps else []), cwd=release)


def allow_port(source, port, protocol):
    rule = (f'rule family="ipv4" source address="{source}" '
            f'port port="{port}" protocol="{protocol}" accept')
    for options in ([], ['--permanent']):
        if not available('firewall-cmd', *options, '--query-rich-rule=' + rule):
            run('firewall-cmd', *options, '--add-rich-rule=' + rule)
    print(f'已为 {source} 放行 {protocol.upper()} {port}。')


def open_client(args):
    if args.allow_client:
        allow_port(f'{args.allow_client}/32', args.port, 'tcp')
    if args.host and CREDENTIAL.exists():
        config = json.loads(CREDENTIAL.read_text())
        network = config.get('lan_network')
        if network and not config.get('relay_only'):
            print(f'局域网发现已验证，客户端可扫描 {config["host"]}。')
            if args.allow_client or available('firewall-cmd', '--state'):
                allow_port(f'{args.allow_client}/32' if args.allow_client else network, 7678, 'udp')
            else:
                print('如有外部防火墙，请为局域网客户端放行 UDP 7678 和配对端口。')


def schedule_resume(release, argv):
    unit = UNITS / 'kiloray-resume.service'
    script = STATE / 'resume.sh'
    kernel = '/boot/vmlinuz-' + platform.release()
    check(not CURRENT.exists() and not os.path.lexists(unit) and not os.path.lexists(script)
          and output('grubby', '--default-kernel') == kernel
          and not output(*DOCKER, 'ps', '-q'), '已有部署、待续任务、运行中的容器或默认内核不匹配，未重启')
    # Re-enter via the checksummed release. Drop reboot permission before the first reboot.
    command = shlex.join(['/bin/bash', 'deploy/linux/install.sh', *(a for a in argv if a != '--reboot-if-needed')])
    write_atomic(script, ('set -eu\nsystemctl disable kiloray-resume.service\n'
                          'rm -f /etc/systemd/system/kiloray-resume.service /var/lib/kiloray/resume.sh\n'
                          'systemctl daemon-reload\nexec ' + command + '\n').encode(), 0o600)
    write_atomic(unit, f"""[Unit]
Description=Finish KILORAY installation after enabling PSI
Wants=network-online.target docker.service
After=network-online.target docker.service firewalld.service
[Service]
Type=oneshot
WorkingDirectory={release}
Environment=KILORAY_HIDE_PAIR=1
ExecStart=/bin/bash {script}
TimeoutStartSec=3600
[Install]
WantedBy=multi-user.target
""".encode(), 0o644)
    try:
        run('systemctl', 'daemon-reload')
        run('systemctl', 'enable', unit.name)
        run('grubby', '--update-kernel=' + kernel, '--args=psi=1')
        print('正在启用 PSI 并重启。重连后用 journalctl -fu kiloray-resume 跟踪，完成后用 sudo kiloray pair 配对。', flush=True)
        run('systemctl', 'reboot')
    except BaseException:
        available('systemctl', 'disable', unit.name)
        unit.unlink(missing_ok=True)
        script.unlink(missing_ok=True)
        raise


def main(argv):
    args = parse(argv)
    check(sys.platform == 'linux' and platform.machine() in ('x86_64', 'aarch64'), '需要 ARM64 或 x86_64 Linux')
    if args.check:
        if args.el9:
            run('/bin/bash', 'deploy/linux/el9/setup.sh', 'check', cwd=PACKAGE)
        dependencies(args)
        print('本机依赖检查通过，Android 可用性仍需实际开机验证。')
        return
    check(os.geteuid() == 0, '请用 sudo 运行')
    os.umask(0o022)
    with open('/run/kiloray-install.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.admin:
            return admin(args.admin)
        if args.el9:
            run('/bin/bash', 'deploy/linux/el9/setup.sh', 'guard', cwd=PACKAGE)
            if PYTHON != '/usr/bin/python3.11':
                if not Path('/usr/bin/python3.11').exists() and not args.no_deps:
                    run('dnf', '-y', 'install', 'python3.11')
                os.execv('/usr/bin/python3.11', ['/usr/bin/python3.11', '-IBu', __file__, *argv])
        if args.allow_client:
            check(available('firewall-cmd', '--state'), '未运行 firewalld，无法按来源地址放行')
        print('[1/4] 校验部署文件')
        release = stage()
        print('[2/4] 检查系统依赖')
        if args.el9:
            run('/bin/bash', 'deploy/linux/el9/setup.sh', 'check' if args.no_deps else 'prepare', cwd=release)
            if not Path('/proc/pressure/memory').exists():
                check(args.reboot_if_needed, '内核缺少 PSI，首次安装可加 --reboot-if-needed 启用并自动续装')
                return schedule_resume(release, argv)
        dependencies(args)
        run(NODE, '-e', "require('ws')", cwd=release)
        print('[3/4] 准备 Android 内核设备')
        prepare_kernel(release, args)
        print('[4/4] 准备镜像，启用并核验服务')
        activate(release, args)
        if args.host:
            open_client(args)


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except BlockingIOError:
        sys.exit('已有安装或镜像操作正在运行，请稍后再试。')
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError, http.client.HTTPException) as exc:
        sys.exit(f'KILORAY 部署或检查失败。{exc}')
