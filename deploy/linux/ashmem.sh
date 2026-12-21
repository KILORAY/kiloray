#!/bin/bash
# This optional path is used only with --with-ashmem on a dedicated Linux host.
set -euo pipefail
[[ "$(uname -s)" == Linux && "$EUID" == 0 ]]
[[ ! -c /dev/ashmem ]] || exit 0
archive=deploy/linux/redroid-modules-1ec533f.tar.gz
printf '%s  %s\n' 074969e25a39aaacfdbac69f0a30c7b57dfef0dc4e8120f21770f867ecc53a43 "$archive" | sha256sum -c -
kernel=$(uname -r)
if modinfo ashmem_linux >/dev/null 2>&1; then
  echo '内核已有 ashmem_linux 但设备不可用。请检查模块加载和系统签名策略。' >&2
  exit 1
fi
if [[ "${1:-}" != --no-deps ]] && { ! command -v dkms >/dev/null || [[ ! -d /lib/modules/$kernel/build ]]; }; then
  if command -v apt-get >/dev/null; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y --no-install-recommends dkms build-essential "linux-headers-$kernel"
  elif command -v dnf >/dev/null; then
    dnf install -y dkms gcc make "kernel-devel-$kernel"
  fi
fi
command -v dkms >/dev/null && [[ -d /lib/modules/$kernel/build ]] || { echo '缺少 DKMS 或对应内核的开发包' >&2; exit 1; }
name=kiloray-ashmem
version=1.0.1ec533f
src=/usr/src/$name-$version
mkdir -p /usr/src
tmp=$(mktemp -d /usr/src/.kiloray-dkms.XXXXXXXX)
trap 'rm -rf -- "$tmp"' EXIT
tar -xzf "$archive" -C "$tmp" --strip-components=2 redroid-modules-1ec533fa82ecb2d34a45141a10fbc7b4d80c1d7a/ashmem
# Upstream's Makefile expects KDIR, including when DKMS targets a newer kernel.
cat > "$tmp/dkms.conf" <<'CONFIG'
PACKAGE_NAME="kiloray-ashmem"
PACKAGE_VERSION="1.0.1ec533f"
MAKE[0]="make all KDIR=/lib/modules/$kernelver/build"
CLEAN="make clean KDIR=/lib/modules/$kernelver/build"
BUILT_MODULE_NAME[0]="ashmem_linux"
DEST_MODULE_LOCATION[0]="/updates"
AUTOINSTALL="yes"
CONFIG
if [[ -e "$src" || -L "$src" ]]; then
  [[ ! -L "$src" ]] && diff -qr "$src" "$tmp" || { echo '已有内核模块源码不同，未覆盖' >&2; exit 1; }
else
  mv "$tmp" "$src"
fi
if [[ ! -e /var/lib/dkms/$name/$version/source ]]; then dkms add -m "$name" -v "$version"; fi
dkms install -m "$name" -v "$version" -k "$kernel"
modprobe ashmem_linux || { echo '请核对内核兼容性和模块签名策略' >&2; exit 1; }
test -c /dev/ashmem
