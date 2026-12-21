import type { DeviceItem } from './types'

// Keep the original storage key for default-port hosts.
export function devKey(d: DeviceItem) {
  return [d.host_ip, ...(d.host_port && d.host_port !== 18182 ? [d.host_port] : []), d.db_id].join(':')
}
