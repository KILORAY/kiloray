<template>
  <div class="page ios-page">
    <div class="panel-card ios-toolbar">
      <div class="ios-host-select">
        <label>{{ $t('目标主机') }}</label>
        <select v-model="hostId">
          <option v-for="h in store.hosts" :key="h.id" :value="h.id">{{ h.name }} ({{ h.pairedAddress || h.ip }})</option>
        </select>
        <span v-if="caps" class="pill" :class="caps.supported ? 'ok' : 'warn'">
          {{ caps.supported ? $t('ARM64 原生支持 ({arch})', { arch: caps.architecture }) : $t(caps.reason || '不支持 iOS 容器') }}
        </span>
      </div>
      <div class="ios-actions">
        <button class="ghost sm" :disabled="loading" @click="refresh">{{ $t('刷新') }}</button>
        <button class="primary sm" :disabled="!caps?.supported || creating" @click="createOpen = !createOpen">
          {{ createOpen ? $t('收起新建') : $t('+ 新建 iOS 云机') }}
        </button>
      </div>
    </div>

    <div v-if="createOpen && caps?.supported" class="panel-card ios-create">
      <div class="create-row">
        <div class="field">
          <label>{{ $t('名称') }}</label>
          <input v-model="form.name" :placeholder="$t('例如 iOS-01')" />
        </div>
        <div class="field">
          <label>{{ $t('iPhone 机型') }}</label>
          <select v-model="form.device">
            <option value="">{{ $t('自动随机机型') }}</option>
            <option v-for="d in caps.devices" :key="d" :value="d">{{ d }}</option>
          </select>
        </div>
        <div class="field">
          <label>{{ $t('内存 (MiB)') }}</label>
          <input v-model.number="form.memory" type="number" min="2048" max="65536" step="512" />
        </div>
        <div class="field">
          <label>{{ $t('CPU 核数') }}</label>
          <input v-model.number="form.cpus" type="number" min="1" max="16" step="0.5" />
        </div>
        <div class="field">
          <label>{{ $t('刷新率 (Hz)') }}</label>
          <input v-model.number="form.refresh" type="number" min="15" max="120" step="5" />
        </div>
        <button class="primary" :disabled="creating" @click="createVm">{{ creating ? $t('创建中…') : $t('确认创建并启动') }}</button>
      </div>
    </div>

    <div class="ios-layout">
      <div class="ios-list">
        <div v-if="!vms.length" class="panel-card empty">
          {{ loading ? $t('加载中…') : (caps?.supported ? $t('暂无 iOS 云机，点击右上角「新建 iOS 云机」即可创建。') : $t('请选择支持 ARM64 Linux 的主机。')) }}
        </div>
        <div v-for="vm in vms" :key="vm.id" class="panel-card ios-card" :class="{ active: activeId === vm.id }">
          <div class="card-head">
            <div>
              <strong>{{ vm.name }}</strong>
              <span class="sub">{{ vm.device }} · {{ vm.memory }} MiB · {{ vm.refresh }}Hz</span>
            </div>
            <span class="pill" :class="vm.state === 'running' ? 'ok' : ''">{{ states[vm.state] ? $t(states[vm.state]) : vm.state }}</span>
          </div>
          <div class="card-btns">
            <button v-if="vm.state === 'running'" class="primary sm" @click="openScreen(vm)">{{ $t('客户端投屏控制') }}</button>
            <button v-if="vm.state !== 'running'" class="sm" @click="runAction('run', vm.id)">{{ $t('启动') }}</button>
            <button v-if="vm.state === 'running'" class="sm" @click="runAction('stop', vm.id)">{{ $t('停止') }}</button>
            <button class="ghost sm" @click="showLogs(vm.id)">{{ $t('日志') }}</button>
            <button class="ghost sm danger" @click="runAction('delete', vm.id)">{{ $t('删除') }}</button>
          </div>
        </div>
      </div>

      <div v-if="activeVm" class="panel-card ios-viewer">
        <div class="viewer-head">
          <div>
            <strong>{{ activeVm.name }}</strong>
            <span class="sub">{{ activeVm.device }} · {{ $t(panelMeta) }}</span>
          </div>
          <button class="ghost sm" @click="closeScreen">{{ $t('关闭投屏') }}</button>
        </div>
        <div class="stage">
          <img
            ref="screenRef"
            :src="streamSrc"
            :alt="$t('iOS 实时画面')"
            draggable="false"
            @pointerdown="onPointerDown"
            @pointermove="onPointerMove"
            @pointerup="onPointerUp"
            @pointercancel="onPointerUp"
          />
          <div v-if="!panelReady" class="overlay">{{ $t(panelStatusText) }}</div>
        </div>
        <div class="viewer-controls">
          <button class="sm" @click="homeSwipe">{{ $t('Home 上滑') }}</button>
          <button class="sm" @click="sendKey('power')">{{ $t('电源 / 唤醒') }}</button>
          <button class="sm" @click="sendKey('volup')">{{ $t('音量 +') }}</button>
          <button class="sm" @click="sendKey('voldown')">{{ $t('音量 -') }}</button>
          <button class="sm" @click="controlCenter">{{ $t('控制中心') }}</button>
        </div>
      </div>
    </div>

    <div v-if="logLines.length" class="panel-card ios-logs">
      <div class="viewer-head">
        <strong>{{ $t('实例日志 ({name})', { name: logTarget }) }}</strong>
        <button class="ghost sm" @click="logLines = []">{{ $t('关闭') }}</button>
      </div>
      <pre>{{ logLines.join('\n') }}</pre>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { apiRequest, baseUrl } from '@/api/client'
import { useAppStore } from '@/stores/appStore'

interface IosVm {
  id: string
  name: string
  device: string
  image: string
  state: string
  memory: number
  cpus?: number
  refresh: number
  web_port: number
}

const store = useAppStore()
const hostId = ref(store.hosts[0]?.id || '')
const host = computed(() => store.hosts.find((h) => h.id === hostId.value) || store.hosts[0])
const caps = ref<any>(null)
const vms = ref<IosVm[]>([])
const loading = ref(false)
const creating = ref(false)
const createOpen = ref(false)
const activeId = ref('')
const activeVm = computed(() => vms.value.find((v) => v.id === activeId.value) || null)
const screenRef = ref<HTMLImageElement | null>(null)
const panelReady = ref(false)
const states: Record<string, string> = { running: '运行中', stopped: '已关机', exited: '已关机', created: '待启动', paused: '已暂停' }
const panelMeta = ref('连接中…')
const panelStatusText = ref('正在连接 iOS 实例，首次启动需下载并准备固件…')
const logTarget = ref('')
const logLines = ref<string[]>([])
let pointerDown = false
let pollTimer: number | undefined

const form = reactive({
  name: 'kiloray-ios-1',
  device: '',
  memory: 6144,
  cpus: 2,
  refresh: 30
})

const streamSrc = computed(() => {
  if (!host.value || !activeVm.value) return ''
  return `${baseUrl(host.value.ip, host.value.port)}/ios_api/v1/panel/${activeVm.value.id}/stream.mjpg`
})

async function refresh() {
  if (!host.value) return
  loading.value = true
  try {
    const [capRes, listRes] = await Promise.all([
      apiRequest(host.value.ip, '/ios_api/v1/capabilities', undefined, { port: host.value.port }),
      apiRequest(host.value.ip, '/ios_api/v1/list', undefined, { port: host.value.port })
    ])
    if (capRes.code === 200) caps.value = capRes.data
    if (listRes.code === 200) vms.value = listRes.data?.list || []
  } catch (e: any) {
    store.notify(e?.message || t('读取 iOS 主机状态失败'), 'err')
  } finally {
    loading.value = false
  }
}

async function createVm() {
  if (!host.value) return
  creating.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/create', {
      name: form.name.trim() || 'kiloray-ios',
      ...(form.device ? { device: form.device } : {}),
      memory: form.memory,
      cpus: form.cpus,
      refresh: form.refresh,
      bool_start: true
    }, { port: host.value.port })
    if (res.code !== 200) throw new Error(res.msg || t('创建 iOS 云机失败'))
    createOpen.value = false
    form.name = 'kiloray-ios-' + (vms.value.length + 2)
    await refresh()
    if (res.data?.id) activeId.value = res.data.id
  } catch (e: any) {
    store.notify(e?.message || t('创建 iOS 云机失败'), 'err')
  } finally {
    creating.value = false
  }
}

async function runAction(action: 'run' | 'stop' | 'reboot' | 'delete', id: string) {
  if (!host.value) return
  try {
    const res = await apiRequest(host.value.ip, `/ios_api/v1/${action}`, { ids: [id] }, { port: host.value.port })
    if (res.code !== 200) throw new Error(res.msg)
    if (action === 'delete' && activeId.value === id) closeScreen()
    await refresh()
  } catch (e: any) {
    store.notify(e?.message || t('操作失败'), 'err')
  }
}

async function showLogs(id: string) {
  if (!host.value) return
  try {
    const res = await apiRequest(host.value.ip, `/ios_api/v1/logs/${id}?tail=50`, undefined, { port: host.value.port })
    if (res.code === 200) {
      logTarget.value = id
      logLines.value = res.data?.lines || []
    }
  } catch (e: any) {
    store.notify(e?.message || t('读取日志失败'), 'err')
  }
}

function openScreen(vm: IosVm) {
  activeId.value = vm.id
  panelReady.value = false
  panelStatusText.value = '正在连接 iOS 画面…'
  startPolling()
}

function closeScreen() {
  activeId.value = ''
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = undefined }
}

async function panelPost(subpath: string, body: Record<string, any>) {
  if (!host.value || !activeVm.value) return
  try {
    await fetch(`${baseUrl(host.value.ip, host.value.port)}/ios_api/v1/panel/${activeVm.value.id}/${subpath}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    })
  } catch { /* ignore transient touch error */ }
}

function coords(e: PointerEvent) {
  const el = screenRef.value
  if (!el) return [0.5, 0.5]
  const r = el.getBoundingClientRect()
  return [
    Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)),
    Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))
  ]
}

function onPointerDown(e: PointerEvent) {
  e.preventDefault()
  ;(e.currentTarget as HTMLElement)?.setPointerCapture?.(e.pointerId)
  pointerDown = true
  const [x, y] = coords(e)
  panelPost('api/touch', { phase: 0, x, y })
}

function onPointerMove(e: PointerEvent) {
  if (!pointerDown) return
  const [x, y] = coords(e)
  panelPost('api/touch', { phase: 1, x, y })
}

function onPointerUp(e: PointerEvent) {
  if (!pointerDown) return
  pointerDown = false
  const [x, y] = coords(e)
  panelPost('api/touch', { phase: 2, x, y })
}

function sendKey(name: string) { panelPost('api/key', { name }) }
function homeSwipe() { panelPost('api/swipe', { x0: 0.5, y0: 0.995, x1: 0.5, y1: 0.4, duration: 0.25 }) }
function controlCenter() { panelPost('api/swipe', { x0: 0.85, y0: 0.0, x1: 0.85, y1: 0.45, duration: 0.25 }) }

async function pollPanel() {
  if (!host.value || !activeVm.value) return
  try {
    const r = await fetch(`${baseUrl(host.value.ip, host.value.port)}/ios_api/v1/panel/${activeVm.value.id}/api/status`)
    const s = await r.json()
    if (s.frames > 0) {
      panelReady.value = true
      panelMeta.value = `${s.width}x${s.height} · #${s.frames}`
    } else {
      panelReady.value = false
      panelStatusText.value = s.connected ? '已连上 iOS 渲染管线，等待首帧画面…' : '正在启动 iOS（首次启动需下载并解包固件）…'
      panelMeta.value = s.connected ? '等待首帧…' : '启动中…'
    }
  } catch {
    panelReady.value = false
    panelStatusText.value = '正在等待 iOS 固件准备与启动，可点击「日志」查看进度…'
  }
  if (activeVm.value) pollTimer = window.setTimeout(pollPanel, 1500)
}

function startPolling() {
  if (pollTimer) clearTimeout(pollTimer)
  pollPanel()
}

watch(host, () => { closeScreen(); refresh() }, { immediate: true })
onBeforeUnmount(() => { if (pollTimer) clearTimeout(pollTimer) })
</script>

<style scoped>
.ios-page { display: flex; flex-direction: column; gap: 14px; }
.ios-toolbar { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
.ios-host-select { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.ios-actions { display: flex; gap: 8px; }
.create-row { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; }
.field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
.ios-layout { display: grid; grid-template-columns: minmax(300px, 420px) 1fr; gap: 14px; align-items: start; }
@media (max-width: 960px) { .ios-layout { grid-template-columns: 1fr; } }
.ios-list { display: flex; flex-direction: column; gap: 10px; }
.ios-card { display: flex; flex-direction: column; gap: 10px; }
.ios-card.active { border-color: var(--accent); }
.card-head, .viewer-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.sub { display: block; font-size: 12px; color: var(--muted); }
.card-btns { display: flex; gap: 6px; flex-wrap: wrap; }
.ios-viewer { display: flex; flex-direction: column; align-items: center; gap: 12px; }
.stage { position: relative; background: #000; border-radius: 22px; overflow: hidden; min-height: 460px; min-width: 240px; display: flex; align-items: center; justify-content: center; }
.stage img { display: block; max-height: 68vh; max-width: 100%; width: auto; height: auto; touch-action: none; cursor: pointer; }
.overlay { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; text-align: center; padding: 20px; background: rgba(0, 0, 0, 0.72); color: #eee; font-size: 13px; }
.viewer-controls { display: flex; gap: 8px; flex-wrap: wrap; justify-content: center; }
.ios-logs pre { max-height: 220px; overflow: auto; font-size: 11px; margin: 8px 0 0; white-space: pre-wrap; }
.pill { padding: 2px 8px; border-radius: 999px; font-size: 11px; background: var(--surface-2); }
.pill.ok { color: #16a34a; }
.pill.warn { color: #d97706; }
.danger { color: var(--danger); }
</style>
