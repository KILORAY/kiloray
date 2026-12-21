<template>
  <div class="modal-backdrop" @click.self="emit('close')">
    <div class="ios-modal panel-card">
      <div class="ios-modal-head">
        <div>
          <strong>{{ device.name || device.db_id }}</strong>
          <span class="ios-sub">iOS · {{ device.model || 'iPhone' }} · {{ $t(meta) }}</span>
        </div>
        <button class="ghost sm" @click="emit('close')">{{ $t('关闭') }}</button>
      </div>
      <div class="ios-stage">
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
        <div v-if="!ready" class="ios-overlay">{{ $t(statusText) }}</div>
      </div>
      <div class="ios-controls">
        <button class="sm" @click="homeSwipe">{{ $t('Home 上滑') }}</button>
        <button class="sm" @click="sendKey('power')">{{ $t('电源 / 唤醒') }}</button>
        <button class="sm" @click="sendKey('volup')">{{ $t('音量 +') }}</button>
        <button class="sm" @click="sendKey('voldown')">{{ $t('音量 -') }}</button>
        <button class="sm" @click="controlCenter">{{ $t('控制中心') }}</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { baseUrl } from '@/api/client'
import type { DeviceItem } from '@/types'

const props = defineProps<{ device: DeviceItem }>()
const emit = defineEmits<{ (e: 'close'): void }>()

const screenRef = ref<HTMLImageElement | null>(null)
const ready = ref(false)
const meta = ref('连接中…')
const statusText = ref('正在连接 iOS 渲染管线…')
let pointerDown = false
let pollTimer: number | undefined

const panelBase = computed(() =>
  `${baseUrl(props.device.host_ip, props.device.host_port || 18182)}/ios_api/v1/panel/${encodeURIComponent(props.device.db_id)}`
)
const streamSrc = computed(() => panelBase.value + '/stream.mjpg')

async function post(subpath: string, body: Record<string, any>) {
  try {
    await fetch(`${panelBase.value}/${subpath}`, {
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
  post('api/touch', { phase: 0, x, y })
}

function onPointerMove(e: PointerEvent) {
  if (!pointerDown) return
  const [x, y] = coords(e)
  post('api/touch', { phase: 1, x, y })
}

function onPointerUp(e: PointerEvent) {
  if (!pointerDown) return
  pointerDown = false
  const [x, y] = coords(e)
  post('api/touch', { phase: 2, x, y })
}

function sendKey(name: string) { post('api/key', { name }) }
function homeSwipe() { post('api/swipe', { x0: 0.5, y0: 0.995, x1: 0.5, y1: 0.4, duration: 0.25 }) }
function controlCenter() { post('api/swipe', { x0: 0.85, y0: 0.0, x1: 0.85, y1: 0.45, duration: 0.25 }) }

async function poll() {
  try {
    const r = await fetch(`${panelBase.value}/api/status`)
    const s = await r.json()
    if (s.frames > 0) {
      ready.value = true
      meta.value = `${s.width}x${s.height} · #${s.frames}`
    } else {
      ready.value = false
      statusText.value = s.connected ? '等待首帧画面…' : 'iOS 启动中…'
    }
  } catch {
    ready.value = false
    statusText.value = '正在连接 iOS 实例…'
  }
  pollTimer = window.setTimeout(poll, 1500)
}

onMounted(poll)
onBeforeUnmount(() => { if (pollTimer) clearTimeout(pollTimer) })
</script>

<style scoped>
.modal-backdrop { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.55); display: flex; align-items: center; justify-content: center; z-index: 900; }
.ios-modal { display: flex; flex-direction: column; gap: 12px; width: min(460px, 94vw); max-height: 92vh; overflow-y:auto; }
.ios-modal-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.ios-modal-head > div { min-width:0; overflow-wrap:anywhere; }
.ios-modal-head button { flex:none; }
.ios-sub { display: block; font-size: 12px; color: var(--muted); }
.ios-stage { position: relative; background: #000; border-radius: 20px; overflow: hidden; display: flex; align-items: center; justify-content: center; min-height: 440px; }
.ios-stage img { display: block; max-height: 70vh; max-width: 100%; width: auto; height: auto; touch-action: none; cursor: pointer; }
.ios-overlay { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; background: rgba(0, 0, 0, 0.72); color: #eee; font-size: 13px; padding: 20px; text-align: center; }
.ios-controls { display: flex; gap: 8px; flex-wrap: wrap; justify-content: center; }
</style>
