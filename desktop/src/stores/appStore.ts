import { t } from '@/i18n'
import { devKey } from '@/deviceKey'
import { defineStore } from 'pinia'
import { applySystemAppearance } from '@/composables/appearance'
import { address, endpoint, isRemoteHost, readHosts } from '@/hostIdentity'
import type {
  AppSettings,
  BackupRecord,
  DesktopStoreData,
  DeviceItem,
  DiscoveryResult,
  GroupRecord,
  HostHealth,
  HostRecord,
  LanHost,
  PairedHost,
  ProxyNode
} from '@/types'

type HostCandidate = Pick<HostRecord, 'ip' | 'port' | 'name'>

function secureResults(rows: DiscoveryResult[]) {
  const hosts = new Map<string, LanHost>()
  for (const row of rows) if (row.secure) hosts.set(endpoint(row), row)
  return Array.from(hosts.values())
}

function localHost(): HostRecord {
  return { id: 'local-default', ip: '127.0.0.1', port: 18182, name: '本机 KILORAY', addedAt: Date.now() }
}

// Serialize host changes and refreshes across both views. A late response must
// never restore an alias (or a host removed while a scan was pending).
const hostQueues = new WeakMap<object, Promise<unknown>>()
function withHosts<T>(store: object, operation: () => Promise<T>) {
  const task = (hostQueues.get(store) ?? Promise.resolve()).then(operation, operation)
  hostQueues.set(store, task)
  return task
}

const DEFAULT_SETTINGS: AppSettings = {
  theme: 'system',
  streamFps: 30,
  streamBitrateMbps: 2,
  streamAudio: true,
  defaultWidth: 480,
  defaultHeight: 854,
  defaultDpi: 240,
  defaultMemory: 2048
}

export const useAppStore = defineStore('app', {
  state: () => ({
    loaded: false,
    hosts: [localHost()],
    lanHosts: [] as LanHost[],
    groups: [{ id: 'default', name: '默认分组' }] as GroupRecord[],
    deviceGroups: {} as Record<string, string>,
    proxies: [] as ProxyNode[],
    backups: [] as BackupRecord[],
    settings: { ...DEFAULT_SETTINGS } as AppSettings,
    health: {} as Record<string, HostHealth>,
    devices: [] as DeviceItem[],
    loadingDevices: false,
    scanningHosts: false,
    selectedHostId: 'all' as string,
    selectedGroupId: 'all' as string,
    selectedDeviceKeys: [] as string[],
    groupSyncMaster: null as string | null,
    toasts: [] as Array<{ id: number; text: string; type: 'ok' | 'err' | 'info' }>
  }),
  getters: {
    pendingHosts(state): LanHost[] {
      const saved = new Set(state.hosts.filter(h => isRemoteHost(h.ip)).map(h =>
        endpoint({ ip: h.pairedAddress || h.name, port: h.port })))
      return state.lanHosts.filter(host => !saved.has(endpoint(host)))
    },
    activeHost(state): HostRecord {
      return state.hosts.find((h) => h.id === state.selectedHostId) || state.hosts[0]
    },
    filteredDevices(state): DeviceItem[] {
      return state.devices.filter((d) => {
        const key = devKey(d)
        if (state.selectedHostId !== 'all') {
          const h = state.hosts.find((x) => x.id === state.selectedHostId)
          if (h && (d.host_ip !== h.ip || (d.host_port || 18182) !== h.port)) return false
        }
        if (state.selectedGroupId !== 'all') {
          const g = state.deviceGroups[key] || 'default'
          if (g !== state.selectedGroupId) return false
        }
        return true
      })
    }
  },
  actions: {
    notify(text: string, type: 'ok' | 'err' | 'info' = 'info') {
      const id = Date.now() + Math.random()
      this.toasts.push({ id, text, type })
      setTimeout(() => {
        this.toasts = this.toasts.filter((t) => t.id !== id)
      }, 3600)
    },
    async init() {
      if (this.loaded) return
      if (window.kilorayDesktop) {
        const saved = await window.kilorayDesktop.getStore()
        this.hosts = Array.isArray(saved.hosts) ? saved.hosts : this.hosts
        this.groups = saved.groups?.length ? saved.groups : this.groups
        this.deviceGroups = saved.deviceGroups || {}
        this.proxies = saved.proxies || []
        this.backups = saved.backups || []
        this.settings = { ...DEFAULT_SETTINGS, ...(saved.settings || {}) }
      }
      this.applyTheme()
      this.loaded = true
      await this.refreshAllHosts()
    },
    async persist(hosts?: HostRecord[]) {
      if (!window.kilorayDesktop) return
      const snapshot: DesktopStoreData = {
        hosts: JSON.parse(JSON.stringify(hosts ?? this.hosts)),
        groups: JSON.parse(JSON.stringify(this.groups)),
        deviceGroups: JSON.parse(JSON.stringify(this.deviceGroups)),
        proxies: JSON.parse(JSON.stringify(this.proxies)),
        backups: JSON.parse(JSON.stringify(this.backups)),
        settings: JSON.parse(JSON.stringify(this.settings))
      }
      await window.kilorayDesktop.setStore(snapshot)
    },
    applyTheme() {
      applySystemAppearance()
    },
    async setTheme(theme: 'dark' | 'light' | 'system') {
      this.settings.theme = theme
      this.applyTheme()
      await this.persist()
    },
    async addHost(ip: string, port = 18182, name?: string) {
      const cleanIp = address(ip)
      if (!cleanIp) return
      if (isRemoteHost(cleanIp) || cleanIp.startsWith('kiloray1.')) throw new Error(t('请使用公网配对'))
      const added = await this.refreshAllHosts([{ ip: cleanIp, port, name: name?.trim() || `KILORAY 主机 (${cleanIp})` }])
      if (added) this.notify(t('已添加主机 {host}', { host: cleanIp }), 'ok')
      else this.notify(t('这台主机已在列表中'), 'info')
    },
    async scanLan(automatic = false) {
      if (this.scanningHosts || !window.kilorayDesktop?.discoverHosts) return
      this.scanningHosts = true
      try {
        if (automatic) {
          // Merely opening host management must not enroll untrusted HTTP hosts.
          const rows = await window.kilorayDesktop.discoverHosts(1600, true)
          this.lanHosts = secureResults(rows)
          return
        }
        const added = await this.refreshAllHosts(async () => {
          const rows = await window.kilorayDesktop!.discoverHosts(1600)
          this.lanHosts = secureResults(rows)
          return rows.filter((row): row is Exclude<DiscoveryResult, LanHost> => !row.secure)
        })
        const summary = []
        if (added) summary.push(t('已添加 {n} 台主机', { n: added }))
        if (this.pendingHosts.length) summary.push(t('{n} 台待配对', { n: this.pendingHosts.length }))
        const known = this.lanHosts.length - this.pendingHosts.length
        if (known) summary.push(t('发现 {n} 台已配对主机', { n: known }))
        if (summary.length) this.notify(summary.join(' · '), 'ok')
        else this.notify(t('未发现新主机'), 'info')
      } catch { if (!automatic) this.notify(t('扫描失败'), 'err') }
      finally { this.scanningHosts = false }
    },
    async removeHost(id: string) {
      await withHosts(this, async () => {
        const host = this.hosts.find(h => h.id === id)
        if (!host) return
        const remaining = this.hosts.filter(h => h.id !== id)
        // Forgetting an endpoint is local, including when all peers are offline.
        await this.persist(remaining)
        this.hosts = remaining
        if (isRemoteHost(host.ip)) this.lanHosts = this.lanHosts.filter(h =>
          h.ip !== (host.pairedAddress || host.name) || h.port !== host.port)
        if (this.selectedHostId === id) this.selectedHostId = 'all'
        const health = { ...this.health }
        delete health[id]
        this.health = health
        this.devices = this.devices.filter(d => d.host_ip !== host.ip || (d.host_port || 18182) !== host.port)
        const keys = new Set(this.devices.map(devKey))
        this.selectedDeviceKeys = this.selectedDeviceKeys.filter(key => keys.has(key))
        if (this.groupSyncMaster && !keys.has(this.groupSyncMaster)) this.groupSyncMaster = null
        this.notify(t('已移除主机 {host}', { host: host.name }), 'ok')
      })
    },
    async addGroup(name: string) {
      const clean = name.trim()
      if (!clean) return
      this.groups.push({ id: 'grp-' + Date.now().toString(36), name: clean })
      await this.persist()
    },
    async renameGroup(id: string, name: string) {
      const g = this.groups.find((x) => x.id === id)
      if (g && name.trim()) {
        g.name = name.trim()
        await this.persist()
      }
    },
    async removeGroup(id: string) {
      if (id === 'default') return
      if (this.selectedGroupId === id) this.selectedGroupId = 'all'
      this.groups = this.groups.filter((g) => g.id !== id)
      for (const k of Object.keys(this.deviceGroups)) {
        if (this.deviceGroups[k] === id) this.deviceGroups[k] = 'default'
      }
      if (this.selectedGroupId === id) this.selectedGroupId = 'all'
      await this.persist()
    },
    async moveDevicesToGroup(keys: string[], groupId: string) {
      for (const k of keys) this.deviceGroups[k] = groupId
      await this.persist()
      this.notify(t('已移动 {n} 台云机到分组', { n: keys.length }), 'ok')
    },
    async refreshAllHosts(source: HostCandidate[] | (() => Promise<HostCandidate[]>) = [], pairing?: PairedHost) {
      return withHosts(this, async () => {
        const incoming = typeof source === 'function' ? await source() : source
        const refreshPaired = typeof source === 'function' && this.lanHosts.length > this.pendingHosts.length
        if (typeof source === 'function' && !incoming.length && !refreshPaired) return 0
        const records = [...this.hosts]
        const known = new Set(records.map(endpoint))
        for (const candidate of incoming) {
          if (isRemoteHost(candidate.ip)) continue
          const key = endpoint(candidate)
          if (known.has(key)) continue
          known.add(key)
          records.push({
            id: 'host-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
            ip: address(candidate.ip), port: candidate.port, name: candidate.name, addedAt: Date.now()
          })
        }
        if (incoming.length && records.length === this.hosts.length && !refreshPaired) return 0
        this.loadingDevices = true
        try {
          const state = await readHosts(records, pairing)
          const added = Math.max(0, state.hosts.length - this.hosts.length)
          const changed = JSON.stringify(this.hosts) !== JSON.stringify(state.hosts)
          this.health = state.health
          this.devices = state.devices
          if (changed) {
            this.selectedHostId = state.migrate(this.deviceGroups, this.selectedHostId)
            this.hosts = state.hosts
          }
          // Renewals must commit the new credential even when metadata is unchanged.
          if ((changed || pairing) && !window.location.hash.startsWith('#/phone')) await this.persist()
          return added
        } finally { this.loadingDevices = false }
      })
    }
  }
})
