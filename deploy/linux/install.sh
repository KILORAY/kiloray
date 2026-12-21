#!/bin/bash
# Entry point for the verified, extracted KILORAY server release.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin
unset PYTHONHOME PYTHONPATH NODE_PATH NODE_OPTIONS DOCKER_CONTEXT DOCKER_HOST DOCKER_TLS_VERIFY
cd -- "$(dirname -- "$0")/../.."

fail() { printf 'KILORAY  %s\n' "$*" >&2; exit 1; }
readonly_check=false
no_deps=false
for arg in "$@"; do
  case "$arg" in
    -h|--help)
      printf '%s\n' 'sudo bash deploy/linux/install.sh [--host IP或域名] [--port 17443] [--relay-only|--direct] [--with-ashmem] [--with-virtual-wifi] [--android 8.1|9|10|11|12|13|14|15|16] [--arm-translation auto|off|required] [--no-pull] [--no-deps] [--check]' \
        '首次省略 --host 只启动本机服务，升级保留已有公网设置。' \
        '--el9 适配 CentOS Stream 9 专用主机，安装外部驱动、SELinux 策略并要求 ARM64 实测通过。' \
        '--allow-client IPv4 为该客户端放行配对端口。--reboot-if-needed 允许 EL9 首装为 PSI 重启并续装。' \
        '--with-ashmem 仅在内核未提供 ashmem 设备时安装兼容模块。' \
        '首次默认 Android 16。x86_64 自动核验 ARM64 转译，off 跳过，required 要求通过。' \
        '--with-virtual-wifi 仅在专用主机上启用虚拟热点，需预装 iw、hostapd、dnsmasq、iptables、ip 和 nsenter。' \
        '--check 只读检查环境。--no-pull 不拉取镜像。--no-deps 不安装系统依赖。'
      exit 0 ;;
    --check) readonly_check=true ;;
    --no-deps) no_deps=true ;;
  esac
done
[[ "$(uname -s)" == Linux ]] || fail '请在目标 Linux 主机上运行安装包'
case "$(uname -m)" in
  aarch64|x86_64) ;;
  *) fail '需要 ARM64 或 x86_64 处理器' ;;
esac
[[ -d /run/systemd/system ]] && command -v systemctl >/dev/null || fail '需要由 systemd 管理的 Linux 主机'
if ! "$readonly_check" && (( EUID != 0 )); then fail '安装需要使用 sudo 或 root'; fi
[[ -s KILORAY-RELEASE && -s SHA256SUMS && -f deploy/linux/installer.py ]] ||
  fail '未找到完整的 KILORAY 发布包'
sha256sum --quiet --strict -c SHA256SUMS || fail '包内文件校验未通过'
if [[ ! -x /usr/bin/python3 ]]; then
  if "$readonly_check" || "$no_deps"; then fail '需要安装 Python 3.10 或更高版本'; fi
  if command -v apt-get >/dev/null; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y --no-install-recommends python3
  elif command -v dnf >/dev/null; then
    dnf install -y python3
  else
    fail '请先安装 Python 3.10 或更高版本'
  fi
fi
python=/usr/bin/python3
if [[ -x /usr/bin/python3.11 && -d /opt/kiloray/el9-v1 ]]; then python=/usr/bin/python3.11; fi
exec "$python" -IBu deploy/linux/installer.py "$@"
