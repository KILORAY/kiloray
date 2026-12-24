<template>
  <div class="modal-backdrop" v-dialog="close" @click.self="close">
    <div class="modal" style="width:min(660px,94vw)">
      <div class="modal-head">
        <div class="resource-title"><span class="metal-icon"><Smartphone :size="19" /></span>{{ $t('新建云机') }}</div>
        <button :aria-label="$t('关闭对话框')" class="ghost sm" @click="close" :disabled="submitting"><X :size="16" /></button>
      </div>
      <div class="modal-body" :inert="submitting || !!retry">
        <div class="os-switch" role="tablist" :aria-label="$t('操作系统')">
          <button type="button" role="tab" :aria-selected="osType === 'android'" :class="{ active: osType === 'android' }" @click="switchOs('android')">Android</button>
          <button type="button" role="tab" :aria-selected="osType === 'ios'" :class="{ active: osType === 'ios' }" @click="switchOs('ios')">iOS</button>
        </div>
        <div class="row">
          <div class="field">
            <label>{{ $t('目标主机') }}</label>
            <select v-model="hostId" @change="loadHostAssets()">
              <option v-for="h in store.hosts" :key="h.id" :value="h.id">{{ hostLabel(h) }}</option>
            </select>
          </div>
          <div class="field">
            <label>{{ $t('名称前缀') }}</label>
            <input v-model="form.user_name" :placeholder="osType === 'ios' ? 'iOS' : 'cloud-phone'" />
          </div>
          <div class="field" style="flex:0 0 84px">
            <label>{{ $t('数量') }}</label>
            <input v-model.number="form.count" type="number" min="1" :max="osType === 'ios' ? 6 : 12" />
          </div>
        </div>
        <div v-if="bootRoom != null && form.count > bootRoom" class="row boot-room">
          <small role="status">{{ bootRoom ? $t('按当前内存估算，可再启动约 {n} 台安卓云机', { n: bootRoom }) : $t('当前可用内存不足，建议先释放内存或更换主机') }}</small>
          <button v-if="bootRoom" type="button" class="sm" @click="form.count = bootRoom">{{ $t('改为 {n} 台', { n: bootRoom }) }}</button>
        </div>

        <template v-if="osType === 'ios'">
          <div v-if="iosCap" class="ios-checks" :class="{ unsupported: !iosCap.supported }">
            <span v-if="!iosCap.supported">{{ $t(iosCap.reason || '当前主机不支持原生 ARM64 iOS 容器') }}</span>
            <template v-else>
              <span>ARM64 Linux ✓</span>
              <span v-if="iosCap.kernel_version">{{ $t('内核') }} {{ iosCap.kernel_version.split('-')[0] }} {{ iosCap.checks?.kernel_ok === false ? '✗' : '✓' }}</span>
              <span v-if="iosCap.checks?.lse !== null && iosCap.checks?.lse !== undefined">LSE {{ iosCap.checks.lse ? '✓' : '✗' }}</span>
              <span>{{ $t('镜像') }} {{ iosCap.image_ready ? $t('就绪') : $t('首次拉取') }}</span>
              <span>{{ $t('固件缓存') }} {{ iosCap.firmware_ready ? $t('已共享') : $t('首次准备') }}</span>
              <span>H.264 {{ iosCap.ffmpeg_h264 ? '✓' : $t('缺失') }}</span>
            </template>
          </div>
          <div class="row">
            <div class="field">
              <label>{{ $t('设备型号') }}</label>
              <select v-model="iosForm.device">
                <option value="">{{ $t('自动随机 iPhone 机型') }}</option>
                <option v-for="d in iosDeviceOptions" :key="d.id" :value="d.id">{{ d.label }} ({{ d.id }})</option>
              </select>
            </div>
            <div class="field">
              <label>{{ $t('内存') }}</label>
              <select v-model.number="iosForm.memory">
                <option :value="4096">4 GB (4096 MiB)</option>
                <option :value="6144">6 GB (6144 MiB)</option>
                <option :value="8192">8 GB (8192 MiB)</option>
                <option :value="12288">12 GB (12288 MiB)</option>
                <option :value="16384">16 GB (16384 MiB)</option>
              </select>
            </div>
          </div>
          <div class="row">
            <div class="field">
              <label>{{ $t('CPU 核数（留空自动）') }}</label>
              <input v-model="iosForm.cpus" type="number" step="0.5" min="1" max="16" :placeholder="$t('自动分配')" />
            </div>
            <div class="field">
              <label>{{ $t('刷新率 (Hz)') }}</label>
              <input v-model.number="iosForm.refresh" type="number" min="15" max="120" />
            </div>
          </div>
          <div class="toggles">
            <label>{{ $t('自动启动') }}<input type="checkbox" role="switch" v-model="form.bool_start" /></label>
            <label>{{ $t('共享固件缓存（多开免重复下载）') }}<input type="checkbox" role="switch" v-model="iosForm.shareFirmware" /></label>
          </div>
        </template>

        <template v-else>

        <div class="field">
          <div class="image-heading">
            <label for="create-image">{{ $t('Android 镜像') }}</label>
            <button class="ghost sm" :disabled="loadingImages || loadingTemplates" @click="reloadAssets" :aria-label="$t('重新读取镜像和机型')">
              <RefreshCw :size="13" />{{ loadingImages ? $t('读取镜像中…') : loadingTemplates ? $t('读取机型中…') : $t('刷新') }}
            </button>
          </div>
          <select id="create-image" :aria-label="$t('Android 镜像')" v-model="form.image_repository" :disabled="loadingImages || !images.length"
            @change="requestedByHost.set(hostId, form.image_repository)">
            <option v-if="!form.image_repository" disabled value="">{{ $t('选择镜像') }}</option>
            <option v-for="img in images" :key="img.repository" :value="img.repository">
              {{ imageOption(img) }} · {{ gmsLabel(img) }}
            </option>
          </select>
          <small v-if="selectedImage && renderingLabel(selectedImage)">{{ renderingLabel(selectedImage) }}</small>
        </div>

        <div class="row">
          <div class="field">
            <label>{{ $t('机型模式') }}</label>
            <select v-model="form.device_type" @change="assetError = ''">
              <option v-if="!form.device_type" disabled value="">{{ $t('请重新选择机型模式') }}</option>
              <option value="real">{{ $t('真机自动模拟（每次建机自动配置）') }}</option>
              <option value="virtual">{{ $t('默认机型') }}</option>
            </select>
          </div>
          <div class="field" v-if="form.device_type === 'real'">
            <label>{{ $t('机型') }}</label>
            <select v-model="form.adiID" :aria-label="$t('机型')">
              <option value="">{{ $t('自动随机真机（按当前 Android 版本匹配）') }}</option>
              <option v-for="a in adis" :key="a.adiID" :value="a.adiID">{{ a.brand }} {{ a.model }}</option>
            </select>
          </div>
        </div>

        <div class="metrics">
          <div class="field" v-for="metric in metrics" :key="metric.key">
            <label :for="metric.key">{{ $t(metric.title) }}</label>
            <input :id="metric.key" v-model.number="form[metric.key]" type="number" required :min="metric.min" :max="metric.max" />
          </div>
        </div>
        <details class="advanced">
          <summary>{{ $t('高级设置') }}</summary>
          <div v-if="coreCount" class="core-field">
            <span>{{ $t('CPU 核心') }}</span>
            <div class="core-picker" role="group" :aria-label="$t('CPU 核心')">
              <button class="sm ghost" :aria-pressed="!cores.length" @click="cores = []">{{ $t('自动') }}</button>
              <button v-for="index in coreCount" :key="index" class="sm ghost" :aria-label="'CPU ' + (index - 1)"
                :aria-pressed="cores.includes(index - 1)" @click="toggleCore(index - 1)">{{ index - 1 }}</button>
            </div>
          </div>
          <div class="row">
          <div class="field"><label>{{ $t('语言') }}</label><input v-model="form.locale" placeholder="en-US" /></div>
          <div class="field"><label>{{ $t('地区') }}</label><input v-model="form.country" placeholder="US" /></div>
          <div class="field"><label>{{ $t('时区') }}</label><input v-model="form.timezone" placeholder="UTC" /></div>
        </div>

        <div class="row">
          <div class="field"><label>DNS</label><input v-model="form.dns" class="mono" placeholder="8.8.8.8,1.1.1.1" /></div>
          <div class="field"><label>{{ $t('备注') }}</label><input v-model="form.remark" :placeholder="$t('可选备注')" /></div>
        </div>

        <div class="row">
          <div class="field">
            <label>{{ $t('代理') }}</label>
            <select v-model="form.proxyId">
              <option value="">{{ $t('不设置代理') }}</option>
              <option v-for="p in store.proxies" :key="p.id" :value="p.id">{{ p.name }} ({{ p.protocol }}://{{ p.host }}:{{ p.port }})</option>
            </select>
          </div>
          <div class="field">
            <label>{{ $t('CA 证书') }}</label>
            <div class="row">
              <button class="sm" @click="pickCert">{{ certFile ? certFile.name : $t('选择证书文件…') }}</button>
              <button v-if="certFile" class="ghost sm" style="flex:0 0 auto" @click="certFile = null">{{ $t('清除') }}</button>
            </div>
          </div>
        </div>

        <div class="row">
          <label style="display:flex;align-items:center;gap:6px;flex:0 0 auto;cursor:pointer">
            <input type="checkbox" v-model="form.enableGps" style="width:auto" /> {{ $t('初始定位 GPS') }}
          </label>
          <input v-if="form.enableGps" v-model.number="form.lat" type="number" step="0.0001" :placeholder="$t('纬度')" />
          <input v-if="form.enableGps" v-model.number="form.lon" type="number" step="0.0001" :placeholder="$t('经度')" />
        </div>

        <div class="field">
          <label>{{ $t('系统属性') }}</label>
          <input v-model="form.userProp" placeholder='{"persist.kiloray.tag":"demo"}' class="mono" />
        </div>

        </details>
        <div class="toggles">
          <label>{{ $t('自动启动') }}<input type="checkbox" role="switch" v-model="form.bool_start" /></label>
          <label v-if="canRecover">{{ $t('异常退出后自动启动') }}<input type="checkbox" role="switch" :aria-label="$t('异常退出后自动启动')" v-model="form.auto_recover" /></label>
          <label v-if="canRecover && form.auto_recover && store.health[hostId]?.framework_watchdog">{{ $t('系统持续无响应时重启') }}<input type="checkbox" role="switch" v-model="form.framework_recover" /></label>
          <label v-if="hasGms">{{ $t('要求 GMS') }}<input type="checkbox" role="switch" :aria-label="$t('要求 GMS')" v-model="requireGms" :disabled="form.bool_gms_disabled" /></label>
          <label>{{ $t('禁用 GMS 服务') }}<input type="checkbox" role="switch" :aria-label="$t('禁用 GMS 服务')" v-model="form.bool_gms_disabled" :disabled="requireGms" /></label>
        </div>
        <small v-if="canRecover && form.auto_recover">{{ $t('启用系统监测后，连续三次无响应并复核失败会重启云机，未保存的操作可能丢失。15 分钟内最多尝试 3 次。手动关机或内存耗尽后保持停止。') }}</small>
        </template>
      </div>
      <p v-if="assetError" role="alert" style="padding:0 18px">{{ assetError }}</p>
      <p v-if="submitError" role="alert" class="submit-error">{{ submitError }}</p>
      <p v-if="progress" role="status" style="padding:0 18px">{{ progress }}</p>
      <div class="modal-foot">
        <button @click="close" :disabled="submitting">{{ retry ? $t('关闭并核对列表') : $t('取消') }}</button>
        <button class="primary" :disabled="!canSubmit" @click="submit">
          {{ submitting ? $t('创建与初始化中…') : retry ? $t('重试原请求') : $t('创建云机') }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import type { HostRecord } from '@/types'
import { endpoint, hostLabel } from '@/hostIdentity'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { X, Smartphone, RefreshCw } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { useTaskCenterStore } from '@/stores/taskCenter'
import { creationBlocker, creationImages, renderingLabel, gmsCheck, gmsLabel, imageOption, listImages, type ImageProfile } from '@/api/imageProfiles'
import { apiRequest, apiUploadFile, base64ToBlob } from '@/api/client'

const props = defineProps<{ initialHostId?: string; initialRepository?: string; initialOs?: 'android' | 'ios' }>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'created', os: 'android' | 'ios'): void }>()
const store = useAppStore()
const taskCenter = useTaskCenterStore()
const osType = ref<'android' | 'ios'>(props.initialOs ?? 'android')
const hostId = ref(props.initialHostId ?? store.activeHost.id)
const bootRoom = computed(() => {
  const h = store.health[hostId.value]
  if (osType.value !== 'android' || !h?.online || h.recommended_capacity == null ||
      !h.checkedAt || Date.now() - h.checkedAt > 30000) return null
  return Math.min(12, h.recommended_capacity)
})
const iosCap = ref<any>(null)
const loadingIosCap = ref(false)
const iosDeviceOptions = [
  { id: 'iPhone14,7', label: 'iPhone 14' },
  { id: 'iPhone14,8', label: 'iPhone 14 Plus' },
  { id: 'iPhone15,2', label: 'iPhone 14 Pro' },
  { id: 'iPhone15,3', label: 'iPhone 14 Pro Max' },
  { id: 'iPhone15,4', label: 'iPhone 15' },
  { id: 'iPhone16,1', label: 'iPhone 15 Pro' },
  { id: 'iPhone16,2', label: 'iPhone 15 Pro Max' }
]
const iosForm = reactive({
  device: 'iPhone15,4',
  memory: 6144,
  cpus: '' as string | number,
  refresh: 30,
  shareFirmware: true
})
function switchOs(next: 'android' | 'ios') {
  if (osType.value === next || submitting.value) return
  osType.value = next
  submitError.value = ''
  assetError.value = ''
  if (next === 'ios') {
    if (!form.user_name || form.user_name.startsWith('kiloray-')) form.user_name = 'iOS'
    if (form.count > 6) form.count = 1
    ++loadGeneration
    loadingImages.value = false
    void loadIosCapabilities()
  } else {
    if (form.user_name === 'iOS') form.user_name = 'kiloray-' + Math.random().toString(36).slice(2, 6)
    if (!images.value.length) void loadHostAssets()
  }
}
let iosGeneration = 0
async function loadIosCapabilities() {
  const generation = ++iosGeneration
  iosCap.value = null
  loadingIosCap.value = false
  const host = store.hosts.find(h => h.id === hostId.value)
  if (!host) { iosCap.value = null; return }
  loadingIosCap.value = true
  try {
    const res = await apiRequest(host.ip, '/ios_api/v1/capabilities', undefined, { port: host.port, timeoutMs: 8000 })
    if (generation !== iosGeneration) return
    iosCap.value = res.code === 200 ? res.data : { supported: false, reason: res.msg || '无法获取主机 iOS 能力' }
  } catch {
    if (generation !== iosGeneration) return
    iosCap.value = { supported: false, reason: '无法连接主机检测 iOS 能力' }
  } finally {
    if (generation === iosGeneration) loadingIosCap.value = false
  }
}
const canRecover = computed(() => store.health[hostId.value]?.auto_recovery_version === 1)
const requestedByHost = new Map<string, string>()
if (props.initialRepository) requestedByHost.set(hostId.value, props.initialRepository)
const images = ref<ImageProfile[]>([])
const adis = ref<any[]>([])
const certFile = ref<{ path: string; name: string; size: number } | null>(null)
const submitting = ref(false)
const submitError = ref('')
const retry = ref<Awaited<ReturnType<typeof prepareRequest>>>()
const loadingImages = ref(false)
function close() { if (!submitting.value) emit('close') }

const form = reactive({
  user_name: osType.value === 'ios' ? 'iOS' : 'kiloray-' + Math.random().toString(36).slice(2, 6),
  count: 1,
  image_repository: '',
  device_type: 'real',
  adiID: '',
  width: store.settings.defaultWidth,
  height: store.settings.defaultHeight,
  dpi: store.settings.defaultDpi,
  fps: store.settings.streamFps,
  memory: store.settings.defaultMemory,
  locale: 'en-US',
  country: 'US',
  timezone: 'UTC',
  dns: '',
  remark: '',
  proxyId: '',
  enableGps: false,
  lat: 37.7749,
  lon: -122.4194,
  userProp: '',
  bool_start: true,
  auto_recover: false,
  framework_recover: false,
  bool_gms_disabled: false
})

const metrics = [
  { key: 'width', title: '宽度', min: 128, max: 4096 },
  { key: 'height', title: '高度', min: 128, max: 4096 },
  { key: 'dpi', title: '像素密度', min: 72, max: 640 },
  { key: 'fps', title: '帧率', min: 1, max: 120 },
  { key: 'memory', title: '内存 (MiB)', min: 512, max: 65536 }
] as const
const cores = ref<number[]>([])
const coreCount = computed(() => {
  const count = store.health[hostId.value]?.ncpu
  return count && Number.isSafeInteger(count) && count > 0 && count <= 1024 ? count : 0
})
watch(coreCount, n => { cores.value = cores.value.filter(id => id < n) })
function toggleCore(id: number) {
  cores.value = cores.value.includes(id) ? cores.value.filter(core => core !== id) : [...cores.value, id].sort((a,b) => a-b)
}
const selectedImage = computed(() => images.value.find(img => img.repository === form.image_repository))
const requireGms = ref(false)
const hasGms = computed(() => !!selectedImage.value && gmsCheck(selectedImage.value)?.complete === true)
watch([hostId, () => form.image_repository], () => { requireGms.value = false })
const imageVersion = computed(() => String(selectedImage.value?.android || ''))
const canSubmit = computed(() => {
  if (submitting.value) return false
  if (osType.value === 'ios') {
    const cpuOk = iosForm.cpus === '' || (Number(iosForm.cpus) >= 1 && Number(iosForm.cpus) <= 16)
    return !loadingIosCap.value && iosCap.value?.supported === true &&
      Number.isInteger(form.count) && form.count >= 1 && form.count <= 6 &&
      iosForm.memory >= 4096 && iosForm.memory <= 65536 &&
      iosForm.refresh >= 15 && iosForm.refresh <= 120 && cpuOk
  }
  return !loadingImages.value && !!selectedImage.value && !loadingTemplates.value &&
    (!requireGms.value || (hasGms.value && !form.bool_gms_disabled)) &&
    Number.isInteger(form.count) && form.count >= 1 && form.count <= 12 &&
    metrics.every(({key,min,max}) => Number.isInteger(form[key]) && form[key] >= min && form[key] <= max) &&
    (form.device_type === 'virtual' || form.device_type === 'real')
})

async function pickCert() {
  const picked = await window.kilorayDesktop?.pickFile({ filters: [{ name: t('CA 证书'), extensions: ['pem', 'crt', 'cer', 'der'] }] })
  if (picked?.length) certFile.value = picked[0]
}

const assetError = ref('')
const progress = ref('')
let loadGeneration = 0
const loadingTemplates = ref(false)
function reloadAssets() {
  if (form.image_repository) requestedByHost.set(hostId.value, form.image_repository)
  loadHostAssets(true)
}
async function loadHostAssets(refresh = false) {
  submitError.value = ''
  loadingImages.value = false
  const generation = ++loadGeneration
  if (!refresh) {
    form.framework_recover = false
    form.auto_recover = false
    images.value = []
    cores.value = []
    form.image_repository = ''
  }
  assetError.value = ''
  if (osType.value === 'ios') return loadIosCapabilities()
  const host = store.hosts.find(h => h.id === hostId.value)
  if (!host) { images.value = []; assetError.value = t('所选主机不可用'); return }
  try {
    loadingImages.value = true
    const profiles = await listImages(host)
    if (generation !== loadGeneration) return
    const selection = creationImages(profiles, requestedByHost.get(host.id))
    images.value = selection.images
    form.image_repository = selection.choice?.repository ?? ''
    if (!images.value.length) {
      const reasons = [...new Set(profiles.map(creationBlocker))].join(t('、'))
      assetError.value = reasons ? t('暂无可用镜像，{reason}。请在系统镜像页检查。', { reason: reasons }) : t('主机没有可用镜像')
      return
    }
    if (!selection.choice) assetError.value = t('所选镜像已不可用，请重新选择')
  } catch {
    if (generation === loadGeneration) {
      images.value = []
      form.image_repository = ''
      assetError.value = t('无法读取主机镜像，请检查连接后刷新')
    }
  } finally {
    if (generation === loadGeneration) loadingImages.value = false
  }
}

const fallback = { locale: 'en-US', country: 'US', timezone: 'UTC' }
let previousDefaults: typeof fallback | undefined
watch(selectedImage, async (image, previous, cleanup) => {
  let current = true
  cleanup(() => { current = false })
  const retained = image && image.repository === previous?.repository && form.device_type === 'real' ? form.adiID : ''
  form.adiID = ''
  adis.value = []
  loadingTemplates.value = false
  if (!image) return
  assetError.value = ''
  if (requireGms.value && !hasGms.value) {
    requireGms.value = false
    form.image_repository = ''
    assetError.value = t('刷新后未确认 GMS，请重新选择镜像')
    return
  }
  const host = store.hosts.find(h => h.id === hostId.value)
  const version = imageVersion.value
  const defaults = selectedImage.value?.kiloray_defaults
  for (const key of ['locale', 'country', 'timezone'] as const) {
    if (!previousDefaults || previousDefaults[key] === form[key]) {
      form[key] = defaults?.[key] || fallback[key]
    }
  }
  previousDefaults = { ...fallback, ...defaults }
  if (!host || !/^\d{1,2}$/.test(version)) { form.device_type = 'real'; return }
  loadingTemplates.value = true
  try {
    const res = await apiRequest(host.ip, '/v1/get_adi_list?aosp_version=' + version, undefined, { port: host.port })
    if (!current) return
    if (res.code !== 200 || !Array.isArray(res.data?.list)) throw new Error()
    adis.value = res.data.list.filter((a: any) => String(a.aosp_version ?? a.asopVersion) === version)
    if (retained && !adis.value.some(a => a.adiID === retained)) {
      form.adiID = ''
    } else if (retained) form.adiID = retained
    if (!form.device_type) form.device_type = 'real'
  } catch {
    if (current) {
      form.device_type = 'real'
      form.adiID = ''
    }
  } finally {
    if (current) loadingTemplates.value = false
  }
})

async function prepareRequest(host: HostRecord) {
  const target = endpoint(host)
  let chosenAdi = form.adiID
  if (form.device_type === 'real' && !chosenAdi && adis.value.length) {
    chosenAdi = adis.value[Math.floor(Math.random() * adis.value.length)].adiID
  }
  const payload: Record<string, any> = {
    image_repository: form.image_repository,
    user_name: form.user_name.trim() || 'kiloray',
    count: form.count,
    bool_start: form.bool_start,
    ...(canRecover.value && form.auto_recover && { auto_recover: true }),
    ...(canRecover.value && form.auto_recover && form.framework_recover && store.health[hostId.value]?.framework_watchdog && { framework_recover: true }),
    bool_gms_disabled: form.bool_gms_disabled,
    ...(requireGms.value && { require_gms: true }),
    scdArgs: { audio: store.settings.streamAudio, max_fps: form.fps,
      video_bit_rate: Math.round(store.settings.streamBitrateMbps * 1000000) },
    memory: form.memory,
    device_type: form.device_type,
    resolution: { width: form.width, height: form.height, dpi: form.dpi, fps: form.fps },
    bool_language_country_timezone: true,
    locale: form.locale.trim() || 'en-US',
    country: form.country.trim() || 'US',
    timezone: form.timezone.trim() || 'UTC'
  }
  if (cores.value.length) payload.cpuset = cores.value.join(',')
  if (form.remark.trim()) payload.remark = form.remark.trim()
  if (form.dns.trim()) payload.dns = form.dns.split(',').map((s) => s.trim()).filter(Boolean)
  if (form.enableGps) { payload.lat = form.lat; payload.lon = form.lon }
  if (form.device_type === 'real' && chosenAdi) payload.adiID = chosenAdi
  if (form.userProp.trim()) {
    payload.bool_custom_properties = true
    payload.userProp = form.userProp.trim()
  }

  // Upload CA cert first if provided
  let certHash = ''
  if (certFile.value) {
    if (!window.kilorayDesktop) throw Error(t('客户端无法读取证书'))
    const b64 = await window.kilorayDesktop.readFileBase64(certFile.value.path)
    const fdata = new FormData()
    fdata.append('file', base64ToBlob(b64), certFile.value.name)
    const cRes = await apiUploadFile(host.ip, '/certificate_manage/file_import_cert', fdata, host.port)
    if (cRes.code !== 200) throw new Error(t('证书上传失败，{error}', { error: cRes.msg }))
    certHash = cRes.data?.cert_hash
    if (!certHash || typeof certHash !== 'string') throw Error(t('主机未确认上传的证书'))
  }

  return { payload, target, certHash, key: 'desktop-create-' + crypto.randomUUID() }
}

const stages = new Map(Object.entries({
  android_release: 'Android 版本', initial_properties: '启动属性', network_tools: '网络工具',
  gms_policy: 'GMS 设置', timezone: '时区', locale: '语言地区', proxy: '代理',
  persistent_properties: '持久化属性', location: '定位', gms_verification: 'GMS 核验'
}))

async function submitIos(host: HostRecord) {
  const prefix = form.user_name.trim() || 'iOS'
  const created: string[] = []
  for (let i = 0; i < form.count; i++) {
    const name = form.count > 1 ? `${prefix}-${i + 1}` : prefix
    progress.value = t('正在创建第 {index} / {total} 台 iOS 云机 ({name})…', { index: i + 1, total: form.count, name })
    const body: Record<string, any> = {
      name,
      device: iosForm.device || undefined,
      memory: iosForm.memory,
      refresh: iosForm.refresh,
      bool_start: form.bool_start,
      firmware_volume: iosForm.shareFirmware ? (iosCap.value?.default_firmware_volume || 'kiloray-ios-firmware') : ''
    }
    if (iosForm.cpus !== '' && Number(iosForm.cpus) >= 1) body.cpus = Number(iosForm.cpus)
    const res = await apiRequest(host.ip, '/ios_api/v1/create', body, { port: host.port, timeoutMs: 90000 })
    if (res.code !== 200) {
      throw new Error(res.msg || t('创建 {name} 失败', { name }))
    }
    created.push(res.data?.id || name)
  }
  store.notify(t('已创建 {n} 台 iOS 云机，{state}', { n: created.length, state: t(form.bool_start ? '正在启动（首次需准备固件）' : '保持关机') }), 'ok')
  emit('created', osType.value)
  emit('close')
}

async function submit() {
  if (!canSubmit.value) return
  if (osType.value === 'ios') {
    submitting.value = true
    submitError.value = ''
    try {
      const host = store.hosts.find(h => h.id === hostId.value)
      if (!host) { assetError.value = t('所选主机不可用'); return }
      await submitIos(host)
    } catch (e: any) {
      submitError.value = e instanceof Error ? e.message : t('创建 iOS 云机失败')
    } finally {
      progress.value = ''
      submitting.value = false
    }
    return
  }
  if (!form.bool_start && (form.proxyId || certFile.value)) return store.notify(t('自动下发证书或代理需要勾选创建后启动'), 'err')
  submitting.value = true
  submitError.value = ''
  progress.value = t('正在提交创建请求…')
  let confirmed = false
  try {
    const host = store.hosts.find(h => h.id === hostId.value)
    if (!host) { assetError.value = t('所选主机不可用'); return }
    // A lost response must not reroll a random template, upload the certificate again or allocate a new batch.
    const request = retry.value ?? await prepareRequest(host)
    if (request.target !== endpoint(host)) {
      submitError.value = t('主机地址已变更，请关闭窗口并核对原主机的云机列表。')
      return
    }
    retry.value = request
    const { payload, certHash } = request
    taskCenter.startTask({
      id: request.key,
      kind: 'create',
      title: `${form.user_name || 'KILORAY'} × ${form.count}`,
      hostId: host.id,
      hostIp: host.ip,
      hostPort: host.port || 18182,
      status: 'running',
      total: form.count,
      completed: 0,
      failed: 0,
      message: t('正在提交创建请求…'),
      idempotencyKey: request.key,
      retryPayload: payload,
    })
    const res = await apiRequest(host.ip, '/container_api/v1/create', payload, {
      port: host.port,
      timeoutMs: 150000 + (form.count - 1) * 110000,
      idempotencyKey: request.key
    })
    if (res.data?.creation_intent && res.data.creation_intent !== request.key) {
      taskCenter.updateTask(request.key, { status: 'failed', message: t('主机返回的批次标识不匹配') })
      throw Error(t('主机返回的批次标识不匹配'))
    }
    if (res.code !== 200) {
      const done = Array.isArray(res.data?.created_list) ? res.data.created_list.length : 0
      if (res.code === 400 && !done && !res.data?.creation_intent) retry.value = undefined
      const errMsg = (done ? t('本批已确认 {n} 台。', { n: done }) : '') + (res.msg || t('创建未完成')) +
        (retry.value ? t('。请核对列表，重试会沿用原批次。') : '')
      taskCenter.updateTask(request.key, {
        status: 'failed',
        completed: done,
        failed: Math.max(0, form.count - done),
        message: errMsg,
      })
      submitError.value = errMsg
      emit('created', osType.value)
      return
    }
    const createdIds: string[] = (res.data?.list || []).map((r: any) => r?.db_id)
      .filter((id: unknown) => typeof id === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(id))

    if (createdIds.length !== form.count || new Set(createdIds).size !== form.count) {
      taskCenter.updateTask(request.key, { status: 'failed', message: t('主机返回的设备数量或标识异常') })
      throw Error(t('主机返回的设备数量或标识异常'))
    }
    confirmed = true
    retry.value = undefined
    taskCenter.updateTask(request.key, {
      status: form.bool_start ? 'running' : 'completed',
      completed: createdIds.length,
      failed: 0,
      message: form.bool_start ? t('云机已创建，正在等待系统就绪…') : t('已创建完成'),
    })
    // Immediately refresh the device list so newly created cloud phones appear right away
    // instead of waiting for the full rom_status initialization loop to finish.
    emit('created', osType.value)
    let readyIds = createdIds
    let partial = ''
    if (form.bool_start) {
      const pending = new Set(createdIds)
      const failed = new Set<string>()
      const gmsFailures = new Set<string>()
      const failedStages = new Set<string>()
      const waiting = new Map<string, string>()
      const deadline = Date.now() + 180000 + Math.min(600000, (createdIds.length - 1) * 60000)
      while (pending.size && Date.now() < deadline) {
        const step = pending.size === 1 ? waiting.get([...pending][0]) : ''
        progress.value = t('已就绪 {ready} / {total} 台，剩余 {pending} 台', {
          ready: createdIds.length - pending.size - failed.size, total: createdIds.length, pending: pending.size
        }) + (step ? ' · ' + t(step) : '…')
        await Promise.all([...pending].map(async id => {
          try {
            const status = await apiRequest(host.ip, '/container_api/v1/rom_status/' + id, undefined, { port: host.port, timeoutMs: 10000 })
            if (status.code === 200 && status.data?.ready === true && status.data.db_id === id) pending.delete(id)
            if (status.data?.db_id && status.data.db_id !== id) return
            const stage = stages.get(status.data?.failed_stage || status.data?.stage)
            if (status.code === 409 && stage) waiting.set(id, stage)
            if (status.code === 422) {
              if (stage) failedStages.add(stage)
              failed.add(id)
              pending.delete(id)
              if (requireGms.value && status.data?.failed_stage === 'gms_verification' && Array.isArray(status.data.gms_failures)) {
                for (const reason of status.data.gms_failures) if (typeof reason === 'string') gmsFailures.add(reason)
              }
            }
          } catch { /* a transient failure is retried within the same creation request */ }
        }))
        if (pending.size) await new Promise(resolve => setTimeout(resolve, 2500))
      }
      if (pending.size || failed.size) {
        const detail = gmsFailures.size ? t('GMS 核验失败，{reasons}。', { reasons: [...gmsFailures].join(t('、')) }) :
          failedStages.size ? t('失败步骤为{steps}。', { steps: [...failedStages].map(step => t(step)).join(t('、')) }) : ''
        readyIds = createdIds.filter(id => !failed.has(id) && !pending.has(id))
        partial = t('已就绪 {ready} 台，{failed} 台初始化失败，{pending} 台未确认就绪。{detail}未就绪设备未下发配置，请勿重复创建。', {
          ready: readyIds.length, failed: failed.size, pending: pending.size, detail
        })
      }
    }
    progress.value = t('正在下发配置…')
    if (form.bool_start && readyIds.length && (certHash || form.proxyId)) {
      const warnings: string[] = []
      if (certHash) {
        for (const id of readyIds) {
          try {
            const uRes = await apiRequest(host.ip, '/container_api/v1/update_cert', { db_ids: [id], cert_hash: certHash }, { port: host.port })
            if (uRes.code !== 200) warnings.push(t('{id} 证书下发失败', { id }))
          } catch { warnings.push(t('{id} 证书回执未确认', { id })) }
        }
      }
      if (form.proxyId) {
        const node = store.proxies.find((p) => p.id === form.proxyId)
        if (node) {
          const protoMap: Record<string, string> = { ss: 'shadowsocks', ssr: 'shadowsocksr' }
          const pPayload: Record<string, any> = {
            engineType: 0, proxyType: 'proxy',
            proxyName: protoMap[node.protocol] || node.protocol,
            ip: node.host, port: node.port
          }
          if (node.username) pPayload.account = node.username
          if (node.password) pPayload.password = node.password
          for (const id of readyIds) {
            try {
              const pRes = await apiRequest(host.ip, `/android_api/v1/proxy_set/${id}`, pPayload, { port: host.port })
              if (pRes.code !== 200) warnings.push(t('{id} 代理下发失败', { id }))
            } catch { warnings.push(t('{id} 代理回执未确认', { id })) }
          }
        } else warnings.push(t('所选代理已不可用'))
      }
      if (warnings.length) store.notify((partial ? partial + ' ' : '') + t('后置配置待核对') + ' · ' + warnings.join(t('、')), 'err')
      else if (partial) store.notify(partial, 'err')
      else store.notify(t('成功创建 {n} 台云手机，已提交后置配置', { n: createdIds.length }), 'ok')
    } else if (partial) {
      store.notify(partial, 'err')
    } else {
      store.notify(t('已创建 {n} 台云手机，{state}', { n: createdIds.length, state: t(form.bool_start ? '系统已就绪' : '保持关机') }), 'ok')
    }
    taskCenter.updateTask(request.key, {
      status: partial ? 'partial' : 'completed',
      completed: readyIds.length,
      failed: Math.max(0, createdIds.length - readyIds.length),
      message: partial || t('已完成'),
    })
    emit('created', osType.value)
    emit('close')
  } catch (e: any) {
    if (confirmed) {
      store.notify(t('云机已创建，后置配置未确认。请在云机列表核对。'), 'err')
      emit('created', osType.value)
      emit('close')
    } else if (retry.value) {
      const interruptedMsg = t('未收到完整的建机回执。请核对列表，重试会沿用原批次。')
      taskCenter.updateTask(retry.value.key, { status: 'interrupted', message: interruptedMsg })
      submitError.value = interruptedMsg
      emit('created', osType.value)
    } else {
      submitError.value = e instanceof Error ? e.message : t('准备建机请求失败')
    }
  } finally {
    progress.value = ''
    submitting.value = false
  }
}

onMounted(loadHostAssets)
</script>
<style scoped>
.boot-room { align-items: center; justify-content: flex-end; color: var(--muted); flex-wrap: wrap; }
.os-switch { display:inline-grid; grid-template-columns:1fr 1fr; gap:4px; padding:3px; background:var(--well); border-radius:10px; align-self:flex-start; }
.os-switch button { padding:5px 18px; border-radius:8px; background:transparent; color:var(--muted); font-weight:500; border:none; }
.os-switch button.active { background:var(--accent); color:var(--accent-fg); }
.ios-checks { display:flex; flex-wrap:wrap; gap:8px; padding:8px 12px; border-radius:8px; background:var(--well); font-size:12px; color:var(--muted); }
.ios-checks.unsupported { color:var(--danger); }
.image-heading { display:flex; align-items:center; justify-content:space-between; }
.field small { color:var(--muted); }
.submit-error { padding:0 18px; overflow-wrap:anywhere; max-height:5em; overflow:auto; }
.metrics { display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:10px; align-items:end; }
.metrics input { font-variant-numeric:tabular-nums; }
.metrics input:invalid { border-color:var(--danger)!important; }
.core-field { display:flex; gap:14px; align-items:baseline; }
.core-field > span { flex:none; }
.core-picker { display:flex; flex-wrap:wrap; align-items:center; gap:4px; }
.core-picker button { background:var(--well); border-radius:10px; }
.core-picker button[aria-pressed=true] { background:var(--accent); color:var(--accent-fg); }
.toggles { display:flex; gap:24px; align-items:center; flex-wrap:wrap; }
.toggles label { display:flex; align-items:center; gap:10px; cursor:pointer; min-width:0; overflow-wrap:anywhere; }
.toggles input { flex:none; }
.modal-foot { flex-wrap:wrap; }
[role="alert"] { color:var(--danger); }
@media(max-width:620px){ .metrics { grid-template-columns:repeat(3,minmax(0,1fr)) } }
.advanced { border-block: 1px solid var(--border); padding: 14px 0; }
.advanced summary { cursor: pointer; color:var(--fg); font-weight:500; }
.advanced > div { margin-top: 16px; }
</style>
