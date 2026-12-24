export interface RecipeFile { id: string; name: string; size: number }
export type ImageBuildStage = 'preparing' | 'uploading' | 'building' | 'verifying'
export interface ImageBuildResult {
  name: string
  reference: string
  image_id: string
  imported: boolean
}
export interface ImageRecipe {
  base: string
  require_gms?: boolean
  include_gms?: boolean
  include_attestation?: boolean
  tag: string
  android: number
  architecture: 'arm64' | 'amd64'
  apps: string[]
  wallpaper?: string
  launcher?: string
  locale?: string
  country?: string
  timezone?: string
  overlays: { id: string; target: string; executable: boolean }[]
}

export type LanHost = { secure: true; ip: string; port: number; fingerprint: string }
export type DiscoveryResult = LanHost | { secure?: false; ip: string; port: number; nodeId?: string; name: string }

export interface HostRecord {
  id: string
  ip: string
  port: number
  name: string
  pairedAddress?: string
  nodeId?: string
  addedAt: number
}

export type PairedHost = Pick<HostRecord, 'ip' | 'port' | 'name'> & { nodeId: string }

export interface GroupRecord {
  id: string
  name: string
}

export interface ProxyNode {
  id: string
  name: string
  protocol: 'socks5' | 'http' | 'trojan' | 'ss' | 'ssr' | 'vmess' | 'vless'
  host: string
  port: number
  username?: string
  password?: string
  group?: string
  extra?: Record<string, any>
  group?: string
  latencyMs?: number | null
}

export interface BackupRecord {
  id: string
  dbId: string
  deviceName: string
  hostIp: string
  filePath?: string
  sizeBytes?: number
  createdAt: number
}

export interface AppSettings {
  theme: 'dark' | 'light' | 'system'
  streamFps: number
  streamBitrateMbps: number
  streamAudio: boolean
  defaultWidth: number
  defaultHeight: number
  defaultDpi: number
  defaultMemory: number
}

export interface DesktopStoreData {
  hosts: HostRecord[]
  groups: GroupRecord[]
  deviceGroups: Record<string, string>
  proxies: ProxyNode[]
  backups: BackupRecord[]
  settings: AppSettings
}

export interface DeviceItem {
  db_id: string
  id: string
  name: string
  user_name: string
  state: string
  status: string
  image: string
  adb_port: number
  memory: number
  width: string
  height: string
  fps: string
  aosp_version: string
  host_ip: string
  host_address?: string
  host_port?: number
  os_type?: 'android' | 'ios'
  device_type?: string
  adiID?: string
  adiName?: string
  brand?: string
  model?: string
  arm_translation?: string | null
  tcp_port?: number
  tcp_audio_port?: number
  tcp_control_port?: number
  stream_ready?: boolean
  phase?: string
  ready?: boolean
  created?: string
  remark?: string
}

export interface HostHealth {
  online: boolean
  architecture?: 'ARM64' | 'x86_64'
  version?: string
  kernel_version?: string | null
  ncpu?: number | null
  cpu_percent?: number | null
  mem_total?: number | null
  mem_percent?: number | null
  mem_available?: number | null
  memory_headroom?: number | null
  memory_reserve?: number | null
  boot_memory?: number | null
  reserved_memory?: number | null
  recommended_capacity?: number | null
  active_instances?: number | null
  throttled_instances?: number | null
  boot_limit?: number | null
  booting?: number | null
  launch_queue?: number | null
  admission?: 'ready' | 'busy' | 'low_memory' | 'cpu_limit' | 'unknown'
  metrics_source?: 'lima' | 'linux'
  oom_kill?: number | null
  load1?: number | null
  inventoryAvailable?: boolean
  image_upload_limit_mib?: number
  image_recipe_version?: number
  image_build_version?: number
  framework_watchdog?: boolean
  automation_version?: number
  plugin_sdk_version?: number
  hosted_sdk_version?: number
  auto_recovery_version?: number
  gms_bundle_version?: number
  gms_x86_base?: string
  swap_total?: number | null
  swap_free?: number | null
  swap_percent?: number | null
  ssd_total?: number | null
  ssd_percent?: number | null
  docker_status?: boolean
  checkedAt: number
}

export interface LocalServices {
  available: boolean
  vm: boolean
  control: boolean
  gateway: boolean
  busy: boolean
  stage: string
  logs: string[]
  error?: string
}

interface TemplateApi {
  (action: 'policy', host?: Pick<HostRecord, 'id' | 'ip' | 'port'> & { enabled: boolean }): Promise<string[]>
  (action: 'list'): Promise<import('./api/templateLibrary').TemplateInfo[]>
  (action: 'download', source: { url: string; digest: string }): Promise<import('./api/templateLibrary').TemplateInfo[]>
  (action: 'sync', options: { host: Pick<HostRecord, 'ip' | 'port'>; names: string[] }):
    Promise<{ verified: number; skipped: number; failed: string[] }>
}

declare global {
  interface Window {
    kilorayDesktop?: {
      market?: (action: string, payload?: object) => Promise<{ ok: true; value: unknown } | { ok: false; code: string }>
      templates?: TemplateApi
      onTemplateProgress?(listener: (done: number, total: number) => void): () => void
      onPhoneFocus?(cb: (key: string) => void): () => void
      setMenuLanguage?(code: string): void
      onAppCommand(cb: (command: string) => void): () => void
      exportWorkflowPlugin?(request: import('./flowPlugin').FlowPluginRequest, mode: import('./flowPlugin').SigningMode):
        Promise<import('./flowPlugin').PublishResult>
      pickRecipeFiles(kind: 'apk' | 'wallpaper' | 'overlay'): Promise<RecipeFile[]>
      openImageRecipe(mode?: 'json'): Promise<{ recipe: ImageRecipe; files: RecipeFile[] } | null>
      exportImageRecipe(recipe: ImageRecipe): Promise<{saved:boolean;path?:string}>
      buildImageRecipe(recipe: ImageRecipe, host: Pick<HostRecord, 'ip' | 'port'>): Promise<ImageBuildResult>
      onImageBuildProgress(listener: (stage: ImageBuildStage) => void): () => void
      workspaceInventory(change?: import('./api/workspaceInventory').InventoryChange):
        Promise<import('./api/workspaceInventory').InventoryResponse>
      getStore(): Promise<DesktopStoreData>
      setStore(next: DesktopStoreData): Promise<DesktopStoreData>
      discoverHosts(timeoutMs?: number, secureOnly?: boolean): Promise<DiscoveryResult[]>
      pairRemote(code: string, discovered?: LanHost): Promise<PairedHost>
      downloadLinuxInstaller?(): Promise<void>
      remoteBase(ip: string): string | null
      exportRemoteBackup(ip: string, dbId: string): Promise<{ saved: boolean }>
      phoneMenu(running: boolean, proxyCount?: number, osType?: 'android' | 'ios'): Promise<string | null>
      openPhoneWindow(opts: { osType?: 'android' | 'ios'; preset?: 'compact' | 'regular' | 'fit'; hostIp: string; port?: number; dbId: string; name?: string; width?: number; height?: number; syncTargets?: string[]; syncFollowers?: Array<{ key: string; hostIp: string; port: number; dbId: string; name: string; width: number; height: number; osType?: string }> }): Promise<{ opened: boolean; reused: boolean }>
      fitPhoneWindow(layout: { width: number; height: number; drawer: boolean; preset?: 'compact' | 'regular' | 'fit' }): void
      setAlwaysOnTop(flag: boolean): Promise<boolean>
      broadcastControl(targets: string[], packet: number[]): Promise<{ sent: number }>
      onSyncControl(cb: (packet: number[]) => void): () => void
      onSetSyncTargets(cb: (targets: string[]) => void): () => void
      onSetSyncFollowers?(cb: (followers: Array<{ key: string; hostIp: string; port: number; dbId: string; name: string; width: number; height: number; osType?: string }>) => void): () => void
      pickFile(opts?: { multi?: boolean; filters?: Array<{ name: string; extensions: string[] }> }): Promise<Array<{ path: string; name: string; size: number }>>
      readFileBase64(filePath: string): Promise<string>
      saveBuffer(defaultName: string, base64: string): Promise<{ saved: boolean; path?: string }>
      onSetSyncFollowers?(cb: (followers: Array<{ key: string; hostIp: string; port: number; dbId: string; name: string; width: number; height: number; osType?: string }>) => void): () => void
      readLocalClipboard(): Promise<string>
      writeLocalClipboard(text: string): Promise<void>
      localServices(action: 'status' | 'start' | 'restart'): Promise<LocalServices>
      openExternal(url: string): Promise<void>
      probeTcp(host: string, port: number, timeoutMs?: number): Promise<{ ok: boolean; latencyMs: number | null; error: string | null }>
    }
  }
}
