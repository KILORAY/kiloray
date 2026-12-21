// Use the visible picture in physical pixels. Decoder dimensions are the result
// of this policy, never its ceiling: shrinking must not prevent later expansion.
export function windowMaxSize(width: number, height: number, dpr: number, nativeLongEdge?: number) {
  if (![width, height, dpr].every(n => Number.isFinite(n) && n > 0)) return undefined
  const ceiling = nativeLongEdge && Number.isInteger(nativeLongEdge) && nativeLongEdge >= 128
    ? Math.min(4096, nativeLongEdge) : 4096
  const target = Math.ceil(Math.max(width, height) * dpr / 64) * 64
  return Math.max(128, Math.min(ceiling, target))
}

export function shouldResize(previous: number | undefined, next: number | undefined) {
  return next !== undefined && (previous === undefined || Math.abs(next - previous) >= 128)
}

// The automation canvas is hidden until its first decoded frame. Estimate the
// contained picture from its stage, then use the actual rendered canvas.
export function containedSize(width: number, height: number, ratio: number, dpr: number, nativeLongEdge: number) {
  const w = Math.min(width, height * ratio)
  return windowMaxSize(w, w / ratio, dpr, nativeLongEdge)
}

// Only bind on relays advertising support. max_size is a session option, never
// written back to persistent device settings. Let a drag settle before switching.
export function watchStreamSize(canvas: HTMLCanvasElement, nativeLongEdge: number,
  ready: () => boolean, resize: (size: number) => void, fallback?: number) {
  const measure = () => {
    const { width, height } = canvas.getBoundingClientRect()
    return windowMaxSize(width, height, window.devicePixelRatio, nativeLongEdge)
  }
  const initial = measure() ?? fallback
  let requested = initial
  let timer: number | undefined
  const schedule = () => {
    clearTimeout(timer)
    timer = window.setTimeout(() => {
      if (document.hidden || !ready()) return
      const size = measure()
      if (size === undefined || !shouldResize(requested, size)) return
      requested = size
      resize(size)
    }, 800)
  }
  const observer = new ResizeObserver(schedule)
  observer.observe(canvas)
  window.addEventListener('resize', schedule)
  document.addEventListener('visibilitychange', schedule)
  return {
    initial, schedule,
    stop() {
      clearTimeout(timer)
      observer.disconnect()
      window.removeEventListener('resize', schedule)
      document.removeEventListener('visibilitychange', schedule)
    }
  }
}

export interface LatencySummary {
  count: number
  p50: number
  p95: number
}

// Passive diagnostic only. An unrelated animation can produce the next frame.
// Only accept decoder timestamps submitted after a successful pointer down.
export class NextFrameLatency {
  private pending?: number
  private submitted = new Set<number>()
  private samples: number[] = []
  summary?: LatencySummary

  reset() {
    this.pending = undefined
    this.submitted.clear()
    this.samples.length = 0
    this.summary = undefined
  }

  down(now = performance.now()) {
    // Multiple downs before a frame share one sample from the first down.
    if (this.pending !== undefined && now - this.pending <= 2000) return
    this.pending = now
    this.submitted.clear()
  }

  queued(timestamp: number) {
    if (this.pending === undefined) return
    if (this.submitted.size >= 240) {
      this.pending = undefined
      this.submitted.clear()
      return
    }
    this.submitted.add(timestamp)
  }

  drawn(timestamp: number, now?: number) {
    if (this.pending === undefined || !this.submitted.has(timestamp)) return
    const ms = (now ?? performance.now()) - this.pending
    this.pending = undefined
    this.submitted.clear()
    if (!Number.isFinite(ms) || ms < 0 || ms > 2000) return
    this.samples.push(ms)
    if (this.samples.length > 100) this.samples.shift()
    const sorted = this.samples.slice().sort((a, b) => a - b)
    const count = sorted.length
    const at = (q: number) => Math.round(sorted[Math.ceil(count * q) - 1])
    this.summary = { count, p50: at(.50), p95: at(.95) }
  }
}
