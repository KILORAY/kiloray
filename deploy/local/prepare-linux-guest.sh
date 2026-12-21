#!/bin/bash
# Run via the project's limactl shell on the dedicated Linux VM, never on macOS.
set -euo pipefail
[[ "$(uname -s)" == Linux && "$(uname -m)" == aarch64 && $EUID == 0 ]]
test -e /etc/modules-load.d/kiloray-binder.conf
exec 9>/run/lock/kiloray-prepare.lock
flock -w 30 9
# The /dev symlinks in the initial cloud-init setup disappear on a cold boot.
if [[ ! -c /dev/binder || ! -c /dev/hwbinder || ! -c /dev/vndbinder ]]; then
  modprobe binder_linux devices=binder,hwbinder,vndbinder
  mkdir -p /dev/binderfs
  mountpoint -q /dev/binderfs || mount -t binder binder /dev/binderfs
  for node in binder hwbinder vndbinder; do
    if [[ ! -e /dev/$node ]]; then
      test -c "/dev/binderfs/$node"
      ln -sfn "/dev/binderfs/$node" "/dev/$node"
    fi
    test -c "/dev/$node"
  done
fi
test -c /dev/ashmem || modprobe ashmem_linux
test -c /dev/ashmem
modprobe iptable_raw
modprobe ip6table_raw
systemctl is-active -q docker || systemctl start docker
docker info >/dev/null
swap=/swapfile
if [[ ! -e "$swap" && ! -L "$swap" ]]; then
  # Leave working space for Android data. Never truncate a pre-existing file.
  (( $(df -Pk / | awk 'NR==2 {print $4}') > 6 * 1024 * 1024 ))
  umask 077
  tmp=$(mktemp /.kiloray-swap.XXXXXXXX)
  trap 'rm -f "$tmp"' EXIT
  dd if=/dev/zero of="$tmp" bs=1M count=4096 status=none
  mkswap "$tmp" >/dev/null
  ln "$tmp" "$swap"
  rm "$tmp"
  trap - EXIT
fi
[[ -f "$swap" && ! -L "$swap" && "$(stat -c '%u:%a' "$swap")" == 0:600 ]]
[[ "$(blkid -p -o value -s TYPE "$swap")" == swap ]]
if ! awk '$1=="/swapfile" {ok=1} END{exit !ok}' /proc/swaps; then swapon "$swap"; fi
if ! awk '$1=="/swapfile" && $3=="swap" {ok=1} END{exit !ok}' /etc/fstab; then
  if [[ ! -e /etc/fstab.kiloray-original ]]; then cp -a /etc/fstab /etc/fstab.kiloray-original; fi
  printf '\n/swapfile none swap sw,nofail 0 0\n' >> /etc/fstab
  systemctl daemon-reload
fi
awk '$1=="/swapfile" {print "Active swap (KiB):", $3; ok=1} END{exit !ok}' /proc/swaps
