/**
 * Lightweight 1-master + N-follower group control hub.
 * Connects ONLY to each Android follower's touch WebSocket port (triggering
 * control-only mode in stream-relay.cjs with zero video/audio capture overhead)
 * and projects master control packets to each follower's native resolution.
 */
import { apiRequest, streamUrl } from '../api/client'
import { projectControl } from './scrcpyStream'

export interface GroupFollowerSpec {
  key: string
  hostIp: string
  port: number
  dbId: string
  name: string
  width: number
  height: number
  osType?: string
}

export type FollowerConnState = 'connecting' | 'connected' | 'reconnecting' | 'error'

export interface FollowerStatus {
  key: string
  name: string
  state: FollowerConnState
  error?: string
}

export interface GroupHubSummary {
  total: number
  connected: number
  reconnecting: number
  failed: number
  followers: FollowerStatus[]
}

interface FollowerSlot {
  spec: GroupFollowerSpec
  ws: WebSocket | null
  touchPort: number
  width: number
  height: number
  state: FollowerConnState
  error?: string
  attempts: number
  timer: number | null
}

export class GroupControlHub {
  private slots = new Map<string, FollowerSlot>()
  private disposed = false
  private onUpdate: (summary: GroupHubSummary) => void

  constructor(onUpdate: (summary: GroupHubSummary) => void) {
    this.onUpdate = onUpdate
  }

  setFollowers(specs: GroupFollowerSpec[]) {
    const nextKeys = new Set(specs.map(s => s.key))
    for (const [key, slot] of [...this.slots]) {
      if (!nextKeys.has(key)) {
        this.closeSlot(slot)
        this.slots.delete(key)
      }
    }
    for (const spec of specs) {
      if (this.slots.has(spec.key)) continue
      const slot: FollowerSlot = {
        spec,
        ws: null,
        touchPort: 0,
        width: spec.width || 480,
        height: spec.height || 854,
        state: 'connecting',
        attempts: 0,
        timer: null,
      }
      this.slots.set(spec.key, slot)
      void this.connectSlot(slot)
    }
    this.emit()
  }

  private async connectSlot(slot: FollowerSlot) {
    if (this.disposed || this.slots.get(slot.spec.key) !== slot) return
    if (slot.timer !== null) {
      clearTimeout(slot.timer)
      slot.timer = null
    }
    if (slot.ws) {
      slot.ws.onopen = slot.ws.onclose = slot.ws.onerror = slot.ws.onmessage = null
      try { slot.ws.close() } catch { /* ignore */ }
      slot.ws = null
    }
    try {
      if (!slot.touchPort) {
        const det = await apiRequest(
          slot.spec.hostIp,
          `/container_api/v1/get_android_detail/${slot.spec.dbId}`,
          undefined,
          { port: slot.spec.port || 18182, timeoutMs: 10000 }
        )
        if (this.disposed || this.slots.get(slot.spec.key) !== slot) return
        if (det.code !== 200 || !det.data?.tcp_control_port) {
          throw new Error(det.msg || '控制通道未就绪')
        }
        slot.touchPort = Number(det.data.tcp_control_port)
        if (Number(det.data.width) > 0 && Number(det.data.height) > 0) {
          slot.width = Number(det.data.width)
          slot.height = Number(det.data.height)
        }
      }
      const ws = new WebSocket(streamUrl(slot.spec.hostIp, slot.touchPort))
      ws.binaryType = 'arraybuffer'
      slot.ws = ws
      ws.onopen = () => {
        if (this.disposed || slot.ws !== ws) return
        slot.attempts = 0
        slot.state = 'connected'
        slot.error = undefined
        this.emit()
      }
      ws.onerror = () => {
        if (this.disposed || slot.ws !== ws) return
        slot.state = 'error'
        slot.error = '触控连接异常'
        this.emit()
      }
      ws.onclose = () => {
        if (slot.ws !== ws) return
        slot.ws = null
        if (this.disposed || this.slots.get(slot.spec.key) !== slot) return
        if (slot.attempts < 5) {
          const delay = Math.min(5000, 1000 * Math.pow(2, slot.attempts))
          slot.attempts += 1
          slot.state = 'reconnecting'
          this.emit()
          slot.timer = window.setTimeout(() => {
            slot.timer = null
            void this.connectSlot(slot)
          }, delay)
        } else {
          slot.state = 'error'
          slot.error = '触控通道已断开'
          this.emit()
        }
      }
    } catch (err: any) {
      if (this.disposed || this.slots.get(slot.spec.key) !== slot) return
      slot.touchPort = 0
      if (slot.attempts < 5) {
        const delay = Math.min(5000, 1000 * Math.pow(2, slot.attempts))
        slot.attempts += 1
        slot.state = 'reconnecting'
        slot.error = err?.message || '正在重试连接'
        this.emit()
        slot.timer = window.setTimeout(() => {
          slot.timer = null
          void this.connectSlot(slot)
        }, delay)
      } else {
        slot.state = 'error'
        slot.error = err?.message || '连接失败'
        this.emit()
      }
    }
  }

  broadcast(packet: Uint8Array): { sent: number; total: number } {
    let sent = 0
    for (const slot of this.slots.values()) {
      if (slot.state !== 'connected' || !slot.ws || slot.ws.readyState !== WebSocket.OPEN) continue
      const projected = projectControl(packet, slot.width, slot.height)
      if (!projected) continue
      try {
        slot.ws.send(projected)
        sent += 1
      } catch {
        /* onclose/onerror will handle reconnect */
      }
    }
    return { sent, total: this.slots.size }
  }

  private closeSlot(slot: FollowerSlot) {
    if (slot.timer !== null) {
      clearTimeout(slot.timer)
      slot.timer = null
    }
    if (slot.ws) {
      slot.ws.onopen = slot.ws.onclose = slot.ws.onerror = slot.ws.onmessage = null
      try { slot.ws.close() } catch { /* ignore */ }
      slot.ws = null
    }
  }

  private emit() {
    const followers: FollowerStatus[] = []
    let connected = 0
    let reconnecting = 0
    let failed = 0
    for (const slot of this.slots.values()) {
      if (slot.state === 'connected') connected += 1
      else if (slot.state === 'reconnecting' || slot.state === 'connecting') reconnecting += 1
      else failed += 1
      followers.push({ key: slot.spec.key, name: slot.spec.name, state: slot.state, error: slot.error })
    }
    this.onUpdate({ total: followers.length, connected, reconnecting, failed, followers })
  }

  dispose() {
    this.disposed = true
    for (const slot of this.slots.values()) this.closeSlot(slot)
    this.slots.clear()
  }
}
