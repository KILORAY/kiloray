/**
 * Real-time WebCodecs H.264 VideoDecoder + scrcpy 3.3.3 binary control client.
 * Local relay ports and authenticated remote streams share the same protocol.
 */
import { streamUrl } from '../api/client'
import { NextFrameLatency, type LatencySummary } from './streamPolicy'

export interface StreamStats {
  connected: boolean
  transport?: 'webrtc' | 'ws'
  touchConnected: boolean
  touchReconnecting: boolean
  audioConnected: boolean
  muted: boolean
  width: number
  height: number
  codec: string
  fps: number
  packets: number
  nextFrame?: LatencySummary
  error: string | null
}

function extractAvcCodec(annexB: Uint8Array): string {
  for (let i = 0; i < annexB.length - 6; i++) {
    const start4 = annexB[i] === 0 && annexB[i + 1] === 0 && annexB[i + 2] === 0 && annexB[i + 3] === 1
    const start3 = annexB[i] === 0 && annexB[i + 1] === 0 && annexB[i + 2] === 1
    if (!start4 && !start3) continue
    const off = start4 ? i + 4 : i + 3
    const nalType = annexB[off] & 0x1f
    if (nalType === 7 && off + 3 < annexB.length) {
      const p = annexB[off + 1].toString(16).padStart(2, '0')
      const c = annexB[off + 2].toString(16).padStart(2, '0')
      const l = annexB[off + 3].toString(16).padStart(2, '0')
      return `avc1.${p}${c}${l}`
    }
  }
  return 'avc1.42c01f'
}

export function encodeTouchEvent(
  action: 0 | 1 | 2,
  x: number,
  y: number,
  width: number,
  height: number,
  pointerId = -1n
): Uint8Array {
  const buf = new ArrayBuffer(32)
  const v = new DataView(buf)
  v.setUint8(0, 2) // INJECT_TOUCH_EVENT
  v.setUint8(1, action)
  v.setBigInt64(2, pointerId, false)
  v.setInt32(10, Math.min(width - 1, Math.max(0, Math.round(x))), false)
  v.setInt32(14, Math.min(height - 1, Math.max(0, Math.round(y))), false)
  v.setUint16(18, Math.max(1, Math.round(width)), false)
  v.setUint16(20, Math.max(1, Math.round(height)), false)
  v.setUint16(22, action === 1 ? 0 : 0xffff, false)
  v.setUint32(24, 1, false)
  v.setUint32(28, action === 1 ? 0 : 1, false)
  return new Uint8Array(buf)
}

export function encodeKeyEvent(action: 0 | 1, keycode: number): Uint8Array {
  const buf = new ArrayBuffer(14)
  const v = new DataView(buf)
  v.setUint8(0, 0) // INJECT_KEYCODE
  v.setUint8(1, action)
  v.setUint32(2, keycode, false)
  v.setUint32(6, 0, false)
  v.setUint32(10, 0, false)
  return new Uint8Array(buf)
}

export function encodeScrollEvent(
  x: number,
  y: number,
  width: number,
  height: number,
  hScroll: number,
  vScroll: number
): Uint8Array {
  const buf = new ArrayBuffer(21)
  const v = new DataView(buf)
  v.setUint8(0, 3) // INJECT_SCROLL_EVENT
  v.setInt32(1, Math.min(width - 1, Math.max(0, Math.round(x))), false)
  v.setInt32(5, Math.min(height - 1, Math.max(0, Math.round(y))), false)
  v.setUint16(9, Math.max(1, Math.round(width)), false)
  v.setUint16(11, Math.max(1, Math.round(height)), false)
  const clamp16 = (n: number) => Math.max(-32768, Math.min(32767, Math.round(n * 32767)))
  v.setInt16(13, clamp16(hScroll), false)
  v.setInt16(15, clamp16(vScroll), false)
  v.setUint32(17, 0, false)
  return new Uint8Array(buf)
}

export function encodeTextEvent(text: string): Uint8Array {
  const utf8 = new TextEncoder().encode(text)
  const buf = new ArrayBuffer(5 + utf8.length)
  const v = new DataView(buf)
  v.setUint8(0, 1) // INJECT_TEXT
  v.setUint32(1, utf8.length, false)
  new Uint8Array(buf, 5).set(utf8)
  return new Uint8Array(buf)
}

export function encodeRotateEvent(): Uint8Array {
  return new Uint8Array([11])
}

// scrcpy 3.3.3 ControlMessageReader.parsePosition(), signed x/y then unsigned w/h.
// Copy the packet so every target is scaled from the original device.
export function projectControl(packet: Uint8Array, width: number, height: number): Uint8Array | null {
  const type = packet[0]
  const result = packet.slice()
  const view = new DataView(result.buffer)
  if (type === 0) return packet.length === 14 ? result : null
  if (type === 1) return packet.length >= 5 && view.getUint32(1) === packet.length - 5 ? result : null
  if (type === 11) return packet.length === 1 ? result : null
  const offset = type === 2 && packet.length === 32 ? 10 : type === 3 && packet.length === 21 ? 1 : 0
  if (!offset || ![width, height].every(n => Number.isInteger(n) && n > 0 && n <= 65535)) return null
  for (const [axis, size] of [width, height].entries()) {
    const dim = offset + 8 + 2 * axis
    const coord = offset + 4 * axis
    const from = view.getUint16(dim)
    if (!from) return null
    const pixel = Math.round(view.getInt32(coord) * size / from)
    view.setInt32(coord, Math.max(0, Math.min(size - 1, pixel)))
    view.setUint16(dim, size)
  }
  return result
}

export interface VideoSample { data: Uint8Array; timestamp: number; key: boolean; codec: string }

export class ScrcpyPlayer {
  onEncodedFrame?: (sample: VideoSample) => void
  onConfigurationChange?: () => void
  private avc = 'avc1.42c01f'
  private videoWs: WebSocket | null = null
  private audioWs: WebSocket | null = null
  private touchWs: WebSocket | null = null
  private decoder: VideoDecoder | null = null
  private audioDecoder: AudioDecoder | null = null
  private audioCtx: AudioContext | null = null
  private nextAudioTime = 0
  private gotAudioMeta = false
  private muted = false
  private canvas: HTMLCanvasElement
  private ctx: CanvasRenderingContext2D | null
  private configData: Uint8Array | null = null
  private configured = false
  private gotMeta = false
  private waitingKey = true
  private latency = new NextFrameLatency()
  private framesInWindow = 0
  private fpsTimer: number | null = null
  private touchTarget: { hostIp: string; touchPort: number } | null = null
  private touchReconnectTimer: number | null = null
  private touchReconnectAttempts = 0
  private disposed = false
  private onStats: (s: StreamStats) => void
  private stats: StreamStats = {
    connected: false,
    touchConnected: false,
    touchReconnecting: false,
    audioConnected: false,
    muted: false,
    width: 480,
    height: 854,
    codec: 'h264',
    fps: 0,
    packets: 0,
    error: null
  }

  constructor(canvas: HTMLCanvasElement, onStats: (s: StreamStats) => void) {
    this.canvas = canvas
    this.ctx = canvas.getContext('2d')
    this.onStats = onStats
  }

  connect(hostIp: string, videoPort: number, touchPort?: number, audioPort?: number, preview = false, maxSize?: number) {
    this.disconnect()
    this.disposed = false
    this.stats.error = null
    this.stats.touchConnected = false
    this.stats.touchReconnecting = false
    this.touchReconnectAttempts = 0
    this.stats.fps = this.framesInWindow = this.stats.packets = 0
    this.emit()
    this.gotMeta = false
    this.gotAudioMeta = false
    this.configured = false
    this.waitingKey = true
    this.configData = null

    this.fpsTimer = window.setInterval(() => {
      this.stats.fps = this.framesInWindow
      this.framesInWindow = 0
      this.emit()
    }, 1000)

    this.videoWs = new WebSocket(streamUrl(hostIp, videoPort, preview, maxSize))
    this.videoWs.binaryType = 'arraybuffer'
    this.videoWs.onerror = () => {
      this.stats.connected = false
      this.stats.error = '视频通道连接失败'
      this.emit()
    }
    this.videoWs.onclose = () => {
      this.disconnect()
      this.stats.error ||= '视频连接已断开'
      this.stats.connected = false
      this.emit()
    }
    let previewConfirmed = !preview
    this.videoWs.onmessage = (ev) => {
      if (!previewConfirmed) {
        // A legacy relay ignores the URL and returns the full-size stream.
        // Decline it instead of decoding an extra high-bitrate feed per card.
        if (ev.data === 'kiloray-preview-v1') previewConfirmed = true
        else {
          this.disconnect()
          this.stats.error = '低码率预览不可用'
          this.emit()
        }
        return
      }
      if (!(ev.data instanceof ArrayBuffer)) return
      this.handleVideoMessage(new Uint8Array(ev.data))
    }

    if (touchPort) {
      this.touchTarget = { hostIp, touchPort }
      this.connectTouch(hostIp, touchPort)
    }

    if (audioPort && audioPort > 0 && typeof AudioDecoder !== 'undefined') {
      this.audioWs = new WebSocket(streamUrl(hostIp, audioPort))
      this.audioWs.binaryType = 'arraybuffer'
      this.audioWs.onopen = () => {
        this.stats.audioConnected = true
        this.emit()
      }
      this.audioWs.onclose = () => {
        this.stats.audioConnected = false
        this.emit()
      }
      this.audioWs.onmessage = (ev) => {
        if (!(ev.data instanceof ArrayBuffer)) return
        this.handleAudioMessage(new Uint8Array(ev.data))
      }
    }
  }

  setMuted(flag: boolean) {
    this.muted = flag
    this.stats.muted = flag
    if (!flag && this.audioCtx && this.audioCtx.state === 'suspended') {
      this.audioCtx.resume().catch(() => {})
    }
    this.emit()
  }

  private handleAudioMessage(bytes: Uint8Array) {
    if (!this.gotAudioMeta && bytes.length === 4) {
      this.gotAudioMeta = true
      const codecTag = new TextDecoder().decode(bytes).replace(/\0/g, '')
      if (codecTag !== 'opus') return
      try {
        this.audioCtx = new AudioContext({ sampleRate: 48000 })
        this.nextAudioTime = 0
        this.audioDecoder = new AudioDecoder({
          output: (audioData) => {
            if (!this.muted && this.audioCtx && this.audioCtx.state !== 'closed') {
              const ch = audioData.numberOfChannels
              const frames = audioData.numberOfFrames
              const buf = this.audioCtx.createBuffer(ch, frames, audioData.sampleRate)
              for (let c = 0; c < ch; c++) {
                const plane = new Float32Array(frames)
                audioData.copyTo(plane, { planeIndex: c, format: 'f32-planar' })
                buf.copyToChannel(plane, c)
              }
              const src = this.audioCtx.createBufferSource()
              src.buffer = buf
              src.connect(this.audioCtx.destination)
              const now = this.audioCtx.currentTime
              if (this.nextAudioTime < now || this.nextAudioTime > now + 0.3) {
                this.nextAudioTime = now + 0.02
              }
              src.start(this.nextAudioTime)
              this.nextAudioTime += buf.duration
            }
            audioData.close()
          },
          error: () => {}
        })
        this.audioDecoder.configure({ codec: 'opus', sampleRate: 48000, numberOfChannels: 2 })
      } catch { /* ignore unsupported audio codec */ }
      return
    }
    if (bytes.length <= 12 || !this.audioDecoder || this.audioDecoder.state !== 'configured') return
    if (bytes[0] & 0x80) return // skip config packet
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
    const ptsHi = dv.getUint32(0, false) & 0x3fffffff
    const ptsLo = dv.getUint32(4, false)
    const timestamp = ptsHi * 0x100000000 + ptsLo
    try {
      this.audioDecoder.decode(new EncodedAudioChunk({
        type: 'key',
        timestamp,
        data: bytes.subarray(12)
      }))
    } catch { /* ignore malformed packet */ }
  }

  private ensureDecoder(codec: string, width: number, height: number) {
    if (this.configured && this.decoder && this.decoder.state === 'configured') return
    if (this.decoder) {
      try { this.decoder.close() } catch { /* ignore */ }
    }
    if (typeof VideoDecoder === 'undefined') {
      this.stats.error = '当前环境不支持 WebCodecs VideoDecoder'
      this.emit()
      return
    }
    this.decoder = new VideoDecoder({
      output: (frame) => {
        const changed = !this.stats.connected || this.stats.width !== frame.displayWidth || this.stats.height !== frame.displayHeight
        if (this.canvas.width !== frame.displayWidth || this.canvas.height !== frame.displayHeight) {
          this.canvas.width = frame.displayWidth
          this.canvas.height = frame.displayHeight
          this.stats.width = frame.displayWidth
          this.stats.height = frame.displayHeight
        }
        if (this.ctx) {
          this.ctx.drawImage(frame, 0, 0, this.canvas.width, this.canvas.height)
          this.latency.drawn(frame.timestamp)
        }
        frame.close()
        this.framesInWindow++
        this.stats.error = null
        this.stats.connected = true
        if (changed) this.emit()
      },
      error: (err) => {
        this.stats.connected = false
        this.configured = false
        this.stats.error = '解码器错误: ' + err.message
        this.waitingKey = true
        this.emit()
      }
    })
    this.decoder.configure({
      codec,
      codedWidth: width,
      codedHeight: height,
      optimizeForLatency: true,
      hardwareAcceleration: 'no-preference'
    })
    this.configured = true
    this.waitingKey = true
  }

  private handleVideoMessage(bytes: Uint8Array) {
    if (!this.gotMeta && bytes.length === 76) {
      this.gotMeta = true
      const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
      this.stats.codec = new TextDecoder().decode(bytes.subarray(64, 68)).replace(/\0/g, '') || 'h264'
      this.stats.width = dv.getUint32(68, false) || 480
      this.stats.height = dv.getUint32(72, false) || 854
      if (this.stats.codec !== 'h264' || this.stats.width > 8192 || this.stats.height > 8192) {
        this.disconnect()
        this.stats.error = '不支持的视频格式或尺寸'
        this.emit()
        return
      }
      this.canvas.width = this.stats.width
      this.canvas.height = this.stats.height
      this.emit()
      return
    }
    if (!this.gotMeta || bytes.length <= 12) return
    if (new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength).getUint32(8) !== bytes.length - 12) return
    const isConfig = !!(bytes[0] & 0x80)
    const isKey = !!(bytes[0] & 0x40)
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
    const ptsHi = dv.getUint32(0, false) & 0x3fffffff
    const ptsLo = dv.getUint32(4, false)
    const timestamp = ptsHi * 0x100000000 + ptsLo
    const payload = bytes.subarray(12)

    if (isConfig) {
      if (this.configData && (this.configData.length !== payload.length ||
        this.configData.some((value, i) => value !== payload[i]))) this.onConfigurationChange?.()
      this.configData = new Uint8Array(payload)
      const avc = extractAvcCodec(this.configData)
      this.ensureDecoder(avc, this.stats.width, this.stats.height)
      return
    }
    this.stats.packets++
    if (!this.configured) {
      this.ensureDecoder(this.configData ? extractAvcCodec(this.configData) : 'avc1.42c01f', this.stats.width, this.stats.height)
    }
    if (!this.decoder || this.decoder.state !== 'configured') return
    if (this.waitingKey && !isKey) return
    let data = payload
    if (isKey && this.configData) {
      const merged = new Uint8Array(this.configData.length + payload.length)
      merged.set(this.configData, 0)
      merged.set(payload, this.configData.length)
      data = merged
      this.waitingKey = false
    } else if (isKey) {
      this.waitingKey = false
    }
    if (this.onEncodedFrame) {
      if (isKey) this.avc = extractAvcCodec(data)
      this.onEncodedFrame({ data, timestamp, key: isKey, codec: this.avc })
    }
    try {
      this.decoder.decode(new EncodedVideoChunk({
        type: isKey ? 'key' : 'delta',
        timestamp,
        data
      }))
      this.latency.queued(timestamp)
    } catch {
      this.waitingKey = true
    }
  }

  private connectTouch(hostIp: string, touchPort: number) {
    if (this.touchReconnectTimer !== null) {
      clearTimeout(this.touchReconnectTimer)
      this.touchReconnectTimer = null
    }
    if (this.touchWs) {
      this.touchWs.onopen = this.touchWs.onclose = this.touchWs.onerror = this.touchWs.onmessage = null
      try { this.touchWs.close() } catch { /* ignore */ }
      this.touchWs = null
    }
    const ws = new WebSocket(streamUrl(hostIp, touchPort))
    ws.binaryType = 'arraybuffer'
    this.touchWs = ws
    ws.onopen = () => {
      if (this.touchWs !== ws || this.disposed) return
      this.touchReconnectAttempts = 0
      this.stats.touchConnected = true
      this.stats.touchReconnecting = false
      this.emit()
    }
    ws.onerror = () => {
      if (this.touchWs !== ws || this.disposed) return
      this.stats.touchConnected = false
      this.emit()
    }
    ws.onclose = () => {
      if (this.touchWs !== ws) return
      this.touchWs = null
      this.stats.touchConnected = false
      if (!this.disposed && this.touchTarget && this.videoWs && this.videoWs.readyState === WebSocket.OPEN && this.touchReconnectAttempts < 5) {
        const delayMs = Math.min(5000, 1000 * Math.pow(2, this.touchReconnectAttempts))
        this.touchReconnectAttempts += 1
        this.stats.touchReconnecting = true
        this.emit()
        const { hostIp: h, touchPort: p } = this.touchTarget
        this.touchReconnectTimer = window.setTimeout(() => {
          this.touchReconnectTimer = null
          if (!this.disposed && this.touchTarget && this.videoWs && this.videoWs.readyState === WebSocket.OPEN) {
            this.connectTouch(h, p)
          }
        }, delayMs)
        return
      }
      this.stats.touchReconnecting = false
      this.emit()
    }
  }

  sendControl(packet: Uint8Array) {
    if (this.stats.touchConnected && this.touchWs && this.touchWs.readyState === WebSocket.OPEN) {
      this.touchWs.send(packet)
      if (this.stats.connected && packet.length === 32 && packet[0] === 2 && packet[1] === 0) this.latency.down()
      return true
    }
    return false
  }

  getDimensions() {
    return { width: this.stats.width, height: this.stats.height }
  }

  private emit() {
    this.onStats({ ...this.stats, nextFrame: this.latency.summary })
  }

  disconnect() {
    this.disposed = true
    this.touchTarget = null
    this.touchReconnectAttempts = 0
    if (this.touchReconnectTimer !== null) {
      clearTimeout(this.touchReconnectTimer)
      this.touchReconnectTimer = null
    }
    this.latency.reset()
    this.stats.connected = this.stats.touchConnected = this.stats.touchReconnecting = this.stats.audioConnected = false
    for (const socket of [this.videoWs, this.audioWs, this.touchWs]) {
      if (socket) socket.onmessage = socket.onclose = socket.onopen = socket.onerror = null
    }
    if (this.fpsTimer !== null) {
      clearInterval(this.fpsTimer)
      this.fpsTimer = null
    }
    if (this.videoWs) {
      try { this.videoWs.close() } catch { /* ignore */ }
      this.videoWs = null
    }
    if (this.audioWs) {
      try { this.audioWs.close() } catch { /* ignore */ }
      this.audioWs = null
    }
    if (this.touchWs) {
      try { this.touchWs.close() } catch { /* ignore */ }
      this.touchWs = null
    }
    if (this.decoder) {
      try { this.decoder.close() } catch { /* ignore */ }
      this.decoder = null
    }
    if (this.audioDecoder) {
      try { this.audioDecoder.close() } catch { /* ignore */ }
      this.audioDecoder = null
    }
    if (this.audioCtx) {
      try { this.audioCtx.close() } catch { /* ignore */ }
      this.audioCtx = null
    }
    this.configured = false
  }
}
