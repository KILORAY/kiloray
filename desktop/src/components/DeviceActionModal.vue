<template>
  <div class="modal-backdrop" v-dialog="close" @click.self="close">
    <div class="modal" :aria-label="mode === 'upgrade' ? $t('更换镜像') : undefined">
      <div class="modal-head">
        <div class="resource-title" v-if="mode === 'upgrade'">
          <span class="metal-icon"><Disc3 :size="18" /></span>{{ $t('更换镜像') }}
        </div>
        <span v-else>{{ $t(titleMap[mode]) }} · {{ targets.length === 1 ? (targets[0].name || targets[0].db_id) : $t('{count} 台云机', { count: targets.length }) }}</span>
        <button class="ghost sm" :aria-label="$t('关闭对话框')" @click="close" :disabled="locked"><X :size="16" /></button>
      </div>
      <div class="modal-body">
        <template v-if="mode === 'rename'">
          <div class="field"><label>{{ $t('新名称') }}</label><input v-model="f.name" /></div>
        </template>

        <template v-else-if="mode === 'clone'">
          <div class="row">
            <div class="field"><label>{{ $t('克隆名称前缀') }}</label><input v-model="f.cloneName" /></div>
            <div class="field" style="flex:0 0 90px"><label>{{ $t('数量') }}</label><input v-model.number="f.cloneCount" type="number" min="1" max="16" /></div>
          </div>
          <label style="display:flex;align-items:center;gap:8px"><input type="checkbox" v-model="f.updateProp" style="width:auto" />{{ $t('随机化设备序列号') }}</label>
          <label style="display:flex;align-items:center;gap:8px"><input type="checkbox" v-model="f.boolStart" style="width:auto" />{{ $t('克隆后自动启动') }}</label>
        </template>

        <template v-else-if="mode === 'renew'">
          <div class="field">
            <label for="renew-template">{{ $t('目标机型模板') }}</label>
            <select id="renew-template" v-model="f.adiID">
              <option value="">{{ $t('随机匹配当前版本') }}</option>
              <option v-for="a in adis" :key="a.adiID" :value="a.adiID">{{ a.brand }} {{ a.model }} (ID:{{ a.adiID }})</option>
            </select>
          </div>
          <label style="display:flex;align-items:center;gap:8px"><input type="checkbox" v-model="f.wipeData" style="width:auto" />{{ $t('同时清空 /data 数据（彻底重置）') }}</label>
        </template>

        <template v-else-if="mode === 'upgrade'">
          <div class="field" role="group" :aria-label="$t('当前镜像')">
            <label>{{ $t('当前镜像') }} · {{ $t('{count} 台云机', { count: targets.length }) }}</label>
            <div class="current-images">
              <div v-for="d in targets" :key="devKey(d)">
                <span>{{ d.name || d.db_id }}</span>
                <small v-if="hostGroups.size > 1">{{ deviceAddress(d) }}</small>
                <code>{{ d.image || $t('未知镜像') }}</code>
              </div>
            </div>
          </div>
          <div class="field">
            <label for="target-image">{{ $t('目标镜像') }}</label>
            <select id="target-image" ref="imagePicker" :aria-label="$t('目标镜像')" v-model="f.repository"
              :disabled="!images.length || reviewing || busy || submitted" :aria-busy="loadingImages">
              <option value="" disabled>{{ loadingImages ? $t('正在读取镜像…') : images.length ? $t('选择镜像') : $t('暂无同版本、同架构的可用镜像') }}</option>
              <option v-for="img in images" :key="img.repository" :value="img.repository">{{ imageOption(img) }}</option>
            </select>
            <code class="target-ref" v-if="selectedImage">{{ selectedImage.reference }}</code>
          </div>
          <div v-if="reviewing && !submitted" class="rebuild-warning" role="alert">
            <TriangleAlert :size="17" />
            <span>{{ $t('将重建 {count} 台云机并保留原数据卷。运行中的云机会重启，已关机的也会启动。更换前请备份重要数据。', { count: targets.length }) }}</span>
          </div>
          <label v-if="reviewing && !submitted && selectedImage && !selectedImage.validated" class="unverified">
            <input type="checkbox" v-model="acceptUnverified" :aria-label="$t('接受未验证镜像的开机风险')" />
            {{ $t('目标镜像未经启动验证，可能无法开机。我已备份并接受风险。') }}
          </label>
          <div v-if="imageError" class="image-error" role="alert">
            {{ imageError }}
            <button v-if="!submitted" class="sm" :disabled="busy || loadingImages" @click="loadImages">{{ $t('重新读取') }}</button>
          </div>
        </template>

        <template v-else-if="mode === 'gps'">
          <div class="row">
            <div class="field"><label>{{ $t('纬度 (Latitude)') }}</label><input v-model.number="f.lat" type="number" step="0.0001" /></div>
            <div class="field"><label>{{ $t('经度 (Longitude)') }}</label><input v-model.number="f.lon" type="number" step="0.0001" /></div>
          </div>
        </template>

        <template v-else-if="mode === 'locale'">
          <div class="row">
            <div class="field"><label>{{ $t('语言 (如 en / zh / de)') }}</label><input v-model="f.language" /></div>
            <div class="field"><label>{{ $t('国家 (如 US / CN / DE)') }}</label><input v-model="f.country" /></div>
          </div>
          <div class="field"><label>{{ $t('时区 (如 America/New_York / Asia/Shanghai)') }}</label><input v-model="f.timezone" /></div>
        </template>

        <template v-else-if="mode === 'prop'">
          <div class="field">
            <label>{{ $t('属性键值对 JSON') }} · <code>{"persist.kiloray.demo":"1"}</code></label>
            <textarea v-model="f.propJson" rows="4" class="mono"></textarea>
          </div>
          <label style="display:flex;align-items:center;gap:8px"><input type="checkbox" v-model="f.isRestart" style="width:auto" />{{ $t('修改后重启云机') }}</label>
        </template>

        <template v-else-if="mode === 'proxy'">
          <div class="field" v-if="store.proxies.length">
            <label>{{ $t('从代理池快速填充') }}</label>
            <select @change="pickPoolProxy">
              <option value="">{{ $t('-- 选择已保存代理节点 --') }}</option>
              <option v-for="p in store.proxies" :key="p.id" :value="p.id">{{ p.name }} ({{ p.protocol }}://{{ p.host }}:{{ p.port }})</option>
            </select>
          </div>
          <div class="row">
            <div class="field">
              <label>{{ $t('协议 (proxyName)') }}</label>
              <select v-model="f.proxyName">
                <option value="socks5">SOCKS5</option>
                <option value="http">HTTP</option>
                <option value="https">HTTPS</option>
                <option value="shadowsocks">Shadowsocks (SS)</option>
                <option value="shadowsocksr">ShadowsocksR (SSR)</option>
                <option value="vmess">VMess</option>
                <option value="vless">VLESS</option>
              </select>
            </div>
            <div class="field"><label>{{ $t('主机') }}</label><input v-model="f.proxyHost" placeholder="192.0.2.10" class="mono" /></div>
            <div class="field" style="flex:0 0 100px"><label>{{ $t('端口') }}</label><input v-model.number="f.proxyPort" type="number" /></div>
          </div>
          <div class="row" v-if="['socks5','http','https'].includes(f.proxyName)">
            <div class="field"><label>{{ $t('用户名 (可选)') }}</label><input v-model="f.proxyUser" /></div>
            <div class="field"><label>{{ $t('密码 (可选)') }}</label><input v-model="f.proxyPass" type="password" /></div>
          </div>
          <div class="row" v-else-if="['shadowsocks','shadowsocksr'].includes(f.proxyName)">
            <div class="field"><label>{{ $t('加密方式 (cipher)') }}</label><input v-model="f.proxyCipher" placeholder="aes-256-gcm" class="mono" /></div>
            <div class="field"><label>{{ $t('密码') }}</label><input v-model="f.proxyPass" type="password" /></div>
          </div>
          <div class="row" v-else>
            <div class="field"><label>UUID</label><input v-model="f.proxyUuid" placeholder="00000000-0000-0000-0000-000000000000" class="mono" /></div>
            <div class="field"><label>{{ $t('SNI / ServerName (可选)') }}</label><input v-model="f.proxySni" class="mono" /></div>
          </div>
          <button class="danger sm" :disabled="busy" @click="stopProxy">{{ $t('关闭选中云机代理') }}</button>
        </template>

        <template v-else-if="mode === 'shell'">
          <div class="field">
            <label>{{ $t('Android Shell 命令') }}</label>
            <input v-model="f.cmd" class="mono" placeholder="getprop ro.product.model" @keydown.enter="runAction" />
          </div>
          <pre v-if="shellOutput" class="mono" style="background:var(--bg);padding:10px;border-radius:8px;max-height:240px;overflow:auto;font-size:12px">{{ shellOutput }}</pre>
        </template>

        <template v-else-if="mode === 'apk'">
          <div class="field">
            <label>{{ $t('分发方式') }}</label>
            <select v-model="source" :disabled="busy" @change="receipts = []">
              <option value="local">{{ $t('安装本地应用') }}</option>
              <option value="install">{{ $t('从 HTTPS 地址安装应用') }}</option>
              <option value="file">{{ $t('发送至 Download（覆盖同名文件）') }}</option>
            </select>
          </div>
          <template v-if="source !== 'local'">
            <div class="field"><label>{{ $t('公网 HTTPS 地址') }}</label><input v-model.trim="url" type="url" :disabled="busy" placeholder="https://…" /></div>
            <div class="field"><label>{{ $t('文件名（默认取自网址）') }}</label><input v-model.trim="filename" :disabled="busy" /></div>
            <div class="field"><label>{{ $t('SHA-256（可选）') }}</label><input v-model.trim="digest" maxlength="64" :disabled="busy" /></div>
            <div role="status" class="package-receipt" v-for="line in receipts" :key="line">{{ line }}</div>
          </template>
          <div v-else class="field">
            <label>{{ androidPackageFormats }}</label>
            <input ref="packagePicker" type="file" hidden multiple :accept="androidPackageAccept" @change="pickApks" />
            <button :disabled="busy" @click="packagePicker?.click()">{{ $t('选择安装包…') }}</button>
            <div v-for="(p, i) in pickedFiles" :key="i" class="mono" style="font-size:12px;margin-top:6px;color:var(--muted)">
              {{ p.name }} ({{ (p.size / 1024 / 1024).toFixed(2) }} MB)
            </div>
            <div v-if="installError" class="package-receipt" role="alert">{{ installError }}</div>
          </div>
        </template>

        <template v-else-if="mode === 'resources'">
          <div class="row">
            <div class="field">
              <label style="display:flex;align-items:center;gap:6px">
                <input type="checkbox" v-model="f.applyMemory" style="width:auto" />
                {{ $t('内存配额 (MiB)') }}
              </label>
              <input v-model.number="f.memory" @input="f.applyMemory = true" type="number" min="512" max="65536" step="512" />
            </div>
            <div class="field">
              <label style="display:flex;align-items:center;gap:6px">
                <input type="checkbox" v-model="f.applyCpus" style="width:auto" />
                {{ $t('CPU 配额 (核)') }}
              </label>
              <input v-model.number="f.cpus" @input="f.applyCpus = true" type="number" min="0.25" max="16" step="0.5" />
            </div>
          </div>
          <div class="row" style="gap:6px;margin-bottom:10px">
            <button v-for="preset in [2048, 3072, 4096, 5120]" :key="preset" type="button" class="ghost sm" @click="f.memory = preset; f.applyMemory = true">{{ preset / 1024 }} GB</button>
          </div>
          <div class="field">
            <label style="display:flex;align-items:center;gap:6px">
              <input type="checkbox" v-model="f.applyPowerMode" style="width:auto" />
              {{ $t('运行策略') }}
            </label>
            <select v-model="f.powerMode" @change="f.applyPowerMode = true">
              <option value="performance">{{ $t('性能模式（保持完整配额，不休眠不冻结）') }}</option>
              <option value="resident">{{ $t('业务常驻（允许轻度降配，禁止休眠与冻结）') }}</option>
              <option value="balanced">{{ $t('智能节能（动态降配与休眠，不自动冻结）') }}</option>
              <option value="density">{{ $t('极致密度（长时空闲自动冻结，按需解冻）') }}</option>
            </select>
          </div>
          <small style="color:var(--muted)">{{ $t('仅提交已勾选/修改的项，未勾选项保持各云机原配置不变。') }}</small>
        </template>

        <template v-else-if="mode === 'detail'">
          <pre class="mono" style="background:var(--bg);padding:10px;border-radius:8px;max-height:360px;overflow:auto;font-size:12px">{{ detail }}</pre>
        </template>
      </div>
      <div class="modal-foot">
        <button ref="cancelButton" @click="close" :disabled="locked">{{ mode === 'upgrade' && !submitted ? $t('取消') : $t('关闭') }}</button>
        <template v-if="mode === 'upgrade'">
          <button v-if="!reviewing && !submitted" class="primary" :aria-label="$t('更换镜像')" :disabled="busy || !selectedImage" @click="reviewUpgrade">{{ $t('更换镜像…') }}</button>
          <button v-else-if="!submitted || busy" class="primary" :aria-label="$t('确认更换并重启')" :disabled="busy || !selectedImage || (!selectedImage.validated && !acceptUnverified)" @click="submitUpgrade">
            {{ busy ? $t('处理中…') : $t('确认更换并重启') }}
          </button>
        </template>
        <button v-else-if="mode !== 'detail'" class="primary" :disabled="busy || (mode === 'resources' && !f.applyMemory && !f.applyCpus && !f.applyPowerMode)" @click="runAction">
          {{ busy ? $t('执行中…') : $t('确认执行') }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { deviceAddress } from '@/hostIdentity'
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { Disc3, TriangleAlert, X } from 'lucide-vue-next'
import { devKey } from '@/deviceKey'
import { imageArchitecture, imageOption, listImages, usableImage, type ImageProfile } from '@/api/imageProfiles'
import { useAppStore } from '@/stores/appStore'
import { apiRequest } from '@/api/client'
import { androidPackageAccept, androidPackageFormats, installAndroidPackages, readPackageSelection } from '@/api/androidPackages'
import type { DeviceItem } from '@/types'

export type ActionMode = 'rename' | 'clone' | 'renew' | 'upgrade' | 'resources' | 'gps' | 'locale' | 'prop' | 'proxy' | 'shell' | 'apk' | 'detail'

const props = defineProps<{ mode: ActionMode; targets: DeviceItem[] }>()
const detail = computed(() => {
  const { host_address, ...device } = props.targets[0]
  return JSON.stringify({ ...device, host_ip: host_address || device.host_ip }, null, 2)
})
const emit = defineEmits<{ (e: 'close'): void; (e: 'done'): void }>()
const store = useAppStore()
const busy = ref(false)
const shellOutput = ref('')
const adis = ref<any[]>([])
const locked = computed(() => props.mode === 'upgrade' && busy.value)
function close() { if (!locked.value) emit('close') }
const packagePicker = ref<HTMLInputElement>()
const pickedFiles = ref<File[]>([])
const installError = ref('')

const titleMap: Record<ActionMode, string> = {
  rename: '修改名称',
  clone: '克隆云机',
  renew: '一键新机',
  upgrade: '更换镜像',
  resources: '调整资源与策略',
  gps: '修改定位 (GPS)',
  locale: '修改语言与时区',
  prop: '修改系统属性',
  proxy: '设置代理',
  shell: '执行 Shell',
  apk: '应用与文件分发',
  detail: '云机详情'
}

const f = reactive({
  name: props.targets[0]?.name || '',
  cloneName: (props.targets[0]?.name || 'kiloray') + '-clone',
  cloneCount: 1,
  updateProp: true,
  boolStart: true,
  adiID: '',
  wipeData: false,
  repository: '',
  applyMemory: false,
  applyCpus: false,
  applyPowerMode: false,
  memory: Number((props.targets[0] as any)?.memory) || 2048,
  cpus: Number((props.targets[0] as any)?.cpus) || 2,
  powerMode: ((props.targets[0] as any)?.power_mode as string) || 'balanced',
  lat: 37.7749,
  lon: -122.4194,
  language: 'en',
  country: 'US',
  timezone: 'America/Los_Angeles',
  propJson: '{"persist.kiloray.custom":"1"}',
  isRestart: false,
  proxyName: 'socks5',
  proxyHost: '',
  proxyPort: 1080,
  proxyUser: '',
  proxyPass: '',
  proxyCipher: 'aes-256-gcm',
  proxyUuid: '',
  proxySni: '',
  cmd: 'getprop ro.product.model; getprop ro.build.version.release'
})

function pickPoolProxy(ev: Event) {
  const id = (ev.target as HTMLSelectElement).value
  const p = store.proxies.find((x) => x.id === id)
  if (!p) return
  const protoMap: Record<string, string> = { ss: 'shadowsocks', ssr: 'shadowsocksr' }
  f.proxyName = protoMap[p.protocol] || p.protocol
  f.proxyHost = p.host
  f.proxyPort = p.port
  f.proxyUser = p.username || ''
  f.proxyPass = p.password || ''
  if (['vmess', 'vless'].includes(f.proxyName) && p.password) f.proxyUuid = p.password
}

const source = ref('local')
const url = ref('')
const filename = ref('')
const digest = ref('')
const receipts = ref<string[]>([])

const hostGroups = computed(() => {
  const groups = new Map<string, DeviceItem[]>()
  for (const d of props.targets) {
    const key = `${d.host_ip}:${d.host_port || 18182}`
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(d)
  }
  return groups
})
const images = ref<ImageProfile[]>([])
const selectedImage = computed(() => images.value.find(i => i.repository === f.repository))
const loadingImages = ref(false)
const reviewing = ref(false)
const acceptUnverified = ref(false)
const submitted = ref(false)
const imageError = ref('')
const imagePicker = ref<HTMLSelectElement>()
const cancelButton = ref<HTMLButtonElement>()

function sameImage(a: ImageProfile, b: ImageProfile) {
  return a.validated === b.validated && a.repository === b.repository && a.reference === b.reference && a.name === b.name &&
    String(a.android) === String(b.android) && imageArchitecture(a) === imageArchitecture(b) &&
    (!a.arm_translation || a.image_id === b.image_id) &&
    (a.arm_translation || '') === (b.arm_translation || '')
}

async function availableImages(recheck = false) {
  const perHost = await Promise.all(Array.from(hostGroups.value, async ([, devices]) => {
    const address = deviceAddress(devices[0])
    const host = store.hosts.find(h => h.ip === devices[0].host_ip && h.port === (devices[0].host_port || 18182))
    if (!host) throw new Error(t('找不到主机 {address}', { address }))
    if (devices.length > 32) throw new Error(t('{address} 每次最多可更换 32 台云机的镜像', { address }))
    const profiles = await listImages(host)
    if (recheck) {
      const result = await apiRequest<{list: DeviceItem[]}>(host.ip, '/container_api/v1/get_db', {}, { port: host.port })
      if (result.code !== 200 || !Array.isArray(result.data?.list) || devices.some(d => {
        const fresh = result.data.list.find(row => row.db_id === d.db_id)
        return !fresh || fresh.image !== d.image || fresh.created !== d.created || fresh.aosp_version !== d.aosp_version
      })) throw new Error(t('{address} 云机清单已变化或无法核对，请刷新后重新选择。', { address }))
    }
    const current = devices.map(d => {
      const match = profiles.find(p => p.reference === d.image)
      if (!d.image || !match?.architecture || !d.aosp_version || String(match.android) !== String(d.aosp_version)) {
        throw new Error(t('{name} 当前镜像的版本或架构无法核对。', { name: d.name || d.db_id }))
      }
      return match
    })
    return profiles.filter(img =>
      (img.validated === true || img.imported) && usableImage(img) && !!img.name && !!img.reference && !!img.repository &&
      profiles.filter(p => [p.repository, p.name, p.reference].includes(img.repository)).length === 1 &&
      current.every(src => src.reference !== img.reference && src.repository !== img.repository &&
        String(src.android) === String(img.android) && imageArchitecture(src) === imageArchitecture(img) &&
        (src.arm_translation || '') === (img.arm_translation || '')))
  }))
  return (perHost[0] || []).filter(img => perHost.every(list => list.some(p => sameImage(p, img))))
}

async function loadImages() {
  if (loadingImages.value || busy.value || submitted.value) return
  loadingImages.value = true
  imageError.value = f.repository = ''
  images.value = []
  reviewing.value = false
  try {
    images.value = await availableImages()
  } catch (e) {
    imageError.value = e instanceof Error ? e.message : t('镜像列表不可用')
  } finally {
    loadingImages.value = false
    await nextTick()
    if (document.activeElement === document.body) (images.value.length ? imagePicker : cancelButton).value?.focus()
  }
}

async function reviewUpgrade() {
  if (busy.value || submitted.value || !selectedImage.value) return
  acceptUnverified.value = false
  reviewing.value = true
  await nextTick()
  cancelButton.value?.focus()
}

async function submitUpgrade(event: MouseEvent) {
  const image = selectedImage.value
  if (!image || (!image.validated && !acceptUnverified.value) || !reviewing.value || busy.value || submitted.value || event.detail > 1) return
  busy.value = true
  imageError.value = ''
  let confirmed = 0
  try {
    // Resolve all hosts before the first rebuild. A failed batch may already
    // have changed earlier devices, so never automatically resubmit the batch.
    if (!(await availableImages(true)).some(p => sameImage(p, image))) throw new Error(t('目标镜像已变化或不可用。'))
    submitted.value = true
    for (const devices of hostGroups.value.values()) {
      const address = deviceAddress(devices[0])
      const result = await apiRequest<{list: DeviceItem[]}>(devices[0].host_ip, '/container_api/v1/upgrade_image', {
        db_ids: devices.map(d => d.db_id), repository: image.repository
      }, { port: devices[0].host_port || 18182, timeoutMs: 180000 * devices.length })
      if (result.code !== 200 || !Array.isArray(result.data?.list) ||
          !devices.every(d => result.data.list.some(row => row.db_id === d.db_id && row.image === image.reference))) {
        throw new Error(t('{address} 未返回完整的镜像更换回执。', { address }))
      }
      confirmed += devices.length
    }
    store.notify(t('已收到 {count} 台云机的重建回执，开机状态待确认', { count: confirmed }), 'ok')
    emit('close')
  } catch (e) {
    imageError.value = e instanceof Error ? e.message : t('镜像更换结果未确认。')
    if (submitted.value) {
      imageError.value += ' ' + t('已确认重建 {count} / {total} 台，请核对云机状态。', { count: confirmed, total: props.targets.length })
    } else {
      reviewing.value = false
      images.value = []
      f.repository = ''
    }
  } finally {
    busy.value = false
    if (submitted.value) emit('done')
  }
}

function pickApks(event: Event) {
  pickedFiles.value = readPackageSelection(event)
  installError.value = ''
}

async function stopProxy() {
  busy.value = true
  try {
    const errors: string[] = []
    for (const d of props.targets) {
      const res = await apiRequest(d.host_ip, `/android_api/v1/proxy_stop/${d.db_id}`, undefined, {
        port: d.host_port || 18182,
        method: 'GET'
      })
      if (res.code !== 200) errors.push(`${d.name || d.db_id}: ${res.msg}`)
    }
    if (errors.length) {
      store.notify(t('关闭代理部分失败 ({count}/{total}) · {error}', { count: errors.length, total: props.targets.length, error: errors[0] }), 'err')
      return
    }
    store.notify(t('已关闭代理'), 'ok')
    emit('done')
    emit('close')
  } finally {
    busy.value = false
  }
}

async function runAction() {
  if (busy.value || props.mode === 'upgrade') return
  busy.value = true
  try {
    const byHost = hostGroups.value

    if (props.mode === 'rename') {
      const d = props.targets[0]
      const res = await apiRequest(d.host_ip, `/container_api/v1/rename/${d.db_id}/${encodeURIComponent(f.name.trim())}`, undefined, { port: d.host_port || 18182 })
      if (res.code !== 200) throw new Error(res.msg)
    } else if (props.mode === 'clone') {
      const d = props.targets[0]
      const res = await apiRequest(d.host_ip, '/container_api/v1/clone', {
        db_id: d.db_id, user_name: f.cloneName, count: f.cloneCount,
        update_prop: f.updateProp, bool_start: f.boolStart
      }, { port: d.host_port || 18182, timeoutMs: 240000 })
      if (res.code !== 200) throw new Error(res.msg)
    } else if (props.mode === 'renew') {
      for (const [, list] of byHost) {
        const payload: any = { db_ids: list.map((x) => x.db_id), wipeData: f.wipeData }
        if (f.adiID) payload.adiID = f.adiID
        const res = await apiRequest(list[0].host_ip, '/container_api/v1/replace_devinfo', payload, { port: list[0].host_port || 18182, timeoutMs: 180000 })
        if (res.code !== 200) throw new Error(res.msg)
      }
    } else if (props.mode === 'resources') {
      for (const d of props.targets) {
        const payload: Record<string, any> = { db_id: d.db_id }
        if (f.applyMemory) payload.memory = Math.round(Number(f.memory))
        if (f.applyCpus) payload.cpus = Number(f.cpus)
        if (f.applyPowerMode) payload.power_mode = f.powerMode
        const res = await apiRequest(d.host_ip, '/container_api/v1/update_resources', payload, { port: d.host_port || 18182, timeoutMs: 30000 })
        if (res.code !== 200) throw new Error(res.msg)
      }
    } else if (props.mode === 'gps') {
      for (const d of props.targets) {
        const res = await apiRequest(d.host_ip, `/android_api/v1/gps_inject/${d.db_id}`, { lat: f.lat, lon: f.lon }, { port: d.host_port || 18182 })
        if (res.code !== 200) throw new Error(res.msg)
      }
    } else if (props.mode === 'locale') {
      const errors: string[] = []
      for (const d of props.targets) {
        const r1 = await apiRequest(d.host_ip, `/android_api/v1/timezone_set/${d.db_id}`, { timezone: f.timezone }, { port: d.host_port || 18182 })
        if (r1.code !== 200) errors.push(t('{name} 时区 · {error}', { name: d.name || d.db_id, error: r1.msg }))
        const r2 = await apiRequest(d.host_ip, `/android_api/v1/language_set/${d.db_id}`, { language: f.language, country: f.country }, { port: d.host_port || 18182 })
        if (r2.code !== 200) errors.push(t('{name} 语言 · {error}', { name: d.name || d.db_id, error: r2.msg }))
      }
      if (errors.length) throw new Error(errors[0])
    } else if (props.mode === 'prop') {
      const parsed = JSON.parse(f.propJson)
      for (const [, list] of byHost) {
        const res = await apiRequest(list[0].host_ip, '/container_api/v1/update_user_prop', {
          db_ids: list.map((x) => x.db_id), user_prop: parsed, isRestart: f.isRestart
        }, { port: list[0].host_port || 18182, timeoutMs: 120000 })
        if (res.code !== 200) throw new Error(res.msg)
      }
    } else if (props.mode === 'proxy') {
      const payload: Record<string, any> = {
        engineType: 0,
        proxyType: 'proxy',
        proxyName: f.proxyName,
        ip: f.proxyHost.trim(),
        port: Number(f.proxyPort)
      }
      if (['socks5', 'http', 'https'].includes(f.proxyName)) {
        if (f.proxyUser.trim()) payload.account = f.proxyUser.trim()
        if (f.proxyPass) payload.password = f.proxyPass
      } else if (['shadowsocks', 'shadowsocksr'].includes(f.proxyName)) {
        payload.cipher = f.proxyCipher.trim()
        payload.password = f.proxyPass
      } else {
        payload.uuid = f.proxyUuid.trim()
        if (f.proxySni.trim()) payload.servername = f.proxySni.trim()
      }
      const errors: string[] = []
      for (const d of props.targets) {
        const res = await apiRequest(d.host_ip, `/android_api/v1/proxy_set/${d.db_id}`, payload, { port: d.host_port || 18182, timeoutMs: 60000 })
        if (res.code !== 200) errors.push(`${d.name || d.db_id}: ${res.msg}`)
      }
      if (errors.length) throw new Error(t('代理设置失败 ({count}/{total}) · {error}', { count: errors.length, total: props.targets.length, error: errors[0] }))
    } else if (props.mode === 'shell') {
      const lines: string[] = []
      for (const d of props.targets) {
        const res = await apiRequest(d.host_ip, `/android_api/v2/${d.db_id}/system/shell`, { command: f.cmd }, { port: d.host_port || 18182 })
        lines.push(`=== ${d.name || d.db_id} (exit=${res.data?.exit_code ?? res.code}) ===\n${res.data?.stdout || res.msg || ''}`)
      }
      shellOutput.value = lines.join('\n')
      return
    } else if (props.mode === 'apk' && source.value !== 'local') {
      if (!url.value.startsWith('https://')) throw new Error(t('请输入 HTTPS 地址'))
      if (digest.value && !/^[a-f0-9]{64}$/i.test(digest.value)) throw new Error(t('SHA-256 应为 64 位十六进制字符'))
      const action = source.value === 'file' ? 'upload_file_from_url_batch' : 'install_apk_from_url_batch'
      receipts.value = []
      for (const list of byHost.values()) {
        const result = await apiRequest(list[0].host_ip, '/android_api/v1/' + action, {
          db_ids: list.map(d => d.db_id).join(','), url: url.value, filename: filename.value || undefined,
          sha256: digest.value || undefined
        }, { port: list[0].host_port || 18182, timeoutMs: 150000 + list.length * 240000 }).catch(() => ({
          code: 503, data: {} as any, msg: t('连接中断，结果未确认')
        }))
        for (const d of list) {
          const receipt = result.data?.results?.[d.db_id]
          receipts.value.push([deviceAddress(d), d.name, d.db_id, receipt?.code === 200 ? t('已完成') : receipt?.msg || (result.code === 200 ? t('缺少设备回执') : result.msg)].join(' · '))
        }
      }
      emit('done')
      return
    } else if (props.mode === 'apk') {
      installError.value = ''
      for (const list of byHost.values()) {
        await installAndroidPackages(list[0].host_ip, list[0].host_port || 18182, list.map(d => d.db_id), pickedFiles.value)
      }
    }

    store.notify(t('{action}成功', { action: t(titleMap[props.mode]) }), 'ok')
    emit('done')
    emit('close')
  } catch (e: any) {
    if (props.mode === 'apk' && source.value === 'local') installError.value = e.message || t('安装失败')
    else store.notify(e.message || t('操作失败'), 'err')
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  const first = props.targets[0]
  if (!first) return
  if (props.mode === 'renew') {
    const version = String(first.aosp_version)
    if (!/^[1-9][0-9]?$/.test(version) || props.targets.some(d => String(d.aosp_version) !== version)) return
    try {
      const available = await Promise.all(Array.from(hostGroups.value.values(), async ([d]) => {
        const r = await apiRequest(d.host_ip, '/v1/get_adi_list?aosp_version=' + version, undefined, { port: d.host_port || 18182 })
        return r.code === 200 && Array.isArray(r.data?.list)
          ? r.data.list.filter((a: any) => String(a.aosp_version ?? a.asopVersion) === version) : []
      }))
      adis.value = available[0].filter((a: any) => available.every(rows => rows.some((b: any) =>
        b.adiID === a.adiID && b.model === a.model && b.brand === a.brand)))
    } catch { adis.value = [] }
  } else if (props.mode === 'upgrade') {
    await loadImages()
  }
})
</script>

<style scoped>
.unverified { display:flex; align-items:center; gap:8px; color:var(--warn); }
.current-images { max-height:180px; overflow:auto; background:var(--well); border-radius:13px; }
.current-images > div { display:grid; grid-template-columns:1fr auto; gap:3px 8px; padding:10px 13px; overflow-wrap:anywhere; }
.current-images > div + div { border-top:1px solid var(--border); }
.current-images small, .current-images code, .target-ref { font-size:.9rem; color:var(--muted); }
.current-images code { grid-column:1 / -1; }
.target-ref { display:block; margin-top:7px; overflow-wrap:anywhere; }
.rebuild-warning, .image-error { display:flex; align-items:flex-start; gap:10px; padding:12px; border-radius:12px; overflow-wrap:anywhere; }
.rebuild-warning { color:var(--warn); background:var(--signal-bg); }
.image-error { color:var(--danger); background:var(--danger-bg); }
.image-error button { flex:none; margin-left:auto; }
.package-receipt { overflow-wrap:anywhere; user-select:text; }
.package-receipt[role="alert"] { color:var(--danger); }
</style>
