#!/bin/bash
# Starts only our isolated Linux runtime and independent API; no client changes.
set -euo pipefail
if [[ "$#" -gt 1 || ( "$#" -eq 1 && "${1:-}" != --vm-only ) ]]; then exit 2; fi
local_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
project_root="$(cd -- "$local_dir/../.." && pwd)"
runtime_dir="$project_root/outputs/lima"
export LIMA_HOME="$project_root/outputs/kiloray-vm"
export XDG_CACHE_HOME="$project_root/outputs/kiloray-cache"
export PYTHONPYCACHEPREFIX=/tmp/kiloray-pycache
limactl_bin="$runtime_dir/bin/limactl"
if [ ! -x "$limactl_bin" ]; then
  limactl_bin="$(command -v limactl || true)"
fi
if [ -z "$limactl_bin" ] || [ ! -x "$limactl_bin" ]; then
  echo 'Missing verified Lima >= 2.3.0 runtime. Install lima (brew install lima) or restore outputs/lima.' >&2
  exit 1
fi
mkdir -p "$LIMA_HOME" "$XDG_CACHE_HOME"
if [ -f "$LIMA_HOME/a/lima.yaml" ]; then
  "$limactl_bin" start --tty=false --timeout=10m a
else
  memory=8
  if (( $(/usr/sbin/sysctl -n hw.memsize) < 16 * 1024 * 1024 * 1024 )); then memory=4; fi
  "$limactl_bin" start --tty=false --timeout=10m --name=a --memory="$memory" "$local_dir/linux-runtime.yaml"
fi
# Recheck readiness even if the VM was already running.
"$limactl_bin" shell a sudo -n bash -s < "$local_dir/prepare-linux-guest.sh"
if [[ "${1:-}" == --vm-only ]]; then exit 0; fi
echo 'Linux/Binder ready. Independent API: http://127.0.0.1:18194'
/usr/bin/python3 "$project_root/server/host_services.py" \
  --upstream http://127.0.0.1:18194 --auto-lan --daemon
exec /usr/bin/python3 "$project_root/server/server.py" \
  --android-runtime --port 18194 \
  --state "$project_root/state/linux-runtime" \
  --socket "$LIMA_HOME/a/sock/docker.sock"
