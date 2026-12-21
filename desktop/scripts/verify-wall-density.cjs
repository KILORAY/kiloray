/** Real Electron layout, isolated HTTP fixtures, simulated preview sockets. No guest contact. */
const { app, BrowserWindow, ipcMain, protocol } = require('electron')
const fs = require('node:fs')
const path = require('node:path')
const os = require('node:os')
const assert = require('node:assert/strict')
const { setTimeout: sleep } = require('node:timers/promises')
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-density-'))
app.setPath('userData', temp)
app.dock?.hide()
const count = 32
const rows = Array.from({ length: count }, (_, i) => ({
  db_id: 'KILO' + String(i).padStart(20, '0'), name: 'Fixture ' + i, state: 'running',
  tcp_port: 18200 + i * 3, adb_port: 31000 + i, width: '480', height: '854', created: 'test'
}))
const ip = 'fixture.invalid'
const iosId = 'IOS' + 'A'.repeat(20)
let iosMode = false
ipcMain.handle('ui-test:store', () => ({ hosts: [{ id: 'lab', name: 'Lab', ip, port: 18182 }], settings: {} }))
ipcMain.handle('ui-test:persist', (_, store) => store)
let active = 0, peak = 0, snapshots = 0
app.on('quit', () => fs.rmSync(temp, { recursive: true, force: true }))
app.whenReady().then(async () => {
  protocol.handle('https', () => Response.error())
  protocol.handle('http', async request => {
    const url = new URL(request.url)
    if (url.hostname !== ip) return Response.error()
    if (iosMode && url.pathname === '/ios_api/v1/list') {
      return Response.json({ code: 200, data: { list: [{ id: iosId, state: 'running', ws_port: 19400 }] } })
    }
    if (url.pathname.includes('/screenshots/') || iosMode && url.pathname === '/ios_api/v1/panel/' + iosId + '/stream.mjpg') {
      peak = Math.max(peak, ++active)
      await sleep(45)
      active--
      snapshots++
      return new Response('<svg width="48" height="85" xmlns="http://www.w3.org/2000/svg"><rect width="48" height="85" fill="gray"/></svg>',
        { headers: { 'Content-Type': 'image/svg+xml' } })
    }
    const list = url.pathname.endsWith('/get_db') ? rows : []
    return Response.json({ code: 200, data: { list, docker_status: true, ncpu: 8 } })
  })
  const win = new BrowserWindow({ width: 1540, height: 970, show: false, webPreferences: {
    preload: path.join(__dirname, 'ui-fixture-preload.cjs'), backgroundThrottling: false
  } })
  const evaluate = s => win.webContents.executeJavaScript(s)
  async function wait(expr) {
    for (let i = 0; i < 130; i++) {
      if (await evaluate('Boolean(' + expr + ')')) return
      await sleep(40)
    }
    console.error(await evaluate("JSON.stringify({sockets: Array.from(sockets), focused: document.activeElement?.ariaLabel, last: document.querySelectorAll('.preview')[31]?.ariaLabel })"))
    throw Error('Timed out: ' + expr)
  }
  const baseline = !!process.env.KILORAY_BASELINE_DIST
  const dist = process.env.KILORAY_BASELINE_DIST || path.join(__dirname, '../dist')
  await win.loadFile(path.join(dist, 'index.html'), { hash: '/cloud' })
  await wait("document.querySelectorAll('.phone-card').length === 32")
  await evaluate(`{
    Object.defineProperty(document, 'hidden', { configurable: true, value: false })
    document.dispatchEvent(new Event('visibilitychange'))
    window.sockets = new Set()
    window.WebSocket = class {
      constructor(url) { this.url = url; sockets.add(url); window.latestSocket = this }
      close() { sockets.delete(this.url) }
    }
    const input = document.querySelector('[aria-label=云机卡片缩放]')
    input.value = 80
    input.dispatchEvent(new Event('input'))
  }`)
  await wait("[...document.querySelectorAll('.preview img')].filter(el => el.naturalWidth).length === 32")
  const result = { fixture: true, count, peakSnapshotRequests: peak, snapshots }
  await evaluate("document.querySelector('[aria-label=实时预览]').click()")
  await sleep(420)
  result.streams = await evaluate('sockets.size')
  if (baseline) assert.equal(result.streams, count)
  else {
    assert.equal(peak, 2)
    assert.equal(result.streams, 4)
    await evaluate("document.querySelectorAll('.preview')[30].dispatchEvent(new PointerEvent('pointerenter'))")
    await wait("sockets.has('ws://fixture.invalid:18290/preview') && sockets.size === 4")
    await evaluate("document.querySelectorAll('.preview')[31].dispatchEvent(new FocusEvent('focus'))")
    await wait("sockets.has('ws://fixture.invalid:18293/preview') && sockets.size === 4")
    win.webContents.send('wall:phone-focus', 'fixture.invalid:' + rows[31].db_id)
    await wait("sockets.size === 1 && !sockets.has('ws://fixture.invalid:18293/preview')")
    result.duringControl = await evaluate('sockets.size')
    win.webContents.send('wall:phone-focus', '')
    await wait('sockets.size === 4')
    await evaluate("document.querySelector('[aria-label=自动分配实时预览]').click()")
    await wait('sockets.size === 32')
    result.explicitAll = await evaluate('sockets.size')
    await evaluate("document.querySelector('[aria-label=自动分配实时预览]').click()")
    await wait('sockets.size === 4')
    for (let round = 0; round < 3; round++) {
      await evaluate("document.querySelector('[aria-label=暂停预览]').click()")
      await wait('sockets.size === 0')
      await evaluate("document.querySelector('[aria-label=恢复预览]').click()")
      await wait('sockets.size === 4')
    }
    result.pauseResumeCycles = 3
  }
  await evaluate("document.querySelector('[aria-label=暂停预览]').click()")
  await wait('sockets.size === 0')
  result.paused = await evaluate('sockets.size')
  if (!baseline) {
    iosMode = true
    await evaluate(`location.hash='/phone?hostIp=${ip}&dbId=${iosId}&name=Test&width=480&height=1038'`)
    await wait(`sockets.has('ws://${ip}:19400/?id=${iosId}') && latestSocket.onclose`)
    assert.ok(await evaluate("!!document.querySelector('.stage-overlay') && !!document.querySelector('[aria-label=保存截图]:disabled')"))
    await evaluate("latestSocket.onclose()")
    await wait("document.querySelector('img.video-canvas')?.naturalWidth && !document.querySelector('.stage-overlay')")
    assert.ok(await evaluate("sockets.size === 0 && !document.querySelector('[aria-label=工具栏]') && !!document.querySelector('[aria-label=保存截图]:enabled')"))
    result.iosFallback = true
  }
  console.log(JSON.stringify(result))
  app.exit(0)
}).catch(err => { console.error(err); app.exit(1) })
