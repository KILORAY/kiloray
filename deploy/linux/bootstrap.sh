#!/bin/bash
# After packaging, run: bash deploy/linux/bootstrap.sh --build v1.0.0
# Publish desktop/artifacts/linux/{bootstrap.sh,kiloray-linux.run} together.
set -euo pipefail
unset CDPATH BASH_ENV ENV
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin
release=''
digest=''

fail() { printf 'KILORAY  %s\n' "$1" >&2; exit 1; }
sha256() {
  if command -v sha256sum >/dev/null; then sha256sum < "$1"
  else shasum -a 256 < "$1"; fi | awk '{print $1}'
}

# Only the source template can build a release. Never trust checksums supplied
# by the install environment, or follow "latest" again after selecting a tag.
if [[ -z $release && -z $digest ]]; then
  [[ $# == 2 && $1 == --build ]] ||
    fail '请使用 GitHub Release 中的 bootstrap.sh。构建命令为 bash deploy/linux/bootstrap.sh --build 版本标签'
  [[ $2 =~ ^[a-zA-Z0-9][a-zA-Z0-9._+-]{0,95}$ ]] || fail '版本标签无效'
  out=$(cd -- "$(dirname -- "$0")/../../desktop/artifacts/linux" && pwd -P)
  [[ -s "$out/kiloray-linux.run" ]] || fail '请先生成 kiloray-linux.run'
  sum=$(sha256 "$out/kiloray-linux.run")
  [[ $sum =~ ^[a-f0-9]{64}$ ]] || fail '安装包校验值无效'
  tmp=$(mktemp "$out/.bootstrap.XXXXXXXX")
  trap 'rm -f -- "$tmp"' EXIT
  sed -e "s/^release=''$/release='$2'/" -e "s/^digest=''$/digest='$sum'/" "$0" > "$tmp"
  /bin/bash -n "$tmp"
  chmod 755 "$tmp"
  mv -f -- "$tmp" "$out/bootstrap.sh"
  printf '%s\n' "$out/bootstrap.sh"
  exit 0
fi

# Offer only private broadcast addresses. Docker networks and point-to-point
# links do not advertise discovery to a desktop on the physical LAN.
lan_hosts() {
  command -v ip >/dev/null || return 0
  ip -o -4 address show up scope global 2>/dev/null | awk '
    $2 !~ /^(lo$|docker|br-|virbr|veth|podman|cni|flannel|tun|tap|wg)/ && $3=="inet" && $5=="brd" {
      split($4, a, "/"); split(a[1], b, ".")
      if (a[2] <= 30 && ((b[1]==10 && a[2]>=8) ||
          (b[1]==172 && b[2]>=16 && b[2]<=31 && a[2]>=12) ||
          (b[1]==192 && b[2]==168 && a[2]>=16)) && !seen[a[1]]++) print a[1]
    }' || :
}

install_release() {
  [[ $release =~ ^[a-zA-Z0-9][a-zA-Z0-9._+-]{0,95}$ && $digest =~ ^[a-f0-9]{64}$ ]] ||
    fail '发布信息无效'
  [[ $(uname -s) == Linux ]] || fail '请在目标 Linux 主机上执行'
  case "$(uname -m)" in x86_64|aarch64) ;; *) fail '需要 x86_64 或 ARM64 主机' ;; esac
  local arg check=false el9=false upgrade=false
  for arg in "$@"; do
    case "$arg" in
      --check|--help|-h) check=true ;;
      --el9) el9=true ;;
      --admin|--admin=*) fail '请使用本机 kiloray 管理命令' ;;
    esac
  done
  if ! "$check" && (( EUID != 0 )); then fail '请用 sudo 或 root 运行安装命令'; fi
  if [[ -e /opt/kiloray/current || -L /opt/kiloray/current || -e /etc/kiloray/public.json ]]; then
    upgrade=true
  fi

  umask 077
  work=$(mktemp -d /tmp/kiloray-bootstrap.XXXXXXXX)
  trap 'rm -rf -- "$work"' EXIT
  local file="$work/kiloray-linux.run"
  printf 'KILORAY %s · 正在下载 Linux 安装包…\n' "$release"
  curl -q --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
    --retry 3 --connect-timeout 15 --max-time 900 --max-filesize 536870912 \
    --output "$file" "https://github.com/KILORAY/kiloray/releases/download/$release/kiloray-linux.run" \
    </dev/null || fail '下载失败，未运行安装包'
  [[ -s $file && $(sha256 "$file") == "$digest" ]] || fail 'SHA-256 校验失败，未运行安装包'

  if (( $# == 0 )); then
    # Suppress the package’s second set of interactive prompts. "auto" is the
    # installer default and leaves existing image profiles intact on upgrades.
    set -- --arm-translation auto
    if ! "$upgrade" && [[ -t 0 && -t 1 ]]; then
      local host addr n=0
      local -a choices=()
      printf '填写地址将启用 HTTPS 配对服务，请仅允许可信客户端访问。\n'
      while IFS= read -r addr; do
        n=$((n + 1))
        choices[n]=$addr
        printf '  %s) %s\n' "$n" "$addr"
      done < <(lan_hosts)
      read -r -p '主机地址（输入序号、IPv4 或域名，回车仅本机）  ' host || fail '安装已取消'
      if [[ $host =~ ^[0-9]+$ ]]; then
        [[ $host =~ ^[1-9][0-9]{0,4}$ && $host -le $n ]] || fail '地址序号无效'
        host=${choices[host]}
      fi
      if [[ -n $host ]]; then set -- "$@" --host "$host"; fi
    fi
  fi

  # --el9 implies a fresh Android 16 translation build. The installed kernel
  # service already verifies EL9 drivers on a routine upgrade.
  if ! "$el9" && { ! "$upgrade" || "$check"; } && [[ $(uname -m) == x86_64 &&
      -r /etc/centos-release && $(< /etc/centos-release) == 'CentOS Stream release 9' ]]; then
    printf '使用 CentOS Stream 9 专用驱动和 SELinux 策略。\n'
    set -- "$@" --el9
  fi
  KILORAY_HIDE_PAIR=1 /bin/bash "$file" "$@"
}

install_release "$@"
