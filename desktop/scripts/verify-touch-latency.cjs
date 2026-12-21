/*
 * From desktop, after npm ci in the project root (ws) and desktop:
 *   env -u ELECTRON_RUN_AS_NODE ./node_modules/.bin/electron scripts/verify-touch-latency.cjs --self-test
 * Live use: open scripts/touch-target.html in a browser ON YOUR DEDICATED TEST DEVICE
 * and reload to reset its marker to zero. Keep the page visible, portrait, zoom 100%.
 * Replace --self-test with --local-live --device KILO... (loopback gateway) or
 * --paired-live --device KILO... (a single pairing code on noninteractive stdin).
 * Optional --samples 30 (1..63) and --timeout-ms 2000 (100..10000).
 * Fault injection: --self-test --drop-at 2 should stop after two attempts
 * with one completion, one timeout, a 0.5 loss rate and exit status 1.
 * The live test only taps the center of this page. Stop other operators/automation.
 * No shell, APK, device settings, credentials in argv, stored screenshots or audio.
 */
'use strict'
const fs = require('node:fs')
const path = require('node:path')
const os = require('node:os')
const { app, BrowserWindow, session } = require('electron')
const { readMarker, parseArgs, summarize, verifyTarget } = require('./touch-latency.cjs')

let opts
try { opts = parseArgs(process.argv.slice(2)) }
catch (err) {
  console.error(JSON.stringify({ passed: false, error: err.message }))
  process.exit(2)
}
const selfTest = opts.mode === 'self-test'
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-touch-'))
app.setPath('userData', temp)
app.setPath('sessionData', temp)
app.commandLine.appendSwitch('disable-background-networking')
app.commandLine.appendSwitch('disable-logging')
app.on('quit', () => fs.rmSync(temp, { recursive: true, force: true }))
app.on('window-all-closed', () => {})
let win, connection, stage = 'init', done = false
let observations = { sent: 0, samples: [], timeouts: 0 }
function finish(error) {
  if (done) return
  done = true
  const { samples, ...details } = observations
  const result = {
    mode: opts.mode, live: !selfTest, target: 'KILORAY visual counter',
    interval: 'scrcpy down to first animation frame with matching decoded canvas',
    requested: opts.count, timeoutMs: opts.timeoutMs, ...details, ...summarize(observations),
    samplesMs: samples.map(n => Number(n.toFixed(2))), error: error || details.error || null
  }
  result.passed = !result.error && result.completed === opts.count && result.lost === 0
  console.log(JSON.stringify(result))
  connection?.close()
  win?.destroy()
  app.exit(result.passed ? 0 : 1)
}

async function paired() {
  // Same pinned TLS bridge as verify-paired-live.cjs, without launching the wall
  // or touching any other guest. Pairing material stays in this process.
  if (process.stdin.isTTY) throw Error()
  let input = ''
  process.stdin.setEncoding('utf8')
  for await (const chunk of process.stdin) {
    input += chunk
    if (input.length > 4100) throw Error()
  }
  const { parsePair, identify, bridge } = require('../electron/remote-hosts.cjs')
  const target = parsePair(input.trim())
  const id = await identify(target)
  connection = await bridge(target)
  return { ip: id + '.kiloray.invalid', root: connection.base }
}

async function device(root) {
  const r = await fetch(root + '/container_api/v1/get_android_detail/' + opts.id,
    { redirect: 'error', signal: AbortSignal.timeout(10000), cache: 'no-store' })
  if (!r.ok) throw Error()
  const body = await r.json()
  if (body.code !== 200) throw Error()
  return verifyTarget(body.data, opts.id)
}

// In self-test mode encode the actual HTML page's counter canvas with WebCodecs.
// Changes outside the marker rows simulate unrelated background animation frames.
function installFixture() {
  const target = document.getElementById('target')
  let packet, pts = 0
  const encoder = new VideoEncoder({
    output(chunk) {
      const bytes = new Uint8Array(12 + chunk.byteLength)
      const view = new DataView(bytes.buffer)
      view.setUint8(0, 64)
      view.setUint32(4, chunk.timestamp)
      view.setUint32(8, chunk.byteLength)
      chunk.copyTo(bytes.subarray(12))
      packet = bytes
    },
    error() { packet = null }
  })
  encoder.configure({ codec: 'avc1.42c01f', width: target.width, height: target.height,
    avc: { format: 'annexb' }, latencyMode: 'realtime', framerate: 30 })
  window.fixtureFrame = async action => {
    if (action === 'press') target.dispatchEvent(new PointerEvent('pointerdown'))
    if (action === 'noise') {
      const ctx = target.getContext('2d')
      ctx.fillStyle = '#ff3040'
      ctx.fillRect(0, 0, target.width, 50)
    }
    packet = null
    const frame = new VideoFrame(target, { timestamp: pts += 33333 })
    encoder.encode(frame, { keyFrame: true })
    frame.close()
    await encoder.flush()
    if (!packet) throw Error()
    return [...packet]
  }
}

// Two real loopback WebSockets carry the production player's control bytes
// and H.264 packets. Only a valid down/up pair advances the synthetic target.
async function loopback() {
  const { WebSocketServer } = require('ws')
  const sockets = []
  connection = { close() {
    for (const server of sockets) {
      for (const ws of server.clients) ws.terminate()
      server.close()
    }
  } }
  const run = async action => Buffer.from(await win.webContents.executeJavaScript(
    'window.fixtureFrame(' + JSON.stringify(action) + ')'))
  async function listen(accept) {
    const server = new WebSocketServer({ host: '127.0.0.1', port: 0, maxPayload: 32 })
    sockets.push(server)
    server.on('connection', socket => {
      socket.on('error', () => finish('fixture_socket'))
      accept(socket)
    })
    await new Promise((resolve, reject) => server.once('listening', resolve).once('error', reject))
    return server.address().port
  }
  let output, down = false, pressed = 0
  const video = await listen(socket => {
    output = socket
    const meta = Buffer.alloc(76)
    meta.write('h264', 64)
    meta.writeUInt32BE(384, 68)
    meta.writeUInt32BE(640, 72)
    output.send(meta)
    run('initial').then(bytes => output.send(bytes)).catch(() => finish('fixture_encoder'))
  })
  const control = await listen(socket => socket.on('message', async bytes => {
    if (bytes.length !== 32 || bytes[0] !== 2 || bytes[1] !== Number(down) ||
        bytes.readInt32BE(10) !== 192 || bytes.readInt32BE(14) !== 320 ||
        bytes.readUInt16BE(18) !== 384 || bytes.readUInt16BE(20) !== 640) return finish('fixture_packet')
    down = !down
    if (down) return
    try {
      output.send(await run('noise'))
      if (++pressed === opts.dropAt) return
      output.send(await run('press'))
    } catch { finish('fixture_encoder') }
  }))
  return { ip: '127.0.0.1', video, control }
}

// This function runs in the isolated renderer so sending and observing a paint
// share one monotonic clock. No cross-process polling enters the timed interval.
async function measure({ ScrcpyPlayer, encodeTouchEvent }, marker, target, count, timeout) {
  if (target.root) window.kilorayDesktop = { remoteBase: () => target.root }
  const canvas = document.createElement('canvas')
  document.body.prepend(canvas)
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  const draw = ctx.drawImage.bind(ctx)
  const samples = []
  let sent = 0, timeouts = 0, ignored = 0, lastDraw = 0, error = null, waiting
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
  const player = new ScrcpyPlayer(canvas, stats => { if (stats.error) fail('stream_error') })
  function fail(reason) {
    error ||= reason
    waiting?.resolve()
  }
  function scan() {
    const w = canvas.width, h = canvas.height
    return marker(ctx.getImageData(0, (h >> 1) - 1, w, 3).data, w)
  }
  ctx.drawImage = (...args) => {
    draw(...args)
    lastDraw = performance.now()
    const current = waiting
    if (!current || current.matched) return
    const code = scan()
    if (code === current.expected - 1) { ignored++; return }
    if (code !== current.expected) return fail('marker_changed')
    current.matched = true
    requestAnimationFrame(() => {
      if (waiting !== current || error) return
      if (scan() !== current.expected) return fail('marker_not_visible')
      const elapsed = performance.now() - current.start
      if (elapsed >= timeout) { timeouts++; return fail('timeout') }
      samples.push(elapsed)
      current.resolve()
    })
  }
  try {
    player.connect(target.ip, target.video, target.control)
    const deadline = performance.now() + 15000
    while (!error && (!lastDraw || scan() !== 0) && performance.now() < deadline) await sleep(50)
    if (!error && (!lastDraw || scan() !== 0)) fail('target_not_visible_or_not_reset')
    for (let i = 0; i < count && !error; i++) {
      await sleep(150)
      const { width, height } = player.getDimensions()
      if (error) break
      if (width !== canvas.width || height !== canvas.height || performance.now() - lastDraw > 1500 || scan() !== i) {
        fail('target_changed_or_stale')
        break
      }
      const packets = [0, 1].map(action => encodeTouchEvent(action, width / 2, height / 2, width, height, 0n))
      let timer
      await new Promise(resolve => {
        waiting = { expected: i + 1, resolve, start: performance.now() }
        if (!player.sendControl(packets[0])) return fail('control_not_open')
        sent++
        if (!player.sendControl(packets[1])) return fail('release_not_sent')
        timer = setTimeout(() => { timeouts++; fail('timeout') }, timeout)
      })
      clearTimeout(timer)
      waiting = null
    }
  } finally { player.disconnect() }
  return { samples, sent, timeouts, ignored, error }
}

async function run() {
  const local = session.fromPartition('touch-latency', { cache: false })
  await local.setProxy({ mode: 'direct' })
  const allowed = new Set()
  local.webRequest.onBeforeRequest({ urls: ['http://*/*', 'https://*/*', 'ws://*/*', 'wss://*/*'] },
    (request, answer) => answer({ cancel: !allowed.has(request.url) }))
  win = new BrowserWindow({ show: false, width: 480, height: 800, webPreferences: {
    session: local, backgroundThrottling: false, nodeIntegration: false, contextIsolation: true, sandbox: true
  } })
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  win.webContents.on('will-navigate', event => event.preventDefault())
  win.webContents.on('console-message', e => e.preventDefault())
  await win.loadFile(path.join(__dirname, 'touch-target.html'))
  stage = 'load_player'
  const bundle = require('esbuild').buildSync({
    entryPoints: [path.join(__dirname, '../src/stream/scrcpyStream.ts')],
    bundle: true, write: false, format: 'iife', globalName: 'KilorayStream'
  }).outputFiles[0].text
  await win.webContents.executeJavaScript(bundle + '\nvoid 0')
  let target
  if (selfTest) {
    stage = 'fixture_setup'
    await win.webContents.executeJavaScript('(' + installFixture.toString() + ')()')
    target = await loopback()
  } else {
    stage = 'pairing'
    target = opts.mode === 'paired-live' ? await paired() : { ip: '127.0.0.1' }
    stage = 'target_verification'
    Object.assign(target, await device(target.root || 'http://127.0.0.1:18182'))
  }
  for (const port of [target.video, target.control]) {
    allowed.add(target.root ? target.root.replace(/^http:/, 'ws:') + '/_kiloray/ws/' + port : 'ws://127.0.0.1:' + port + '/')
  }
  stage = 'measurement'
  observations = await win.webContents.executeJavaScript(
    '(' + measure.toString() + ')(KilorayStream, ' + readMarker.toString() + ', ' +
    JSON.stringify(target) + ', ' + opts.count + ', ' + opts.timeoutMs + ')')
  if (!selfTest) {
    stage = 'generation_check'
    const after = await device(target.root || 'http://127.0.0.1:18182')
    if (target.created !== after.created || target.video !== after.video || target.control !== after.control) {
      return finish('device_changed')
    }
  }
  finish()
}
setTimeout(() => finish(stage + '_deadline'), 65000 + opts.count * (opts.timeoutMs + 200)).unref()
app.whenReady().then(run).catch(() => finish(stage))
