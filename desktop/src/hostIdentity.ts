import { t } from '@/i18n'
import { apiRequest, isRemoteHost, pairedId, type ApiResp } from './api/client'
import type { DeviceItem, HostHealth, HostRecord, PairedHost } from './types'
export { isRemoteHost }

const defaultPort = 18182

export function address(value: string) {
  const host = value.trim().toLowerCase().replace(/\.$/, '')
  return host === 'localhost' ? '127.0.0.1' : host
}
export function endpoint(host: Pick<HostRecord, 'ip' | 'port'>) {
  return address(host.ip) + ':' + (host.port || defaultPort)
}

// Keep stable aliases for routing and membership keys, and use the verified
// public address everywhere the host is presented to the user.
export function hostAddress(host: HostRecord) {
  return isRemoteHost(host.ip) ? host.pairedAddress || host.name : host.ip
}
export function hostConnection(host: HostRecord) {
  if (!isRemoteHost(host.ip)) return host.ip
  return (address(hostAddress(host)) === '127.0.0.1' ? t('本机') : t('已配对')) + ' · ' + host.port
}
export function hostArchitecture(raw: unknown): HostHealth['architecture'] {
  const arch = typeof raw === 'string' ? raw.trim().toLowerCase() : ''
  if (arch === 'arm64' || arch === 'aarch64') return 'ARM64'
  if (arch === 'amd64' || arch === 'x86_64') return 'x86_64'
}
export function hostLabel(host: HostRecord) {
  return (isRemoteHost(host.ip) && host.name === hostAddress(host) ? t('公网') : host.name) + ' · ' + hostAddress(host) + ':' + host.port
}
export function deviceAddress(device: DeviceItem) {
  return (device.host_address || (isRemoteHost(device.host_ip) ? t('公网主机') : device.host_ip)) + ':' + (device.host_port || defaultPort)
}

// A discovery reply may use the sender's IP when no stable ID was provided.
function stableId(value: unknown) {
  if (typeof value !== 'string') return
  const id = value.trim()
  if (!id || id.length > 128 || /^(?:unknown|null|undefined|none|localhost|[0-]+|(?:\d+\.){3}\d+)$/i.test(id)) return
  return /^[a-f\d-]{32,36}$/i.test(id) ? id.toLowerCase() : id
}

interface Reading {
  identity?: string
  health: HostHealth
  rows?: DeviceItem[]
}

function amount(value: unknown, upper = Infinity) {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= upper ? value : null
}

// Keep values in the gateway's units (MiB, percent, counts). Missing telemetry
// must never become a healthy-looking zero or an estimated capacity.
export function systemMetrics(data: Record<string, unknown> = {}) {
  const admission: HostHealth['admission'] = data.admission === 'ready' || data.admission === 'busy' ||
    data.admission === 'low_memory' || data.admission === 'cpu_limit' ? data.admission : 'unknown'
  const metrics_source: HostHealth['metrics_source'] = data.metrics_source === 'lima' || data.metrics_source === 'linux'
    ? data.metrics_source : undefined
  return {
    admission, metrics_source,
    cpu_percent: amount(data.cpu_percent, 100),
    load1: amount(data.load1),
    mem_total: amount(data.mem_total),
    mem_available: amount(data.mem_available),
    mem_percent: amount(data.mem_percent, 100),
    swap_total: amount(data.swap_total),
    swap_free: amount(data.swap_free),
    swap_percent: amount(data.swap_percent, 100),
    ssd_total: amount(data.ssd_total),
    ssd_percent: amount(data.ssd_percent, 100),
    oom_kill: amount(data.oom_kill),
    memory_headroom: amount(data.memory_headroom),
    memory_reserve: amount(data.memory_reserve),
    boot_memory: amount(data.boot_memory),
    reserved_memory: amount(data.reserved_memory),
    recommended_capacity: amount(data.recommended_capacity),
    active_instances: data.scheduler_enabled === true ? amount(data.active_instances) : null,
    throttled_instances: data.scheduler_enabled === true ? amount(data.throttled_instances) : null,
    boot_limit: amount(data.boot_limit),
    booting: amount(data.booting),
    launch_queue: amount(data.launch_queue)
  }
}

export async function readHostMetrics(host: HostRecord) {
  const result = await apiRequest(host.ip, '/v1/systeminfo', undefined, { port: host.port, timeoutMs: 4500 })
  if (result.code !== 200 || !result.data) throw new Error(t('主机指标暂不可用'))
  const observed = stableId(result.data.node_id)
  if (host.nodeId && observed && observed !== host.nodeId) throw new Error(t('主机已变化，请刷新'))
  return systemMetrics(result.data)
}

async function inspect(host: HostRecord): Promise<Reading> {
  const get = (path: string, body?: object): Promise<ApiResp> =>
    apiRequest(address(host.ip), path, body, { port: Number(host.port) || defaultPort, timeoutMs: body ? 12000 : 8000 })
      .catch(() => ({ code: 0, data: {}, msg: '' }))
  const [hb, si, hw, db, ios] = await Promise.all([
    get('/v1/heartbeat'), get('/v1/systeminfo'), get('/v1/get_hardware_cfg'),
    get('/container_api/v1/get_db', {}), get('/ios_api/v1/list')
  ])
  const observed = [hw.code === 200 && (stableId(hw.data?.device_id) || stableId(hw.data?.node_id)),
    si.code === 200 && stableId(si.data?.node_id), hb.code === 200 && stableId(hb.data?.node_id)]
    .filter((id): id is string => !!id)
  const paired = pairedId(address(host.ip))
  if (paired && observed.some(id => id !== paired)) {
    return { identity: paired, health: { online: false, inventoryAvailable: false, checkedAt: Date.now() } }
  }
  const identity = paired || observed[0]
  const androidRows = db.code === 200 && Array.isArray(db.data?.list) ? db.data.list : undefined
  const iosRows = ios.code === 200 && Array.isArray(ios.data?.list)
    ? ios.data.list.map((vm: any) => ({
        db_id: vm.id, id: vm.id, name: vm.name, user_name: vm.name,
        state: vm.state, status: vm.state, image: vm.image,
        adb_port: vm.web_port, tcp_port: vm.ws_port || (vm.web_port ? Number(vm.web_port) + 1000 : undefined),
        memory: vm.memory,
        ...(Number.isFinite(+vm.width) && +vm.width > 0 && Number.isFinite(+vm.height) && +vm.height > 0
          ? { width: String(+vm.width), height: String(+vm.height) }
          : { width: '480', height: '1038' }),
        fps: String(vm.refresh || 30),
        aosp_version: 'iOS', os_type: 'ios', device_type: 'real',
        brand: 'Apple', model: vm.device, created: vm.created,
        phase: vm.phase, ready: vm.ready,
        stream_ready: vm.ready === true || (vm.ready === undefined && vm.state === 'running')
      }))
    : []
  const mergedRows = androidRows !== undefined ? [...androidRows, ...iosRows] : (iosRows.length ? iosRows : undefined)
  return {
    // A live service without an identity must not inherit another host's cached ID.
    identity: identity || (hb.code !== 200 && db.code !== 200 && !hw.code ? stableId(host.nodeId) : undefined),
    rows: mergedRows,
    health: {
      online: hb.code === 200,
      inventoryAvailable: db.code === 200 && Array.isArray(db.data?.list),
      version: hb.data?.version,
      docker_status: hb.data?.docker_status,
      kernel_version: si.data?.kernel_version || hw.data?.kernel_version || null,
      ncpu: si.data?.ncpu || hw.data?.ncpu || null,
      architecture: hostArchitecture(si.data?.architecture) || hostArchitecture(hw.data?.architecture),
      ...systemMetrics(si.code === 200 ? si.data ?? {} : {}),
      mem_total: (si.code === 200 ? amount(si.data?.mem_total) : null) ?? amount(hw.data?.mem_total),
      image_upload_limit_mib: hb.data?.image_upload_limit_mib,
      image_recipe_version: hb.data?.image_recipe_version,
      image_build_version: hb.data?.image_build_version,
      framework_watchdog: hb.data?.framework_watchdog,
      automation_version: hb.data?.automation_version,
      plugin_sdk_version: hb.data?.plugin_sdk_version,
      hosted_sdk_version: hb.data?.hosted_sdk_version,
      auto_recovery_version: hb.data?.auto_recovery_version,
      gms_bundle_version: hb.data?.gms_bundle_version,
      gms_x86_base: hb.data?.gms_x86_base,
      checkedAt: Date.now()
    }
  }
}

function groupPrefix(host: HostRecord) {
  const port = Number(host.port) || defaultPort
  return host.ip + (port === defaultPort ? '' : ':' + port) + ':'
}

function moveGroups(groups: Record<string, string>, from: HostRecord, to: HostRecord) {
  const old = groupPrefix(from)
  const current = groupPrefix(to)
  if (old === current) return
  for (const [key, value] of Object.entries(groups)) {
    if (!key.startsWith(old)) continue
    const id = key.slice(old.length)
    if (id.includes(':')) continue // Non-default ports use ip:port:db_id.
    const target = current + id
    if (!groups[target] || groups[target] === 'default') groups[target] = value
    if (groups[target] === value || value === 'default') delete groups[key]
  }
}

export async function readHosts(records: HostRecord[], pairing?: PairedHost) {
  // Renewing an existing pair may change the host or HTTPS port. Keep the
  // selection and migrate its device groups to the new endpoint.
  const previous = pairing && records.find(h => address(h.ip) === pairing.ip)
  if (pairing) {
    records = records.filter(h => h !== previous)
    const label = previous?.pairedAddress && previous.name !== previous.pairedAddress ? previous.name : pairing.name
    records.push({ id: previous?.id ?? 'paired-' + pairing.nodeId, addedAt: previous?.addedAt ?? Date.now(),
      ip: pairing.ip, name: label, pairedAddress: pairing.name, port: pairing.port, nodeId: pairing.nodeId })
  }
  // Read each endpoint once. Use HTTP identity rather than trusting a broadcast
  // or treating an equal device inventory as evidence that two hosts match.
  const readings = new Map<string, Reading>()
  const endpoints = new Map<string, HostRecord>()
  for (const host of records) if (!endpoints.has(endpoint(host))) endpoints.set(endpoint(host), host)
  await Promise.all(Array.from(endpoints, async ([key, host]) => readings.set(key, await inspect(host))))
  const paired = new Set(records.map(host => pairedId(address(host.ip))).filter(Boolean))
  const clusters = new Map<string, HostRecord[]>()
  for (const host of records) {
    const key = endpoint(host)
    const id = readings.get(key)!.identity
    const cluster = id ? 'id:' + id + ':' + (paired.has(id) ? 'paired' : host.port || defaultPort) : 'endpoint:' + key
    const group = clusters.get(cluster) || []
    group.push(host)
    clusters.set(cluster, group)
  }
  const priority = (host: HostRecord) => {
    const reading = readings.get(endpoint(host))!
    return (pairedId(address(host.ip)) ? 16 : 0) + (reading.health.online ? 8 : 0) + (reading.rows ? 4 : 0) +
      (address(host.ip) === '127.0.0.1' ? 2 : 0) + (host.id === 'local-default' ? 1 : 0)
  }
  const hosts: HostRecord[] = []
  const devices: DeviceItem[] = []
  const health: Record<string, HostHealth> = {}
  const aliases = new Map<HostRecord, HostRecord>()
  for (const group of clusters.values()) {
    const preferred = group.reduce((best, h) => priority(h) > priority(best) ? h : best)
    const reading = readings.get(endpoint(preferred))!
    const host = { ...preferred, ip: address(preferred.ip), port: Number(preferred.port) || defaultPort, nodeId: reading.identity }
    hosts.push(host)
    health[host.id] = reading.health
    for (const old of group) aliases.set(old, host)
    if (previous && host.ip === pairing?.ip) aliases.set(previous, host)
    for (const row of reading.rows || []) devices.push({ ...row, host_ip: host.ip, host_port: host.port, host_address: hostAddress(host) })
  }
  function migrate(groups: Record<string, string>, selectedHostId: string) {
    for (const [old, host] of aliases) {
      moveGroups(groups, old, host)
      if (old.id === selectedHostId) selectedHostId = host.id
    }
    return selectedHostId
  }
  return { hosts, devices, health, migrate }
}
