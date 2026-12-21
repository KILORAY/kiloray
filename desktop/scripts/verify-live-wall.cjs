/**
 * Read-only live check. From desktop: env -u ELECTRON_RUN_AS_NODE ./node_modules/.bin/electron scripts/verify-live-wall.cjs
 * Uses the real local gateway and its normal on-demand preview encoders. No
 * control or audio connection, input injection or saved pixels. --sensor-readback
 * additionally checks the sensor and SIM panels on a paired test guest.
 */
'use strict'
const { app, BrowserWindow, ipcMain, nativeImage, screen, session } = require('electron')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { setTimeout: sleep } = require('node:timers/promises')
const paired = process.argv.includes('--paired-live')
const sensorReadback = paired && process.argv.includes('--sensor-readback')
const imageReadback = paired && process.argv.includes('--image-readback')
const pkg = path.resolve(__dirname, '../artifacts/KILORAY.app/Contents/Resources/app')
const dist = path.resolve(process.env.KILORAY_TEST_DIST || (paired ? path.join(pkg, 'dist') : path.join(__dirname, '../dist')))
const electronDir = paired ? path.resolve(dist, '../electron') : path.resolve(__dirname, '../electron')
const { phoneLayout, videoSize } = require(path.join(electronDir, 'phone-layout.cjs'))
const { attachPhoneLayout } = require(path.join(electronDir, 'phone-window.cjs'))

let root = paired ? null : 'http://127.0.0.1:18182'
let connection, wall, phone
const inventoryPath = '/container_api/v1/get_db'
const screenshot = '/container_api/v1/screenshots/'
const detail = '/container_api/v1/get_android_detail/'
const html = path.join(dist, 'index.html')
const soak = process.argv.includes('--soak')
const output = path.resolve(__dirname, '../artifacts/live', (paired ? 'paired-' : '') + (soak ? 'wall-2min.json' : 'wall.json'))
const isolated = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-live-'))
app.setPath('userData', isolated)
app.setPath('sessionData', isolated)
app.commandLine.appendSwitch('disable-background-networking')
app.commandLine.appendSwitch('disable-http-cache')
if (paired) app.commandLine.appendSwitch('disable-logging')
app.on('window-all-closed', () => {})
app.on('quit', () => fs.rmSync(isolated, { recursive: true, force: true }))
const start = Date.now()
const elapsed = () => Date.now() - start
const report = {
  started: new Date(start).toISOString(), live: true, passed: false, samples: soak ? 25 : 4, intervalMs: 5000,
  method: { inset: .08, lumaThreshold: 16, minimumBrightFraction: .01, minimumVariance: 4 },
  guests: [], pressure: [], errors: [], switchedToLive: false, returnedToSnapshots: false,
  inventoryUnchanged: false, blockedNonVideoSockets: 0
}
let phase = 'startup'
let finished = false
function finish(error) {
  if (finished) return
  finished = true
  if (error) report.errors.push(error)
  for (const w of BrowserWindow.getAllWindows()) w.destroy()
  connection?.close()
  report.durationMs = elapsed()
  const video = report.guests.length > 0 && report.switchedToLive && report.returnedToSnapshots && report.guests.every(g => g.passed)
  report.passed = !report.errors.length && report.inventoryUnchanged &&
    (video || !!(paired && report.hostOnline && report.noRunningGuests))
  fs.mkdirSync(path.dirname(output), { recursive: true })
  fs.writeFileSync(output + '.tmp', JSON.stringify(report, null, 2) + '\n', { mode: 0o600 })
  fs.renameSync(output + '.tmp', output)
  console.log(JSON.stringify({ passed: report.passed, guests: report.guests.length, durationMs: report.durationMs,
    errors: report.errors, output: path.relative(path.resolve(__dirname, '..'), output) }))
  app.exit(report.passed ? 0 : 1)
}
const timer = setTimeout(() => finish(phase + '_deadline'), 100000 + (report.samples - 1) * report.intervalMs)
timer.unref()

async function request(endpoint, png = false) {
  const response = await fetch(root + endpoint, {
    ...(endpoint === inventoryPath && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }),
    redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(10000)
  })
  if (!response.ok) throw Error('HTTP')
  if (png) {
    if (response.headers.get('content-type')?.split(';')[0] !== 'image/png') throw Error('PNG')
    const buffer = Buffer.from(await response.arrayBuffer())
    if (buffer.subarray(0, 8).toString('hex') !== '89504e470d0a1a0a') throw Error('PNG')
    return nativeImage.createFromBuffer(buffer)
  }
  const result = await response.json()
  if (result.code !== 200) throw Error('API')
  return result.data
}

async function pressure() {
  try {
    const data = await request('/v1/systeminfo')
    const row = { elapsedMs: elapsed() }
    for (const key of ['mem_total', 'mem_available', 'mem_percent', 'swap_total', 'swap_percent', 'cpu_percent',
      'load1', 'oom_kill', 'memory_headroom', 'booting', 'launch_queue']) {
      row[key] = Number.isFinite(data[key]) ? data[key] : null
    }
    report.pressure.push(row)
    if (row.mem_available == null || row.oom_kill == null) report.errors.push('pressure_unavailable')
    if (row.oom_kill > report.pressure[0].oom_kill) report.errors.push('oom_increased')
    if (row.mem_available != null && row.mem_available < 512) throw Error('pressure')
  } catch { throw Error('pressure') }
}

// The same central crop and luma statistics are used on the PNG and the real
// WebCodecs canvas. Pixel buffers stay in the measuring process and are discarded.
function statistics(bytes, width, height, method, bgra = false) {
  const left = Math.floor(width * method.inset)
  const top = Math.floor(height * method.inset)
  let count = 0, bright = 0, sum = 0, squares = 0
  for (let y = top; y < height - top; y += 2) {
    for (let x = left; x < width - left; x += 2) {
      const i = (y * width + x) * 4
      const luma = (.2126 * bytes[i + (bgra ? 2 : 0)] + .7152 * bytes[i + 1] +
        .0722 * bytes[i + (bgra ? 0 : 2)]) * bytes[i + 3] / 255
      count++
      if (luma >= method.lumaThreshold) bright++
      sum += luma
      squares += luma * luma
    }
  }
  const variance = Math.max(0, squares / count - (sum / count) ** 2)
  return { width, height, brightFraction: +(bright / count).toFixed(4), variance: +variance.toFixed(2),
    visibleContent: bright / count >= method.minimumBrightFraction && variance >= method.minimumVariance }
}

// Observe actual VideoFrame draws without replacing frames or the decoder.
// A static launcher can legitimately be sampled more often than it redraws.
function monitor(stats, method) {
  const frames = new WeakMap()
  const draw = CanvasRenderingContext2D.prototype.drawImage
  CanvasRenderingContext2D.prototype.drawImage = function (image, ...args) {
    const result = draw.call(this, image, ...args)
    if (image instanceof VideoFrame) frames.set(this.canvas, (frames.get(this.canvas) || 0) + 1)
    return result
  }
  window.measureVideo = (canvas, live) => {
    const decoded = frames.get(canvas) || 0
    const rect = canvas?.getBoundingClientRect()
    if (!live || !decoded || !rect?.width || !rect.height || !canvas.isConnected) return { decoded, live: false }
    const { width, height } = canvas
    const pixels = canvas.getContext('2d').getImageData(0, 0, width, height).data
    return { decoded, live: true, ...stats(pixels, width, height, method) }
  }
}

const evaluate = (win, code) => win.webContents.executeJavaScript(code)
async function waitFor(win, code, timeout = 10000) {
  const stop = Date.now() + timeout
  do {
    if (await evaluate(win, code)) return true
    await sleep(160)
  } while (Date.now() < stop)
  return false
}
const toggle = 'document.querySelector("button[aria-label=实时预览]")'
const images = 'Array.from(document.querySelectorAll(".phone-card .screen img"))'
const phoneCanvas = 'document.querySelector("canvas.video-canvas")'
const renderedPhone = '!document.querySelector(".stage-overlay") && !!' + phoneCanvas
const runningRows = rows => rows.filter(row => row.state === 'running')

async function run() {
  if (paired) {
    connection = await require('./verify-paired-live.cjs').pair({
      html, electronDir, waitFor, evaluate, report, stage: value => { phase = value },
      getWall: () => wall, getPhone: () => phone
    })
    root = connection.root
  }
  phase = 'inventory'
  let all = (await request(inventoryPath)).list
  // Idle relays produce their first frame only after we subscribe.
  const deadline = Date.now() + 30000
  while (runningRows(all).some(row => row.stream_ready === false && !row.relay_ready) && Date.now() < deadline) {
    await sleep(1000)
    all = (await request(inventoryPath)).list
  }
  const rows = runningRows(all)
  const identity = list => list.map(row => [row.db_id, row.created, row.state].join('|')).sort().join(';')
  if (paired && !rows.length) {
    report.noRunningGuests = true
    report.samples = 0
    await request('/v1/systeminfo')
    report.inventoryUnchanged = identity(all) === identity((await request(inventoryPath)).list)
    return
  }
  if (!rows.length || rows.length > 12 || !rows.every(row => /^KILO[A-F0-9]{20}$/.test(row.db_id) && row.created)) {
    throw Error('inventory')
  }
  const ids = rows.map(row => row.db_id)
  if (new Set(ids).size !== ids.length) throw Error('inventory')
  report.guests = rows.map((_, i) => ({ slot: i + 1, preview: [], errors: [] }))
  phase = 'baseline_pressure'
  await pressure()

  const local = session.fromPartition('live-wall', { cache: false })
  await local.setProxy({ mode: 'direct' })
  const allowed = new Set(['/v1/heartbeat', '/v1/systeminfo', '/v1/get_hardware_cfg',
    ...ids.map(id => screenshot + id), detail + ids[0]])
  if (imageReadback) {
    allowed.add('/v1/get_img_list')
    allowed.add('/v1/get_adi_list')
  }
  if (sensorReadback) {
    for (const op of ['sensor/list', 'sensor/get_data', 'sim/get']) allowed.add('/android_api/v2/' + ids[0] + '/' + op)
    if (process.argv.includes('--camera-readback')) allowed.add('/android_api/v1/test_camera/' + ids[0])
  }
  const videoPorts = new Set(rows.map(r => Number(r.tcp_port)).filter(port => Number.isInteger(port) && port >= 1024 && port <= 65535))
  if (videoPorts.size !== rows.length) report.errors.push('missing_or_duplicate_video_port')
  const blockedPorts = new Set(rows.flatMap(r => [Number(r.tcp_control_port), Number(r.tcp_audio_port)]))
  let observePrimary
  const observing = new Promise(resolve => { observePrimary = resolve })
  local.webRequest.onBeforeRequest({ urls: ['http://*/*', 'https://*/*', 'ws://*/*', 'wss://*/*'] }, (req, done) => {
    const u = new URL(req.url)
    const route = req.url.startsWith(root + '/') ? req.url.split('?')[0].slice(root.length) : ''
    if ((req.method === 'POST' && route === inventoryPath) || (req.method === 'GET' && allowed.has(route))) return done({})
    if (u.protocol === 'ws:' && u.hostname === '127.0.0.1' && !u.hash) {
      const prefix = root.replace(/^http:/, 'ws:') + '/_kiloray/ws/'
      const match = req.url.startsWith(prefix) && /^(\d+)(\/preview)?$/.exec(req.url.split('?')[0].slice(prefix.length))
      const port = paired ? match && Number(match[1]) : Number(u.port)
      const route = paired ? match && (match[2] || '/') : u.pathname
      if (blockedPorts.has(port)) {
        report.blockedNonVideoSockets++
        return done({ cancel: true })
      }
      if (!u.search && videoPorts.has(port) && route === '/preview') return done({})
      const size = /^\?max_size=([1-9]\d{2,3})$/.exec(u.search)
      if (videoPorts.has(port) && port === rows[0].tcp_port && route === '/' &&
          (!u.search || (size && Number(size[1]) >= 128 && Number(size[1]) <= 4096))) {
        observing.then(() => done({}))
        return
      }
    }
    report.errors.push('unexpected_network_request')
    done({ cancel: true })
  })
  if (!paired) {
    ipcMain.handle('store:get', () => ({ hosts: [{ id: 'check', ip: '127.0.0.1', port: 18182, name: 'Local', addedAt: 0 }] }))
    ipcMain.handle('store:set', () => undefined)
  }
  const makeWindow = opts => {
    const win = new BrowserWindow({
      ...opts, show: false, backgroundColor: '#151515', titleBarStyle: 'hiddenInset',
      webPreferences: { session: local, preload: path.join(electronDir, 'preload.cjs'),
        nodeIntegration: false, contextIsolation: true, sandbox: true, backgroundThrottling: false, webSecurity: false }
    })
    win.setIgnoreMouseEvents(true)
    win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
    win.webContents.on('will-navigate', e => e.preventDefault())
    win.webContents.on('console-message', e => e.preventDefault())
    win.webContents.on('render-process-gone', () => finish('renderer_lost'))
    return win
  }
  const observe = win => evaluate(win, '(' + monitor + ')(' + statistics + ',' + JSON.stringify(report.method) + ')')
  phase = 'snapshot_grid'
  wall = makeWindow({ width: 1800, height: 1300 })
  await wall.loadFile(html, { hash: '/cloud' })
  if (await evaluate(wall, 'document.hidden') && process.platform === 'darwin') {
    wall.setOpacity(0)
    wall.showInactive()
  }
  await observe(wall)
  if (!await waitFor(wall, images + '.length === ' + rows.length, 14000)) throw Error('cards')
  const loaded = images + '.length === ' + rows.length + ' && ' + images + '.every(img=>img.complete && img.naturalWidth>0)'
  await waitFor(wall, loaded)
  const snapshotStates = await evaluate(wall, '(() => { const imgs=' + images + '; window.liveCards=' +
    JSON.stringify(ids) + '.map(id => imgs.find(img=>new URL(img.src).pathname.endsWith("/"+id))?.closest(".screen"));' +
    'return liveCards.map(card=> !!card?.querySelector("img")?.naturalWidth) })()')
  phase = 'png'
  for (const [index, id] of ids.entries()) {
    const guest = report.guests[index]
    guest.snapshotLoaded = snapshotStates[index]
    if (!guest.snapshotLoaded) guest.errors.push('initial_snapshot')
    try {
      const image = await request(screenshot + id, true)
      const { width, height } = image.getSize()
      if (image.isEmpty() || width < 32 || height < 32 || width * height > 4096 ** 2) throw Error('dimensions')
      guest.png = statistics(image.toBitmap(), width, height, report.method, true)
      if (!guest.png.visibleContent) guest.errors.push('png_dark_or_uniform')
    } catch { guest.errors.push('png_request_or_decode') }
  }

  phase = 'live_switch'
  await evaluate(wall, toggle + '.click()')
  report.switchedToLive = await waitFor(wall, toggle + '.getAttribute("aria-pressed") === "true"')
  // The real-host media check explicitly requires every tile to produce frames.
  // The separate density fixture verifies the default automatic budget.
  const budget = 'document.querySelector("[aria-label=自动分配实时预览]")'
  if (await evaluate(wall, budget + '?.getAttribute("aria-pressed") === "true"')) {
    await evaluate(wall, budget + '.click()')
  }
  phase = 'phone'
  const video = videoSize(+rows[0].width, +rows[0].height)
  const layout = phoneLayout({ video, workArea: screen.getPrimaryDisplay().workArea })
  phone = makeWindow(layout.bounds)
  attachPhoneLayout(phone, video, layout)
  await phone.loadFile(html, { hash: '/phone?' + new URLSearchParams({
    hostIp: connection?.ip || '127.0.0.1', port: String(connection?.port || 18182),
    dbId: ids[0], name: 'Live', width: video.width, height: video.height
  }) })
  await observe(phone)
  observePrimary()
  report.guests[0].primary = []
  phase = 'decode'
  await Promise.all([
    waitFor(wall, 'liveCards.every(card=>!!card?.querySelector("[aria-label=实时]"))', 12000),
    waitFor(phone, renderedPhone, 12000)
  ])
  const began = Date.now()
  for (let i = 0; i < report.samples; i++) {
    await sleep(Math.max(0, began + report.intervalMs * i - Date.now()))
    phase = 'measure_video'
    const previews = await evaluate(wall, 'liveCards.map(c=>measureVideo(c?.querySelector("canvas"),!!c?.querySelector("[aria-label=实时]")))')
    const primary = await evaluate(phone, 'measureVideo(' + phoneCanvas + ',' + renderedPhone + ')')
    const time = elapsed()
    previews.forEach((sample, n) => report.guests[n].preview.push({ elapsedMs: time, ...sample }))
    report.guests[0].primary.push({ elapsedMs: time, ...primary })
    phase = 'sampling_pressure'
    await pressure()
  }
  if (sensorReadback) {
    phase = 'sensor_panel'
    const click = selector => evaluate(phone, 'document.querySelector(' + JSON.stringify(selector) + ').click()')
    await click('[aria-label="工具栏"]')
    await click('[aria-label="传感器"]')
    const fields = 'document.querySelectorAll(".sensor-grid input")'
    const select = 'document.querySelector(".drawer-body select")'
    if (!await waitFor(phone, fields + '.length === 3')) throw Error('sensor panel')
    report.sensorCount = await evaluate(phone, select + '.options.length')
    if (report.sensorCount !== 18) throw Error('sensor count')
    report.sensorFields = {}
    for (const [type, count] of [[1,3], [5,1], [14,6], [11,3], [8,1]]) {
      await evaluate(phone, `{ const s = ${select}; s.value = "${type}"; s.dispatchEvent(new Event("change")); }`)
      if (!await waitFor(phone, fields + '.length === ' + count + ' && !' + select + '.disabled && document.querySelector(".drawer-body [role=status]")?.textContent.includes("当前读数")')) throw Error('sensor fields')
      report.sensorFields[type] = count
    }
    phase = 'sim_panel'
    await click('[aria-label="SIM 与短信"]')
    report.simReady = await waitFor(phone, 'document.querySelector(".drawer-body [role=status]")?.textContent.includes("虚拟 SIM 已就绪") && !!document.querySelector("#sim-number").value')
    if (!report.simReady) throw Error('SIM panel')
    if (process.argv.includes('--camera-readback')) {
      phase = 'camera_readback'
      await click('[aria-label="测试相机"]')
      await click('[aria-label="检测测试相机"]')
      const status = 'document.querySelector(".test-camera [role=status]")?.textContent'
      if (!await waitFor(phone, '["已启用","已停用","当前不可用"].includes(' + status + ')', 20000)) throw Error('camera panel')
      report.testCamera = await evaluate(phone, status)
    }
  }
  phone.destroy()
  phase = 'snapshot_return'
  await evaluate(wall, toggle + '.click()')
  report.returnedToSnapshots = await waitFor(wall, toggle + '.getAttribute("aria-pressed") === "false" && ' + loaded)
  if (imageReadback) {
    phase = 'create_form_readback'
    // Only exercise the picker. The request allowlist also blocks submission.
    await evaluate(wall, 'window.dispatchEvent(new Event("kiloray:create-cloud"))')
    const ready = '!!document.querySelector("#create-image")?.value && !!document.querySelector(".modal-foot .primary:enabled")'
    if (!await waitFor(wall, ready, 15000)) throw Error('no available image')
    const inspect = `(() => {
      const image = document.getElementById('create-image')
      return {
        images: image.options.length,
        verifiedTranslation: image.selectedOptions[0].textContent.includes('ARM64 转译已验证'),
        configuredGpu: document.querySelector('.modal-body').innerText.includes('宿主机 GPU'),
        templates: document.querySelector('[aria-label="机型"]')?.options.length - 1 || 0
      }
    })()`
    report.creation = await evaluate(wall, inspect)
    const selected = await evaluate(wall, 'document.getElementById("create-image").value')
    await evaluate(wall, 'document.querySelector("[aria-label=重新读取镜像和机型]").click()')
    if (!await waitFor(wall, ready, 15000) || selected !== await evaluate(wall, 'document.getElementById("create-image").value') ||
        JSON.stringify(report.creation) !== JSON.stringify(await evaluate(wall, inspect))) throw Error('image refresh')
    report.creation.refreshStable = true
    await evaluate(wall, 'document.querySelector("[aria-label=关闭对话框]").click()')
  }
  wall.destroy()
  for (const [n, guest] of report.guests.entries()) {
    for (const key of n ? ['preview'] : ['preview', 'primary']) {
      const samples = guest[key]
      if (samples.length !== report.samples || samples.some(s => !s.live)) guest.errors.push(key + '_decode_missing')
      if (samples.some(s => s.live && !s.visibleContent)) guest.errors.push(key + '_dark_or_uniform')
      if (key === 'preview' && samples.some(s => Math.max(s.width, s.height) > 384)) guest.errors.push('not_low_resolution')
      guest[key + 'RedrawnDuringSampling'] = samples.at(-1)?.decoded > samples[0]?.decoded
    }
    guest.passed = !guest.errors.length
    if (!guest.passed) report.errors.push('slot_' + guest.slot + '_failed')
  }
  phase = 'final_inventory'
  report.inventoryUnchanged = identity(all) === identity((await request(inventoryPath)).list)
  if (!report.inventoryUnchanged) report.errors.push('inventory_changed')
  if (!report.switchedToLive || !report.returnedToSnapshots) report.errors.push('grid_switch')
}
app.whenReady().then(run).then(() => finish(), () => finish(phase + '_failed'))
