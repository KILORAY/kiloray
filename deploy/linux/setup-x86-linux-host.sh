#!/bin/bash
# Compatibility entry point. Use the same verified installer as the desktop.
set -euo pipefail
cd -- "$(dirname -- "$0")/../.."
# From macOS or another workstation, stream the exact desktop installer over
# one authenticated SSH connection. Use only validated IPv4 literals and flags.
if [[ ${1:-} == --ssh ]]; then
  host=${2:-}
  [[ $host =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || { echo '需要目标主机 IPv4'; exit 2; }
  for octet in ${host//./ }; do
    (( 10#$octet <= 255 )) && [[ $octet == "$((10#$octet))" ]] || { echo 'IPv4 地址无效'; exit 2; }
  done
  shift 2
  flags=''
  for arg in "$@"; do
    case "$arg" in
      --el9|--check|--no-pull|--no-deps|--reboot-if-needed|--with-ashmem|--with-virtual-wifi) flags+=" $arg" ;;
      *) echo '支持 --el9 --reboot-if-needed --check --no-pull --no-deps --with-ashmem --with-virtual-wifi'; exit 2 ;;
    esac
  done
  file=desktop/artifacts/linux/kiloray-linux.run
  if [[ -f deploy/linux/package.py ]]; then python3 -B deploy/linux/package.py; fi
  [[ -s $file && -s $file.sha256 ]] || { echo '找不到 Linux 安装包和校验文件'; exit 1; }
  digest=$(awk 'NR == 1 {print $1}' "$file.sha256")
  [[ $digest =~ ^[a-f0-9]{64}$ ]] || exit 1
  echo "通过 SSH 上传到 root@${host}，安装时为 SSH 来源放行配对端口，直连内网 IPv4 同时启用 UDP 7678 扫描。"
  exec ssh -T "root@$host" "set -eu
    umask 077
    work=\$(mktemp -d /tmp/kiloray-upload.XXXXXXXX)
    trap 'rm -rf -- \"\$work\"' EXIT
    cd \"\$work\"
    cat > kiloray-linux.run
    echo '$digest  kiloray-linux.run' | sha256sum -c -
    bash ./kiloray-linux.run --arm-translation required --host '$host' --allow-client \"\${SSH_CONNECTION%% *}\"$flags" < "$file"
fi

if [[ "$(uname -s)" != Linux || "$(uname -m)" != x86_64 ]]; then
  echo '请在 x86_64 Linux 主机上运行。' >&2
  exit 1
fi
if [[ -s KILORAY-RELEASE && -s SHA256SUMS ]]; then
  entry=deploy/linux/install.sh
elif [[ -s desktop/artifacts/linux/kiloray-linux.run ]]; then
  entry=desktop/artifacts/linux/kiloray-linux.run
else
  echo '请从 KILORAY 导出 Linux 安装包，或运行 python3 deploy/linux/package.py 生成。' >&2
  exit 1
fi
if (( EUID == 0 )); then exec bash "$entry" --arm-translation required "$@"; fi
exec sudo bash "$entry" --arm-translation required "$@"
