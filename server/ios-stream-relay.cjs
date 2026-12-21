#!/usr/bin/env node
'use strict'
// On-demand H.264 + binary touch WebSocket relay for ikernel's panel link (port 27042).
// Zero encode CPU when no viewer is connected; spawns libx264 zerolatency only while watched.
const net = require('node:net')
const http = require('node:http')
const { spawn } = require('node:child_process')

const FRAME_MAGIC = 0x42464449
const MAX_FRAME_BYTES = 64 * 1024 * 1024
const PROBE_INTERVAL = 20000
const TOUCH_MAGIC = 0x43544449
const KEY_MAGIC = 0x594b4449

const KEY_CODES = {
  power: [0x0c, 0x30],
  volup: [0x0c, 0xe9],
  voldown: [0x0c, 0xea],
  home: [0x0c, 0x40]
}

function parseArgs(argv) {
  const out = { panelHost: '127.0.0.1', panelPort: 27042, wsHost: '127.0.0.1', wsPort: 19400, width: 480, fps: 24, bitrate: '1000k' }
  for (let i = 2; i < argv.length; i += 2) {
    const k = argv[i], v = argv[i + 1]
    if (k === '--panel-host') out.panelHost = v
    else if (k === '--panel-port') out.panelPort = Number(v)
    else if (k === '--ws-host') out.wsHost = v
    else if (k === '--ws-port') out.wsPort = Number(v)
    else if (k === '--instance-id') {
      if (!/^IOS[A-F0-9]{20}$/.test(v || '')) throw Error('Invalid --instance-id')
      out.instanceId = v
    } else if (k === '--width') out.width = Number(v)
    else if (k === '--fps') out.fps = Math.max(5, Math.min(60, Math.round(Number(v) || 24)))
    else if (k === '--bitrate') out.bitrate = v
  }
  return out
}

// Keep one bounded frame instead of repeatedly copying the growing TCP prefix.
// Do not expose a partially filled image, even if the panel disappears mid-frame.
class PanelReader {
  constructor(onFrame) {
    this.onFrame = onFrame
    this.header = Buffer.alloc(16)
    this.frame = null
    this.offset = 0
  }

  push(chunk) {
    let start = 0
    while (start < chunk.length) {
      const target = this.frame || this.header
      const size = Math.min(chunk.length - start, target.length - this.offset)
      chunk.copy(target, this.offset, start, start + size)
      start += size
      this.offset += size
      if (this.offset < target.length) continue
      this.offset = 0
      if (this.frame) {
        this.frame = null
        if (this.onFrame(target, this.width, this.height) === false) return
      } else if (this.header.readUInt32LE(0) === FRAME_MAGIC) {
        this.width = this.header.readUInt32LE(4)
        this.height = this.header.readUInt32LE(8)
        const bytes = this.width * this.height * 4
        if (this.width < 2 || this.height < 2 || this.width > 8192 ||
            this.height > 8192 || bytes > MAX_FRAME_BYTES) throw Error('Invalid panel frame dimensions')
        this.frame = Buffer.allocUnsafe(bytes)
      }
      // Other default panel messages (e.g. power and brightness) are header-only.
    }
  }
}

// A late join or a slow viewer must not decode a delta after missing references.
// Cache a bounded, contiguous keyframe group, shared by all viewers.
class VideoFanout {
  constructor(refresh = () => {}) {
    this.refresh = refresh
    this.viewers = new Set()
    this.reset()
  }

  reset() {
    clearTimeout(this.retry)
    this.retry = null
    this.overflow = false
    this.group = []
    this.bytes = 0
    for (const ws of this.viewers) ws.needsKey = true
  }

  join(ws) {
    this.viewers.add(ws)
    ws.needsKey = !this.group.length
    for (const packet of this.group) ws.send(packet, { binary: true })
    if (this.overflow) this.refresh()
  }

  // A static panel may never send another keyframe after congestion subsides.
  // Retry only for stalled viewers, from a complete group or a fresh encoder.
  recover() {
    if (this.retry) return
    this.retry = setTimeout(() => {
      this.retry = null
      for (const ws of this.viewers) {
        if (!ws.needsKey || ws.readyState !== 1) continue
        if (ws.bufferedAmount < 65536) this.join(ws)
        else this.recover()
      }
    }, 300)
    this.retry.unref()
  }

  send(isKey, payload) {
    const packet = Buffer.allocUnsafe(1 + payload.length)
    packet[0] = isKey ? 1 : 0
    payload.copy(packet, 1)
    if (isKey) {
      this.group = []
      this.bytes = 0
      this.overflow = false
    }
    if (isKey || this.group.length) {
      if (this.group.length < 60 && this.bytes + packet.length <= 384 * 1024) {
        this.group.push(packet)
        this.bytes += packet.length
      } else {
        this.group = []
        this.bytes = 0
        this.overflow = true
      }
    }
    for (const ws of this.viewers) {
      if (ws.readyState !== 1) continue
      if (ws.bufferedAmount >= 256 * 1024) {
        ws.needsKey = true
        this.recover()
        continue
      }
      if (!isKey && ws.needsKey) continue
      ws.needsKey = false
      ws.send(packet, { binary: true })
    }
  }
}

function matchesTarget(url, instanceId) {
  const query = url.indexOf('?')
  if (!instanceId || query < 0) return true
  const ids = new URLSearchParams(url.slice(query + 1)).getAll('id')
  return ids.length === 0 || (ids.length === 1 && ids[0] === instanceId)
}

module.exports = { PanelReader, VideoFanout, parseArgs, matchesTarget }
const cfg = parseArgs(process.argv)

let panelSock = null
let panelConnected = false
let panelReady = false
let reconnectTimer = null
let panelGeneration = 0
let frameWaiter = null
let srcWidth = 0
let srcHeight = 0
let latestFrame = null
let latestFrameSeq = 0
let cachedSnap = null
let cachedSnapSeq = 0
let cachedSnapAt = 0
let snapPending = null
let flushTimer = null
let encoderDeadline = null
let ffmpeg = null
let spsNal = null
let ppsNal = null
const video = new VideoFanout(() => {
  stopEncoder()
  ensureEncoder()
})
let h264Buf = Buffer.alloc(0)
const viewers = video.viewers

function sendPanel(buf) {
  if (panelSock && !panelSock.destroyed) {
    try { panelSock.write(buf) } catch { /* ignore */ }
  }
}

function sendTouch(phase, x, y, finger = 1) {
  const b = Buffer.alloc(20)
  b.writeUInt32LE(TOUCH_MAGIC, 0)
  b.writeUInt32LE(finger, 4)
  b.writeUInt32LE(phase, 8)
  b.writeFloatLE(Math.max(0, Math.min(1, Number(x) || 0)), 12)
  b.writeFloatLE(Math.max(0, Math.min(1, Number(y) || 0)), 16)
  sendPanel(b)
}

function sendKey(name) {
  const source = panelSock
  const pair = KEY_CODES[name]
  if (!pair) return
  const down = Buffer.alloc(20)
  down.writeUInt32LE(KEY_MAGIC, 0)
  down.writeUInt32LE(pair[0], 4)
  down.writeUInt32LE(pair[1], 8)
  down.writeUInt32LE(1, 12)
  down.writeUInt32LE(0, 16)
  sendPanel(down)
  setTimeout(() => {
    if (source !== panelSock) return
    const up = Buffer.alloc(20)
    up.writeUInt32LE(KEY_MAGIC, 0)
    up.writeUInt32LE(pair[0], 4)
    up.writeUInt32LE(pair[1], 8)
    up.writeUInt32LE(0, 12)
    up.writeUInt32LE(0, 16)
    sendPanel(up)
  }, 60)
}

function sendSwipe(x0, y0, x1, y1, duration = 0.25) {
  const source = panelSock
  duration = Math.min(5, Math.max(0, Number(duration) || 0.25))
  const steps = Math.max(4, Math.min(20, Math.round(duration * 40)))
  const interval = Math.max(8, Math.round((duration * 1000) / steps))
  sendTouch(0, x0, y0)
  let step = 1
  const timer = setInterval(() => {
    if (source !== panelSock) return clearInterval(timer)
    const t = step / steps
    sendTouch(1, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
    if (++step > steps) {
      clearInterval(timer)
      sendTouch(2, x1, y1)
    }
  }, interval)
}

function stopEncoder() {
  clearTimeout(flushTimer)
  clearTimeout(encoderDeadline)
  if (ffmpeg) {
    const proc = ffmpeg
    ffmpeg = null
    try { proc.stdin.end() } catch { /* ignore */ }
    try { proc.kill('SIGTERM') } catch { /* ignore */ }
  }
  video.reset()
  spsNal = ppsNal = null
  h264Buf = Buffer.alloc(0)
}

function closeViewers(code, reason) {
  // Detach immediately; close handshakes can outlive a newly routed session.
  for (const ws of viewers) {
    viewers.delete(ws)
    ws.close(code, reason)
  }
}

function findStartCode(buf, offset) {
  for (let i = offset; i <= buf.length - 3; i++) {
    if (buf[i] === 0 && buf[i + 1] === 0) {
      if (buf[i + 2] === 1) return { pos: i, len: 3 }
      if (i <= buf.length - 4 && buf[i + 2] === 0 && buf[i + 3] === 1) return { pos: i, len: 4 }
    }
  }
  return null
}

function handleH264Chunk(chunk) {
  h264Buf = Buffer.concat([h264Buf, chunk])
  let cur = findStartCode(h264Buf, 0)
  if (!cur) return
  while (true) {
    const next = findStartCode(h264Buf, cur.pos + cur.len)
    if (!next) break
    const nal = h264Buf.subarray(cur.pos, next.pos)
    const nalType = nal[cur.len] & 0x1f
    if (nalType === 7) spsNal = Buffer.from(nal)
    else if (nalType === 8) ppsNal = Buffer.from(nal)
    else if (nalType === 5) {
      clearTimeout(encoderDeadline)
      const combined = spsNal && ppsNal ? Buffer.concat([spsNal, ppsNal, nal]) : Buffer.from(nal)
      video.send(true, combined)
    } else if (nalType === 1) {
      video.send(false, nal)
    }
    cur = next
  }
  h264Buf = h264Buf.subarray(cur.pos)
}

function ensureEncoder() {
  if (ffmpeg || !latestFrame || viewers.size === 0) return
  const outW = Math.min(cfg.width, srcWidth) & ~1
  const outH = Math.round((srcHeight * outW) / srcWidth) & ~1
  const fps = Math.max(5, Math.min(60, Math.round(Number(cfg.fps) || 24)))
  const kbps = Math.max(250, Math.min(8192, parseInt(String(cfg.bitrate), 10) || 1000))
  const args = [
    '-loglevel', 'error', '-filter_threads', '1', '-flags', 'low_delay',
    '-f', 'rawvideo', '-threads', '1', '-pix_fmt', 'rgba', '-s', `${srcWidth}x${srcHeight}`, '-r', String(fps), '-i', 'pipe:0',
    '-vf', `scale=${outW}:${outH}`,
    '-c:v', 'libx264', '-threads', '1', '-preset', 'ultrafast', '-tune', 'zerolatency',
    '-x264-params', 'sliced-threads=0:slices=1:repeat-headers=1',
    '-profile:v', 'baseline', '-level', '3.2', '-pix_fmt', 'yuv420p',
    '-g', String(fps * 2), '-keyint_min', String(fps), '-bf', '0',
    '-b:v', `${kbps}k`, '-maxrate', `${Math.round(kbps * 1.4)}k`, '-bufsize', `${Math.round(kbps * 0.7)}k`,
    '-flush_packets', '1',
    '-f', 'h264', 'pipe:1'
  ]
  let proc
  const ended = () => {
    if (proc && ffmpeg !== proc) return
    // Trigger the client's MJPEG fallback instead of repeatedly spawning
    // an unavailable encoder behind an apparently healthy WebSocket.
    stopEncoder()
    closeViewers(1011, 'Video encoder unavailable')
    standby()
  }
  try { proc = spawn('ffmpeg', args, { stdio: ['pipe', 'pipe', 'ignore'] }) }
  catch { return ended() }
  ffmpeg = proc
  encoderDeadline = setTimeout(ended, 4000)
  proc.on('error', ended)
  proc.on('exit', ended)
  proc.stdout.on('data', chunk => {
    if (ffmpeg === proc) handleH264Chunk(chunk)
  })
  proc.stdin.on('error', ended)

  // Keep only the newest frame while stdin drains. The Annex B reader needs a
  // following start code to complete the final NAL, so flush once after a pause.
  // An unchanged screen then consumes no more encoder input.
  let written = -1, writing = false
  function writeLatest(flush = false) {
    if (ffmpeg !== proc || !latestFrame || !viewers.size || !proc.stdin.writable) return
    if (writing) return
    if (!flush && written === latestFrameSeq) return
    clearTimeout(flushTimer)
    written = latestFrameSeq
    writing = true
    proc.stdin.write(latestFrame, (err) => {
      writing = false
      if (ffmpeg !== proc) return
      if (err) return ended()
      if (written !== latestFrameSeq) return writeLatest()
      if (!flush) flushTimer = setTimeout(() => writeLatest(true), 65)
    })
  }
  proc.writeLatest = writeLatest
  writeLatest()
}

function invalidatePanel() {
  panelGeneration++
  srcWidth = srcHeight = 0
  latestFrame = cachedSnap = null
  panelReady = false
  stopEncoder()
}

function schedulePanel(delay) {
  clearTimeout(reconnectTimer)
  reconnectTimer = setTimeout(connectPanel, delay)
}

// ikernel sends the current framebuffer on each new client connection, even
// on a static desktop. Probe once at boot, then sample occasionally while idle.
// "connected" describes TCP and "ready" describes the last complete frame.
function standby() {
  if (viewers.size || frameWaiter) return
  stopEncoder()
  latestFrame = null
  const sock = panelSock
  panelSock = null
  panelConnected = false
  if (sock) sock.destroy()
  schedulePanel(panelReady ? PROBE_INTERVAL : 1500)
}

function feedFrame(rgba, width, height) {
  if (width !== srcWidth || height !== srcHeight) {
    invalidatePanel()
    srcWidth = width
    srcHeight = height
    for (const ws of viewers) {
      if (ws.readyState === 1) ws.send(JSON.stringify({ type: 'meta', width, height }))
    }
  }
  panelReady = true
  latestFrame = rgba
  latestFrameSeq++
  if (frameWaiter) frameWaiter(rgba)
  if (!viewers.size) {
    standby()
    return false
  }
  if (ffmpeg) ffmpeg.writeLatest()
  else ensureEncoder()
}

function connectPanel() {
  if (panelSock) return
  clearTimeout(reconnectTimer)
  const sock = net.createConnection({ host: cfg.panelHost, port: cfg.panelPort })
  panelSock = sock
  const reader = new PanelReader((rgba, w, h) => {
    clearTimeout(firstFrameTimer)
    return feedFrame(rgba, w, h)
  })
  const firstFrameTimer = setTimeout(() => sock.destroy(), 8000)
  sock.on('connect', () => {
    if (panelSock === sock) panelConnected = true
  })
  sock.on('data', chunk => {
    if (panelSock !== sock) return
    try { reader.push(chunk) } catch { sock.destroy() }
  })
  sock.on('error', () => {})
  sock.on('close', () => {
    clearTimeout(firstFrameTimer)
    if (panelSock !== sock) return
    panelSock = null
    panelConnected = false
    invalidatePanel()
    // The same TCP port can be allocated to another container after removal.
    // Subscribers must re-resolve the instance via the gateway before reconnecting.
    closeViewers(1012, 'Panel disconnected')
    if (frameWaiter) frameWaiter(null)
    schedulePanel(1500)
  })
}

function waitForFrame() {
  if (latestFrame) return Promise.resolve(latestFrame)
  return new Promise(resolve => {
    const timer = setTimeout(() => {
      frameWaiter(null)
      if (!viewers.size) {
        invalidatePanel()
        standby()
      }
    }, 3500)
    frameWaiter = frame => {
      clearTimeout(timer)
      frameWaiter = null
      resolve(frame)
    }
    connectPanel()
  })
}

function renderSnapshot() {
  if (cachedSnap && ((latestFrame && cachedSnapSeq === latestFrameSeq) || Date.now() - cachedSnapAt < 1200)) {
    return Promise.resolve(cachedSnap)
  }
  if (!snapPending) snapPending = waitForFrame().then(encodeSnapshot).finally(() => { snapPending = null })
  return snapPending
}

function encodeSnapshot(frame) {
  if (!frame || !panelReady) return null
  const generation = panelGeneration
  const seq = latestFrameSeq
  const w = srcWidth
  const h = srcHeight
  return new Promise((resolve) => {
    const outW = Math.min(270, w) & ~1
    const proc = spawn('ffmpeg', [
      '-loglevel', 'error', '-filter_threads', '1',
      '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', `${w}x${h}`, '-i', 'pipe:0',
      '-vf', `scale=${outW}:-2`,
      '-frames:v', '1', '-threads', '1', '-q:v', '6', '-f', 'mjpeg', 'pipe:1'
    ], { stdio: ['pipe', 'pipe', 'ignore'] })
    const chunks = []
    let settled = false
    const done = (buf) => {
      if (settled) return
      settled = true
      if (generation !== panelGeneration) return resolve(null)
      if (buf && buf.length > 0) {
        cachedSnap = buf
        cachedSnapSeq = seq
        cachedSnapAt = Date.now()
        resolve(buf)
      } else {
        resolve(cachedSnap)
      }
    }
    const timer = setTimeout(() => {
      try { proc.kill('SIGKILL') } catch { /* ignore */ }
      done(null)
    }, 4000)
    proc.stdout.on('data', (c) => chunks.push(c))
    proc.on('error', () => { clearTimeout(timer); done(null) })
    proc.on('close', code => { clearTimeout(timer); done(code === 0 && chunks.length ? Buffer.concat(chunks) : null) })
    proc.stdin.on('error', () => {})
    try { proc.stdin.end(frame) } catch { clearTimeout(timer); done(null) }
  })
}

const server = http.createServer((req, res) => {
  if (!matchesTarget(req.url, cfg.instanceId)) {
    res.writeHead(409, { 'Cache-Control': 'no-store' })
    res.end()
    return
  }
  const urlPath = (req.url || '/').split('?')[0]
  if (urlPath === '/snapshot.jpg') {
    renderSnapshot().then((jpeg) => {
      if (!jpeg) {
        res.writeHead(503, { 'Content-Type': 'text/plain', 'Cache-Control': 'no-store' })
        res.end('No iOS frame yet')
        return
      }
      res.writeHead(200, {
        'Content-Type': 'image/jpeg',
        'Content-Length': String(jpeg.length),
        'Cache-Control': 'no-store'
      })
      res.end(jpeg)
    })
    return
  }
  res.writeHead(200, { 'Content-Type': 'application/json' })
  res.end(JSON.stringify({ id: cfg.instanceId, instance_id: cfg.instanceId, ready: panelReady, connected: panelConnected, width: srcWidth, height: srcHeight, viewers: viewers.size, encoding: !!ffmpeg, fps: cfg.fps, bitrate: cfg.bitrate }))
})

function main() {
  const { WebSocketServer } = require('ws')
  const wss = new WebSocketServer({
    server,
    maxPayload: 65536,
    verifyClient: ({ req }) => matchesTarget(req.url, cfg.instanceId)
  })
  wss.on('connection', onViewer)
  server.listen(cfg.wsPort, cfg.wsHost, () => {
    connectPanel()
    console.log(`[ios-stream-relay] ws://${cfg.wsHost}:${server.address().port} -> ${cfg.panelHost}:${cfg.panelPort}`)
  })
}

function onViewer(ws) {
  if (srcWidth && srcHeight) {
    ws.send(JSON.stringify({ type: 'meta', width: srcWidth, height: srcHeight }))
  }
  video.join(ws)
  connectPanel()
  ensureEncoder()
  ws.on('error', () => ws.terminate())
  ws.on('message', (data, isBinary) => {
    if (isBinary || !viewers.has(ws)) return
    try {
      const msg = JSON.parse(data.toString('utf8'))
      if (msg.t === 'touch') sendTouch(msg.p, msg.x, msg.y, msg.f || 1)
      else if (msg.t === 'key') sendKey(msg.name)
      else if (msg.t === 'swipe') sendSwipe(msg.x0, msg.y0, msg.x1, msg.y1, msg.d || 0.25)
      else if (msg.t === 'quality') {
        const nextFps = Math.max(5, Math.min(60, Math.round(Number(msg.fps) || cfg.fps)))
        const bps = Number(msg.bitrate)
        const nextBitrate = Number.isFinite(bps) && bps >= 250000 && bps <= 8388608 ? `${Math.round(bps / 1000)}k` : cfg.bitrate
        if (nextFps !== cfg.fps || nextBitrate !== cfg.bitrate) {
          cfg.fps = nextFps
          cfg.bitrate = nextBitrate
          stopEncoder()
          ensureEncoder()
        }
      }
    } catch { /* ignore malformed input */ }
  })
  ws.on('close', () => {
    if (viewers.delete(ws) && viewers.size === 0) standby()
  })
}

if (require.main === module) main()
