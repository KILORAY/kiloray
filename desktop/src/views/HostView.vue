<template>
  <div class="page">
    <div class="page-head">
      <div class="resource-tools">
        <span class="summary">{{ $t('{n} 台主机', { n: store.hosts.length }) }}</span>
        <button class="sm ghost" :aria-label="$t('实时监测')" :aria-pressed="live" @click="live = !live">
          <Activity v-if="live" :size="14" /><Pause v-else :size="14" />{{ live ? $t('每 5 秒') : $t('已暂停') }}
        </button>
      </div>
      <div class="resource-tools">
        <button :aria-label="$t('局域网自动扫描')" :disabled="store.scanningHosts" @click="store.scanLan()"><Radar :size="16" :class="{ spinning: store.scanningHosts }" />{{ store.scanningHosts ? $t('扫描中…') : $t('扫描') }}</button>
        <button class="primary" @click="adding = true"><Plus :size="15" />{{ $t('添加主机') }}</button>
      </div>
    </div>
    <section v-if="hasServices" class="panel-card services" :aria-label="$t('本机服务')" :aria-busy="serviceBusy">
      <div class="resource-title">
        <span class="metal-icon"><MonitorCog :size="18" /></span><h2>{{ $t('本机服务') }}</h2>
      </div>
      <div class="components">
        <span v-for="item in components" :key="item.key" :class="{ offline: services?.available && !services[item.key] }">
          <CircleCheck v-if="services?.[item.key]" :size="14" :aria-label="$t('运行中')" />
          <CircleAlert v-else-if="services?.available" :size="14" :aria-label="$t('已停止')" />
          <CircleDashed v-else :size="14" :aria-label="$t('未知')" />{{ $t(item.name) }}
        </span>
      </div>
      <div class="resource-tools">
        <span v-if="serviceBusy" class="health" role="status"><LoaderCircle :size="14" class="spinning" />{{ $t(services?.busy && services.stage || '处理中…') }}</span>
        <span v-else-if="services && !services.available" class="summary">{{ $t(services.stage || '不可用') }}</span>
        <button class="sm ghost" :aria-label="$t('本机服务日志')" @click="openLogs('local')"><ScrollText :size="16" /></button>
        <button v-if="!servicesReady" :aria-label="$t('启动本机服务')" :disabled="!services?.available || serviceBusy" @click="operate('start')">
          <Play :size="14" />{{ $t('启动') }}
        </button>
        <button v-if="services?.vm" :aria-label="$t('重启本机服务')" :disabled="!services.available || serviceBusy" @click="operate('restart')">
          <RotateCw :size="14" />{{ $t('重启') }}
        </button>
      </div>
      <div v-if="serviceError || services?.error" class="service-error" role="alert">{{ $t(serviceError || services?.error || '') }}</div>
    </section>
    <section v-for="item in store.pendingHosts" :key="item.ip + ':' + item.port" class="panel-card lan-result">
      <ShieldCheck :size="18" />
      <strong class="mono">{{ item.ip }}:{{ item.port }}</strong>
      <span class="summary">{{ $t('局域网 · 待配对') }}</span>
      <button class="sm" @click="adding = item">{{ $t('配对') }}</button>
    </section>
    <div v-if="!hosts.length && !store.pendingHosts.length" class="panel-card" role="status">{{ $t('暂无主机，可添加主机或扫描局域网。') }}</div>
    <div class="host-grid">
      <article v-for="{ host, health, running, total, metrics, stale } in hosts" :key="host.id" class="panel-card host-card" :aria-busy="busy === host.id">
        <header class="host-head">
          <div class="resource-title">
            <span class="metal-icon"><Server :size="19" /></span>
            <div>
              <h2><ShieldCheck v-if="isRemoteHost(host.ip)" :size="15" :aria-label="$t('已配对')" />{{ isRemoteHost(host.ip) && host.name === hostAddress(host) ? $t('已配对主机') : host.name }}</h2>
              <span class="mono">{{ hostAddress(host) }}:{{ host.port }}</span>
            </div>
          </div>
          <div class="health" :class="{ offline: health && !health.online }">
            <LoaderCircle v-if="busy === host.id || !health" class="spinning" :size="15" />
            <CircleCheck v-else-if="health.online" :size="15" />
            <CircleAlert v-else :size="15" />
            {{ !health ? $t('检查中') : health.online ? $t('在线') : $t('离线') }}
            <span v-if="stale" class="badge warn">{{ $t('采样中断') }}</span>
            <span v-if="health?.online && health.docker_status === false" class="badge warn">{{ $t('容器服务离线') }}</span>
          </div>
        </header>

        <dl class="metrics" :aria-label="$t('主机资源（只读）')">
          <div v-for="m in metrics" :key="m.key" :class="m.level" :data-metric="m.key">
            <dt><component :is="m.icon" :size="15" />{{ $t(m.label) }}
              <LockKeyhole v-if="m.key === 'swap_percent'" :size="12" :aria-label="$t('只读')" />
              <CircleAlert v-if="m.level" :size="14" :aria-label="m.level === 'critical' ? $t('高占用') : $t('预警')" />
            </dt>
            <dd :aria-label="m.key === 'swap_percent' ? $t('交换空间') : $t('{name}占用率', { name: $t(m.label) })" :class="{ unavailable: m.value == null }">
              <span>{{ m.value == null ? m.empty : percent(m.value) }}</span>
              <svg v-if="m.line" viewBox="0 0 90 30" preserveAspectRatio="none" role="img" :aria-label="$t('{name}趋势', { name: $t(m.label) })">
                <path :d="m.line" vector-effect="non-scaling-stroke" />
              </svg>
            </dd>
            <dd class="meter" v-if="m.value != null" aria-hidden="true"><i :style="{ width: m.value + '%' }"></i></dd>
            <dd class="meter" v-else aria-hidden="true"></dd>
            <dd class="caption">{{ m.caption }}</dd>
          </div>
        </dl>
        <div class="legend">
          <span>{{ health?.metrics_source === 'lima' ? 'Lima · ' : health?.metrics_source === 'linux' ? 'Linux · ' : '' }}{{ health?.checkedAt ? new Date(health.checkedAt).toLocaleTimeString(locale) : '—' }}</span>
          <span class="warning">{{ $t('预警 ≥ 80%') }}</span><span class="critical">{{ $t('高占用 ≥ 90%') }}</span>
        </div>
        <details class="capacity">
          <summary>
            <span>{{ $t('运行中') }} <strong>{{ health?.inventoryAvailable ? $t('{n} 台', { n: running + ' / ' + total }) : '—' }}</strong></span>
            <span :title="$t('仅按当前内存和单台启动预算估算，不代表稳定运行上限')">{{ $t('安卓启动余量') }} <strong>{{ !stale && health?.online && health.recommended_capacity != null ? $t('{n} 台', { n: health.recommended_capacity }) : '—' }}</strong></span>
            <span v-if="health?.booting != null">{{ $t('启动中') }} <strong>{{ health.booting }} / {{ health.boot_limit ?? '—' }}</strong></span>
            <span v-if="health?.launch_queue != null">{{ $t('排队') }} <strong>{{ health.launch_queue }}</strong></span>
            <span v-if="health?.admission === 'low_memory'" class="badge warn">{{ $t('内存不足') }}</span>
            <span v-else-if="health?.admission === 'cpu_limit'" class="badge warn">{{ $t('已达 CPU 建议上限') }}</span>
            <span v-else-if="health?.admission === 'busy'" class="badge">{{ $t('启动繁忙') }}</span>
            <span v-if="health?.oom_kill" class="badge warn">{{ $t('内存终止累计') }} {{ health.oom_kill }}</span>
            <ChevronDown :size="15" />
          </summary>
          <dl class="details">
            <div v-if="!stale && health?.online && health.active_instances != null"><dt>{{ $t('安卓 · 正常配额') }}</dt><dd>{{ $t('{n} 台', { n: health.active_instances }) }}</dd></div>
            <div v-if="!stale && health?.online && health.throttled_instances != null"><dt>{{ $t('安卓 · 空闲降频') }}</dt><dd>{{ $t('{n} 台', { n: health.throttled_instances }) }}</dd></div>
            <div><dt>{{ $t('启动可用') }}</dt><dd>{{ capacity(health?.memory_headroom) }}</dd></div>
            <div><dt>{{ $t('系统预留') }}</dt><dd>{{ capacity(health?.memory_reserve) }}</dd></div>
            <div><dt>{{ $t('已预订') }}</dt><dd>{{ capacity(health?.reserved_memory) }}</dd></div>
            <div><dt>{{ $t('单台启动估算') }}</dt><dd>{{ capacity(health?.boot_memory) }}</dd></div>
            <div><dt>{{ $t('内核') }}</dt><dd>{{ health?.kernel_version || '—' }}</dd></div>
            <div><dt>{{ $t('服务版本') }}</dt><dd>{{ health?.version || '—' }}</dd></div>
            <div><dt>{{ $t('OOM 累计') }}</dt><dd>{{ health?.oom_kill ?? '—' }}</dd></div>
          </dl>
        </details>
        <div v-if="importResult?.receipt.target === endpoint(host)" class="resource-tools import-result" role="status">
          <span>{{ $t('已导入「{name}」', { name: importResult.name }) }} · {{ importResult.message }}</span>
          <button v-if="importResult.retry" class="sm" :disabled="!!busy" @click="verifyImport(host, importResult.name, importResult.receipt)">{{ $t('重新核验 GMS') }}</button>
        </div>
        <footer class="host-foot">
          <div class="host-actions" role="group" :aria-label="$t('{name} 的操作', { name: host.name })">
            <button class="sm ghost" :aria-label="$t('主机日志')" @click="openLogs(host.id)"><ScrollText :size="16" /></button>
            <button class="sm ghost" :aria-label="$t('网络配置')" :disabled="!!busy" @click="openNet(host)"><Network :size="16" /></button>
            <button class="sm ghost" :aria-label="$t('CA 证书')" :disabled="!!busy" @click="openCerts(host)"><ShieldCheck :size="16" /></button>
            <button class="sm ghost" :aria-label="$t('重启投屏服务')" :disabled="!!busy" @click="refreshScd(host)"><MonitorCog :size="16" /></button>
            <span class="divider"></span>
            <button class="sm ghost" :aria-label="$t('导入镜像')" :disabled="!!busy" @click="imageHost = host"><Disc3 :size="16" /></button>
            <button class="sm ghost" :aria-label="$t('清理镜像')" :title="$t('清理镜像')" :disabled="!!busy" @click="prune(host)"><Trash2 :size="16" /></button>
            <button class="sm ghost" :aria-label="$t('导入备份')" :disabled="!!busy" @click="pickBackup(host)"><ArchiveRestore :size="16" /></button>
            <button class="sm ghost danger" :aria-label="$t('移除主机')" :disabled="!!busy" :title="$t('移除主机')" @click="removing = host"><MinusCircle :size="16" />{{ $t('移除主机') }}</button>
          </div>
          <div class="resource-tools">
            <button :aria-label="$t('在此主机新建云机')" :disabled="!health?.online || health.docker_status === false || !!busy" @click="createHost = host"><Plus :size="14" />{{ $t('新建云机') }}</button>
          </div>
        </footer>
      </article>
    </div>
    <input hidden ref="backupFile" type="file" accept=".tar,.gz,.tgz" @change="importBackup" />
    <input hidden ref="certPicker" type="file" accept=".pem,.crt,.cer,.der" @change="uploadCertFile" />
    <RemoveHostDialog v-if="removing" :host="removing" @close="removing = null" />
    <WorkspaceDialog v-if="adding" host :discovered="adding === true ? undefined : adding" @close="adding = false" />
    <ImageImportDialog v-if="imageHost" :host="imageHost" @close="imageHost = null" @imported="afterImport" />
    <CreateCloudModal v-if="createHost" :initial-host-id="createHost.id" @close="createHost = null" @created="store.refreshAllHosts()" />

    <div v-if="netHost" class="modal-backdrop" v-dialog="closeNet" @click.self="closeNet">
      <form class="modal" @submit.prevent="saveNet(false)">
        <div class="modal-head">
          <div class="resource-title"><span class="metal-icon"><Network :size="18" /></span>{{ $t('网络配置草稿') }}</div>
          <small>{{ hostAddress(netHost) }}:{{ netHost.port }}</small>
        </div>
        <div class="modal-body" :inert="!!busy">
          <div class="field">
            <label for="network-mode">{{ $t('模式') }}</label>
            <select id="network-mode" v-model="netCfg.mode"><option value="dhcp">DHCP</option><option value="static">{{ $t('静态 IP') }}</option></select>
          </div>
          <div class="row">
            <div class="field"><label for="network-ip">{{ $t('主机 IP') }}</label><input id="network-ip" v-model.trim="netCfg.host_ip" class="mono" /></div>
            <div class="field"><label for="network-netmask">{{ $t('子网掩码') }}</label><input id="network-netmask" v-model.trim="netCfg.netmask" class="mono" /></div>
          </div>
          <div class="row">
            <div class="field"><label for="network-gateway">{{ $t('网关') }}</label><input id="network-gateway" v-model.trim="netCfg.gateway" class="mono" /></div>
            <div class="field"><label for="network-dns">DNS</label><input id="network-dns" v-model="netCfg.dns" class="mono" /></div>
          </div>
        </div>
        <div class="modal-foot">
          <button type="button" class="ghost danger" :disabled="!!busy" @click="saveNet(true)">{{ $t('清除草稿') }}</button>
          <button type="button" :disabled="!!busy" @click="closeNet">{{ $t('取消') }}</button>
          <button class="primary" :disabled="!!busy">{{ $t('保存草稿') }}</button>
        </div>
      </form>
    </div>

    <div v-if="certHost" class="modal-backdrop" v-dialog="closeCert" @click.self="closeCert">
      <div class="modal" :aria-label="$t('CA 证书')">
        <div class="modal-head">
          <div class="resource-title"><span class="metal-icon"><ShieldCheck :size="18" /></span>{{ $t('CA 证书') }}</div>
          <small>{{ hostAddress(certHost) }}:{{ certHost.port }}</small>
        </div>
        <div class="modal-body">
          <div v-if="!certList.length" class="cert-empty">{{ $t('暂无证书') }}</div>
          <div v-for="cert in certList" :key="cert.cert_hash" class="cert-row">
            <div><strong class="mono">{{ cert.cert_hash }}.0</strong> · {{ cert.size }} B
              <small>{{ cert.subject || cert.android_path }}</small>
            </div>
            <button class="sm" :disabled="!!busy || !runningHostDevices.length" @click="batchInstallCert(cert.cert_hash)">
              {{ $t('安装到 {n} 台云机', { n: runningHostDevices.length }) }}
            </button>
          </div>
        </div>
        <div class="modal-foot">
          <button :disabled="!!busy" @click="certPicker?.click()"><Upload :size="14" />{{ $t('导入证书') }}</button>
          <button class="primary" :disabled="!!busy" @click="closeCert">{{ $t('完成') }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { locale, t } from '@/i18n'
import { computed, reactive, ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { endpoint, readHostMetrics, hostAddress, isRemoteHost } from '@/hostIdentity'
import {
  Activity, ChevronDown, CircleDashed, Pause, Play, RotateCw, ScrollText, MinusCircle, Radar, Plus, Upload, Trash2, ArchiveRestore, Network, MonitorCog, ShieldCheck, CircleAlert,
  ArrowLeftRight, CircleCheck, Cpu, Disc3, HardDrive, LoaderCircle, LockKeyhole, MemoryStick, Server
} from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { apiRequest, apiUploadFile } from '@/api/client'
import { checkGmsImage, gmsCheckError, gmsLabel, importedProfile, listImages, pruneImages, type ImageImportReceipt } from '@/api/imageProfiles'
import type { HostRecord, HostHealth, LocalServices, LanHost } from '@/types'
import RemoveHostDialog from '@/components/RemoveHostDialog.vue'
import WorkspaceDialog from '@/components/WorkspaceDialog.vue'
import CreateCloudModal from '@/components/CreateCloudModal.vue'
import ImageImportDialog from '@/components/ImageImportDialog.vue'

const store = useAppStore()
const removing = ref<HostRecord | null>(null)
const adding = ref<boolean | LanHost>(false)
const busy = ref('')
const createHost = ref<HostRecord | null>(null)
const imageHost = ref<HostRecord | null>(null)
const importResult = ref<{ name: string; receipt: ImageImportReceipt; message: string; retry: boolean }>()
const netHost = ref<HostRecord | null>(null)
const netCfg = reactive({ mode: 'dhcp', host_ip: '', netmask: '', gateway: '', dns: '' })
const backupHost = ref<HostRecord>()
const backupFile = ref<HTMLInputElement>()
const certHost = ref<HostRecord | null>(null)
const certPicker = ref<HTMLInputElement>()
const certList = ref<Array<{ cert_hash: string; size: number; subject?: string; android_path: string }>>([])
function devices(host: HostRecord) {
  return store.devices.filter(d => d.host_ip === host.ip && (d.host_port ?? 18182) === host.port)
}
const runningHostDevices = computed(() => certHost.value ? devices(certHost.value).filter(d => d.state === 'running') : [])
const router = useRouter()
function openLogs(id: string) { router.push({ name: 'General', query: { logs: id } }) }

const live = ref(true)
const history = ref<Record<string, HostHealth[]>>({})
const interrupted = ref<Record<string, boolean>>({})
const labels = [
  { key: 'cpu_percent', label: '处理器', icon: Cpu },
  { key: 'mem_percent', label: '主机内存', icon: MemoryStick },
  { key: 'swap_percent', label: '虚拟内存', icon: ArrowLeftRight },
  { key: 'ssd_percent', label: '数据卷', icon: HardDrive }
] as const
type Metric = typeof labels[number]['key']

// Plot only received observations. A missing sample starts a new segment.
function trend(points: HostHealth[], key: Metric) {
  let drawing = false, path = '', hasLine = false
  const first = points[0]?.checkedAt, last = points.at(-1)?.checkedAt
  if (!first || !last || first >= last) return ''
  for (const point of points) {
    const value = point[key]
    if (value == null) { drawing = false; continue }
    if (drawing) hasLine = true
    path += (drawing ? 'L' : 'M') + (90 * (point.checkedAt - first) / (last - first)).toFixed(2) + ' ' + (29 - value * .28).toFixed(2)
    drawing = true
  }
  return hasLine ? path : ''
}
function record(id: string, sample: HostHealth) {
  const points = history.value[id] || []
  const elapsed = sample.checkedAt - (points.at(-1)?.checkedAt ?? 0)
  const previous = elapsed < 0 || elapsed > 12500 ? [] : points.filter(p => sample.checkedAt - p.checkedAt < 150000)
  if (elapsed < 1000) previous.pop()
  history.value[id] = [...previous.slice(-29), sample]
  interrupted.value[id] = false
}
watch(() => store.health, health => {
  for (const id of Object.keys(history.value)) {
    if (!health[id]) { delete history.value[id]; delete interrupted.value[id] }
  }
  for (const [id, sample] of Object.entries(health)) record(id, sample)
}, { immediate: true })

const hosts = computed(() => store.hosts.map(host => {
  const list = devices(host)
  const points = history.value[host.id] || []
  const health = points.at(-1) || store.health[host.id]
  const captions = {
    cpu_percent: [health?.architecture, health?.ncpu ? t('{n} 核', { n: health.ncpu }) : '', health?.load1 != null ? t('负载 {n}', { n: health.load1 }) : ''].filter(Boolean).join(' · '),
    mem_percent: capacityInfo(health?.mem_total, health?.mem_available),
    swap_percent: capacityInfo(health?.swap_total, health?.swap_free),
    ssd_percent: capacityInfo(health?.ssd_total, health?.ssd_total != null && health.ssd_percent != null ? health.ssd_total * (1 - health.ssd_percent / 100) : null)
  }
  const metrics = labels.map(m => {
    const value = health?.[m.key]
    const level = value == null ? '' : value >= 90 ? 'critical' : value >= 80 ? 'warning' : ''
    const empty = !health?.online ? '—' : m.key === 'swap_percent' && health.swap_total === 0 ? t('未启用') : t('未上报')
    return { ...m, value, level, empty, caption: captions[m.key], line: trend(points, m.key) }
  })
  return { host, health, metrics, stale: interrupted.value[host.id], total: list.length, running: list.filter(d => d.state === 'running').length }
}))
function capacityInfo(total?: number | null, free?: number | null) {
  return total == null ? '' : free != null ? t('可用 {free} / {total}', { free: capacity(free), total: capacity(total) }) : t('共 {total}', { total: capacity(total) })
}

let mounted = false, polling = false
let timer: number
let nextInventory = Date.now() + 30000
async function poll() {
  if (!mounted || !live.value || document.hidden || polling || store.loadingDevices || !store.loaded) return
  polling = true
  try {
    if (Date.now() >= nextInventory) {
      nextInventory = Date.now() + 30000
      await store.refreshAllHosts()
      return
    }
    await Promise.all(store.hosts.map(async host => {
      const prior = store.health[host.id]
      if (!prior) return
      try {
        const values = await readHostMetrics(host)
        if (mounted && live.value && prior === store.health[host.id]) {
          record(host.id, { ...prior, ...values, mem_total: values.mem_total ?? prior.mem_total, checkedAt: Date.now() })
        }
      } catch {
        if (mounted && prior === store.health[host.id]) interrupted.value[host.id] = true
      }
    }))
  } catch {
    if (mounted) store.notify(t('主机清单刷新失败'), 'err')
  } finally { polling = false }
}
watch(live, enabled => { if (enabled) poll() })

const hasServices = !!window.kilorayDesktop?.localServices
const components = [
  { key: 'vm', name: '虚拟机' }, { key: 'control', name: '控制服务' }, { key: 'gateway', name: '网关' }
] as const
const services = ref<LocalServices>()
const serviceError = ref('')
const acting = ref(false)
const serviceBusy = computed(() => !!services.value?.busy || acting.value)
const servicesReady = computed(() => components.every(c => services.value?.[c.key]))
let statusPending = false, version = 0
async function checkServices(initial = false) {
  if (!hasServices || !mounted || (document.hidden && !initial) || statusPending) return
  const generation = version
  statusPending = true
  try {
    const result = await window.kilorayDesktop!.localServices('status')
    if (mounted && generation === version) {
      const completed = services.value?.busy && !result.busy && !acting.value
      services.value = result
      if (!result.busy && servicesReady.value && !result.error) serviceError.value = ''
      if (completed) await store.refreshAllHosts()
    }
  } catch (e) {
    if (mounted && generation === version) serviceError.value = e instanceof Error ? e.message : '本机服务状态不可用'
  } finally { statusPending = false }
}
async function operate(action: 'start' | 'restart') {
  if (!services.value?.available || serviceBusy.value) return
  if (action === 'restart' && !confirm(t('重启本机管理服务？期间管理和投屏连接可能中断。'))) return
  acting.value = true
  serviceError.value = ''
  version++
  try {
    const result = await window.kilorayDesktop!.localServices(action)
    version++
    services.value = result
    serviceError.value = result.error || ''
    if (!result.busy) await store.refreshAllHosts()
  } catch (e) { serviceError.value = e instanceof Error ? e.message : '本机服务操作失败' }
  finally { acting.value = false }
}
function refresh() { poll(); checkServices() }
onMounted(() => {
  mounted = true
  void store.scanLan(true)
  poll()
  checkServices(true)
  timer = window.setInterval(refresh, 5000)
  document.addEventListener('visibilitychange', refresh)
})
onBeforeUnmount(() => {
  mounted = false
  clearInterval(timer)
  document.removeEventListener('visibilitychange', refresh)
})

function capacity(mib?: number | null) {
  if (mib == null || !Number.isFinite(mib) || mib < 0) return '—'
  const gib = mib >= 1024
  return (gib ? mib / 1024 : mib).toLocaleString(locale.value, { maximumFractionDigits: 1 }) + (gib ? ' GiB' : ' MiB')
}
function percent(value: number) { return value.toLocaleString(locale.value, { maximumFractionDigits: 1 }) + '%' }

async function execute(host: HostRecord, task: () => Promise<void>) {
  if (busy.value) return
  busy.value = host.id
  try { await task() }
  catch (e) { store.notify(e instanceof Error ? e.message : t('主机操作失败'), 'err') }
  finally { busy.value = '' }
}

function afterImport(name: string, receipt: ImageImportReceipt) {
  const host = imageHost.value
  imageHost.value = null
  importResult.value = undefined
  if (host && receipt.checkGms) verifyImport(host, name, receipt)
}

function verifyImport(host: HostRecord, name: string, receipt: ImageImportReceipt) {
  if (receipt.target !== endpoint(host)) return
  execute(host, async () => {
    importResult.value = { name, receipt, message: t('正在核验预装 GMS…'), retry: false }
    try {
      const image = importedProfile(await listImages(host), name, receipt)
      if (!image) throw Error(t('未确认镜像标识'))
      const report = await checkGmsImage(host, { ...image, image_id: receipt.imageId || image.image_id })
      const message = gmsLabel({ ...image, image_id: report.image_id, gms_check: report })
      importResult.value = { name, receipt, message, retry: false }
    } catch (error) {
      importResult.value = { name, receipt, message: t('GMS 核验未完成，{error}', { error: gmsCheckError(error) }), retry: true }
    }
  })
}
function prune(host: HostRecord) {
  execute(host, async () => {
    if (await pruneImages(host)) store.notify(t('清理完成'), 'ok')
  })
}
function refreshScd(host: HostRecord) {
  if (!confirm(t('重启「{name}」上所有运行中云机的投屏服务？', { name: host.name }))) return
  execute(host, async () => {
    const res = await apiRequest(host.ip, '/container_api/v1/refreshScreenService', {}, { port: host.port })
    if (res.code !== 200) throw new Error(res.msg || t('重启投屏失败'))
    store.notify(t('已刷新投屏服务'), 'ok')
  })
}
function pickBackup(host: HostRecord) {
  backupHost.value = host
  backupFile.value?.click()
}
function importBackup(event: Event) {
  const picker = event.target as HTMLInputElement
  const file = picker.files?.[0]
  picker.value = ''
  const host = backupHost.value
  if (!file || !host || !confirm(t('将「{file}」恢复到「{name}」？', { file: file.name, name: host.name }))) return
  execute(host, async () => {
    const form = new FormData()
    form.append('file', file)
    const res = await apiUploadFile(host.ip, '/backup/import', form, host.port, 900000)
    await store.refreshAllHosts()
    if (res.code !== 200) throw new Error(res.msg || t('恢复失败'))
    if (!res.data?.list?.[0]?.db_id) throw new Error(t('主机未确认恢复结果'))
    store.notify(t('备份已恢复'), 'ok')
  })
}

function closeNet() { if (!busy.value) netHost.value = null }
function openNet(host: HostRecord) {
  execute(host, async () => {
    const res = await apiRequest(host.ip, '/sys/network/config', undefined, { port: host.port })
    if (res.code !== 200) throw new Error(res.msg || t('网络草稿读取失败'))
    if (!res.data?.mode) throw new Error(t('当前主机不支持网络配置草稿'))
    const cfg = res.data
    Object.assign(netCfg, { mode: cfg.mode || 'dhcp', host_ip: cfg.host_ip || (isRemoteHost(host.ip) ? '' : host.ip), netmask: cfg.netmask || '',
      gateway: cfg.gateway || '', dns: Array.isArray(cfg.dns) ? cfg.dns.join(', ') : cfg.dns || '' })
    netHost.value = host
  })
}
function saveNet(reset: boolean) {
  const host = netHost.value
  if (!host || (reset && !confirm(t('清除「{name}」的网络配置草稿？', { name: host.name })))) return
  execute(host, async () => {
    const fields = { ...netCfg, dns: netCfg.dns.split(/[,，\s]+/).filter(Boolean) }
    const res = await apiRequest(host.ip, '/sys/network/config' + (reset ? '/reset' : ''), reset ? {} : fields, { port: host.port })
    if (res.code !== 200) throw new Error(res.msg || t('网络配置草稿操作失败'))
    netHost.value = null
  })
}

function closeCert() { if (!busy.value) certHost.value = null }
async function listCerts(host: HostRecord) {
  const res = await apiRequest(host.ip, '/certificate_manage/list', undefined, { port: host.port })
  if (res.code !== 200) throw new Error(res.msg || t('证书读取失败'))
  if (!Array.isArray(res.data?.list)) throw new Error(t('证书列表不可用'))
  certList.value = res.data.list
}
function openCerts(host: HostRecord) {
  execute(host, async () => {
    await listCerts(host)
    certHost.value = host
  })
}
function uploadCertFile(event: Event) {
  const host = certHost.value
  const picker = event.target as HTMLInputElement
  const file = picker.files?.[0]
  picker.value = ''
  if (!host || !file) return
  execute(host, async () => {
    const form = new FormData()
    form.append('file', file)
    const res = await apiUploadFile(host.ip, '/certificate_manage/file_import_cert', form, host.port)
    if (res.code !== 200) throw new Error(res.msg || t('证书导入失败'))
    if (!res.data?.cert_hash) throw new Error(t('主机未确认导入结果'))
    await listCerts(host)
  })
}
function batchInstallCert(certHash: string) {
  const host = certHost.value
  const ids = runningHostDevices.value.map(d => d.db_id)
  if (!host || !ids.length || !confirm(t('向「{name}」的 {n} 台运行中云机安装 CA 证书 {hash}？', { name: host.name, n: ids.length, hash: certHash }))) return
  execute(host, async () => {
    const res = await apiRequest(host.ip, '/container_api/v1/update_cert', { db_ids: ids, cert_hash: certHash }, { port: host.port })
    if (res.code !== 200) throw new Error(res.msg || t('安装失败'))
    const confirmed = new Set(res.data?.results?.filter((r: { installed: boolean }) => r.installed).map((r: { db_id: string }) => r.db_id))
    if (!ids.every(id => confirmed.has(id))) throw new Error(t('部分云机未确认安装结果'))
    store.notify(t('证书安装完成'), 'ok')
  })
}
</script>

<style scoped>
.import-result { overflow-wrap:anywhere; color:var(--muted); }
.summary, small, .mono, dt { color:var(--muted); }
.summary { font-size:.95rem; }
.services, .components, .components span, .legend, summary { display:flex; align-items:center; flex-wrap:wrap; gap:14px; }
.lan-result { display:flex; align-items:center; gap:12px; padding:12px 16px; flex-wrap:wrap; }
.lan-result button { margin-left:auto; }
.services { padding:15px 20px; gap:14px 26px; }
.services .resource-tools { margin-left:auto; }
.components { gap:8px 22px; font-size:.95rem; }
.components span { gap:6px; }
.service-error { flex-basis:100%; font-size:.95rem; overflow-wrap:anywhere; color:var(--danger); }
.service-error:empty { display:none; }
.host-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(470px,100%), 1fr)); gap:18px; align-items:start; }
.host-card { container-type:inline-size; display:grid; gap:20px; font-variant-numeric:tabular-nums; }
.host-head, .host-foot, .health, .details, .host-actions { display:flex; align-items:center; flex-wrap:wrap; gap:12px; }
.host-head, .host-foot { justify-content:space-between; }
.host-head h2 { display:flex; align-items:center; gap:5px; }
.resource-title > div { min-width:0; overflow-wrap:anywhere; }
.resource-title .mono { font-size:.91rem; }
.health { font-size:.95rem; gap:6px; }
.offline { color:var(--danger); }
dl, dd { margin:0; }
.metrics { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:16px 0; border-radius:14px; padding:17px 0; background:var(--well); box-shadow:inset 0 1px 1px #10101405,0 1px var(--rim); }
.metrics > div { padding:0 clamp(16px,2.2cqw,28px); }
.metrics > div + div { border-left:.5px solid var(--border); }
.metrics dt,.details div { display:flex; align-items:center; gap:7px; }
.metrics dt { font-size:.93rem; flex-wrap:wrap; }
.metrics dd:first-of-type { display:flex; align-items:center; justify-content:space-between; gap:8px; font-weight:595; font-size:1.65rem; letter-spacing:-.03em; margin-top:6px; }
.metrics dd.unavailable { font-weight:510; color:var(--muted); font-size:1.15rem; line-height:2.15; }
.metrics dd svg { width:46%; height:28px; flex-shrink:1; min-width:0; overflow:visible; }
.metrics dd svg path { stroke:currentColor; stroke-linejoin:round; stroke-linecap:round; stroke-width:1.6; fill:none; }
.metrics .meter { margin-top:8px; border-radius:3px; height:4px; background:var(--border); }
.metrics .meter i { display:block; border-radius:inherit; height:100%; background:currentColor; }
.metrics .caption { color:var(--muted); font-size:.9rem; margin-top:9px; min-height:1.35em; }
.warning, .warning dt svg:last-child { color:var(--warn); }
.critical, .critical dt svg:last-child { color:var(--danger); }
.legend { justify-content:flex-end; font-size:.86rem; color:var(--muted); margin-top:-10px; padding-inline:3px; }
.legend span:first-child { margin-right:auto; }
summary { list-style:none; cursor:pointer; color:var(--muted); gap:7px 21px; }
summary::-webkit-details-marker { display:none; }
summary strong { color:var(--fg); font-weight:560; margin-left:4px; }
summary svg { margin-left:auto; }
details[open] summary svg { transform:rotate(180deg); }
details[open] .details { padding-top:12px; }
.details { font-size:.93rem; gap:6px 24px; }
.details div { min-width:0; }
.details dt { flex:none; }
.details dd { overflow-wrap:anywhere; }
.host-foot { padding-top:14px; border-top:.5px solid var(--border); }
.host-actions { gap:3px; margin-left:-5px; }
.host-actions button { padding:6px; min-width:32px; min-height:32px; color:var(--muted); border-radius:11px; }
.host-actions button:hover { color:var(--fg); }
.host-actions button.danger:hover { color:var(--danger); }
.divider { width:1px; height:15px; background:var(--border); margin:0 6px; }
.modal-head small,.cert-row small { display:block; font-size:.95rem; font-weight:400; overflow-wrap:anywhere; }
.modal-foot .danger { margin-right:auto; }
.cert-row { display:flex; flex-wrap:wrap; overflow-wrap:anywhere; justify-content:space-between; align-items:center; gap:12px; padding:14px; background:var(--well); border-radius:12px; }
.cert-row > div { flex: 1 1 175px; min-width:0; }
.cert-row button { flex:none; }
.modal-foot { flex-wrap:wrap; }
.cert-empty { color:var(--muted); text-align:center; padding:22px; }
.spinning { animation:spin 1s linear infinite; }
@keyframes spin { to { transform:rotate(360deg); } }
@container (max-width: 660px) {
  .metrics { grid-template-columns:repeat(2,minmax(0,1fr)); }
  .metrics > div:nth-child(3) { border-left:none; }
}
@container (max-width: 305px) {
  .metrics { grid-template-columns:minmax(0,1fr); }
  .metrics > div + div { border-left:none; }
}
</style>
