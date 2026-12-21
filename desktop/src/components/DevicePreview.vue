<template>
  <span class="screen" ref="screen">
    <template v-if="isIos">
      <img v-if="active && iosReady && tick" :src="iosStream" :class="{ failed }" alt="" @error="settle(false)" @load="settle(true)" />
      <span v-else-if="iosPhaseLabel" class="phase-badge">{{ iosPhaseLabel }}</span>
    </template>
    <template v-else>
      <canvas ref="canvas" v-show="playing" aria-hidden="true" />
      <img v-if="active && !playing && tick" :src="snapshot" :class="{ failed }" alt="" @error="settle(false)" @load="settle(true)" />
    </template>
    <ImageOff v-if="!playing && failed && (!isIos || iosReady)" :size="18" :aria-label="$t('画面不可用')" />
    <span v-if="live && active && !paused && !isIos" class="mode"><Radio v-if="playing" :size="13" :aria-label="$t('实时')" /><ImageIcon v-else :size="13" :aria-label="$t('快照')" /></span>
  </span>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { Radio, ImageOff, Image as ImageIcon } from 'lucide-vue-next'
import { requestSnapshot } from '@/composables/wallPreview'
import { devKey } from '@/deviceKey'
import { baseUrl } from '@/api/client'
import { ScrcpyPlayer } from '@/stream/scrcpyStream'
import type { DeviceItem } from '@/types'

const props = defineProps<{ device: DeviceItem; live: boolean; allowed: boolean; paused: boolean; interval: number }>()
const screen = ref<HTMLElement>()
const canvas = ref<HTMLCanvasElement>()
const visible = ref(false)
const foreground = ref(!document.hidden)
const active = computed(() => visible.value && foreground.value)
const playing = ref(false)
const failed = ref(false)
const emit = defineEmits<{ visibility: [key: string, show: boolean] }>()
const tick = ref(0)
const isIos = computed(() => props.device.os_type === 'ios')
const iosReady = computed(() => !props.device.phase || props.device.phase === 'ready')
const iosPhaseLabel = computed(() => {
  if (!isIos.value || props.device.state !== 'running') return ''
  if (props.device.phase === 'preparing_firmware') return t('准备固件中…')
  if (props.device.phase === 'preparing_image') return t('准备镜像中…')
  if (props.device.phase === 'booting') return t('iOS 启动中…')
  return ''
})
const iosStream = computed(() => baseUrl(props.device.host_ip, props.device.host_port)
  + '/ios_api/v1/panel/' + encodeURIComponent(props.device.db_id) + '/snapshot.jpg?t=' + tick.value)
const snapshot = computed(() => baseUrl(props.device.host_ip, props.device.host_port)
  + '/container_api/v1/screenshots/' + encodeURIComponent(props.device.db_id) + '?t=' + tick.value)

const observer = new IntersectionObserver(([entry]) => { visible.value = entry.isIntersecting })
function visibility() { foreground.value = !document.hidden }
onMounted(() => {
  observer.observe(screen.value!)
  document.addEventListener('visibilitychange', visibility)
})
onBeforeUnmount(() => {
  observer.disconnect()
  document.removeEventListener('visibilitychange', visibility)
})

watch(() => active.value && !isIos.value && props.device.tcp_port && !props.paused,
  (eligible, _, cleanup) => {
    if (!eligible) return
    const key = devKey(props.device)
    emit('visibility', key, true)
    cleanup(() => emit('visibility', key, false))
  })
let complete: ((ok: boolean) => void) | undefined
function settle(ok: boolean) { complete?.(ok) }
const liveTile = computed(() => props.live && props.allowed && !isIos.value)
watch([() => active.value && !playing.value && !props.paused && (!isIos.value || iosReady.value),
  () => props.device.created], ([enabled, generation], before, cleanup) => {
  if (!active.value || playing.value || generation !== before[1] || (isIos.value && !iosReady.value)) tick.value = 0
  if (!enabled) return
  let timer: number
  let cancel: (() => void) | undefined
  function schedule() {
    cancel = requestSnapshot(props.device.host_ip, () => {
      tick.value = Math.max(tick.value + 1, Date.now())
      complete = ok => {
        window.clearTimeout(timer)
        complete = undefined
        failed.value = !ok
        cancel?.()
        timer = window.setTimeout(schedule, props.interval * 1000)
      }
      timer = window.setTimeout(() => { tick.value = 0; settle(false) }, 10000)
    })
  }
  // Ignore fast scroll-by. Let a live stream deliver its first frame without
  // also launching a full PNG capture for every visible guest.
  timer = window.setTimeout(() => {
    if (liveTile.value) timer = window.setTimeout(schedule, 860)
    else schedule()
  }, 90)
  cleanup(() => {
    complete = undefined
    window.clearTimeout(timer)
    cancel?.()
  })
})

// Preview sockets carry no audio or input and never open off-screen.
watch([active, liveTile, () => props.device.tcp_port, () => props.device.created, () => props.paused],
  ([show, live, port, , paused], before, cleanup) => {
    if (show && paused && props.device.created === before[3]) return
    playing.value = false
    if (isIos.value || paused || !show || !live || !port || !canvas.value || typeof VideoDecoder === 'undefined') return
    let player: ScrcpyPlayer | undefined
    let timer: number
    function retry() {
      clearTimeout(timer)
      player?.disconnect()
      player = undefined
      playing.value = false
      timer = window.setTimeout(start, 12000)
    }
    function start() {
      const current = new ScrcpyPlayer(canvas.value!, stats => {
        if (current !== player) return
        if (stats.error) return retry()
        if (stats.connected) {
          clearTimeout(timer)
          playing.value = true
        }
      })
      player = current
      timer = window.setTimeout(retry, 9000)
      try { current.connect(props.device.host_ip, port!, undefined, undefined, true) } catch { retry() }
    }
    timer = window.setTimeout(start, 120)
    cleanup(() => {
      clearTimeout(timer)
      player?.disconnect()
      player = undefined
    })
  })
</script>

<style scoped>
.screen { position: absolute; inset: 0; display: grid; place-items: center; }
.screen canvas, .screen img { position: absolute; width: 100%; height: 100%; object-fit: contain; }
.failed { visibility: hidden; }
.unavailable { font-size: 12px; color: var(--muted); }
.phase-badge { font-size: 11px; color: var(--muted); padding: 4px 10px; border-radius: 999px; background: #ffffff12; letter-spacing: .02em; }
.mode { position: absolute; bottom: 8px; left: 8px; padding: 4px; display:grid; place-items:center; color: white; background: #141414a6; border-radius: 5px; }
</style>
