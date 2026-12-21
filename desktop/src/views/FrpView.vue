<template>
  <div class="page">
    <div class="remote">
      <div class="page-head">
        <select v-model="hostId" :aria-label="$t('连接主机')" :disabled="busy || !store.hosts.length">
          <option v-if="!store.hosts.length" value="">{{ $t('暂无主机') }}</option>
          <option v-for="h in store.hosts" :key="h.id" :value="h.id">{{ hostLabel(h) }}</option>
        </select>
        <button class="ghost" :aria-label="$t('刷新隧道')" :disabled="busy || !host" @click="request('status')"><RefreshCw :size="16" /></button>
      </div>

      <section class="panel-card" aria-labelledby="tunnel-title" :aria-busy="busy">
        <div class="page-head">
          <div class="resource-title">
            <span class="metal-icon"><Network :size="19" /></span>
            <h2 id="tunnel-title">{{ $t('FRP 公网连接') }}</h2>
            <span class="badge" role="status">{{ $t(label) }}</span>
          </div>
          <div class="resource-tools">
            <span v-if="status?.configured && !paired" class="badge"><Lock :size="12" />{{ $t('仅配对连接可管理') }}</span>
            <button v-else-if="active" :disabled="busy" @click="askToStop"><Square :size="13" />{{ $t('停止连接') }}</button>
            <button v-else class="primary" :disabled="busy || !paired || !endpoint" @click="request('enable')">
              <Play :size="14" />{{ $t('启动连接') }}
            </button>
          </div>
        </div>
        <dl v-if="status?.configured">
          <div><dt>{{ $t('KILORAY 入口') }}</dt><dd class="mono">{{ endpoint || $t('地址不可用') }}</dd></div>
          <div><dt>{{ $t('FRP 客户端') }}</dt><dd>{{ status.running ? $t('运行中') : $t('未运行') }}</dd></div>
          <div><dt>{{ $t('HTTPS 配对证书') }}</dt><dd>{{ connected ? $t('已验证') : $t('未验证') }}</dd></div>
        </dl>
        <p v-if="error || status?.error" role="alert">{{ error ? $t(error) : status?.error }}</p>
      </section>
    </div>

    <div v-if="confirmStop" class="modal-backdrop" v-dialog="cancelStop" @click.self="cancelStop">
      <div class="modal">
        <div class="modal-head"><span>{{ $t('停止这台主机的 FRP 连接？') }}</span></div>
        <div class="modal-body">
          <strong class="mono">{{ endpoint || host?.name }}</strong>
          {{ $t('通过此入口访问的客户端会断开。直连和已有配对码仍然有效。') }}
        </div>
        <div class="modal-foot">
          <button @click="cancelStop">{{ $t('取消') }}</button>
          <button class="danger" @click="request('disable')">{{ $t('停止连接') }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Lock, Network, Play, RefreshCw, Square } from 'lucide-vue-next'
import { hostLabel } from '@/hostIdentity'
import { useAppStore } from '@/stores/appStore'
import { apiRequest, pairedId } from '@/api/client'

interface TunnelStatus {
  kind: string
  configuration_only?: boolean
  configured: boolean
  enabled: boolean
  running: boolean
  connected: boolean
  endpoint: string
  error: string
}

const store = useAppStore()
const hostId = ref(store.activeHost?.id || '')
const host = computed(() => store.hosts.find(h => h.id === hostId.value))
const paired = computed(() => !!pairedId(host.value?.ip || ''))
const busy = ref(false)
const status = ref<TunnelStatus>()
const error = ref('')
const confirmStop = ref(false)
const active = computed(() => status.value?.configured && (status.value.enabled || status.value.running))
const endpoint = computed(() => {
  if (!status.value?.configured || !status.value.endpoint) return ''
  try {
    const url = new URL(status.value.endpoint)
    if (url.protocol === 'https:' && !url.username && !url.password && url.pathname === '/' && !url.search && !url.hash) return url.origin
  } catch { /* Invalid host configuration */ }
  return ''
})
const connected = computed(() => !!endpoint.value && status.value?.connected && status.value.running && status.value.enabled)
const label = computed(() => {
  const t = status.value
  if (!t) return busy.value ? '正在读取…' : '不可用'
  if (!t.configured) return t.error ? '配置异常' : '主机管理员尚未配置'
  if (connected.value) return '已连接'
  if (t.error || !endpoint.value) return '连接异常'
  if (!t.enabled) return t.running ? '正在停止…' : '已停止'
  return t.running ? '正在连接…' : '正在启动…'
})

let revision = 0
let poll: number | undefined
function askToStop() {
  // Keep the exact destination visible throughout the confirmation.
  revision++
  clearTimeout(poll)
  confirmStop.value = true
}
function cancelStop() {
  confirmStop.value = false
  request('status', true)
}

async function request(action: 'status' | 'enable' | 'disable', background = false) {
  const h = host.value
  if (!h || busy.value) return
  if (action !== 'status' && !paired.value) return
  if (action === 'enable' && (!endpoint.value || active.value)) return
  if (action === 'disable' && (!confirmStop.value || !active.value)) return
  confirmStop.value = false
  clearTimeout(poll)
  const current = ++revision
  busy.value = !background
  try {
    const res = await apiRequest<TunnelStatus>(h.ip, '/tunnel/' + action,
      action === 'status' ? undefined : {}, { port: h.port, timeoutMs: action === 'status' ? 8000 : 15000 })
    if (current !== revision) return
    const t = res.data
    if (res.code !== 200) {
      status.value = undefined
      error.value = res.code === 403 ? '主机要求使用已配对的加密连接'
        : action === 'status' ? '无法读取连接状态' : '操作未确认，正在重新读取状态'
    } else if (t?.kind !== 'frp' || t.configuration_only ||
      ![t.configured, t.enabled, t.running, t.connected].every(v => typeof v === 'boolean')) {
      status.value = undefined
      error.value = '此主机不支持 FRP 公网连接'
    } else {
      status.value = t
      error.value = ''
    }
  } catch {
    if (current !== revision) return
    status.value = undefined
    error.value = action === 'disable' ? '无法连接主机，停止状态待确认' : '无法连接主机'
  } finally {
    if (current === revision) {
      busy.value = false
      const delay = action !== 'status' || (active.value && !connected.value && !status.value?.error) ? 2000 : 12000
      poll = window.setTimeout(() => request('status', true), delay)
    }
  }
}

watch([hostId, () => host.value?.ip, () => host.value?.port], () => {
  revision++
  clearTimeout(poll)
  confirmStop.value = false
  busy.value = false
  status.value = undefined
  error.value = ''
  if (!host.value) hostId.value = store.activeHost?.id || ''
  else request('status')
}, { immediate: true })
onBeforeUnmount(() => {
  revision++
  clearTimeout(poll)
})
</script>

<style scoped>
.remote { width: min(100%, 740px); margin: 0 auto; display: grid; gap: 18px; }
.resource-title { flex-wrap: wrap; }
dl { margin: 20px 0 0; }
dl > div { border-top: 1px solid var(--border); display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 8px; padding: 15px 0; }
dl > div:last-child { padding-bottom: 0; }
dt { color: var(--muted); }
dd { margin: 0; font-weight: 550; }
.mono { user-select: text; overflow-wrap: anywhere; }
[role=alert] { margin: 16px 0 0; color: var(--danger); }
.modal { width: min(435px, 94vw); }
</style>
