'use strict'
// Run with KILORAY desktop's Electron. The sole input on stdin is a pairing code.
// No ADB, installation, audio, external browser, or captures. Only the first
// target receives touches unless --round-robin is explicitly requested.
const { app, BrowserWindow, session } = require('electron')
const path = require('node:path')
const fs = require('node:fs')
const os = require('node:os')
const { readMarker, summarize, verifyTarget } = require('./touch-latency.cjs')

const flags = new Map([
  ['--seconds', 'seconds'], ['--samples', 'samples'], ['--timeout-ms', 'timeoutMs'],
  ['--stagger-ms', 'staggerMs'], ['--max-size', 'maxSize'], ['--self-test', 'fixture'], ['--drop-at', 'dropAt'], ['--warm-ms', 'warmMs']
])

function parse(args) {
  const o = { seconds: 20, samples: 25, timeoutMs: 2500, fixture: 0, dropAt: 0, warmMs: 1000, staggerMs: 0 }
  const seen = new Set()
  for (let i = 0; i < args.length; i++) {
    const k = args[i]
    if (seen.has(k)) throw Error()
    seen.add(k)
    if (k === '--round-robin') {
      o.roundRobin = true
      continue
    }
    const v = args[++i]
    if (!v) throw Error()
    if (k === '--devices') o.ids = v.split(',')
    else {
      const opt = flags.get(k)
      if (!opt || !/^\d+$/.test(v)) throw Error()
      o[opt] = Number(v)
    }
  }
  if (seen.has('--self-test')) {
    if (o.ids || o.fixture < 1 || o.fixture > 16) throw Error()
    o.ids = Array.from({ length: o.fixture }, (_, i) => 'KILO' + (i + 1).toString(16).padStart(20, '0').toUpperCase())
  }
  if (!o.ids?.length || o.ids.length > 32 || o.ids.some(id => !/^KILO[A-F0-9]{20}$/.test(id)) ||
    new Set(o.ids).size !== o.ids.length || o.samples > 63 || o.seconds < 1 || o.seconds > 600 ||
    (seen.has('--max-size') && (o.fixture || o.maxSize < 128 || o.maxSize > 4096)) ||
    o.timeoutMs < 100 || o.timeoutMs > 10000 || o.staggerMs > 8000 || o.warmMs > 30000 || o.dropAt > o.samples ||
    (seen.has('--drop-at') && (!o.fixture || o.dropAt < 1))) throw Error()
  return o
}
let options
try { options = parse(process.argv.slice(2)) } catch {
  console.error('Usage: electron scripts/verify-multi-stream.cjs (--devices KILO...,KILO... | --self-test N) [--seconds 20] [--samples 25] [--round-robin] [--timeout-ms 2500] [--warm-ms 1000] [--max-size 640] [--stagger-ms 2000]')
  process.exit(2)
}
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-multi-stream-'))
app.setPath('userData', temp)
app.setPath('sessionData', temp)
app.commandLine.appendSwitch('disable-background-networking')
app.commandLine.appendSwitch('disable-logging')
app.on('quit', () => fs.rmSync(temp, { recursive: true, force: true }))
app.on('window-all-closed', () => { })
let connection, win, stage = 'init', done = false, result
const begun = Date.now()
function finish(error) {
  if (done) return
  done = true
  const { samples = [], sent = 0, timeouts = 0, perDevice = [], sampleDevices = [], failedDevice = null, ...rest } = result || {}
  const latency = summarize({ samples, sent, timeouts })
  const split = options.roundRobin ? {
    roundRobin: true, sampleDevices, failedDevice,
    devices: options.ids.map((device, index) => {
      const observations = perDevice[index] || { samples: [], sent: 0, timeouts: 0, ignored: 0, counters: [] }
      const requested = Math.floor(options.samples / options.ids.length) + Number(index < options.samples % options.ids.length)
      return {
        device, requested, ...summarize(observations), ignored: observations.ignored,
        counters: observations.counters, samplesMs: observations.samples.map(ms => Number(ms.toFixed(2)))
      }
    })
  } : {}
  error = error || rest.error || null
  const passed = !error && latency.completed === options.samples && !latency.lost &&
    rest.streams?.length === options.ids.length && rest.streams.every(x => x.frames > 1)
  console.log(JSON.stringify({
    mode: options.fixture ? 'self-test' : 'paired-live', passed, requestedSeconds: options.seconds, warmMs: options.warmMs, staggerMs: options.staggerMs, maxSize: options.maxSize || 0,
    totalMs: Date.now() - begun, ...rest, error,
    touch: {
      device: options.samples && !options.roundRobin ? options.ids[0] : null, requested: options.samples, timeoutMs: options.timeoutMs,
      metric: 'down to first animation frame with decoded matching counter', ...latency,
      samplesMs: samples.map(n => Number(n.toFixed(2))), ...split
    }
  }))
  connection?.close()
  win?.destroy()
  app.exit(passed ? 0 : 1)
}
async function paired() {
  if (process.stdin.isTTY) throw Error()
  let raw = ''
  process.stdin.setEncoding('utf8')
  for await (const chunk of process.stdin) { raw += chunk; if (raw.length > 4100) throw Error() }
  const { parsePair, identify, bridge } = require('../electron/remote-hosts.cjs')
  const target = parsePair(raw.trim())
  raw = ''
  const ip = await identify(target) + '.kiloray.invalid'
  connection = await bridge(target)
  return { ip, root: connection.base }
}
async function verify(root) {
  const devices = await Promise.all(options.ids.map(async id => {
    const r = await fetch(root + '/container_api/v1/get_android_detail/' + id, {
      signal: AbortSignal.timeout(12000), redirect: 'error', cache: 'no-store'
    })
    if (!r.ok) throw Error()
    const data = await r.json()
    if (data.code !== 200) throw Error()
    return { id, ...verifyTarget(data.data, id) }
  }))
  if (new Set(devices.flatMap(d => [d.video, d.video + 1, d.control])).size !== devices.length * 3) throw Error()
  return devices
}
// A local animated HTML target is encoded as Annex B in a real VideoEncoder.
// Each round-robin peer gets its own counter, encoder and pair of sockets.
// Sharing one changing picture would hide a touch routed to the wrong device.
async function encodeFixture(url, index) {
  let page = document
  if (index) {
    const frame = document.createElement('iframe')
    frame.hidden = true
    await new Promise((resolve, reject) => {
      frame.onload = () => resolve()
      frame.onerror = () => reject(Error('fixture_page'))
      frame.src = 'touch-target.html'
      document.body.appendChild(frame)
    })
    page = frame.contentDocument
  }
  // Scale only the companion page's barcode into the moving 480×854 scene.
  const marker = page.getElementById('target')
  const target = document.createElement('canvas')
  target.width = 480
  target.height = 854
  const ctx = target.getContext('2d', { alpha: false })
  function draw(frame) {
    ctx.fillStyle = '#11151d'
    ctx.fillRect(0, 0, 480, 854)
    ctx.drawImage(marker, 0, 260, 480, 334)
    for (let i = 0; i < 9; i++) {
      const x = frame * (i + 3) % 580 - 100
      ctx.fillStyle = i % 2 ? '#f2c675' : '#b6cde9'
      ctx.fillRect(x, 40 + i * 20, 100, 12)
      ctx.fillRect(380 - x, 630 + i * 20, 100, 12)
    }
  }
  const socket = new WebSocket(url)
  let encoder, seq = 0, timer
  socket.onopen = () => {
    encoder = new VideoEncoder({
      output(chunk) {
        const bytes = new Uint8Array(12 + chunk.byteLength)
        const header = new DataView(bytes.buffer)
        header.setUint8(0, chunk.type === 'key' ? 64 : 0)
        header.setUint32(4, chunk.timestamp)
        header.setUint32(8, chunk.byteLength)
        chunk.copyTo(bytes.subarray(12))
        if (socket.readyState === 1) socket.send(bytes)
      },
      error() { socket.close() }
    })
    encoder.configure({
      codec: 'avc1.42c01f', width: target.width, height: target.height,
      avc: { format: 'annexb' }, latencyMode: 'realtime', framerate: 30, bitrate: 2000000
    })
    socket.onmessage = () => marker.dispatchEvent(new PointerEvent('pointerdown'))
    timer = setInterval(() => {
      if (encoder.encodeQueueSize > 2) return
      draw(seq)
      const frame = new VideoFrame(target, { timestamp: seq * 33333 })
      encoder.encode(frame, { keyFrame: seq++ % 30 === 0 })
      frame.close()
    }, 1000 / 30)
  }
  socket.onclose = () => { clearInterval(timer); encoder?.close() }
}
async function fixture(allowed) {
  const { WebSocketServer } = require('ws')
  const servers = []
  let pressed = 0
  connection = { close() { for (const server of servers) { for (const ws of server.clients) ws.terminate(); server.close() } } }
  async function listen(accept) {
    const server = new WebSocketServer({ host: '127.0.0.1', port: 0, perMessageDeflate: false, maxPayload: 4 * 1024 * 1024 })
    servers.push(server)
    server.on('connection', ws => { ws.on('error', () => finish('fixture_socket')); accept(ws) })
    await new Promise((ok, err) => server.once('listening', ok).once('error', err))
    return server.address().port
  }
  async function source(index) {
    const outputs = new Set()
    let encoder, down = false
    const publisher = await listen(ws => {
      encoder = ws
      ws.on('message', packet => {
        for (const output of outputs) if (output.readyState === 1) output.send(packet)
      })
      ws.on('close', () => finish('fixture_encoder_closed'))
    })
    const control = await listen(ws => ws.on('message', packet => {
      if (packet.length !== 32 || packet[0] !== 2 || packet[1] !== Number(down) || packet.readInt32BE(10) !== 240 ||
        packet.readInt32BE(14) !== 427 || packet.readUInt16BE(18) !== 480 || packet.readUInt16BE(20) !== 854)
        return finish('fixture_control_packet')
      if (options.roundRobin && index !== pressed % options.ids.length) return finish('fixture_wrong_device')
      down = !down
      if (!down && ++pressed !== options.dropAt) encoder.send('press')
    }))
    const url = 'ws://127.0.0.1:' + publisher + '/'
    allowed.add(url)
    await win.webContents.executeJavaScript('(' + encodeFixture.toString() + ')(' + JSON.stringify(url) + ',' + index + ')')
    return { control, outputs }
  }
  const devices = []
  const shared = await source(0)
  for (const [index, id] of options.ids.entries()) {
    const { outputs, control } = options.roundRobin && options.samples && index ? await source(index) : shared
    const video = await listen(ws => {
      outputs.add(ws)
      ws.on('close', () => outputs.delete(ws))
      const meta = Buffer.alloc(76)
      meta.write('h264', 64); meta.writeUInt32BE(480, 68); meta.writeUInt32BE(854, 72)
      ws.send(meta)
    })
    devices.push({ id, video, control })
  }
  return { ip: '127.0.0.1', devices }
}
// Only the renderer's monotonic clock is used for frame pacing and input lag.
// H.264 packets do not count as frames. A drawImage(VideoFrame) does.
async function measure({ ScrcpyPlayer, encodeTouchEvent }, marker, host, opts) {
  if (host.root) window.kilorayDesktop = { remoteBase: () => host.root }
  const now = () => performance.now(), sleep = ms => new Promise(ok => setTimeout(ok, ms))
  const round = v => Number.isFinite(v) ? Number(v.toFixed(2)) : null
  const samples = [], sampleDevices = []
  let error = null, failedDevice = null, waiting = null, start = 0, end = 0
  function fail(reason, row) {
    if (!error) {
      error = reason
      failedDevice = row?.id || null
    }
    waiting?.resolve()
  }
  const rows = host.devices.map(({ id, video, control }, index) => {
    const canvas = document.createElement('canvas')
    document.body.appendChild(canvas)
    const active = !!opts.samples && (!index || opts.roundRobin)
    const ctx = canvas.getContext('2d', active ? { willReadFrequently: true } : {})
    const raw = ctx.drawImage.bind(ctx)
    const touch = { samples: [], sent: 0, timeouts: 0, ignored: 0, counters: [] }
    const stream = { id, canvas, first: 0, last: 0, frames: 0, encoded: 0, bytes: 0, draws: [],
      touch, active, stable: 0, lastCode: null }
    const scan = () => marker(ctx.getImageData(0, (canvas.height >> 1) - 1, canvas.width, 3).data, canvas.width)
    stream.scan = scan
    const player = stream.player = new ScrcpyPlayer(canvas, stats => {
      if (!stats.error) return
      const cause = stats.error.startsWith('解码器错误') ? 'decoder' :
        stats.error === '视频通道连接失败' ? 'socket' : stats.error === '视频连接已断开' ? 'closed' : 'stream'
      fail(cause + '_error_' + id, stream)
    })
    player.onEncodedFrame = ({ data }) => { if (start) { stream.encoded++; stream.bytes += data.byteLength } }
    stream.connect = () => player.connect(host.ip, video, active ? control : undefined, undefined, false, opts.maxSize)
    ctx.drawImage = (...args) => {
      raw(...args)
      const t = now()
      if (!stream.first) stream.first = t
      stream.last = t
      stream.frames++
      if (start) stream.draws.push(t)
      if (!active || error) return
      const code = scan()
      stream.stable = code === null ? 0 : code === stream.lastCode ? stream.stable + 1 : 1
      stream.lastCode = code
      const w = waiting
      if (!w || w.stream !== stream) {
        if (opts.roundRobin && start && code !== touch.counters.at(-1)) fail('unexpected_marker_change', stream)
        return
      }
      if (w.matched) return
      if (code === w.previous) { touch.ignored++; return }
      if (code !== w.expected) return fail(code === null ? 'marker_unreadable' : 'marker_out_of_order', stream)
      w.matched = true
      requestAnimationFrame(() => {
        if (error || waiting !== w) return
        if (scan() !== w.expected) return fail('marker_not_visible', stream)
        const elapsed = now() - w.down
        if (elapsed >= opts.timeoutMs) { touch.timeouts++; return fail('touch_timeout', stream) }
        samples.push(elapsed)
        touch.samples.push(elapsed)
        touch.counters.push(w.expected)
        w.resolve()
      })
    }
    return stream
  })
  const first = rows[0], targets = rows.filter(r => r.active)
  async function until(predicate, deadline) {
    while (!error && !predicate() && now() < deadline) await sleep(12)
    return !error && predicate()
  }
  try {
    for (const row of rows) {
      if (row !== first && opts.staggerMs) await sleep(opts.staggerMs)
      if (error) break
      row.connectAt = now()
      row.connect()
    }
    // All participating devices must be on a stable test marker before any
    // one receives input. Each subsequent tap needs two fresh frames on that peer.
    if (!await until(() => rows.every(r => r.frames >= 3) && targets.every(r => r.stable >= 2), now() + 25000)) {
      const missing = targets.find(r => r.stable < 2)
      if (!first.frames) fail('first_stream_missing', first)
      else if (missing) fail('initial_marker_not_visible', missing)
      else fail('missing_stream_frames', rows.find(r => r.frames < 3))
    }
    if (!error) await sleep(opts.warmMs)
    const inactive = rows.find(r => now() - r.last > 1500)
    if (inactive) fail('inactive_stream_after_warmup', inactive)
    for (const row of targets) {
      if (error) break
      if (row.stable < 2 || row.scan() !== row.lastCode) fail('initial_marker_unstable', row)
      else row.touch.counters.push(row.lastCode)
    }
    if (!error) start = now()
    for (let i = 0; i < opts.samples && !error; i++) {
      const row = targets[i % targets.length]
      const { touch } = row
      const due = start + (i + 0.5) * opts.seconds * 1000 / opts.samples
      const previous = touch.counters.at(-1)
      const atFrame = row.frames
      if (!await until(() => now() >= due && row.frames >= atFrame + 2 && row.stable >= 2, Math.max(due, now()) + opts.timeoutMs)) {
        fail('fresh_marker_unavailable', row)
        break
      }
      const { width, height } = row.player.getDimensions()
      if (width !== row.canvas.width || height !== row.canvas.height || now() - row.last > 1000 ||
        row.lastCode !== previous || row.scan() !== previous) {
        fail('marker_changed_or_stale', row)
        break
      }
      const packets = [0, 1].map(action => encodeTouchEvent(action, width / 2, height / 2, width, height, 0n))
      let timer
      await new Promise(resolve => {
        waiting = { resolve, stream: row, previous, expected: (previous + 1) & 63, down: now() }
        if (!row.player.sendControl(packets[0])) return fail('control_not_open', row)
        touch.sent++
        sampleDevices.push(row.id)
        if (!row.player.sendControl(packets[1])) return fail('release_not_sent', row)
        timer = setTimeout(() => { touch.timeouts++; fail('touch_timeout', row) }, opts.timeoutMs)
      })
      clearTimeout(timer)
      waiting = null
    }
    if (!error) await until(() => now() - start >= opts.seconds * 1000, start + opts.seconds * 1000 + 100)
    end = now()
    const stalled = rows.find(r => r.draws.length < 2 || end - r.last > 1500)
    if (stalled) fail('stream_stalled', stalled)
    if (!error) {
      const changed = targets.find(r => r.scan() !== r.touch.counters.at(-1))
      if (changed) fail('final_marker_changed', changed)
    }
  } finally { for (const r of rows) r.player.disconnect() }
  const duration = start ? end - start : 0
  const streams = rows.map(({ id, canvas, first, last, draws, encoded, bytes, connectAt }) => {
    const intervals = draws.slice(1).map((v, i) => v - draws[i]).sort((a, b) => a - b)
    const rank = p => round(intervals[Math.ceil(intervals.length * p) - 1])
    return {
      id, width: canvas.width, height: canvas.height, firstFrameMs: first ? round(first - connectAt) : null,
      durationMs: round(duration), frames: draws.length, fps: duration ? round(draws.length * 1000 / duration) : null,
      encodedFrames: encoded, mbps: duration ? round(bytes * 8 / 1000 / duration) : null,
      intervalsMs: {
        p50: rank(.5), p95: rank(.95), p99: rank(.99), max: rank(1), over100: intervals.filter(ms => ms > 100).length,
        firstGap: draws.length ? round(draws[0] - start) : null, lastGap: draws.length ? round(end - last) : null
      }
    }
  })
  const perDevice = rows.map(r => r.touch)
  const sum = key => perDevice.reduce((total, row) => total + row[key], 0)
  return { durationMs: round(duration), streams, counters: first.touch.counters, samples, sent: sum('sent'),
    timeouts: sum('timeouts'), ignored: sum('ignored'), error, perDevice, sampleDevices, failedDevice }
}
async function run() {
  const local = session.fromPartition('kiloray-bench', { cache: false })
  await local.setProxy({ mode: 'direct' })
  const allowed = new Set()
  local.webRequest.onBeforeRequest({ urls: ['http://*/*', 'https://*/*', 'ws://*/*', 'wss://*/*'] },
    (req, reply) => reply({ cancel: !allowed.has(req.url) }))
  win = new BrowserWindow({
    show: false, width: 480, height: 854, webPreferences: {
      session: local, backgroundThrottling: false, nodeIntegration: false, contextIsolation: true, sandbox: true
    }
  })
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  win.webContents.on('will-navigate', e => e.preventDefault())
  win.webContents.on('console-message', e => e.preventDefault())
  win.webContents.on('render-process-gone', () => finish('renderer_exited'))
  stage = 'load_player'
  await win.loadFile(path.join(__dirname, 'touch-target.html'))
  const bundle = require('esbuild').buildSync({
    entryPoints: [path.join(__dirname, '../src/stream/scrcpyStream.ts')],
    bundle: true, write: false, format: 'iife', globalName: 'KilorayStream'
  }).outputFiles[0].text
  await win.webContents.executeJavaScript(bundle + '\nvoid 0')
  let host
  if (options.fixture) {
    stage = 'fixture_setup'
    host = await fixture(allowed)
  } else {
    stage = 'pairing'
    host = await paired()
    stage = 'verify_devices'
    host.devices = await verify(host.root)
  }
  for (const [i, d] of host.devices.entries()) {
    const ports = (!i || options.roundRobin) && options.samples ? [d.video, d.control] : [d.video]
    for (const port of ports) allowed.add(host.root ? host.root.replace(/^http:/, 'ws:') + '/_kiloray/ws/' + port + (options.maxSize && port === d.video ? '?max_size=' + options.maxSize : '') : 'ws://127.0.0.1:' + port + '/')
  }
  stage = 'measurement'
  result = await win.webContents.executeJavaScript('(' + measure.toString() + ')(KilorayStream,' + readMarker.toString() + ',' + JSON.stringify(host) + ',' + JSON.stringify(options) + ')')
  if (!options.fixture) {
    stage = 'generation_recheck'
    if (JSON.stringify(host.devices) !== JSON.stringify(await verify(host.root))) return finish('device_changed')
  }
  finish()
}
setTimeout(() => finish(stage + '_deadline'), 90000 + options.staggerMs * (options.ids.length - 1) + options.seconds * 1000 + options.warmMs + 2 * options.samples * options.timeoutMs).unref()
app.whenReady().then(run).catch(() => finish(stage))
