/** Offline Pinia checks. There is no discovery socket, network request or user store. */
const test = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const ts = require('typescript')
const pinia = require('pinia')

function load(module, imports, window) {
  const source = fs.readFileSync(path.join(__dirname, '../src', module + '.ts'), 'utf8')
  const exports = {}
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } })
  new Function('exports', 'require', 'window', compiled.outputText)(exports, name => {
    if (name === '@/i18n') return { t: (key, vars = {}) => key.replace(/\{(\w+)\}/g, (_, token) => vars[token]) }
    assert.ok(imports[name], 'unexpected module ' + name)
    return imports[name]
  }, window)
  return exports
}
const local = { ip: '127.0.0.1', port: 18182, id: 'local-default', name: '本机', addedAt: 1 }
const lan = { ip: '192.0.2.45', port: 18182, id: 'lan', name: 'LAN', addedAt: 2 }
const other = { ip: 'other.invalid', port: 18182, id: 'other', name: 'LAN', addedAt: 3 }
const same = 'abcdef0123456789abcdef0123456789'
function fixture(hosts, identities, hash = '#/cloud', discovered) {
  const writes = [], reads = []
  const previous = { hosts, groups: [{id:'lab', name:'自定义'}], deviceGroups: {
    '192.0.2.45:KILO1': 'lab', '192.0.2.45:18183:KILO1': 'other-group'
  }, settings: { defaultDpi: 331 }, proxies: [{ name: 'saved' }], backups: [{ dbId: 'KILO1' }] }
  let scans = 0
  const window = { location: { hash }, kilorayDesktop: {
    getStore: async () => structuredClone(previous),
    setStore: async data => { writes.push(data); return data },
    discoverHosts: async () => { scans++; return discovered || [lan, { ...lan, nodeId: same }, local, other] }
  } }
  async function apiRequest(ip, url, body, {port}) {
    const id = identities[ip]
    if (id === false) throw Error('offline')
    if (url === '/v1/get_hardware_cfg') {
      reads.push(ip + ':' + port)
      return {code: 200, data: {device_id: id}}
    }
    if (url === '/container_api/v1/get_db') return {code: 200, data: {list: [{db_id:'KILO1'}]}}
    return {code: 200, data: {}}
  }
  const store = load('stores/appStore', {
    pinia, '@/deviceKey': load('deviceKey', {}), '@/composables/appearance': {applySystemAppearance() {}},
    '@/hostIdentity': load('hostIdentity', {'./api/client': {...load('api/client', {}, window), apiRequest}})
  }, window).useAppStore(pinia.createPinia())
  store.notify = () => {}
  return { store, writes, reads, scans: () => scans }
}

test('startup reconciles LAN and loopback, keeps selected host, group keys, settings and non-default ports', async () => {
  const { store, writes, reads } = fixture([lan, local, {...lan, id:'other-port', port:18183},
    {...local, ip:'LOCALHOST.', id:'name-alias'}], { [local.ip]: same, [lan.ip]: same })
  store.selectedHostId = 'lan'
  await store.init()
  assert.deepEqual(store.hosts.map(h => h.id), ['local-default', 'other-port'])
  assert.equal(store.selectedHostId, 'local-default')
  assert.equal(store.activeHost.nodeId, same)
  assert.equal(store.devices.length, 2)
  assert.equal(reads.length, 3)
  assert.equal(writes.length, 1)
  assert.deepEqual(writes[0].deviceGroups, { '127.0.0.1:KILO1': 'lab', '192.0.2.45:18183:KILO1': 'other-group' })
  assert.equal(writes[0].settings.defaultDpi, 331)
  assert.equal(writes[0].groups[0].name, '自定义')
  assert.equal(writes[0].proxies[0].name, 'saved')
  assert.equal(writes[0].backups[0].dbId, 'KILO1')
  store.selectedGroupId = 'lab'
  assert.equal(store.filteredDevices.length, 1)
  await store.refreshAllHosts()
  assert.equal(writes.length, 1)
})

test('manual and LAN imports share a single inventory during repeated concurrent scans and refresh', async () => {
  const { store, writes, scans } = fixture([local], { [local.ip]: same, [lan.ip]: same, [other.ip]: 'second-host' })
  await store.init()
  await Promise.all([store.scanLan(), store.scanLan(), store.addHost(lan.ip), store.addHost(' LocalHost. '), store.refreshAllHosts(), store.addHost('OTHER.invalid')])
  assert.equal(scans(), 1)
  assert.deepEqual(store.hosts.map(h => h.ip), [local.ip, other.ip])
  assert.equal(store.devices.length, 2)
  assert.ok(writes.every(data => data.hosts.length <= 2 && !data.hosts.some(h => h.ip === lan.ip)))
  const before = writes.length
  await store.scanLan()
  await store.addHost(lan.ip)
  assert.equal(writes.length, before)
  assert.equal(store.loadingDevices, false)
  assert.equal(store.scanningHosts, false)
})

test('distinct live identities, unverified services and address fallbacks remain separate even with identical cloud IDs', async () => {
  const { store } = fixture([local, { ...lan, nodeId: same }, { ...other, nodeId: same }], {
    [local.ip]: same, [lan.ip]: 'different-host', [other.ip]: 'unknown'
  })
  await store.init()
  assert.equal(store.hosts.length, 3)
  assert.equal(store.devices.length, 3)
  assert.equal(store.hosts[1].nodeId, 'different-host')
  assert.equal(store.hosts[2].nodeId, undefined)
})

test('healthy alias replaces offline cached endpoint without phone windows persisting old settings', async () => {
  const { store, writes } = fixture([{...local, nodeId:same}, lan], { [local.ip]:false, [lan.ip]:same }, '#/phone')
  await store.init()
  assert.deepEqual(store.hosts.map(h => h.id), ['lan'])
  assert.equal(store.devices.length, 1)
  assert.equal(writes.length, 0)
})

test('an in-flight discovery and refresh cannot bring back a removed host', async () => {
  const { store, writes } = fixture([local, other], { [local.ip]: same, [lan.ip]: same, [other.ip]: 'other' })
  await store.init()
  await Promise.all([store.scanLan(), store.refreshAllHosts(), store.removeHost(other.id), store.refreshAllHosts()])
  assert.equal(store.hosts.length, 1)
  assert.equal(store.devices.length, 1)
  assert.deepEqual(writes.at(-1).hosts.map(h => h.id), [local.id])
})

test('resource sampling preserves meaningful zero, reports missing data as unknown and rejects impossible counters', () => {
  const { systemMetrics } = load('hostIdentity', { './api/client': {} })
  const absent = systemMetrics()
  assert.equal(absent.cpu_percent, null)
  assert.equal(absent.swap_total, null)
  assert.equal(absent.recommended_capacity, null)
  assert.equal(absent.admission, 'unknown')
  const loaded = systemMetrics({
    cpu_percent: 0, load1: 0, mem_percent: 0, mem_available: 640, swap_total: 0, swap_percent: null,
    ssd_total: 84000, ssd_percent: 105, oom_kill: -12, booting: 0, boot_limit: 1, launch_queue: 2,
    recommended_capacity: 0, admission: 'low_memory', metrics_source: 'linux', memory_headroom: 0
  })
  assert.equal(loaded.cpu_percent, 0)
  assert.equal(loaded.mem_available, 640)
  assert.equal(loaded.swap_total, 0)
  assert.equal(loaded.swap_percent, null)
  assert.equal(loaded.ssd_percent, null)
  assert.equal(loaded.oom_kill, null)
  assert.equal(loaded.memory_headroom, 0)
  assert.equal(loaded.recommended_capacity, 0)
  assert.equal(loaded.booting, 0)
  assert.equal(loaded.launch_queue, 2)
  assert.equal(loaded.admission, 'low_memory')
  assert.equal(systemMetrics({ admission: 'cpu_limit' }).admission, 'cpu_limit')
})

test('lightweight monitoring only queries systeminfo and rejects a replaced host', async () => {
  const requests = []
  const { readHostMetrics } = load('hostIdentity', { './api/client': {
    apiRequest: async (ip, path, body, options) => {
      requests.push([ip, path, body, options.port])
      return {code: 200, data: {node_id: same, mem_total: 4000, cpu_percent: 36.7, metrics_source: 'lima'}}
    }
  } })
  assert.equal((await readHostMetrics({ ...lan, nodeId: same })).cpu_percent, 36.7)
  assert.deepEqual(requests, [[lan.ip, '/v1/systeminfo', undefined, 18182]])
  await assert.rejects(readHostMetrics({ ...lan, nodeId: 'other' }), /主机已变化/)
})

const publicHost = { nodeId: same, ip: same + '.kiloray.invalid', name: 'server.example', port: 17443 }
test('host architecture displays the Linux runtime, without inferring from a client or guest', () => {
  const { hostArchitecture } = load('hostIdentity', { './api/client': {} })
  assert.equal(hostArchitecture('amd64'), 'x86_64')
  assert.equal(hostArchitecture('x86_64'), 'x86_64')
  assert.equal(hostArchitecture('aarch64'), 'ARM64')
  assert.equal(hostArchitecture('arm64'), 'ARM64')
  assert.equal(hostArchitecture('x86'), undefined)
  assert.equal(hostArchitecture(undefined), undefined)
})
test('paired addresses are distinct from the display name and a loopback pair is local', () => {
  const { hostConnection, hostLabel } = load('hostIdentity', { './api/client': {
    isRemoteHost: ip => ip.endsWith('.kiloray.invalid')
  } })
  const host = { ...publicHost, name: 'GMS · Android 16', pairedAddress: '127.0.0.1' }
  assert.equal(hostConnection(host), '本机 · 17443')
  assert.equal(hostLabel(host), 'GMS · Android 16 · 127.0.0.1:17443')
  assert.equal(hostConnection(publicHost), '已配对 · 17443')
  assert.equal(hostConnection(lan), lan.ip)
})
test('pairing replaces an unsigned LAN identity on a different port and migrates selection and groups', async () => {
  const identities = { [lan.ip]: same, [publicHost.ip]: same, [other.ip]: 'other-id' }
  const { store, writes } = fixture([lan, other], identities)
  await store.init()
  store.selectedHostId = lan.id
  await store.refreshAllHosts([], publicHost)
  assert.equal(store.hosts.length, 2)
  assert.equal(store.activeHost.ip, publicHost.ip)
  assert.equal(store.devices.filter(d => d.host_ip === publicHost.ip).length, 1)
  assert.equal(store.deviceGroups[publicHost.ip + ':17443:KILO1'], 'lab')
  const id = store.activeHost.id
  await store.refreshAllHosts([], { ...publicHost, name: 'next.example', port: 17444 })
  assert.equal(store.hosts.length, 2)
  assert.equal(store.selectedHostId, id)
  assert.equal(store.activeHost.port, 17444)
  assert.equal(store.deviceGroups[publicHost.ip + ':17444:KILO1'], 'lab')
  assert.equal(store.deviceGroups[publicHost.ip + ':17443:KILO1'], undefined)
  assert.equal(writes.at(-1).hosts.find(h => h.id === id).name, 'next.example')
  const count = writes.length
  await store.refreshAllHosts([], { ...publicHost, name: 'next.example', port: 17444 })
  assert.equal(writes.length, count + 1)
  assert.equal(store.hosts.length, 2)
})

test('an offline pair cannot be replaced by an active unencrypted endpoint or an unexpected host identity', async () => {
  const identities = { [lan.ip]: same, [publicHost.ip]: false, [local.ip]: same }
  const { store } = fixture([{ ...publicHost, id: 'paired', addedAt: 4 }], identities)
  await store.init()
  await store.addHost(local.ip)
  await store.addHost(lan.ip)
  assert.equal(store.hosts.length, 1)
  assert.equal(store.activeHost.ip, publicHost.ip)
  assert.equal(store.devices.length, 0)
  assert.equal(store.health.paired.online, false)
  identities[publicHost.ip] = 'unknown-other-id'
  await store.refreshAllHosts()
  assert.equal(store.devices.length, 0)
  assert.equal(store.health.paired.online, false)
  identities[publicHost.ip] = same
  await store.refreshAllHosts()
  assert.equal(store.devices[0].host_address, publicHost.name)
  await store.removeHost('paired')
  assert.deepEqual(store.hosts, [])
})

test('manual entry and discovery cannot manufacture a paired alias or submit a pairing code as an address', async () => {
  const { store, reads } = fixture([lan], { [lan.ip]: same })
  await store.init()
  await assert.rejects(store.addHost(publicHost.ip.toUpperCase() + '.'), /公网配对/)
  await assert.rejects(store.addHost('kiloray1.fake'), /公网配对/)
  await store.refreshAllHosts(async () => [publicHost])
  assert.deepEqual(reads, [lan.ip + ':' + lan.port])
})

test('one bridge routes all protocols and missing or foreign bridge URLs never fall back to a direct connection', async () => {
  const base = 'http://127.0.0.1:54321/fixture'
  const downloads = []
  const window = { kilorayDesktop: {
    remoteBase: () => base,
    exportRemoteBackup: (...args) => downloads.push(args),
    openExternal: url => downloads.push(url)
  } }
  const { streamUrl, baseUrl, downloadBackup } = load('api/client', {}, window)
  const ip = publicHost.ip
  assert.equal(baseUrl(ip, 17443), base)
  assert.equal(streamUrl(ip, 18200, true), 'ws://127.0.0.1:54321/fixture/_kiloray/ws/18200/preview')
  for (const port of [18200,18201,18202]) assert.equal(streamUrl(ip, port), 'ws://127.0.0.1:54321/fixture/_kiloray/ws/' + port)
  assert.equal(streamUrl(lan.ip, 18203), 'ws://' + lan.ip + ':18203')
  assert.equal(streamUrl(lan.ip, 18203, false, 512), 'ws://' + lan.ip + ':18203/?max_size=512')
  assert.equal(streamUrl(ip, 18200, false, 896), 'ws://127.0.0.1:54321/fixture/_kiloray/ws/18200?max_size=896')
  assert.equal(streamUrl(ip, 18200, true, 512), 'ws://127.0.0.1:54321/fixture/_kiloray/ws/18200/preview')
  for (const size of [127, 4097, 480.5, NaN, '640&id=1']) assert.throws(() => streamUrl(ip, 18200, false, size))
  await downloadBackup({ host_ip: ip, db_id: 'KILO1' })
  await downloadBackup({ host_ip: lan.ip, db_id: 'KILO2', host_port: 18185 })
  assert.deepEqual(downloads, [[ip, 'KILO1'], 'http://' + lan.ip + ':18185/backup/export?db_id=KILO2'])
  for (const invalid of [null, 'http://foreign.example/anything', 'http://127.0.0.1:1234/path?redirect=1']) {
    window.kilorayDesktop.remoteBase = () => invalid
    assert.throws(() => baseUrl(ip), /重新配对/)
    assert.throws(() => streamUrl(ip, 18200), /重新配对/)
  }
})

test('forgetting the last offline host persists an empty list without contacting peers or rediscovering localhost', async () => {
  const { store, writes, reads } = fixture([other], { [other.ip]: false })
  await store.init()
  store.selectedHostId = other.id
  const count = reads.length
  await store.removeHost(other.id)
  await store.refreshAllHosts()
  assert.equal(reads.length, count)
  assert.deepEqual(writes.at(-1).hosts, [])
  assert.equal(store.selectedHostId, 'all')
  assert.deepEqual(store.health, {})
  const next = fixture(writes.at(-1).hosts, {})
  await next.store.init()
  assert.deepEqual(next.store.hosts, [])
  await next.store.addHost(lan.ip)
  assert.equal(next.store.hosts.length, 1)
})

test('remove only the selected endpoint and its active selection, retaining other ports and backups', async () => {
  const { store, writes, reads } = fixture([lan, {...lan,id:'second',port:18183}], {[lan.ip]:same})
  await store.init()
  const count = reads.length
  store.selectedDeviceKeys = [lan.ip + ':KILO1', lan.ip + ':18183:KILO1']
  await store.removeHost(lan.id)
  assert.equal(reads.length, count)
  assert.deepEqual(store.selectedDeviceKeys, [lan.ip + ':18183:KILO1'])
  assert.deepEqual(store.devices.map(d=>d.host_port), [18183])
  assert.deepEqual(writes.at(-1).backups, [{dbId:'KILO1'}])
})

test('automatic discovery never enrolls HTTP hosts or persists unpaired TLS endpoints', async () => {
  const item = { secure: true, ip: '10.20.1.42', port: 17443, fingerprint: 'f'.repeat(64) }
  const { store, reads, writes } = fixture([], {}, '#/host', [lan, item, item])
  await store.init()
  await store.scanLan(true)
  assert.equal(store.pendingHosts.length, 1)
  assert.equal(store.hosts.length, 0)
  assert.equal(reads.length, 0)
  assert.equal(writes.length, 0)
})

test('re-scan keeps the paired alias and never probes a secure endpoint with HTTP', async () => {
  const item = { secure: true, ip: '10.20.1.42', port: 17443, fingerprint: 'e'.repeat(64) }
  const h = { ...publicHost, name: 'Lab', pairedAddress: item.ip, id: 'paired', addedAt: 3 }
  const { store, reads, writes } = fixture([h], { [h.ip]: same }, '#/host', [item, item])
  await store.init()
  await store.scanLan()
  await store.scanLan()
  assert.equal(store.pendingHosts.length, 0)
  assert.equal(store.hosts.length, 1)
  assert.equal(store.hosts[0].name, 'Lab')
  assert.ok(reads.every(endpoint => endpoint === h.ip + ':17443'))
  assert.equal(writes.length, 0)
  await store.removeHost('paired')
  assert.equal(store.pendingHosts.length, 0)
  await store.scanLan()
  assert.equal(store.pendingHosts.length, 1)
  assert.equal(store.hosts.length, 0)
  assert.deepEqual(writes.at(-1).hosts, [])
})
