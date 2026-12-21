import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'

// Keep a stable set of streams while the wall is scrolling or being refreshed.
// Hover only promotes a tile after a short dwell, so sweeping over the wall
// doesn't continually start Android encoders.
export function useWallPreview() {
  const visible = reactive(new Set<string>())
  const priority = ref('')
  const focusedPhone = ref('')
  const allLive = ref(localStorage.getItem('wall.liveLimit') === 'all')
  let dwell: number | undefined
  let disposeFocus: (() => void) | undefined
  onMounted(() => {
    disposeFocus = window.kilorayDesktop?.onPhoneFocus?.(key => { focusedPhone.value = key })
  })
  onBeforeUnmount(() => { window.clearTimeout(dwell); disposeFocus?.() })

  function report(key: string, show: boolean) {
    if (show) visible.add(key)
    else {
      visible.delete(key)
      if (priority.value === key) priority.value = ''
    }
  }
  function prioritize(key: string, keyboard = false) {
    window.clearTimeout(dwell)
    if (!key) return
    const promote = () => {
      if (visible.has(key)) priority.value = key
    }
    if (keyboard) promote()
    else dwell = window.setTimeout(promote, 240)
  }
  function toggleLimit() {
    allLive.value = !allLive.value
    localStorage.setItem('wall.liveLimit', allLive.value ? 'all' : 'auto')
  }
  const streams = computed(() => {
    if (allLive.value) return new Set(visible)
    const limit = focusedPhone.value ? 1 : 4
    const selected = new Set<string>()
    for (const key of [priority.value, ...visible]) {
      if (!visible.has(key) || key === focusedPhone.value) continue
      selected.add(key)
      if (selected.size === limit) break
    }
    return selected
  })
  return { report, prioritize, streams, allLive, toggleLimit, focusedPhone }
}

// Limit outstanding PNG and JPEG loads even when many tiles mount together.
// The same host cannot monopolize the entire queue. Each tile owns at most
// one job, removed immediately on scroll-out, pause, unmount or live handoff.
type Shot = { host: string; start: () => void }
const waiting = new Set<Shot>()
const running = new Set<Shot>()
function pump() {
  for (const job of waiting) {
    if (running.size >= 5) break
    if (Array.from(running).filter(r => r.host === job.host).length >= 2) continue
    waiting.delete(job)
    running.add(job)
    job.start()
  }
}
export function requestSnapshot(host: string, start: () => void) {
  const job = { host, start }
  waiting.add(job)
  pump()
  return () => {
    waiting.delete(job)
    if (running.delete(job)) queueMicrotask(pump)
  }
}
