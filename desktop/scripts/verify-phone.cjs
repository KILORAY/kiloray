/** Isolated native window + renderer test. All HTTP/WS are in-process fixtures. */
const { app, BrowserWindow, ipcMain, protocol, nativeTheme, screen, session } = require('electron')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { phoneLayout } = require('../electron/phone-layout.cjs')
const { attachPhoneLayout } = require('../electron/phone-window.cjs')

const output = path.resolve(__dirname, '../artifacts/apple-design')
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-phone-'))
if (!app.commandLine.hasSwitch('lang')) app.commandLine.appendSwitch('lang', 'zh-CN')
app.setPath('userData', temp)
app.setPath('sessionData', temp)
app.on('quit', () => fs.rmSync(temp, { recursive: true, force: true }))
app.commandLine.appendSwitch('disable-background-networking')
ipcMain.handle('store:get', () => ({ hosts: [{ id: 'test', ip: 'fixture.invalid', port: 18182 }] }))
let clipboard = '本机文字', guestClip = '云机文字', saved = null
ipcMain.handle('phone:clipboard-read', () => clipboard)
ipcMain.handle('phone:clipboard-write', (_, text) => { clipboard = text })
ipcMain.handle('dialog:saveBuffer', (_, recording) => { saved = recording; return { saved: true } })

// Send synthetic key frames over a fake scrcpy socket, through the actual WebCodecs decoder.
async function sendVideo(width, height, first) {
  const channel = window.channels.at(-2)
  if (first) {
    const meta = new ArrayBuffer(76)
    new Uint8Array(meta, 64, 4).set(new TextEncoder().encode('h264'))
    new DataView(meta).setUint32(68, width)
    new DataView(meta).setUint32(72, height)
    channel.onmessage({ data: meta })
  }
  const c = document.createElement('canvas')
  c.width = width
  c.height = height
  const ctx = c.getContext('2d')
  const sky = ctx.createLinearGradient(0, 0, width, height)
  sky.addColorStop(0, '#e7e5e3')
  sky.addColorStop(.5, '#878990')
  sky.addColorStop(1, '#1a1a20')
  ctx.fillStyle = sky
  ctx.fillRect(0, 0, width, height)
  for (let i = 0; i < 3; i++) {
    const fold = ctx.createLinearGradient(width, height * .25, 0, height)
    fold.addColorStop(0, '#d8d8da')
    fold.addColorStop(.55, '#626268')
    fold.addColorStop(1, '#16171b')
    ctx.fillStyle = fold
    ctx.beginPath()
    ctx.moveTo(0, height * (.4 + i * .14))
    ctx.bezierCurveTo(width * .35, height * (.24 + i * .16), width * .6, height * (.65 + i * .11), width, height * (.44 + i * .14))
    ctx.lineTo(width, height)
    ctx.lineTo(0, height)
    ctx.fill()
  }
  ctx.fillStyle = '#ffffff'
  ctx.textAlign = 'center'
  ctx.font = '500 16px Helvetica Neue, sans-serif'
  ctx.fillText('P R E V I E W', width / 2, height * .115)
  ctx.font = '300 94px Helvetica Neue, sans-serif'
  ctx.fillText('09:41', width / 2, height * .115 + 89)
  ctx.fillRect(width / 2 - 70, height - 20, 140, 5)
  const encoder = new VideoEncoder({
    output(chunk) {
      const packet = new ArrayBuffer(12 + chunk.byteLength)
      const view = new DataView(packet)
      view.setUint8(0, chunk.type === 'key' ? 64 : 0)
      view.setUint32(4, chunk.timestamp)
      view.setUint32(8, chunk.byteLength)
      chunk.copyTo(new Uint8Array(packet, 12))
      // Emulate scrcpy's split codec metadata and IDR packets, including
      // SPS/PPS before any frames are passed to the MP4 muxer.
      if (chunk.type === 'key') {
        const data = new Uint8Array(packet, 12)
        for (let i = 3; i < data.length - 4; i++) {
          if (data[i] !== 0 || data[i + 1] !== 0 || data[i + 2] !== 1 || (data[i + 3] & 31) !== 5) continue
          const start = data[i - 1] === 0 ? i - 1 : i
          const config = packet.slice(0, 12 + start)
          new DataView(config).setUint8(0, 128)
          new DataView(config).setUint32(8, start)
          channel.onmessage({ data: config })
          const key = packet.slice(0, packet.byteLength - start)
          new Uint8Array(key, 12).set(data.subarray(start))
          new DataView(key).setUint32(8, data.length - start)
          channel.onmessage({ data: key })
          return
        }
      }
      channel.onmessage({ data: packet })
    },
    error(e) { throw e }
  })
  encoder.configure({ codec: 'avc1.42c01f', width, height, avc: { format: 'annexb' }, framerate: 30, latencyMode: 'realtime' })
  for (let i = 0; i < 12; i++) {
    const frame = new VideoFrame(c, { timestamp: (i + (first ? 0 : 30)) * 33333 })
    encoder.encode(frame, { keyFrame: i === 0 })
    frame.close()
  }
  await encoder.flush()
  encoder.close()
}

app.whenReady().then(async () => {
  const errors = []
  const checks = []
  const dimensions = {}
  const check = (label, result) => { assert.ok(result, label); checks.push(label) }
  const cameraCalls = []
  let cameraExit = 0
  let cameraSupported = false, cameraEnabled = false, cameraReject = false, cameraIgnore = false
  const readings = {1:[0,0,9.8],5:[300],14:[1,2,3,4,5,6]}
  let injected
  let adaptive = false
  let quality = {max_fps:'30', video_bit_rate:'2097152', audio:'false'}
  let releaseDetail
  const ready = new Promise(resolve => { releaseDetail = resolve })
  session.defaultSession.webRequest.onBeforeRequest({ urls: ['ws://*/*', 'wss://*/*', 'https://*/*'] }, (_, done) => {
    errors.push('Unexpected networking')
    done({ cancel: true })
  })
  protocol.handle('http', async request => {
    const { hostname, pathname } = new URL(request.url)
    if (hostname !== 'fixture.invalid') throw new Error('Unexpected host')
    let data = { list: [] }
    if (pathname === '/android_api/v2/TEST/sensor/list') data = Object.keys(readings).map(t => ({ type:+t, maximum_range:1000 }))
    if (pathname === '/android_api/v2/TEST/sensor/get_data') data = { available:true, values:readings[new URL(request.url).searchParams.get('type')] }
    if (pathname === '/android_api/v2/TEST/sensor/set_data') {
      injected = (await request.json()).sensors[0]
      readings[injected.type] = injected.values
    }
    if (pathname === '/android_api/v2/TEST/sim/get') data = {sim_ready:true, subId:1, number:'+15555550100'}
    if (pathname === '/android_api/v2/TEST/clipboard/get') data = { text: guestClip }
    if (pathname === '/android_api/v2/TEST/clipboard/set') guestClip = (await request.json()).text
    if (pathname === '/android_api/v2/TEST/system/shell') {
      const payload = await request.json()
      assert.deepEqual(payload, {command: 'dumpsys -t 5 media.camera | grep -m1 "Number of camera devices:"'})
      data = {exit_code: cameraExit, stdout: '  Number of camera devices: 2\r\n'}
    }
    if (pathname === '/android_api/v1/test_camera/TEST') {
      const payload = request.method === 'POST' ? await request.json() : null
      cameraCalls.push({ method: request.method, payload })
      if (payload && cameraReject) return Response.json({ code: 409, msg: '测试相机正在使用中' }, { status: 409 })
      if (payload && !cameraIgnore) cameraEnabled = payload.enabled
      data = { supported: cameraSupported, enabled: cameraEnabled,
        reason: cameraSupported ? '' : cameraEnabled ? '相机已由其他来源启用' : '云机缺少内置测试图' }
    }
    if (pathname === '/container_api/v1/scd_config/TEST') {
      if (request.method === 'POST') quality = JSON.parse((await request.json()).scdArgs)
      data = {config: quality}
    }
    if (pathname === '/container_api/v1/get_android_detail/TEST') {
      await ready
      data = { tcp_port: 18200, tcp_control_port: 18201,
        ...(adaptive ? { adaptive_stream: true, width: 1080, height: 1920 } : {}) }
    }
    return Response.json({ code: 200, data })
  })
  nativeTheme.themeSource = 'dark'
  const video = { width: 480, height: 854 }
  const layout = phoneLayout({ video, workArea: screen.getPrimaryDisplay().workArea })
  const win = new BrowserWindow({
    ...layout.bounds, show: false, titleBarStyle: process.platform === 'darwin' ? 'hiddenInset' : 'default',
    webPreferences: { preload: path.join(__dirname, '../electron/preload.cjs'), contextIsolation: true, nodeIntegration: false }
  })
  attachPhoneLayout(win, video, layout)
  win.webContents.on('console-message', event => { if (event.level === 'error') errors.push(event.message) })
  const evaluate = expression => win.webContents.executeJavaScript(expression)
  const wait = async condition => {
    for (let i = 0; i < 100; i++) {
      if (await evaluate('Boolean(' + condition + ')')) return
      await new Promise(resolve => setTimeout(resolve, 50))
    }
    throw new Error('Timed out waiting for ' + condition)
  }
  const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()')
  const settle = () => evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))')
  const shot = async name => {
    await settle()
    const image = await win.webContents.capturePage()
    fs.writeFileSync(path.join(output, name + '.png'), image.resize({ width: win.getContentSize()[0] }).toPNG())
  }
  const inspect = async (name, width, height) => {
    await settle()
    const actual = await evaluate(`(() => {
      const canvas = document.querySelector('canvas')
      const r = canvas.getBoundingClientRect()
      const h = document.querySelector('.phone-bar')
      const frame = canvas.parentElement
      const nav = document.querySelector('.nav-strip')
      const controls = [...document.querySelectorAll('.phone-bar button,.nav-strip button')]
      const pointer = { clientX: r.left + r.width * .3, clientY: r.top + r.height * .7 }
      canvas.dispatchEvent(new MouseEvent('mousedown', pointer))
      canvas.dispatchEvent(new MouseEvent('mouseup', pointer))
      const packet = new DataView(window.lastControl.buffer)
      return {
        width: innerWidth, height: innerHeight, video: [r.width, r.height],
        margins: [frame.clientWidth - r.width, frame.clientHeight - r.height],
        title: h.clientHeight, fit: h.scrollWidth <= innerWidth && nav.scrollWidth <= nav.clientWidth,
        named: controls.every(el => el.getAttribute('aria-label')),
        touch: [packet.getInt32(10), packet.getInt32(14), packet.getUint16(18), packet.getUint16(20)]
      }
    })()`)
    dimensions[name] = actual
    check(name + ' maintains decoded aspect ratio', Math.abs(actual.video[0] / actual.video[1] - width / height) < .005)
    check(name + ' fills the stage', actual.margins.every(x => Math.abs(x) < 2))
    check(name + ' keeps a single title row and accessible controls', actual.title === 46 && actual.fit && actual.named)
    const [x, y, w, h] = actual.touch
    check(name + ' maps physical touch coordinates', w === width && h === height && Math.abs(x - width * .3) <= 3 && Math.abs(y - height * .7) <= 3)
    return actual
  }
  fs.mkdirSync(output, { recursive: true })
  try {
    const hash = '/phone?hostIp=fixture.invalid&dbId=TEST&name=creation-validation-fake-device-0aabc4eee001&width=480&height=854'
    await win.loadFile(path.resolve(process.env.KILORAY_TEST_DIST || path.join(__dirname, '../dist'), 'index.html'), { hash })
    await evaluate(`
      window.channels = []
      window.controls = []
      window.WebSocket = class {
        static OPEN = 1
        readyState = 1
        constructor(url) { this.url = url; channels.push(this) }
        send(data) { window.lastControl = data; controls.push(data) }
        close() {}
      }
      void 0
    `)
    releaseDetail()
    await wait('channels.length === 2')
    check('Legacy relay receives no query', await evaluate("channels[0].url === 'ws://fixture.invalid:18200'"))
    await evaluate('(' + sendVideo + ')(480, 848, true)')
    await wait("document.querySelector('canvas').height === 848 && !document.querySelector('.stage-overlay')")
    const portrait = await inspect('portrait', 480, 848)
    await shot('phone-preview')
    await evaluate('(' + sendVideo + ')(480, 848, false)')
    await click('[aria-label="投屏画质"]')
    await wait("document.querySelector('.frame-time')?.textContent.includes('P95')")
    check('Touch to next frame is displayed only in stream diagnostics',
      await evaluate("document.querySelector('.stream-stats .frame-time').textContent.includes('P50')"))
    check('Legacy relays hide the stream cap', await evaluate("!document.querySelector('#scd-max-size')"))
    await shot('phone-quality')
    check('Quality diagnostics fit the narrow window', await evaluate(`
      [...document.querySelectorAll('.stream-stats, .frame-time, .modal-body, .modal-foot')].every(el => el.scrollWidth <= el.clientWidth + 1)
    `))
    await click('.modal-foot button')
    await evaluate(`
      window.phoneCanvas = document.querySelector('canvas')
      window.zoomWheel = (ctrlKey) => {
        controls.length = 0
        phoneCanvas.dispatchEvent(new WheelEvent('wheel', { ctrlKey, clientX: 140, clientY: 200, deltaY: -60 }))
      }
      zoomWheel(false)
    `)
    check('Normal wheel remains Android scroll', await evaluate('controls.length === 1 && lastControl[0] === 3'))
    await evaluate('zoomWheel(true)')
    await wait('controls.length === 6')
    check('Pinch has paired down/move/up and two finger IDs', await evaluate(`
      controls.map(p => p[1]).join('') === '002211' &&
      controls.map(p => new DataView(p.buffer).getBigInt64(2)).join('') === '010110' &&
      new DataView(controls[2].buffer).getInt32(10) < new DataView(controls[0].buffer).getInt32(10)
    `))
    await evaluate("phoneCanvas.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', metaKey: true }))")
    await wait("new DataView(lastControl.buffer).getUint32(2) === 278")
    for (let i = 0; i < 40 && clipboard !== '云机文字'; i++) await new Promise(r => setTimeout(r, 25))
    check('Command C copies from the guest to the local clipboard', clipboard === '云机文字')
    clipboard = '粘贴测试'
    await evaluate("phoneCanvas.dispatchEvent(new KeyboardEvent('keydown', { key: 'v', ctrlKey: true }))")
    await wait("new DataView(lastControl.buffer).getUint32(2) === 279")
    check('Control V writes the guest clipboard before pasting', guestClip === '粘贴测试')
    await click('[aria-label="录制 MP4"]')
    await evaluate('(' + sendVideo + ')(480, 848, false)')
    await click('[aria-label="停止并保存 MP4"]')
    for (let i = 0; i < 80 && !saved; i++) await new Promise(r => setTimeout(r, 50))
    check('Recording exports an MP4 file', saved?.defaultName.endsWith('.mp4') && Buffer.from(saved.base64, 'base64').toString('ascii', 4, 8) === 'ftyp')
    check('H.264 MP4 decodes at native dimensions', await evaluate(`
      new Promise(resolve => {
        const v = document.createElement('video')
        v.onloadeddata = () => resolve(v.videoWidth === 480 && v.videoHeight === 848 && v.duration > 0.25)
        v.onerror = () => resolve(false)
        v.src = 'data:video/mp4;base64,' + ${JSON.stringify(saved.base64)}
      })
    `))
    await click('[aria-label="工具栏"]')
    await wait("document.querySelector('.drawer') && innerWidth > " + portrait.width)
    const open = await inspect('inspector', 480, 848)
    check('Inspector adds its own width', open.width === portrait.width + 320)
    check('Inspector leaves height, canvas and touch positions unchanged', open.height === portrait.height &&
      open.video.every((n, i) => n === portrait.video[i]) && open.touch.every((n, i) => n === portrait.touch[i]))
    await click('[aria-label=传感器]')
    const inputs = 'document.querySelectorAll(".sensor-grid input")'
    const choose = async type => evaluate(`{ const s = document.querySelector(".drawer-body select"); s.value = "${type}"; s.dispatchEvent(new Event("change")); }`)
    await wait(inputs + '.length === 3')
    await choose(5)
    await wait(inputs + '.length === 1')
    await evaluate(`{ const i = ${inputs}[0]; i.value = "321"; i.dispatchEvent(new Event("input")); }`)
    await click('.drawer-body button.primary')
    await wait('document.querySelector(".drawer-body [role=status]")?.textContent.includes("读回一致")')
    check('Light writes only one value and reads it back', injected.type === 5 && JSON.stringify(injected.values) === '[321]')
    await choose(14)
    await wait(inputs + '.length === 6')
    check('Uncalibrated sensor shows all three biases', await evaluate(inputs + '[5].value === "6"'))
    await click('[aria-label="SIM 与短信"]')
    await wait('document.querySelector("#sim-number")?.value === "+15555550100"')
    check('SIM restart requires explicit selection', await evaluate('!document.querySelector(".drawer-body input[type=checkbox]").checked'))
    const tabCount = await evaluate("document.querySelectorAll('.drawer-tabs button').length")
    for (let i = 1; i <= tabCount; i++) {
      await click('.drawer-tabs button:nth-child(' + i + ')')
      await settle()
      check('Inspector tab ' + i + ' fits', await evaluate("document.querySelector('.drawer-body').scrollWidth <= document.querySelector('.drawer-body').clientWidth"))
    }
    check('Drawer and selected tool are persisted', await evaluate("localStorage.getItem('phone.drawer') === 'open' && localStorage.getItem('phone.tool') === 'shell'"))
    const cameraRead = '[aria-label="检测测试相机"]'
    const cameraOn = '[aria-label="启用测试相机"]'
    await click('[aria-label="测试相机"]')
    await wait("document.querySelector('.test-camera [role=status]')?.textContent === '未检测'")
    check('Opening the camera tab is passive', cameraCalls.length === 0)
    await click('[aria-label="检测相机状态"]')
    await wait("document.querySelector('.camera-service [role=status]')?.textContent.includes('已识别 2 路相机')")
    check('Enumeration does not imply preview or lens orientation', await evaluate("!document.querySelector('.camera-service').innerText.includes('已就绪')"))
    cameraExit = 1
    await click('[aria-label="检测相机状态"]')
    await wait("document.querySelector('.camera-service [role=alert]')")
    check('Failed inspection clears stale camera count', await evaluate("!document.querySelector('.camera-service .cam-kv')"))
    await click(cameraRead)
    await wait("document.querySelector('.test-camera').textContent.includes('云机缺少内置测试图')")
    check('Unsupported guests show the reason without enabling the camera',
      cameraCalls[0].method === 'GET' && await evaluate("!document.querySelector('[aria-label=启用测试相机]')"))
    cameraEnabled = true
    await click(cameraRead)
    await wait("document.querySelector('.test-camera').textContent.includes('其他来源')")
    check('The current guest cannot stop another camera source', await evaluate("!document.querySelector('[aria-label=停用测试相机]')"))
    cameraEnabled = false
    cameraSupported = true
    await click(cameraRead)
    await wait("document.querySelector('[aria-label=启用测试相机]:enabled')")
    cameraReject = true
    await click(cameraOn)
    await wait("document.querySelector('.test-camera [role=alert]')?.textContent.includes('正在使用中')")
    check('Refused activation clears the previous status', await evaluate("document.querySelector('.test-camera [role=status]').textContent === '状态未知'"))
    cameraReject = false
    cameraIgnore = true
    await click(cameraRead)
    await wait("document.querySelector('[aria-label=启用测试相机]:enabled')")
    await click(cameraOn)
    await wait("document.querySelector('.test-camera [role=alert]')?.textContent.includes('未按预期')")
    check('An unchanged camera readback is not presented as activation', await evaluate("document.querySelector('.test-camera [role=status]').textContent === '已停用'"))
    cameraIgnore = false
    await click(cameraOn)
    await wait("document.querySelector('.test-camera [role=status]').textContent === '已启用'")
    await shot('phone-camera')
    await click('[aria-label="停用测试相机"]')
    await wait("document.querySelector('.test-camera [role=status]').textContent === '已停用'")
    check('Camera commands send only a boolean for the focused guest',
      JSON.stringify(cameraCalls.slice(-2)) === JSON.stringify([{method:'POST',payload:{enabled:true}},{method:'POST',payload:{enabled:false}}]))
    await evaluate("window.originalPhoneHash=location.hash;location.hash='/phone?hostIp=fixture.invalid&dbId=OTHER'")
    await wait("document.querySelector('[aria-label=检测测试相机]').disabled")
    await evaluate("location.hash=window.originalPhoneHash")
    await wait("document.querySelector('.test-camera [role=status]').textContent === '未检测'")
    check('The previous guest’s camera state is discarded across a route change', true)
    await click('.drawer-tabs button')
    await shot('phone-inspector')
    await click('[aria-label="工具栏"]')
    await wait('innerWidth === ' + portrait.width)
    check('Closing inspector restores the original height', await evaluate('innerHeight === ' + portrait.height))
    await evaluate('(' + sendVideo + ')(848, 480, false)')
    await wait("document.querySelector('canvas').width === 848 && innerWidth > innerHeight")
    await inspect('landscape', 848, 480)
    await shot('phone-landscape')
    nativeTheme.themeSource = 'light'
    await evaluate('(' + sendVideo + ')(480, 848, false)')
    await wait("document.querySelector('canvas').width === 480 && innerWidth < innerHeight")
    win.setContentSize(284, Math.round(268 * 848 / 480) + 92)
    await wait('innerWidth === 284')
    await inspect('narrow', 480, 848)
    await shot('phone-narrow')
    await evaluate('channels[0].onclose()')
    await wait("document.querySelector('.stage-overlay[role=alert]')")
    await click('[aria-label="工具栏"]')
    await click('[aria-label="测试相机"]')
    await wait("document.querySelector('.test-camera [role=status]').textContent === '投屏未连接'")
    check('Disconnected camera requests are disabled', await evaluate("document.querySelector('[aria-label=检测测试相机]').disabled"))
    await click('[aria-label="工具栏"]')
    adaptive = true
    await click('[aria-label="重新连接"]')
    await wait('channels.length === 4')
    check('Reconnect replaces the dropped stream', await evaluate("document.querySelector('.stage-overlay[role=status]') !== null"))
    check('Adaptive video negotiates a size without changing control routing', await evaluate(`
      new URL(channels[2].url).searchParams.has('max_size') && channels[3].url === 'ws://fixture.invalid:18201'
    `))
    await evaluate('(' + sendVideo + ')(480, 848, true)')
    await wait("!document.querySelector('.stage-overlay')")
    await click('[aria-label="录制 MP4"]')
    await evaluate("phoneCanvas.style.width = '135px'")
    await evaluate('(' + sendVideo + ')(480, 848, false)')
    await new Promise(resolve => setTimeout(resolve, 1050))
    check('A resize during recording keeps the same stream', await evaluate('channels.length === 4'))
    await click('[aria-label="停止并保存 MP4"]')
    await wait('channels.length === 6')
    check('Deferred resize requests a lower cap', await evaluate(`
      Number(new URL(channels[4].url).searchParams.get('max_size')) <
      Number(new URL(channels[2].url).searchParams.get('max_size'))
    `))
    await evaluate('(' + sendVideo + ')(144, 256, true)')
    await wait("!document.querySelector('.stage-overlay')")
    await evaluate("phoneCanvas.style.width='130px';phoneCanvas.style.width='170px';phoneCanvas.style.width=''")
    await wait('channels.length === 8')
    await evaluate('(' + sendVideo + ')(480, 848, true)')
    await new Promise(resolve => setTimeout(resolve, 1000))
    check('Size recovers without a resize loop', await evaluate('channels.length === 8 && channels[6].url === channels[2].url'))
    await click('[aria-label="投屏画质"]')
    await wait("document.querySelector('#scd-max-size')?.value === '4096' && !document.querySelector('.modal-foot .primary').disabled")
    await shot('phone-stream-limit')
    check('Adaptive controls fit the window', await evaluate(`
      [...document.querySelectorAll('#scd-max-size, .modal-body, .modal-foot')].every(el => el.scrollWidth <= el.clientWidth + 1)
    `))
    await evaluate(`{
      const size = document.querySelector('#scd-max-size')
      size.value = '640'
      size.dispatchEvent(new Event('change',{bubbles:true}))
    }`)
    await click('.modal-foot .primary')
    await wait("!document.querySelector('#scd-max-size')")
    check('Saving the cap preserves the audio and FPS settings',
      quality.max_size === '640' && quality.audio === 'false' && quality.max_fps === '30')
    check('No renderer errors or network requests', errors.length === 0)
    fs.writeFileSync(path.join(output, 'phone-verification.json'), JSON.stringify({ test_double: true, live_host_contacted: false, checks, dimensions }, null, 2))
    console.log(JSON.stringify({ passed: checks.length, dimensions, errors }))
    app.exit(0)
  } catch (error) {
    console.error(error, dimensions, errors)
    await shot('phone-failure')
    app.exit(1)
  }
}).catch(error => { console.error(error); app.exit(1) })
