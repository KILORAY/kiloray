#!/bin/bash
# CentOS Stream 9 dedicated host. Never unload/replace an unknown kernel driver.
set -euo pipefail
umask 022
src=$PWD/deploy/linux/el9
kernel=$(uname -r)
modules=/lib/modules/$kernel/extra/kiloray
target=/opt/kiloray/el9-v1
fail() { echo "EL9  $*" >&2; exit 1; }
[[ "$kernel" == 5.14.0-775.el9.x86_64 && $(cat /etc/centos-release) == 'CentOS Stream release 9' ]] ||
  fail '仅验证了 CentOS Stream 9 的 5.14.0-775.el9.x86_64 内核'
[[ $(getenforce) == Enforcing ]] || fail '此方案需要 SELinux Enforcing'
[[ ! -f /sys/kernel/security/lockdown || $(cat /sys/kernel/security/lockdown) == *'[none]'* ]] ||
  fail '内核限制了外部模块，请使用受信任的已签名驱动'
declare -A versions=([binder_linux]=3436E9183A0EFC503788C04 [ashmem_linux]=44DF4657082C9B11C02036C)
missing=false
for mod in binder_linux ashmem_linux; do
  if [[ -d /sys/module/$mod ]]; then
    [[ $(cat "/sys/module/$mod/srcversion") == "${versions[$mod]}" ]] || fail "已加载其他 ${mod}，停止安装"
  fi
  if modinfo "$mod" >/dev/null 2>&1; then
    [[ $(modinfo -F filename "$mod") == "$modules/$mod.ko" &&
       $(modinfo -F srcversion "$mod") == "${versions[$mod]}" ]] || fail "已存在其他 ${mod}，停止安装"
  else
    missing=true
  fi
done
if [[ ${1:-} == guard ]]; then exit 0; fi
if [[ ${1:-} == boot ]]; then
  ! "$missing" && [[ -r /proc/pressure/memory ]] || fail 'EL9 驱动或 PSI 不可用'
  exit 0
fi
if [[ ${1:-} == check ]]; then
  ! "$missing" && [[ -c /dev/ashmem && -r /proc/pressure/memory && -s $target/libkiloray_filecon.so ]] ||
    fail '缺少 EL9 驱动、PSI 或 Android 标签兼容文件'
  exec /usr/bin/python3.11 -IB "$src/verify-mapping.py"
fi
tmp=$(mktemp -d /var/tmp/kiloray-el9.XXXXXXXX)
trap 'rm -rf -- "$tmp"' EXIT
fetch() {
  curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 --connect-timeout 15 --max-time 600 "$1" -o "$tmp/$2"
  printf '%s  %s\n' "$3" "$tmp/$2" | sha256sum --check --strict
}
echo '检查 CentOS 9 的 Android 运行依赖…'
packages=()
if ! command -v docker >/dev/null; then
  if [[ ! -e /etc/yum.repos.d/docker-ce.repo ]]; then
    fetch https://download.docker.com/linux/centos/docker-ce.repo docker-ce.repo 8cd3ed849a907badfaee913f71a62f71dcde141578f048596c2181aa80d78203
    install -m644 "$tmp/docker-ce.repo" /etc/yum.repos.d/
    restorecon /etc/yum.repos.d/docker-ce.repo
  fi
  packages+=(docker-ce docker-ce-cli containerd.io docker-buildx-plugin)
fi
if [[ ! -x /usr/bin/node ]]; then
  dnf -y module enable nodejs:22
  packages+=(nodejs)
fi
for pkg in gcc openssl kmod policycoreutils; do rpm -q --quiet "$pkg" || packages+=("$pkg"); done
if ! command -v adb >/dev/null; then packages+=(unzip); fi
if "$missing"; then
  packages+=(kernel-devel-"$kernel" make patch perl-interpreter elfutils-libelf-devel openssl-devel bison flex bc cpio zstd xz)
fi
if (( ${#packages[@]} )); then
  dnf -y --setopt=install_weak_deps=False --setopt=max_parallel_downloads=8 install "${packages[@]}"
fi
if ! command -v adb >/dev/null; then
  fetch https://dl.google.com/android/repository/platform-tools_r37.0.3-linux.zip tools.zip 214548146cadb2ca3508143d8a1d4be4c59de5bb837253e3ede89ed74cf450d1
  unzip -p "$tmp/tools.zip" platform-tools/adb > "$tmp/adb"
  echo "7c8042370cb04ad0f6ead179174d8cc52f119ffbcafdefe6db9a4db49b731f95  $tmp/adb" | sha256sum -c
  install -m755 "$tmp/adb" /usr/local/bin/adb
  restorecon /usr/local/bin/adb
fi
systemctl enable --now docker.service
if "$missing"; then
  fetch https://codeload.github.com/n3o4po11o/redroid-modules-standalone/tar.gz/1c96ef80ffc6b82b01295c49b883b46d797a8284 modules.tgz cf71322641432d75da0faed7fe33f123e268d82c98b0556912ef4588ca087b42
  mkdir "$tmp/source"
  tar -xzf "$tmp/modules.tgz" --strip-components=1 -C "$tmp/source"
  patch --batch --fuzz=0 -d "$tmp/source" -p1 < "$src/kernel.patch"
  for dir in binder ashmem; do
    mod=${dir}_linux
    make -s -C "$tmp/source/$dir" -j4
    [[ $(modinfo -F srcversion "$tmp/source/$dir/$mod.ko") == "${versions[$mod]}" ]] ||
      fail "$mod 源码指纹不匹配，拒绝加载"
  done
  install -d -m755 "$modules"
  for dir in binder ashmem; do
    mod=${dir}_linux
    if ! modinfo "$mod" >/dev/null 2>&1; then
      install -m644 "$tmp/source/$dir/$mod.ko" "$modules/"
    fi
  done
  restorecon -R "$modules"
  depmod -a
fi
install -d -m755 "$target"
for name in kiloray_properties kiloray_binder; do
  if ! cmp -s "$src/$name.cil" "$target/$name.cil" || ! semodule -l | grep -x "$name" >/dev/null; then
    semodule -i "$src/$name.cil"
    install -m644 "$src/$name.cil" "$target/"
  fi
done
for mod in loop ext4 erofs veth tun br_netfilter xt_nat xt_tcpudp nft_nat nf_conntrack_netlink; do modprobe "$mod"; done
printf '%s\n' loop ext4 erofs veth tun br_netfilter xt_nat xt_tcpudp nft_nat nf_conntrack_netlink >/etc/modules-load.d/kiloray-android.conf
gcc -O2 -fPIC -nostdlib -shared -Wl,-soname,libkiloray_filecon.so -o "$tmp/libkiloray_filecon.so" "$src/filecon.c"
sed '/^service zygote /a\    setenv LD_PRELOAD /system/lib64/libkiloray_filecon.so' "$src/zygote.rc" > "$tmp/kiloray-zygote.rc"
# Android init runs privileged. Keep global Linux sysctls under host control.
sed -E 's@^([[:space:]]*write /proc/sys/(kernel|vm)/.*)$@    # Host managed@' "$src/init.rc" > "$tmp/kiloray-init.rc"
for file in kiloray-init.rc kiloray-zygote.rc libkiloray_filecon.so; do
  if ! cmp -s "$tmp/$file" "$target/$file"; then
    install -m644 "$tmp/$file" "$target/.$file"
    mv -f "$target/.$file" "$target/$file"
  fi
done
restorecon -R "$target"
