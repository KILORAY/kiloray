/**
 * Native WebRTC transport for KILORAY Rust Android relay (`kiloray-android-relay`).
 * - Negotiates H.264 RTP video + ordered binary `control` DataChannel via POST /webrtc/offer
 * - Fails fast (default 2500ms) so callers can fall back seamlessly to WebSocket H.264
 */
export interface WebRtcSession {
  pc: RTCPeerConnection
  control: RTCDataChannel
  width: number
  height: number
  codec: string
  sendControl: (packet: Uint8Array) => boolean
  close: () => void
}

export interface WebRtcConnectOptions {
  offerUrl: string
  headers?: Record<string, string>
  iceServers?: RTCIceServer[]
  timeoutMs?: number
  onTrack: (stream: MediaStream) => void
  onDisconnected?: () => void
}

export async function tryConnectWebRtc(opts: WebRtcConnectOptions): Promise<WebRtcSession | null> {
  if (typeof RTCPeerConnection === 'undefined') return null
  const timeoutMs = opts.timeoutMs ?? 2500
  const pc = new RTCPeerConnection({
    iceServers: opts.iceServers ?? [{ urls: 'stun:stun.l.google.com:19302' }]
  })
  const control = pc.createDataChannel('control', { ordered: true })
  control.binaryType = 'arraybuffer'
  pc.addTransceiver('video', { direction: 'recvonly' })

  let settled = false
  let timer: number | null = null
  const cleanup = () => {
    if (timer !== null) {
      clearTimeout(timer)
      timer = null
    }
    try { control.close() } catch { /* ignore */ }
    try { pc.close() } catch { /* ignore */ }
  }

  try {
    pc.ontrack = (ev) => {
      const stream = ev.streams?.[0] ?? new MediaStream([ev.track])
      opts.onTrack(stream)
    }

    const offer = await pc.createOffer()
    await pc.setLocalDescription(offer)

    // Wait briefly for ICE gathering (at most 800ms)
    await new Promise<void>((resolve) => {
      if (pc.iceGatheringState === 'complete') return resolve()
      const t = window.setTimeout(resolve, 800)
      pc.onicegatheringstatechange = () => {
        if (pc.iceGatheringState === 'complete') {
          clearTimeout(t)
          resolve()
        }
      }
    })

    const controller = new AbortController()
    const fetchTimer = window.setTimeout(() => controller.abort(), timeoutMs)
    const res = await fetch(opts.offerUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
      body: JSON.stringify({
        sdp: pc.localDescription?.sdp || offer.sdp,
        type: 'offer'
      }),
      signal: controller.signal
    }).finally(() => clearTimeout(fetchTimer))

    if (!res.ok) {
      cleanup()
      return null
    }
    const answer = await res.json() as { sdp?: string; type?: RTCSdpType; width?: number; height?: number; codec?: string }
    if (!answer?.sdp) {
      cleanup()
      return null
    }
    await pc.setRemoteDescription({ type: answer.type || 'answer', sdp: answer.sdp })

    const connected = await new Promise<boolean>((resolve) => {
      if (pc.connectionState === 'connected') return resolve(true)
      timer = window.setTimeout(() => {
        if (!settled) { settled = true; resolve(false) }
      }, timeoutMs)
      pc.onconnectionstatechange = () => {
        if (pc.connectionState === 'connected' && !settled) {
          settled = true
          if (timer !== null) { clearTimeout(timer); timer = null }
          resolve(true)
        } else if (['failed', 'closed', 'disconnected'].includes(pc.connectionState)) {
          if (!settled) {
            settled = true
            if (timer !== null) { clearTimeout(timer); timer = null }
            resolve(false)
          } else {
            opts.onDisconnected?.()
          }
        }
      }
    })

    if (!connected) {
      cleanup()
      return null
    }

    return {
      pc,
      control,
      width: Number(answer.width) || 0,
      height: Number(answer.height) || 0,
      codec: answer.codec || 'h264',
      sendControl: (packet: Uint8Array) => {
        if (control.readyState !== 'open') return false
        try {
          const copy = new ArrayBuffer(packet.byteLength)
          new Uint8Array(copy).set(packet)
          control.send(copy)
          return true
        } catch {
          return false
        }
      },
      close: cleanup
    }
  } catch {
    cleanup()
    return null
  }
}
