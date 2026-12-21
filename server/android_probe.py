"""Fixed, read-only liveness check shared by the gateway and CLI."""

# pidof and start ticks let us distinguish actual process restarts from PID reuse.
PROBE = """set -e
getprop sys.boot_completed
for proc in system_server surfaceflinger kiloray-radio-aidl-service; do
  pid=$(pidof "$proc")
  [ -n "$pid" ]
  awk '{print $1 "-" $22}' "/proc/$pid/stat"
done
"""
