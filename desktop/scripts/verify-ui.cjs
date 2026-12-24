/** Isolated Electron renderer checks. Every HTTP request is intercepted; no live host is used. */
const { app, BrowserWindow, ipcMain, protocol, nativeTheme } = require('electron')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const output = process.env.KILORAY_UI_OUTPUT || path.resolve(__dirname, '../artifacts/apple-design')
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-ui-'))
if (!app.commandLine.hasSwitch('lang')) app.commandLine.appendSwitch('lang', 'zh-CN')
app.setPath('userData', temp)
app.setName('KILORAY UI Verification')
app.dock?.hide()
const store = {
  hosts: [{ id: 'fixture', ip: 'fixture.invalid', port: 18182, name: '设计验证主机（示例）', addedAt: 0 }],
  groups: [{ id: 'default', name: '默认分组' }, { id: 'lab', name: '应用测试' }],
  deviceGroups: {}, proxies: [], backups: [], settings: {}
}
const devices = ['应用测试 · 01', '应用测试 · 02', '备用云机 · 03'].map((name, i) => ({
  db_id: `FIXTURE-${i + 1}`, id: `FIXTURE-${i + 1}`, name, state: i < 2 ? 'running' : 'stopped',
  image: 'example/base:16', model: ['Pixel 9', 'iQOO 13', 'Pixel 9'][i], aosp_version: '16', adb_port: 31001 + i, tcp_port: 18200 + i * 3, width: '480', height: '854'
}))
const sixDevices = [
  ...Array.from({length: 3}, (_, i) => ({
    ...devices[2], db_id: 'OFFLINE-' + i, id: 'OFFLINE-' + i, name: 'backup-validation-aaaaaaaaaaa-0000' + i
  })),
  ...devices
]
let mode = 'populated'
const geoPath = '/android_api/v1/ip_geo/'
let geoFailure = false, delayGeo = false, finishGeo
const tunnel = {
  kind: 'frp', configuration_only: true, configured: false, enabled: false, running: false,
  connected: false, endpoint: 'https://tunnel.example:17443', error: ''
}
const tunnelCommands = []
const requests = []
const pulls = []
let pulledImage
const errors = []
const pairedHost = { nodeId: '0123456789abcdef0123456789abcdef', port: 17443, name: 'server.example' }
const alias = pairedHost.nodeId + '.kiloray.invalid'
let persisted, pairedBackup
let finishInstaller, installerOpens = 0
ipcMain.handle('ui-test:installer', () => {
  installerOpens++
  return new Promise((resolve, reject) => {
    finishInstaller = opened => opened ? resolve() : reject(Error('fixture: browser unavailable'))
  })
})
ipcMain.handle('ui-test:pair', (_, code) => {
  if (code !== 'kiloray1.offline-fixture') return null
  return { ...pairedHost, ip: alias }
})
ipcMain.handle('ui-test:backup', (_, ip, id) => {
  pairedBackup = { ip, id }
  return { saved: true }
})
let exportedRecipe
const builds = []
const gmsIds = ['com.google.android.gms', 'com.google.android.gsf', 'com.android.vending']
const gmsChecks = new Map()
const gmsCommands = []
const gmsCreates = []
const createAttempts = []
let loseCreateReceipt = false
const officialBase = 'redroid/redroid:16.0.0_64only-latest'
let importedGms, importCount = 0, checkRejected = false, gmsBuild
function gmsReport(count, image_id) {
  const packages = Object.fromEntries(gmsIds.slice(0, count).map((id, index) => [id, '/system/priv-app/Example' + index + '/Example.apk']))
  return { image_id, packages, missing: gmsIds.slice(count), complete: count === gmsIds.length }
}
const sampleLogs = [
  { id: '0123456789ab', timestamp: 1797408062000, method: 'GET', path: '/v1/systeminfo', code: 200, duration_ms: 14.5 },
  { id: 'abcde0123456', timestamp: 1797408060000, method: 'POST', path: '/container_api/v1/create', code: 503, duration_ms: 161, reason: '可用内存不足' },
  { id: 'e00000000001', timestamp: 1797408058000, method: 'POST', path: '/container_api/v1/get_db', code: 200, duration_ms: 25 }
]
const serviceCalls = []
let resumeService, serviceOnline = false, fullMetrics = false
async function completeServiceStart(attempt, success) {
  for (let i = 0; i < 80 && serviceCalls.filter(x => x === 'start').length < attempt; i++)
    await new Promise(resolve => setTimeout(resolve, 25))
  assert.equal(serviceCalls.filter(x => x === 'start').length, attempt)
  resumeService(success)
}
ipcMain.handle('ui-test:local-services', async (_, action) => {
  serviceCalls.push(action)
  if (action === 'start') serviceOnline = await new Promise(resolve => { resumeService = resolve })
  return {
    available: true, vm: true, control: true, gateway: serviceOnline, busy: false, stage: '',
    logs: ['gateway started', 'control error sample'], error: action === 'start' && !serviceOnline ? '示例启动失败' : ''
  }
})
let finishBuild, builtImage
ipcMain.handle('ui-test:build', async ({ sender }, recipe, host) => {
  builds.push({ recipe, host })
  sender.send('ui-test:progress', 'building')
  const accepted = await new Promise(resolve => { finishBuild = resolve })
  if (!accepted) return { imported: false }
  sender.send('ui-test:progress', 'verifying')
  if (recipe.include_gms) {
    const image_id = 'sha256:' + 'a'.repeat(64)
    gmsBuild = { name: 'kiloray-studio-gms-v1', reference: recipe.tag, image_id, repository: 'fixture_gms16',
      android: '16', architecture: 'arm64', imported: true, validated: false, gms_check: gmsReport(3, image_id) }
    return gmsBuild
  }
  builtImage = { name: 'kiloray-studio-v1', reference: recipe.tag, image_id: 'fixture-only', repository: 'fixture_build16',
    android: String(recipe.android), architecture: recipe.architecture, imported: true, validated: false }
  return builtImage
})
ipcMain.handle('ui-test:recipe', (_, data) => { exportedRecipe = data; return {saved:true, path:'test-only'} })
ipcMain.handle('ui-test:store', () => store)
ipcMain.handle('ui-test:persist', (_event, data) => { persisted = data; return data })
app.whenReady().then(async () => {
  // Intercept built-in HTTP entirely. Unexpected hosts and mutation requests fail locally.
  protocol.handle('https', () => {
    errors.push('The renderer tried to contact an external HTTPS service')
    return Response.error()
  })
  protocol.handle('http', async request => {
    const url = new URL(request.url)
    requests.push({ method: request.method, path: url.pathname })
    const paired = url.origin === 'http://127.0.0.1:58208' && url.pathname.startsWith('/fixture-only/')
    if (paired) url.pathname = url.pathname.slice('/fixture-only'.length)
    else if (url.hostname !== 'fixture.invalid') throw new Error('Live network is disabled')
    if (url.pathname.includes('/screenshots/')) {
      const warm = url.pathname.endsWith('1')
      const [light, mid, deep, dark] = warm ? ['#fff4e6','#d9ad8d','#935343','#281c27'] : ['#ebe6f4','#b4a6c3','#695b7d','#201c2b']
      // Test artwork lives only in the intercepted fixture. Real screens always come from the guest.
      return new Response(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 854" width="480" height="854">
        <defs>
          <linearGradient id="sky" x2=".3" y2="1"><stop stop-color="${deep}"/><stop offset=".66" stop-color="${mid}"/><stop offset="1" stop-color="${light}"/></linearGradient>
          <linearGradient id="fold" x1=".15" x2=".82" y2=".88">
            <stop stop-color="${light}"/><stop offset=".18" stop-color="${mid}"/><stop offset=".52" stop-color="${deep}"/><stop offset=".9" stop-color="${dark}"/>
          </linearGradient>
          <linearGradient id="edge" x2=".94" y2=".25"><stop stop-color="${dark}"/><stop offset=".48" stop-color="${deep}"/><stop offset="1" stop-color="${light}"/></linearGradient>
        </defs>
        <rect width="480" height="854" fill="url(#sky)"/>
        <g transform="${warm ? '' : 'translate(480 85) scale(-1 .9)'}">
          <path fill="url(#fold)" d="M-100 275 C280 240 200 565 600 440 V930 H-100Z"/>
          <path fill="url(#edge)" d="M-50 700 C295 690 315 355 530 316 L550 900 H-70Z"/>
          <path fill="url(#fold)" d="M-40 480 C75 440 140 468 248 620 S450 825 620 775 V999 H-40Z"/>
          <path fill="url(#edge)" d="M-30 555 C190 456 260 882 570 673 V910 H-50Z"/>
        </g>
        <g text-anchor="middle" font-family="Helvetica Neue, sans-serif" fill="#fff" fill-opacity=".91">
          <text x="240" y="118" font-size="18" letter-spacing="4">PREVIEW</text>
          <text x="240" y="227" font-size="110" font-weight="300" letter-spacing="-5">09:41</text>
        </g>
        <rect x="166" width="148" y="828" height="5" fill="white" rx="3" opacity=".75"/>
      </svg>`, { headers: { 'content-type': 'image/svg+xml' } })
    }
    if (mode === 'offline') return Response.json({ code: 503, msg: 'Fixture host offline', data: {} }, { status: 503 })
    if (!paired && request.method === 'GET' && url.pathname === '/v1/image_sources') {
      return Response.json({ code: 200, data: [
        { android: '16', architecture: 'arm64', reference: officialBase, compressed_bytes: 733630886 },
        { android: '14', architecture: 'arm64', reference: 'redroid/redroid:14.0.0-latest' }
      ] })
    }
    if (!paired && request.method === 'POST' && url.pathname === '/v1/pull_image') {
      const body = await request.json()
      pulls.push(body)
      pulledImage = { name: 'fixture-14', reference: body.reference, android: body.android, architecture: 'arm64',
        repository: 'fixture_pull14', image_id: 'sha256:' + 'f'.repeat(64), imported: true, validated: false }
      return Response.json({ code: 200, data: pulledImage })
    }
    if (!paired && request.method === 'POST' && url.pathname === '/v1/import_image') {
      importCount++
      const fields = await request.text()
      const name = fields.includes('fixture-host-import.tar') ? 'fixture-host-import' : 'fixture-import'
      if (!fields.includes(name + '.tar') || !fields.includes('name="name"')) return Response.json({ code: 400 })
      importedGms = { name, reference: 'fixture/' + name + ':16', image_id: 'sha256:' + 'b'.repeat(64), repository: 'fixture_import',
        android: '16', architecture: 'arm64', imported: true, validated: false }
      return Response.json({ code: 200, data: importedGms })
    }
    if (!paired && request.method === 'POST' && url.pathname === '/v1/check_gms_image') {
      const body = await request.json()
      gmsCommands.push(body)
      if (checkRejected) return Response.json({ code: 501, msg: 'Old fixture' }, { status: 501 })
      const report = body.name === importedGms?.name ? gmsReport(3, importedGms.image_id) :
        body.reference === officialBase ? gmsReport(0, 'sha256:' + 'c'.repeat(64)) : gmsReport(2, 'sha256:' + 'd'.repeat(64))
      gmsChecks.set(body.name, report)
      return Response.json({ code: 200, data: report })
    }
    if (!paired && request.method === 'GET' && url.pathname === '/android_api/v1/gms_status/FIXTURE-2') {
      const packages = Object.fromEntries(gmsIds.map((id, i) => [id, {
        installed: i !== 2, enabled: !i, system: !i, version: i === 2 ? '' : '24.' + i
      }]))
      const crashes = { readable: true, total: 2, advanced_protection: 2,
        packages: Object.fromEntries(gmsIds.map((id, i) => [id, i === 0 ? 2 : 0])) }
      return Response.json({ code: 200, data: { booted: true, packages, store_launchable: false, crashes } })
    }
    if (!paired && request.method === 'POST' && url.pathname === '/container_api/v1/create' && importedGms) {
      const body = await request.json()
      createAttempts.push({ key: request.headers.get('idempotency-key'), body })
      if (loseCreateReceipt) {
        loseCreateReceipt = false
        return new Response('incomplete', {status: 502})
      }
      gmsCreates.push(body)
      return Response.json({ code: 200, data: { list: [{ db_id: 'CREATED-GMS' }] } })
    }
    if (request.method === 'GET' && url.pathname === '/container_api/v1/rom_status/CREATED-GMS') {
      return gmsCreates.at(-1).require_gms ?
        Response.json({ code: 422, data: { failed_stage: 'gms_verification', gms_failures: ['Play 商店缺少启动入口'] } }) :
        Response.json({ code: 200, data: { ready: true, db_id: 'CREATED-GMS' } })
    }
    if (request.method === 'GET' && url.pathname.startsWith(geoPath)) {
      if (delayGeo) await new Promise(resolve => { finishGeo = resolve })
      if (geoFailure) return Response.json({ code: 429, msg: 'private-fixture-error' }, { status: 429 })
      return Response.json({ code: 200, data: {
        ip: '203.0.113.42', country: '日本', region: '东京', city: '东京', latency_ms: 178, provider: 'ipwho.is'
      } })
    }
    if (request.method === 'POST' && ['/tunnel/enable', '/tunnel/disable'].includes(url.pathname)) {
      if (!paired) return Response.json({ code: 403, msg: 'Pairing required' }, { status: 403 })
      tunnelCommands.push({ path: url.pathname, body: await request.text() })
      tunnel.running = tunnel.enabled = url.pathname === '/tunnel/enable'
      tunnel.connected = false
      return Response.json({ code: 200, data: tunnel })
    }
    if (request.method !== 'GET' && !['/container_api/v1/get_db', '/v1/get_adi_list'].includes(url.pathname)) return Response.json({ code: 403, msg: 'Fixture: mutations disabled', data: {} })
    let data = { list: [] }
    if (/^\/android_api\/v2\/FIXTURE-\d+\/package\/list$/.test(url.pathname)) {
      data = ['com.example.demo', 'com.example.notes', 'com.example.notes', 'org.example.reader'].map(package_name => ({ package_name }))
    }
    if (url.pathname === '/tunnel/status') data = tunnel
    if (url.pathname === '/container_api/v1/get_db') data = { list: paired ? devices : mode === 'empty' ? [] : mode === 'six' ? sixDevices : devices }
    if (url.pathname === '/v1/heartbeat') data = { version: 'fixture', docker_status: true, image_build_version: 1, gms_bundle_version: paired ? undefined : 1, auto_recovery_version: paired ? undefined : 1 }
    if (url.pathname === '/v1/get_img_list') data = [
      { name:'示例基础版', reference:'example/base:16', repository:'fixture_android16', android:'16', architecture:'arm64', validated:true, gpu:'host', gpu_node:'/dev/dri/renderD129' },
      { name:'示例纯净版', reference:officialBase, repository:'fixture_studio16', android:'16', architecture:'arm64', validated:true },
      { name:'示例 15', reference:'example/base:15', repository:'fixture_android15', android:'15', architecture:'arm64', imported:true, validated:false, kiloray_defaults:{locale:'fr-FR', country:'FR', timezone:'Europe/Paris'} }
    ]
    if (url.pathname === '/v1/get_img_list' && builtImage) data.push(builtImage)
    if (url.pathname === '/v1/get_img_list' && !paired) {
      if (pulledImage) data.push(pulledImage)
      if (importedGms) data.push(importedGms)
      if (gmsBuild) data.push(gmsBuild)
      data = data.map(i => gmsChecks.has(i.name) ? { ...i, image_id: gmsChecks.get(i.name).image_id, gms_check: gmsChecks.get(i.name) } : i)
    }
    if (url.pathname === '/v1/get_adi_list') data = url.searchParams.get('aosp_version') === '15' ? {list:[]} : { list: [{ adiID: 'fixture-adi', brand: 'Google', model: 'Pixel 9', aosp_version: 16 }] }
    if (url.pathname === '/v1/systeminfo') data = {
      ncpu: 8, kernel_version: '6.8.0', cpu_percent: 31.5, load1: 1.4, metrics_source: 'lima',
      mem_total: 16384, mem_available: 3072, mem_percent: 81.25, memory_headroom: 2432,
      recommended_capacity: 2, admission: 'ready', launch_queue: 0, booting: 0, boot_limit: 1,
      scheduler_enabled: true, active_instances: 1, throttled_instances: 1,
      memory_reserve: 640, boot_memory: 896, reserved_memory: 0, oom_kill: 0,
      ssd_total: 512000, ssd_percent: 91.7,
      ...(fullMetrics ? { swap_total: 2048, swap_free: 1536, swap_percent: 25 } : {})
    }
    if (url.pathname === '/interface_logs/recent') data = { list: sampleLogs, total: sampleLogs.length }
    if (url.pathname === '/interface_logs/stats') data = { total: sampleLogs.length, errors: 1, by_path: Object.fromEntries(sampleLogs.map(row => [row.path, 1])) }
    if (url.pathname === '/interface_logs/detail') data = sampleLogs.find(row => row.id === url.searchParams.get('id'))
    if (paired && url.pathname === '/v1/get_hardware_cfg') data = { device_id: pairedHost.nodeId }
    return Response.json({ code: 200, msg: 'Design fixture only', data })
  })
  nativeTheme.themeSource = 'light'
  const win = new BrowserWindow({ width: 1440, height: 940, show: false, webPreferences: {
    preload: path.join(__dirname, 'ui-fixture-preload.cjs'), contextIsolation: true, nodeIntegration: false, sandbox: false
  } })
  let completed = false
  function abort(reason) {
    if (completed) return
    completed = true
    console.error('UI verification interrupted:', reason)
    process.exitCode = 1
    setImmediate(() => app.exit(1))
  }
  win.once('closed', () => abort('test window closed'))
  win.webContents.once('render-process-gone', (_, details) => abort(details.reason))
  setTimeout(() => abort('90 second deadline exceeded'), 90000).unref()
  win.webContents.on('console-message', event => { if (event.level === 'error' && !event.message.includes('ERR_FAILED')) errors.push(event.message) })
  const evaluate = source => win.webContents.executeJavaScript(source)
  const wait = async (expression) => {
    for (let i = 0; i < 80; i++) {
      if (await evaluate(`Boolean(${expression})`)) return
      await new Promise(resolve => setTimeout(resolve, 50))
    }
    throw new Error(`Timed out: ${expression}`)
  }
  const click = selector => evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`)
  const key = (keyCode, modifiers = []) => { win.webContents.sendInputEvent({ type: 'keyDown', keyCode, modifiers }); win.webContents.sendInputEvent({ type: 'keyUp', keyCode, modifiers }) }
  const shot = async name => {
    await evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))')
    await evaluate("Promise.all(document.getAnimations().filter(a => a.animationName === 'sheet-arrive').map(a => a.finished.catch(()=>{}))).then(()=>true)")
    const page = await win.webContents.capturePage()
    fs.writeFileSync(path.join(output, name + '.png'), page.toPNG())
    if (['recipe', 'building', 'imported', 'settings-light', 'image-sources', 'images', 'gms', 'gms-build', 'gms-create', 'automation', 'templates','proxy','remote','backup','cloud-light', 'six-devices', 'selection', 'create-light', 'hosts', 'cloud-compact', 'logs', 'log-detail', 'pairing'].includes(name)) {
      fs.writeFileSync(path.join(output, name + '-preview.png'), page.resize({ width: 1000 }).toPNG())
    }
  }
  const checks = []
  const check = (name, result) => { assert.ok(result, name); checks.push(name) }
  fs.mkdirSync(output, { recursive: true })
  try {
    await win.loadFile(path.resolve(__dirname, '../dist/index.html'), { hash: '/cloud' })
    await wait("document.querySelectorAll('.phone-card').length === 3")
    await wait("document.querySelector('.brand-logo')?.naturalWidth > 0")
    if (process.argv.includes('--languages')) {
      await require('./verify-languages.cjs')({BrowserWindow,win,evaluate,wait,check,errors,shot})
      completed = true
      app.exit(0)
      return
    }
    check('KILORAY branding', await evaluate("document.title === 'KILORAY（千曜）' && document.querySelector('.brand-name').textContent === 'KILORAY'"))
    check('System light appearance', await evaluate("document.documentElement.dataset.theme === 'light'"))
    check('One cloud page for both systems and a resource pool', await evaluate("document.querySelectorAll('.nav-item').length === 11 && document.querySelector('.nav-item[href=\"#/resources\"]') && !document.querySelector('.nav-item[href=\"#/ios\"]') && document.querySelectorAll('#cloud-systems button').length === 2 && !document.querySelector('.nav').textContent.includes('AI Agent')"))
    check('No horizontal document overflow', await evaluate("document.documentElement.scrollWidth <= innerWidth"))
    check('All visible icon buttons have names', await evaluate(`Array.from(document.querySelectorAll('button')).filter(b => b.getClientRects().length && !b.textContent.trim()).every(b => b.getAttribute('aria-label') || b.title)`))
    check('Portrait preview matches 480:854 device ratio', await evaluate(`Array.from(document.querySelectorAll('.preview')).every(p => { const r = p.getBoundingClientRect(); return Math.abs(r.width / r.height - 480 / 854) < .01 })`))
    check('Wide workspace keeps device cards at most 220px', await evaluate(`Array.from(document.querySelectorAll('.phone-card')).every(p => p.getBoundingClientRect().width <= 221)`))
    await evaluate(`
      Object.defineProperty(document, 'hidden', { configurable: true, value: false })
      document.dispatchEvent(new Event('visibilitychange'))
      window.channels = []
      window.WebSocket = class {
        constructor(url) { this.url = url; channels.push(this) }
        close() { this.closed = true }
      }
      void 0
    `)
    await wait("document.querySelectorAll('.preview img').length === 2")
    check('No per-device action rows or overflow menus', await evaluate("!document.querySelector('.phone-card select,.phone-card button:not(.preview)')"))
    const initialTop = await evaluate("document.querySelector('.preview').getBoundingClientRect().top")
    await shot('cloud-light')
    check('The combined wall identifies all hosts before expanding filters', await evaluate("document.querySelector('.filter-toggle').textContent.trim() === '全部主机'"))
    await click('[aria-label="切换主机与分组筛选"]')
    await click('.host-filter')
    await wait("document.querySelector('.filter-toggle').textContent.trim() === document.querySelector('.host-filter .ellipsis').textContent.trim()")
    await click('[aria-label="显示全部主机和分组"]')
    await wait("document.querySelector('.filter-toggle').textContent.trim() === '全部主机'")
    check('A single click restores the entire host list', await evaluate("document.querySelector('#device-filters .tree-item').getAttribute('aria-pressed') === 'true'"))
    await click('[aria-label="新建分组"]')
    await wait("document.querySelector('form.modal input') === document.activeElement")
    await evaluate("document.activeElement.value = '隔离测试组'; document.activeElement.dispatchEvent(new Event('input'))")
    await click('form.modal .primary')
    await wait("document.querySelector('#device-filters').textContent.includes('隔离测试组')")
    check('Inline group editor works without window.prompt', true)
    await click('[aria-label="手动添加主机"]')
    await wait("document.querySelector('form.modal input[type=number]')?.value === '18182'")
    key('Escape')
    await wait("!document.querySelector('form.modal')")
    check('Manual host dialog has port and Escape support', true)
    await click('[aria-label="切换主机与分组筛选"]')
    await evaluate("document.querySelectorAll('.phone-card input[type=checkbox]').forEach((input, i) => { if(i < 2) input.click() })")
    await wait("document.querySelector('[aria-label=群控主机]')")
    check('Group sync requires explicit master', await evaluate("document.querySelector('[aria-label=群控同步]').disabled"))
    check('Selection does not shift the grid', await evaluate("document.querySelector('.preview').getBoundingClientRect().top") === initialTop)
    await shot('selection')
    await click('[aria-label=操作类型] button:last-child')
    check('Client application preferences require one guest', await evaluate("!document.querySelector('[aria-label=应用管理]')"))
    await click('.batch-bar [aria-label=更换镜像]')
    await wait("document.querySelector('#target-image')?.options.length === 2")
    check('No preselected image or cross-version batch', await evaluate("document.querySelector('.modal [aria-label=更换镜像]').disabled && document.querySelector('#target-image').value === ''"))
    await evaluate("const replacement=document.querySelector('#target-image');replacement.value='fixture_studio16';replacement.dispatchEvent(new Event('change'))")
    await click('.modal [aria-label=更换镜像]')
    await wait("document.querySelector('[aria-label=确认更换并重启]')")
    check('Review required before rebuild', !requests.some(r => r.path.includes('upgrade_image')))
    key('Escape')
    if (await evaluate("!!document.querySelector('.modal')")) key('Escape')
    await wait("!document.querySelector('.modal')")
    await click('[aria-label="清空选择"]')
    check('Context actions disappear after deselecting', await evaluate("!document.querySelector('.batch-bar')"))
    const openClientApps = async index => {
      await evaluate("document.querySelectorAll('.phone-card input[type=checkbox]')[" + index + "].click()")
      await click('[aria-label=操作类型] button:last-child')
      await click('[aria-label=应用管理]')
      await wait("document.querySelector('.modal [aria-label=应用包名] li')")
    }
    const closeClientApps = async () => {
      await click('.modal [aria-label=关闭对话框]')
      await click('[aria-label=清空选择]')
    }
    const beforeApps = requests.length
    await openClientApps(0)
    check('Client application list deduplicates packages', await evaluate("document.querySelectorAll('.modal li').length === 3"))
    await evaluate("document.activeElement.value = 'DEMO'; document.activeElement.dispatchEvent(new Event('input'))")
    check('Package search is case insensitive', await evaluate("document.querySelectorAll('.modal li').length === 1"))
    await click('[aria-label="从客户端列表隐藏 com.example.demo"]')
    await wait("!document.querySelector('.modal li')")
    await closeClientApps()
    await openClientApps(1)
    check('Another device retains its own app list', await evaluate("document.querySelectorAll('.modal li').length === 3"))
    await closeClientApps()
    await openClientApps(0)
    check('Client visibility survives reopening', await evaluate("document.querySelectorAll('.modal li').length === 2"))
    await click('[aria-label=已隐藏]')
    await wait("document.querySelector('.modal li')?.textContent.includes('com.example.demo')")
    await shot('client-apps')
    await click('[aria-label="恢复到客户端列表 com.example.demo"]')
    await click('[aria-label=显示中]')
    check('Client-only restoration does not mutate Android', await evaluate("document.querySelectorAll('.modal li').length === 3") &&
      requests.slice(beforeApps).filter(r => r.path.startsWith('/android_api/')).every(r =>
        r.method === 'GET' && r.path.endsWith('/package/list')))
    await closeClientApps()
    await click('[aria-label="实时预览"]')
    await wait('channels.length === 2')
    check('Wall opens a dedicated preview only for running devices', await evaluate("channels.map(c => c.url).sort().join(',') === 'ws://fixture.invalid:18200/preview,ws://fixture.invalid:18203/preview'"))
    check('No live badge before decode', await evaluate("document.querySelectorAll('.screen [aria-label=快照]').length === 2"))
    await evaluate(`(async () => {
      const channel = channels.find(c => c.url.endsWith('18200/preview'))
      channel.onmessage({data:'kiloray-preview-v1'})
      const meta = new ArrayBuffer(76)
      new Uint8Array(meta, 64, 4).set(new TextEncoder().encode('h264'))
      new DataView(meta).setUint32(68, 96)
      new DataView(meta).setUint32(72, 160)
      channel.onmessage({data:meta})
      const canvas = document.createElement('canvas')
      canvas.width = 96; canvas.height = 160
      const ctx = canvas.getContext('2d')
      ctx.fillStyle = 'red'; ctx.fillRect(0,0,96,160)
      const encoder = new VideoEncoder({output(chunk) {
        const packet = new ArrayBuffer(12 + chunk.byteLength)
        new DataView(packet).setUint32(8, chunk.byteLength)
        new DataView(packet).setUint32(4, chunk.timestamp)
        new Uint8Array(packet)[0] = chunk.type === "key" ? 64 : 0
        chunk.copyTo(new Uint8Array(packet, 12))
        const body = new Uint8Array(packet,12)
        if(chunk.type === 'key') {
          for(let i=4;i<body.length-5;i++) {
            if(body[i] === 0 && body[i+1] === 0 && body[i+2] === 1 && (body[i+3]&31) === 5) {
              const config = packet.slice(0,12+i)
              new Uint8Array(config)[0] = 128
              new DataView(config).setUint32(8,i)
              channel.onmessage({data:config})
              const key = new ArrayBuffer(12+body.length-i)
              new Uint8Array(key)[0] = 64
              new DataView(key).setUint32(8,body.length-i)
              new Uint8Array(key,12).set(body.subarray(i))
              channel.onmessage({data:key})
              return
            }
          }
        }
        channel.onmessage({data:packet})
      }, error(err) { throw err }})
      encoder.configure({codec:'avc1.42c01f', width:96, height:160, avc:{format:'annexb'}, framerate:30, latencyMode:'realtime'})
      for (let i=0; i<32; i++) {
        const frame = new VideoFrame(canvas, {timestamp:i*33333})
        encoder.encode(frame, {keyFrame:i===0})
        frame.close()
      }
      await encoder.flush()
      encoder.close()
    })()`)
    await wait("document.querySelector('.screen [aria-label=实时]')")
    check('Electron decodes H.264 and paints the expected pixel', await evaluate("document.querySelector('.screen canvas').getContext('2d').getImageData(8,8,1,1).data[0] > 200"))
    await evaluate("channels.find(c => c.url.endsWith('18200/preview')).onclose()")
    await wait("document.querySelectorAll('.preview img').length === 2")
    check('Disconnected preview falls back to snapshots', true)
    await evaluate("channels.find(c => c.url.endsWith('18203/preview')).onmessage({data:new ArrayBuffer(76)})")
    check('Legacy stream refused for preview', await evaluate("channels[1].onmessage === null"))
    await click('[aria-label="暂停预览"]')
    await wait("document.querySelector('[aria-label=恢复预览]')")
    await click('[aria-label="实时预览"]')
    await wait("document.querySelector('[aria-label=快照间隔]')")
    check('Polling can be adjusted in the grid', await evaluate("document.querySelector('[aria-label=快照间隔]').options.length >= 4"))
    await click('[aria-label="列表视图"]')
    await wait("document.querySelectorAll('.table tbody tr').length === 3")
    check('List view exposes three devices', true)
    check('Leaving grid releases all channels', await evaluate("channels.every(c => c.closed)"))
    await click('[aria-label="网格视图"]')
    await evaluate(`const input = document.querySelector('[aria-label="搜索云机"]'); input.value = 'missing-device'; input.dispatchEvent(new Event('input', { bubbles: true }));`)
    await wait("document.querySelector('.empty h2')?.textContent === '没有匹配的云机'")
    check('Search empty state distinguishes filters', true)
    await click('.empty button')
    await wait("document.querySelectorAll('.phone-card').length === 3")
    await evaluate("document.querySelector('.workspace-heading button').focus()")
    await click('.workspace-heading button')
    await wait("document.querySelector('[role=dialog]')")
    check('Dialog owns initial focus', await evaluate("document.querySelector('[role=dialog]').contains(document.activeElement)"))
    check('Background isolated during dialog', await evaluate("document.querySelector('.workspace-body').inert"))
    await wait("document.querySelector('.modal-foot .primary:not(:disabled)')")
    await evaluate("Array.from(document.querySelectorAll('.modal button:not(:disabled)')).at(-1).focus()")
    key('Tab')
    await wait("document.activeElement?.getAttribute('aria-label') === '关闭对话框'")
    check('Dialog wraps keyboard focus', true)
    check('Advanced fields are secondary', await evaluate("document.querySelector('.advanced')?.open === false"))
    await shot('create-light')
    await click('summary')
    await click('[aria-label="CPU 2"]')
    check('Per-device CPU pinning', await evaluate("document.querySelector('[aria-label=\"CPU 2\"]').getAttribute('aria-pressed') === 'true'"))
    await evaluate("document.querySelector('#memory').value = '64';document.querySelector('#memory').dispatchEvent(new Event('input'))")
    check('Invalid memory blocks creation', await evaluate("document.querySelector('.modal-foot .primary').disabled"))
    key('Escape')
    await wait("!document.querySelector('.modal-backdrop')")
    check('Dialog restores trigger focus', await evaluate("document.activeElement === document.querySelector('.workspace-heading button')"))
    check('Dialog restores background interaction', await evaluate("!document.querySelector('.workspace-body').inert"))
    await click('.cmd-btn')
    await wait("document.querySelector('.cmd-input-wrap input') === document.activeElement")
    key('Down')
    await wait("document.querySelectorAll('.cmd-item')[1]?.classList.contains('first')")
    check('Command palette supports arrow navigation', true)
    await evaluate("document.querySelector('.cmd-input-wrap input').value='AI Agent';document.querySelector('.cmd-input-wrap input').dispatchEvent(new Event('input'))")
    check('No unpublished page in search', await evaluate("!document.querySelector('.cmd-item')"))
    key('Escape')
    await wait("!document.querySelector('.modal-backdrop')")
    nativeTheme.themeSource = 'dark'
    await wait("document.documentElement.dataset.theme === 'dark'")
    check('Appearance responds live to system dark mode', true)
    await shot('cloud-dark')
    win.setContentSize(760, 650)
    await new Promise(resolve => setTimeout(resolve, 100))
    await wait("innerWidth === 760")
    if (await evaluate("document.querySelector('[aria-label=\"切换侧栏\"]').getAttribute('aria-expanded') === 'true'")) await click('[aria-label="切换侧栏"]')
    await wait("document.querySelector('.shell').classList.contains('sidebar-hidden')")
    check('Compact content uses full window width', await evaluate("document.querySelector('.content-wrap').getBoundingClientRect().x === 0"))
    check('Compact layout has no document overflow', await evaluate("document.documentElement.scrollWidth <= innerWidth"))
    await click('[aria-label="切换主机与分组筛选"]')
    await click('[aria-label="收起筛选"]')
    check('Compact filters can be dismissed', await evaluate("document.querySelector('.cloud-layout').classList.contains('filters-hidden')"))
    await wait("!document.querySelector('.sidebar-scrim') && !document.querySelector('.filter-scrim')")
    await shot('cloud-compact')
    await evaluate("document.documentElement.style.fontSize = '26px'")
    check('200 percent text keeps document within viewport', await evaluate("document.documentElement.scrollWidth <= innerWidth"))
    await evaluate("document.documentElement.style.fontSize = ''")
    win.setContentSize(1440, 900)
    nativeTheme.themeSource = 'light'
    await evaluate("location.hash = '/ai-agent'")
    await wait("location.hash === '#/cloud' && document.querySelector('.cloud-layout')")
    check('Old AI link redirects to the device wall', true)
    if (await evaluate("document.querySelector('.shell').classList.contains('sidebar-hidden')")) await click('[aria-label="切换侧栏"]')
    for (const route of ['/host', '/image', '/adi', '/proxy', '/backups', '/automation', '/frp', '/general']) {
      await evaluate(`location.hash = ${JSON.stringify(route)}`)
      await wait(`document.querySelector('.nav-item.active')?.getAttribute('href') === ${JSON.stringify('#' + route)}`)
      check(`Navigation renders ${route}`, await evaluate("Boolean(document.querySelector('h1'))"))
      check('No explanatory subtitle ' + route, await evaluate("!document.querySelector('.page-intro p')"))
      if (route === '/general') {
        await shot('settings-light')
        await click('.segmented button:last-child')
        await wait("document.querySelector('.logs')")
        check('Logs separate from settings', await evaluate("!document.querySelector('.settings-form')"))
        await wait("document.querySelectorAll('.logs tbody tr').length === 3")
        check('Request totals and per-interface filter', requests.some(r => r.path === '/interface_logs/stats') && await evaluate("document.querySelector('[aria-label=接口路径]').options.length === 4"))
        await shot('logs')
        await click('[aria-label=异常日志]')
        check('Only error records and sanitized reason', await evaluate("document.querySelectorAll('.logs tbody tr').length === 1 && document.querySelector('.logs tbody').textContent.includes('可用内存不足')"))
        await click('[aria-label="日志详情 abcde0123456"]')
        await wait("document.querySelector('.log-detail dl')?.textContent.includes('abcde0123456')")
        check('Log detail retrieved by id', requests.some(r => r.path === '/interface_logs/detail') && await evaluate("document.querySelector('.log-detail').textContent.includes('可用内存不足')"))
        await shot('log-detail')
        key('Escape')
        await wait("!document.querySelector('.log-detail')")
        await evaluate("const logSearch=document.querySelector('[aria-label=搜索日志]');logSearch.value='unknown';logSearch.dispatchEvent(new Event('input'))")
        check('Search filters errors', await evaluate("document.querySelector('.logs').textContent.includes('无匹配记录')"))
        await evaluate("const sourceSelect=document.querySelector('[aria-label=日志主机]');sourceSelect.value='local';sourceSelect.dispatchEvent(new Event('change'))")
        await wait("document.querySelector('.local-lines')?.textContent.includes('gateway started')")
        await click('[aria-label=异常日志]')
        check('Local service logs use their own source and error filter', await evaluate("document.querySelectorAll('.local-lines div').length === 1 && document.querySelector('.local-lines').textContent.includes('control error')"))
      }
      if (route === '/host') {
        check('Unknown swap is not zero', await evaluate("document.querySelector('[aria-label=\"交换空间\"]').textContent.includes('未上报')"))
        await wait("document.querySelector('[aria-label=启动本机服务]:enabled')")
        check('Host resource warning levels and device count', await evaluate("document.querySelector('[data-metric=mem_percent]').classList.contains('warning') && document.querySelector('[data-metric=ssd_percent]').classList.contains('critical') && document.querySelector('.capacity').textContent.includes('2 / 3 台')"))
        await click('[aria-label=启动本机服务]')
        await wait("document.querySelector('[aria-label=启动本机服务]:disabled')")
        await click('[aria-label=启动本机服务]')
        await completeServiceStart(1, false)
        check('Local start is single-flight', serviceCalls.filter(x => x === 'start').length === 1)
        await wait("document.querySelector('.service-error')?.textContent.includes('示例启动失败') && document.querySelector('[aria-label=启动本机服务]:enabled')")
        fullMetrics = true
        await click('[aria-label=启动本机服务]')
        await wait("document.querySelector('[aria-label=启动本机服务]:disabled')")
        await completeServiceStart(2, true)
        await wait("!document.querySelector('[aria-label=启动本机服务]') && document.querySelector('[aria-label=交换空间]').textContent.includes('25%')")
        check('Service recovery refreshes telemetry and leaves restart explicit', await evaluate("document.querySelector('[aria-label=重启本机服务]:enabled') && !document.querySelector('.service-error')"))
        await click('.capacity summary')
        check('Capacity details use host-provided admission data', await evaluate("document.querySelector('.capacity').textContent.includes('640 MiB') && document.querySelector('.capacity').textContent.includes('896 MiB')"))
        await shot('hosts')
        await click('[aria-label="在此主机新建云机"]')
        await wait("document.querySelector('.modal-foot .primary:not(:disabled)')")
        await evaluate(`{ const n = document.querySelector('.modal input[max="12"]'); n.value = '4'; n.dispatchEvent(new Event('input')) }`)
        await wait("document.querySelector('.boot-room button')")
        await click('.boot-room button')
        check('Memory estimate can adjust batch size without submitting', await evaluate(`!document.querySelector('.boot-room') && document.querySelector('.modal input[max="12"]').value === '2'`))
        key('Escape')
        await wait("!document.querySelector('.modal')")
      }
      if (route === '/image') {
        await wait("document.querySelectorAll('.image-row').length === 3")
        await shot('images')
        await click('[aria-label=定制镜像]')
        await wait("document.querySelector('.recipe-dialog')")
        check('Android release and architecture locked for catalog base', await evaluate("document.querySelector('#recipe-android').disabled && document.querySelector('#recipe-arch').disabled"))
        await shot('recipe')
        await click('#recipe-tab-1')
        await click('[aria-label="添加 APK"]')
        await wait("document.querySelector('.recipe-dialog').textContent.includes('Example.apk')")
        await click('#recipe-tab-2')
        await click('[aria-label=选择壁纸]')
        await evaluate("const home=document.querySelector('#recipe-launcher');home.value='com.example.home';home.dispatchEvent(new Event('input'))")
        await click('#recipe-tab-3')
        await click('[aria-label=添加系统文件]')
        await wait("document.querySelector('#recipe-target-0')")
        await evaluate("const fileTarget = document.querySelector('#recipe-target-0');fileTarget.value='/vendor/../test.rc';fileTarget.dispatchEvent(new Event('input'))")
        check('Invalid system overlay blocked', await evaluate("document.querySelector('[aria-label=导出构建包]').disabled"))
        await evaluate("fileTarget.value='/vendor/etc/init/sample.rc';fileTarget.dispatchEvent(new Event('input'))")
        await click('[aria-label=导出构建包]')
        await wait("!document.querySelector('.modal')")
        check('Build kit retains selected inputs and actual Docker base', exportedRecipe?.base === 'example/base:16' && exportedRecipe?.apps[0] === 'apk-test' && exportedRecipe?.wallpaper === 'wallpaper-test' && exportedRecipe.launcher === 'com.example.home' && exportedRecipe.overlays[0].target === '/vendor/etc/init/sample.rc')
        await click('[aria-label=定制镜像]')
        await click('[aria-label=打开构建包]')
        await wait("document.querySelector('#recipe-tag')?.value === 'kiloray/demo:v2'")
        await click('#recipe-tab-1')
        await click('[aria-label="移除 RemoveMe.apk"]')
        check('Reopened recipe can remove its last APK and export a new version', await evaluate("!document.querySelector('.recipe-dialog').textContent.includes('RemoveMe.apk') && !document.querySelector('[aria-label=导出构建包]').disabled"))
        key('Escape')
        await wait("!document.querySelector('.modal')")
        const beforeRefresh = requests.filter(r => r.path === '/v1/get_img_list').length
        await click('[aria-label=刷新镜像列表]')
        await wait("document.querySelector('[aria-label=镜像列表]').getAttribute('aria-busy') === 'false'")
        check('Manual image refresh reloads catalog and shows configured node',
          requests.filter(r => r.path === '/v1/get_img_list').length > beforeRefresh &&
          await evaluate("document.querySelector('.image-row').innerText.includes('renderD129')"))
        await click('.image-row:last-child [aria-label="用此镜像新建云机"]')
        await wait("document.querySelector('.modal-foot .primary:not(:disabled)')")
        check('Create from selected Android 15 profile', await evaluate("document.querySelector('[aria-label=\"Android 镜像\"]').value === 'fixture_android15' && document.querySelector('[aria-label=\"机型模式\"]').value === 'real' && document.querySelector('[aria-label=机型]').options.length === 1"))
        check('Imported region presets populate create sheet', await evaluate("document.querySelector('[aria-label=时区]').value === 'Europe/Paris'"))
        await click('[aria-label=重新读取镜像和机型]')
        await wait("document.querySelector('.modal-foot .primary:enabled')")
        check('Refreshing the create sheet retains the selected image', await evaluate("document.querySelector('#create-image').value === 'fixture_android15'"))
        key('Escape')
        await wait("!document.querySelector('.modal')")
        await click('[aria-label=导入镜像]')
        await wait("document.querySelector('#image-android')")
        check('Image import needs an archive', await evaluate("document.querySelector('.modal-foot .primary').disabled"))
        key('Escape')
        await wait("!document.querySelector('.modal')")
        await click('[aria-label=定制镜像]')
        await wait("document.querySelector('[aria-label=打包并导入]:enabled')")
        check('One click supports a clean build on the selected host', await evaluate("document.querySelector('[aria-label=打包主机]').textContent.includes('fixture.invalid:18182') && document.querySelector('[aria-label=导出构建包]').disabled"))
        await evaluate("const baseSelect=document.querySelector('#recipe-base');baseSelect.value='custom';baseSelect.dispatchEvent(new Event('change'))")
        await evaluate("const baseInput=document.querySelector('#recipe-ref');baseInput.value='example/base:16';baseInput.dispatchEvent(new Event('input'))")
        check('Manual Docker references cannot be built on the host', await evaluate("document.querySelector('[aria-label=打包并导入]').disabled"))
        await evaluate("baseSelect.selectedIndex=0;baseSelect.dispatchEvent(new Event('change'))")
        await click('[aria-label=打包并导入]')
        await wait("document.querySelector('.progress[data-stage=building]')")
        await click('[aria-label=打包并导入]')
        key('Escape')
        win.webContents.send('app:command', 'navigate:/host')
        await shot('building')
        check('A running build stays visible and blocks duplicate submission', builds.length === 1 && await evaluate("location.hash === '#/image' && document.querySelector('.recipe-dialog[aria-busy=true] [aria-label=关闭]').disabled && document.querySelector('[aria-label=打包并导入]').disabled"))
        finishBuild(false)
        await wait("document.querySelector('.recipe-dialog [role=alert]')")
        check('Incomplete build receipt preserves the editable recipe', await evaluate("document.querySelector('#recipe-tag').value === 'kiloray/studio:v1' && !document.querySelector('[aria-label=打包并导入]').disabled"))
        await click('[aria-label=打包并导入]')
        await wait("document.querySelector('.progress[data-stage=building]')")
        finishBuild(true)
        await wait("document.querySelector('.image-row:first-child.just-imported')")
        check('Build uses the selected host and actual base, then refreshes without creating a cloud', builds.length === 2 &&
          builds[1].host.ip === 'fixture.invalid' && builds[1].host.port === 18182 && builds[1].recipe.base === 'example/base:16' &&
          !requests.some(r => r.path === '/container_api/v1/create') &&
          await evaluate("!document.querySelector('.modal') && document.querySelector('.just-imported .mono').textContent === 'kiloray/studio:v1'"))
        await shot('imported')
        await click('.just-imported [aria-label=用此镜像新建云机]')
        await wait("document.querySelector('[aria-label=\"Android 镜像\"]')?.value === 'fixture_build16'")
        key('Escape')
        await wait("!document.querySelector('.modal')")
        const choose = (selector, value) => evaluate(`{
          const c = document.querySelector(${JSON.stringify(selector)})
          c.value = ${JSON.stringify(value)}
          c.dispatchEvent(new Event('change'))
        }`)
        const gmsFilter = '[aria-label="筛选 GMS"]'
        const inspectGms = '[aria-label="核验镜像 GMS"]'
        const row = name => evaluate(`{
          const card = Array.from(document.querySelectorAll('.image-row')).find(item => item.querySelector('h2').textContent === ${JSON.stringify(name)})
          card.querySelector('.gms').open = true
          card.querySelector('[aria-label="核验镜像 GMS"]').click()
        }`)
        check('Catalog checks are opt-in for every profile', gmsCommands.length === 0 && await evaluate("document.querySelectorAll('.gms').length === 4"))
        await row('示例纯净版')
        await wait("document.querySelector('.gms[open] summary')?.textContent === '未预装 GMS'")
        check('Clean image verification uses only the selected profile and Docker reference',
          gmsCommands.length === 1 && JSON.stringify(gmsCommands[0]) === JSON.stringify({name:'示例纯净版', reference:officialBase}))
        await row('示例基础版')
        await wait("document.querySelector('.resource-list').textContent.includes('GMS 2/3')")
        await choose(gmsFilter, 'partial')
        await wait("document.querySelectorAll('.image-row').length === 1")
        await choose('[aria-label="GMS 运行检查云机"]', devices[1].db_id)
        await click('[aria-label="检查云机 GMS"]')
        await wait("document.querySelector('.gms').textContent.includes('Play 商店不可启动')")
        check('Runtime includes observed crash count and diagnostic category',
          await evaluate("document.querySelector('.gms .result').innerText.includes('崩溃记录 2 · AdvancedProtection 2')"))
        check('One runtime read separates installed system apps, user apps and absent packages', requests.filter(r => r.path.includes('/gms_status/')).length === 1 &&
          await evaluate("['已启用 · 系统应用 · 24.0', '已停用 · 用户应用 · 24.1', '未安装'].every(s => document.querySelector('.gms').innerText.includes(s))"))
        await shot('gms')
        await choose('[aria-label="GMS 运行检查云机"]', devices[0].db_id)
        await wait("!document.querySelector('.gms .result')")
        await choose(gmsFilter, 'complete')
        await wait("document.querySelector('.image-state')?.innerText.includes('没有匹配')")
        await click('[aria-label=导入镜像]')
        await wait("document.querySelector('#image-android')")
        check('Import verification is optional', await evaluate("!document.querySelector('[aria-label=\"核验预装 GMS\"]').checked"))
        await click('[aria-label="核验预装 GMS"]')
        await evaluate(`{
          const picker = document.querySelector('form input[type=file]')
          const transfer = new DataTransfer()
          transfer.items.add(new File(['Offline fixture'], 'fixture-import.tar'))
          picker.files = transfer.files
          picker.dispatchEvent(new Event('change'))
          window.savedConfirm = window.confirm
          void (window.confirm = () => true)
        }`)
        checkRejected = true
        await click('form.modal .primary')
        await wait("document.querySelector('.import-notice')?.innerText.includes('核验未完成')")
        await evaluate("void (window.confirm=window.savedConfirm)")
        check('A failed GMS check preserves import and allows verification-only retry', importCount === 1 &&
          await evaluate("!document.querySelector('form.modal') && document.querySelector('.just-imported .gms[open] [role=alert]').innerText.includes('不支持')"))
        checkRejected = false
        await click('.just-imported ' + inspectGms)
        await wait("document.querySelector('.just-imported summary')?.textContent === '预装 GMS'")
        check('Retry never uploads twice', importCount === 1 && gmsCommands.filter(c => c.name === importedGms.name).length === 2)
        await choose(gmsFilter, 'complete')
        await wait("document.querySelectorAll('.image-row').length === 1")
        await click('.just-imported [aria-label=用此镜像新建云机]')
        await wait("document.querySelector('[aria-label=\"要求 GMS\"]')")
        await click('[aria-label="禁用 GMS 服务"]')
        check('Disable GMS prevents requiring GMS', await evaluate("document.querySelector('[aria-label=\"要求 GMS\"]').disabled"))
        await click('[aria-label="禁用 GMS 服务"]')
        await click('[aria-label="要求 GMS"]')
        check('Require GMS prevents disabling GMS', await evaluate("document.querySelector('[aria-label=\"禁用 GMS 服务\"]').disabled"))
        await choose('[aria-label="Android 镜像"]', 'fixture_studio16')
        await wait("!document.querySelector('[aria-label=\"要求 GMS\"]')")
        await choose('[aria-label="Android 镜像"]', 'fixture_import')
        await wait("document.querySelector('.modal-foot .primary:enabled')")
        check('Changing the image resets the opt-in', await evaluate("!document.querySelector('[aria-label=\"要求 GMS\"]').checked"))
        await click('[aria-label="要求 GMS"]')
        await choose('[aria-label="机型"]', 'fixture-adi')
        await click('[aria-label="异常退出后自动启动"]')
        await click('[aria-label=重新读取镜像和机型]')
        await wait("document.querySelector('.modal-foot .primary:enabled')")
        check('Refresh keeps explicit template and GMS requirement on the same image',
          await evaluate("document.querySelector('[aria-label=机型]').value === 'fixture-adi' && document.querySelector('[aria-label=\"要求 GMS\"]').checked"))
        await shot('gms-create')
        loseCreateReceipt = true
        await click('.modal-foot .primary')
        await wait("document.querySelector('.modal-foot .primary:enabled')?.innerText.includes('重试原请求')")
        check('Incomplete create receipt locks the original settings without automatically resubmitting',
          createAttempts.length === 1 && await evaluate("document.querySelector('.modal-body').inert"))
        await click('.modal-foot .primary')
        await wait("!document.querySelector('.modal') && document.body.innerText.includes('Play 商店缺少启动入口')")
        check('Retry uses the exact original request and idempotency key', createAttempts.length === 2 &&
          !!createAttempts[0].key && JSON.stringify(createAttempts[0]) === JSON.stringify(createAttempts[1]))
        check('Required GMS is sent only for the chosen image and failed initialization does not recreate it',
          gmsCreates.length === 1 && gmsCreates[0].require_gms === true && !gmsCreates[0].bool_gms_disabled && gmsCreates[0].image_repository === 'fixture_import')
        check('Recovery setting survives catalog refresh and receipt retry', gmsCreates[0].auto_recover === true)
        await click('.just-imported [aria-label=用此镜像新建云机]')
        await wait("document.querySelector('.modal-foot .primary:enabled')")
        await click('.modal-foot .primary')
        await wait("!document.querySelector('.modal')")
        check('Default creation omits require_gms', gmsCreates.length === 2 && !Object.hasOwn(gmsCreates[1],'require_gms'))
        check('Recovery is opt-in for each new batch', !Object.hasOwn(gmsCreates[1], 'auto_recover'))
        check('A separate creation gets a distinct key', createAttempts[2].key !== createAttempts[0].key)
        await click('[aria-label=定制镜像]')
        await wait("document.querySelector('#recipe-base')")
        await choose('#recipe-base', 'profile:示例纯净版')
        const bundleToggle = '[aria-label="加入 Google 服务"]'
        await wait("document.querySelector('[aria-label=\"加入 Google 服务\"]')")
        check('Official base defaults to a clean image', await evaluate("!document.querySelector('[aria-label=\"加入 Google 服务\"]').checked"))
        await click(bundleToggle)
        await choose('#recipe-base', 'profile:fixture-import')
        check('Imported profiles can verify but cannot include the host bundle',
          await evaluate("!document.querySelector('[aria-label=\"加入 Google 服务\"]') && document.querySelector('[aria-label=\"核验预装 GMS\"]')"))
        await choose('#recipe-base', 'profile:示例纯净版')
        check('Returning to a compatible base requires a fresh opt-in', await evaluate("!document.querySelector('[aria-label=\"加入 Google 服务\"]').checked"))
        await click(bundleToggle)
        check('Bundling discloses the download and blocks export', await evaluate("document.querySelector('.recipe-dialog').innerText.includes('MindTheGapps') && !document.querySelector('[aria-label=导出构建包],[aria-label=\"核验预装 GMS\"]')"))
        await wait("!document.querySelector('.toast.err')")
        await shot('gms-build')
        await click('[aria-label=打包并导入]')
        await wait("document.querySelector('.progress[data-stage=building]')")
        finishBuild(true)
        await wait("document.querySelector('.just-imported h2')?.textContent === 'kiloray-studio-gms-v1'")
        check('One-click host bundle includes mandatory system APK verification',
          builds.at(-1).recipe.include_gms === true && builds.at(-1).recipe.require_gms === true && builds.at(-1).recipe.base === officialBase && !builds[1].recipe.include_gms)
        await click('[aria-label=导入镜像]')
        await wait("document.querySelector('form.modal .segmented button')")
        await click('form.modal .segmented button')
        await wait("document.querySelector('#image-source')?.options.length === 3")
        check('Image selector displays the compressed download size', await evaluate(
          "document.querySelector('.source-size')?.textContent.trim() === '700 MiB'"))
        await shot('image-sources')
        check('Online versions reflect the selected host', await evaluate(
          "document.querySelector('#image-source').options[1].text.includes('Android 14') && !document.querySelector('#image-android')"))
        await choose('#image-source', '-1')
        await wait("document.querySelector('#image-reference')")
        await evaluate(`{
          const ref = document.querySelector('#image-reference')
          ref.value = 'fixture/android'
          ref.dispatchEvent(new Event('input'))
        }`)
        check('Custom pulls require an explicit tag or digest', await evaluate("document.querySelector('form.modal .primary').disabled"))
        await choose('#image-source', '1')
        await wait("document.querySelector('form.modal .primary:enabled')")
        await click('form.modal .primary')
        await wait("document.querySelector('.just-imported h2')?.textContent === 'fixture-14'")
        check('Pulling an Android 14 preset ignores the stale custom reference',
          pulls.length === 1 && pulls[0].android === '14' && pulls[0].reference === 'redroid/redroid:14.0.0-latest' &&
          !pulls[0].arm_translation && pulls[0].name === '')
        await click('.just-imported [aria-label=用此镜像新建云机]')
        await wait("document.querySelector('#create-image')?.value === 'fixture_pull14' && document.querySelector('.modal-foot .primary:enabled')")
        check('Android 14 creation excludes Android 16 device templates',
          await evaluate("document.querySelector('[aria-label=机型模式]').value === 'real' && document.querySelector('[aria-label=机型]').options.length === 1"))
        key('Escape')
        await wait("!document.querySelector('.modal')")
      }
      if (route === '/adi') await shot('templates')
      if (route === '/proxy') {
        const geoRequests = () => requests.filter(r => r.path.startsWith(geoPath))
        const chooseGuest = index => evaluate(`{const s=document.querySelector('[aria-label=检测云机]');s.selectedIndex=${index};s.dispatchEvent(new Event('change'))}`)
        await wait("document.querySelector('[aria-label=检测云机]')?.options.length === 2")
        await chooseGuest(1)
        check('Manual guest check is distinct from desktop TCP and names its external service',
          await evaluate("document.body.innerText.includes('本机 TCP 测速') && document.querySelector('.guest-network').innerText.includes('ipwho.is')") &&
          geoRequests().length === 0)
        delayGeo = true
        await click('[aria-label=检测云机出口]')
        await wait("document.querySelector('[aria-label=检测云机出口]').disabled")
        await click('[aria-label=检测云机出口]')
        await chooseGuest(0)
        await wait("!document.querySelector('[aria-label=检测云机出口]').disabled")
        check('A single manual GET targets the selected running guest',
          typeof finishGeo === 'function' && geoRequests().length === 1 && geoRequests()[0].method === 'GET' && geoRequests()[0].path === geoPath + devices[1].db_id)
        delayGeo = false
        finishGeo()
        await shot('guest-selection')
        check('A late response cannot fill a different guest’s result', await evaluate("!document.querySelector('.guest-network dl')"))
        await click('[aria-label=检测云机出口]')
        await wait("document.querySelector('.guest-network dl')?.textContent.includes('203.0.113.42')")
        check('Guest diagnostics display IP location and HTTPS duration without saving the address',
          await evaluate("document.querySelector('.guest-network dl').innerText.includes('日本 · 东京') && document.querySelector('.guest-network dl').innerText.includes('178 ms') && !JSON.stringify(localStorage).includes('203.0.113.42')") &&
          !JSON.stringify(persisted || {}).includes('203.0.113.42'))
        await shot('proxy')
        geoFailure = true
        await click('[aria-label=检测云机出口]')
        await wait("document.querySelector('.guest-network').innerText.includes('频繁')")
        check('Failed checks remove stale results and omit raw response errors', await evaluate("!document.querySelector('.guest-network dl') && !document.body.innerText.includes('private-fixture-error')"))
      }
      if (route === '/frp') {
        const refresh = () => click('[aria-label=刷新隧道]')
        await wait("document.querySelector('.remote [role=alert]')?.innerText.includes('不支持')")
        check('A legacy tunnel draft is unavailable and never an editable endpoint',
          await evaluate("!document.querySelector('.remote input') && document.querySelector('.remote .primary').disabled && !document.body.innerText.includes('tunnel.example')"))
        tunnel.configuration_only = false
        await refresh()
        await wait("document.querySelector('.remote [role=status]')?.innerText.includes('尚未配置')")
        check('Only an administrator-configured TLS endpoint can be started', await evaluate("document.querySelector('.remote .primary').disabled"))
        tunnel.configured = true
        await refresh()
        await wait("document.querySelector('.remote').innerText.includes('仅配对连接可管理')")
        check('Direct hosts only display status', !tunnelCommands.length && await evaluate("!document.querySelector('.remote .resource-tools button')"))
      }
      if (route === '/backups') {
        await shot('backup')
        check('Only stopped guests can export', await evaluate("document.querySelectorAll('[aria-label=导出备份]:enabled').length === 1"))
      }
      if (route === '/automation') {
        await click('.modebar button[data-mode="script"]')
        await wait("document.querySelector('.studio .code')")
        check('Script workspace opens with a device placeholder', await evaluate("!!document.querySelector('.studio .offline')"))
        await wait("document.querySelector('.cm-content .cm-line span')")
        check('JavaScript has distinct token colors', await evaluate("new Set([...document.querySelectorAll('.cm-content .cm-line span')].map(e=>getComputedStyle(e).color)).size >= 3"))
        await evaluate("document.querySelector('.cm-content').focus()")
        await win.webContents.insertText('\n')
        await evaluate("const sel = document.getSelection();sel.collapse(document.querySelector('.cm-line'),0)")
        await win.webContents.insertText('await wai')
        await wait("document.querySelector('.cm-tooltip-autocomplete')?.textContent.includes('waitFor')")
        check('Cloud SDK completions have Chinese descriptions', await evaluate("document.querySelector('.cm-tooltip-autocomplete').textContent.includes('等待控件')"))
        await shot('studio-completion')
        await evaluate("document.querySelector('.cm-content').dispatchEvent(new KeyboardEvent('keydown',{key:'Tab',code:'Tab',keyCode:9,bubbles:true,cancelable:true}))")
        await wait("document.querySelector('.cm-content').textContent.includes('waitFor(')")
        check('Function hint includes the supported time unit', await evaluate("document.querySelector('.code .status').textContent.includes('毫秒')"))
        await click('.modebar button:last-child')
        await wait("document.querySelectorAll('.step-card').length === 3")
        check('Visual steps open without exposing JSON', await evaluate("!document.querySelector('.script,[aria-label=\"步骤 ID\"]')"))
        await click('[aria-label=添加等待]')
        await wait("document.querySelectorAll('.step-card').length === 4")
        await evaluate("const delay = document.querySelectorAll('[aria-label=等待秒数]').item(1);delay.value='1.5';delay.dispatchEvent(new Event('input'))")
        await click('[aria-label="编辑 JSON"]')
        check('Seconds map to exact milliseconds', await evaluate("const doc=JSON.parse(document.querySelector('.script').value);doc.steps[doc.flow.at(-1)].actions[0].params.duration === 1500"))
        await click('[aria-label=可视化编辑]')
        await click('[aria-label=添加点击]')
        await shot('automation')
        await click('[aria-label=从画面取点]')
        await wait("document.querySelector('.snapshot img')?.naturalWidth === 480")
        await evaluate("const snap = document.querySelector('.snapshot img');const b=snap.getBoundingClientRect();snap.dispatchEvent(new MouseEvent('click',{clientX:b.x+b.width/2,clientY:b.y+b.height/2}))")
        check('Pick coordinates on the screenshot without device input', await evaluate("Math.abs(document.querySelector('[aria-label=取点横坐标]').value - 240)<3"))
        await click('.point-sheet .primary')
        await wait("!document.querySelector('.point-sheet')")
        await evaluate("const template = document.querySelector('[aria-label=脚本模板]');template.value='settings_shot';template.dispatchEvent(new Event('change'))")
        await wait("document.querySelectorAll('.step-card').length === 4")
        await click('.modebar button[data-mode="script"]')
        check('JavaScript draft survives visual mode',await evaluate("document.querySelector('.cm-content').textContent.includes('waitFor(')"))
        check('Template applies without executing a workflow', !requests.some(({path}) => path.includes('/workflow/execute')))
      }
    }
    mode = 'six'
    if (await evaluate("document.querySelector('.shell').classList.contains('sidebar-hidden')")) await click('[aria-label="切换侧栏"]')
    await evaluate("location.hash = '/cloud'")
    win.setContentSize(1420, 900)
    win.webContents.send('app:command', 'refresh')
    await wait("document.querySelectorAll('.phone-card').length === 6 && new Set([...document.querySelectorAll('.phone-card')].map(el => el.offsetTop)).size === 1")
    check('Six devices fit with visible sidebar', await evaluate("!document.querySelector('.shell').classList.contains('sidebar-hidden') && document.querySelector('.grid-scroll').scrollWidth <= document.querySelector('.grid-scroll').clientWidth"))
    check('Running devices shown first', await evaluate("[...document.querySelectorAll('.preview')].slice(0, 2).every(el => !el.classList.contains('asleep'))"))
    check('Long names retain their suffix', await evaluate("document.querySelectorAll('.name-tail')[2].textContent === '-00000'"))
    await shot('six-devices')
    await evaluate("const zoom = document.querySelector('.zoom-box input'); zoom.value = '260'; zoom.dispatchEvent(new Event('input'))")
    await wait("document.querySelector('.phone-card').offsetWidth === 260")
    await evaluate("const slider=document.querySelector('.zoom-box input');slider.value=slider.min;slider.dispatchEvent(new Event('input'))")
    await wait("document.querySelector('.phone-card').offsetWidth === 80")
    check('80 px device cards keep phone proportions', await evaluate("[...document.querySelectorAll('.preview')].every(e=>Math.abs(e.offsetWidth/e.offsetHeight - 480/854)<.01)"))
    await shot('wall-minimum')
    await click('[aria-label="自动适配"]')
    await wait("document.querySelector('.phone-card').offsetWidth < 220")
    check('Zoom can return to automatic sizing', await evaluate("localStorage.getItem('wall.cardWidth') === null"))
    mode = 'empty'
    await evaluate("location.hash = '/cloud'")
    win.webContents.send('app:command', 'refresh')
    await wait("document.querySelector('.empty h2')?.textContent === '暂无云机'")
    check('Empty online host invites first device', true)
    mode = 'offline'
    win.webContents.send('app:command', 'refresh')
    await wait("document.querySelector('.empty h2')?.textContent === '主机离线'")
    check('Offline host is distinct from empty host', true)
    await shot('cloud-offline')
    mode = 'empty'
    await evaluate("location.hash = '/host'")
    await wait("document.querySelector('.page-head .primary')")
    await click('.page-head .primary')
    await wait("document.querySelector('form.modal .segmented')")
    check('Linux installer is absent from direct host entry', await evaluate("!document.querySelector('.installer')"))
    await click('form.modal .segmented button:last-child')
    await wait("document.querySelector('#pairing-code') === document.activeElement")
    check('Pairing input is masked, unremembered and separate from direct host address',
      await evaluate("document.activeElement.type === 'password' && document.activeElement.autocomplete === 'off' && !document.querySelector('#entry-name')"))
    await shot('pairing')
    const setPairCode = code => evaluate(`(() => { const input=document.querySelector('#pairing-code'); input.value=${JSON.stringify(code)}; input.dispatchEvent(new Event('input')) })()`)
    await setPairCode('kiloray1.invalid')
    await click('form.modal .installer')
    await wait("document.querySelector('form.modal .installer:disabled')")
    await click('form.modal .installer')
    for (let i = 0; i < 50 && !finishInstaller; i++) await new Promise(resolve => setTimeout(resolve, 25))
    check('GitHub download is single-flight and cannot submit a pairing', installerOpens === 1 &&
      await evaluate("document.querySelector('form.modal .primary').disabled && document.querySelector('form.modal .primary').textContent.trim() === '配对'"))
    finishInstaller(false)
    finishInstaller = null
    await wait("document.querySelector('form.modal .installer:enabled') && document.activeElement.id === 'pairing-code'")
    check('Browser launch failure preserves the pairing field', await evaluate("document.activeElement.value === 'kiloray1.invalid' && document.querySelector('form.modal [role=alert]')?.textContent.includes('GitHub')"))
    await click('form.modal .installer')
    for (let i = 0; i < 50 && !finishInstaller; i++) await new Promise(resolve => setTimeout(resolve, 25))
    finishInstaller(true)
    await wait("document.querySelector('form.modal .installer:enabled') && document.activeElement.id === 'pairing-code'")
    check('Opening GitHub leaves the pairing dialog ready', installerOpens === 2 &&
      await evaluate("document.querySelector('form.modal .installer').textContent.includes('GitHub') && !document.querySelector('form.modal [role=alert]') && !document.querySelector('form.modal .primary').disabled"))
    await click('form.modal .primary')
    await wait("document.querySelector('form.modal [role=alert]') && !document.querySelector('#pairing-code').value")
    check('Failed pairing clears the field and leaves the original host intact',
      await evaluate("document.querySelectorAll('.host-card').length === 1 && !document.body.innerText.includes('kiloray1.')"))
    await click('form.modal .segmented button:first-child')
    await wait("document.querySelector('#entry-name') === document.activeElement")
    await evaluate(`(() => {
      const data = new DataTransfer()
      data.setData('text/plain','kiloray1.offline-fixture')
      document.activeElement.dispatchEvent(new ClipboardEvent('paste', { clipboardData:data, cancelable:true }))
    })()`)
    await wait("document.querySelector('#pairing-code')?.value === 'kiloray1.offline-fixture'")
    check('Pasting a code in the manual address field switches to pairing before any host request',
      await evaluate("document.activeElement.type === 'password' && !document.querySelector('#entry-name')"))
    await click('form.modal .primary')
    await wait("!document.querySelector('form.modal') && document.querySelectorAll('.host-card').length === 2")
    check('Paired host presents only its public address', await evaluate("document.body.innerText.includes('server.example:17443') && !document.body.innerText.includes('.kiloray.invalid')"))
    check('Store contains neither the code nor the bridge URL', persisted.hosts.some(h => h.ip === alias) &&
      !/kiloray1\.|fixture-only/.test(JSON.stringify(persisted)))
    await evaluate("location.hash = '/cloud'")
    await wait("document.querySelectorAll('.preview img').length === 2")
    check('Paired wall requests screenshots from the bridge', await evaluate("Array.from(document.querySelectorAll('.preview img')).every(i => i.src.startsWith('http://127.0.0.1:58208/fixture-only/container_api/v1/screenshots/'))"))
    await evaluate("location.hash = '/backups'")
    await wait("document.querySelector('[aria-label=备份主机]')")
    await evaluate("const remoteBackupHost = document.querySelector('[aria-label=备份主机]'); remoteBackupHost.selectedIndex = 1; remoteBackupHost.dispatchEvent(new Event('change'))")
    await wait("document.querySelector('[aria-label=导出备份]:enabled')")
    await click('[aria-label=导出备份]:enabled')
    for (let i = 0; i < 40 && !pairedBackup; i++) await new Promise(resolve => setTimeout(resolve, 25))
    check('Paired backups stay inside the app', pairedBackup?.ip === alias && pairedBackup?.id === devices[2].db_id)
    await evaluate("location.hash = '/image'")
    await wait("document.querySelector('[aria-label=目标主机]')?.options.length === 2")
    await evaluate("const pairedImages = document.querySelector('[aria-label=目标主机]'); pairedImages.selectedIndex = 1; pairedImages.dispatchEvent(new Event('change'))")
    await wait("document.querySelectorAll('.image-row').length === 4 && document.querySelector('[aria-label=镜像列表]').getAttribute('aria-busy') === 'false'")
    check('A different host never inherits another catalog’s GMS checks',
      await evaluate("Array.from(document.querySelectorAll('.gms summary')).every(el => el.textContent === 'GMS 未核验')"))
    await click('[aria-label=定制镜像]')
    await wait("document.querySelector('#recipe-base')")
    await evaluate("const oldHostBase = document.querySelector('#recipe-base'); oldHostBase.value = 'profile:示例纯净版'; oldHostBase.dispatchEvent(new Event('change'))")
    check('A host without bundle capability cannot offer downloads even with the official base',
      await evaluate("!document.querySelector('[aria-label=\"加入 Google 服务\"]') && document.querySelector('#recipe-base').value === 'profile:示例纯净版'"))
    key('Escape')
    await wait("!document.querySelector('.modal')")
    tunnel.endpoint = 'https://credential-example@tunnel.example:17443'
    await evaluate("location.hash = '/frp'")
    await wait("document.querySelector('[aria-label=连接主机]')?.options.length === 2")
    await evaluate("const tunnelHost = document.querySelector('[aria-label=连接主机]'); tunnelHost.selectedIndex = 1; tunnelHost.dispatchEvent(new Event('change'))")
    await wait("document.querySelector('.remote .primary:disabled') && document.querySelector('.remote dl')?.innerText.includes('地址不可用')")
    check('Invalid credentials in a public URL are not rendered or usable', await evaluate("!document.body.innerText.includes('credential-example')"))
    tunnel.endpoint = 'https://tunnel.example:17443'
    await click('[aria-label=刷新隧道]')
    await wait("document.querySelector('.remote .primary:enabled')")
    await click('.remote .primary')
    await wait("document.querySelector('.remote [role=status]')?.innerText.includes('正在连接')")
    check('A running process does not imply certificate verification', await evaluate("document.querySelector('.remote dl').innerText.includes('未验证')"))
    tunnel.connected = true
    await wait("document.querySelector('.remote [role=status]')?.innerText === '已连接'")
    check('Polling observes verified registration and the preconfigured public address',
      await evaluate("document.querySelector('.remote dl').innerText.includes('已验证') && document.body.innerText.includes('https://tunnel.example:17443')"))
    await shot('remote')
    await click('.remote .resource-tools button')
    await wait("document.querySelector('.modal')?.innerText.includes('断开')")
    key('Escape')
    await wait("!document.querySelector('.modal')")
    check('Cancelling the disconnect leaves the tunnel alone', tunnelCommands.length === 1)
    await click('.remote .resource-tools button')
    await click('.modal-foot .danger')
    await wait("document.querySelector('.remote [role=status]')?.innerText === '已停止'")
    check('The only commands are enable and disable without forwarding parameters', tunnelCommands.map(c => c.path).join(',') === '/tunnel/enable,/tunnel/disable' && tunnelCommands.every(c => c.body === '{}'))
    await evaluate("location.hash = '/host'")
    await wait("document.querySelectorAll('.host-card').length === 2")
    await evaluate("Array.from(document.querySelectorAll('.host-card')).find(el=>el.innerText.includes('fixture.invalid')).querySelector('[aria-label=导入镜像]').click()")
    await wait("document.querySelector('#image-android')")
    await click('[aria-label="核验预装 GMS"]')
    await evaluate(`{
      const picker = document.querySelector('form input[type=file]')
      const transfer = new DataTransfer()
      transfer.items.add(new File(['Offline fixture'], 'fixture-host-import.tar'))
      picker.files = transfer.files
      picker.dispatchEvent(new Event('change'))
      void (window.confirm = () => true)
    }`)
    checkRejected = true
    const uploadsBeforeHostImport = importCount
    await click('form.modal .primary')
    await wait("document.querySelector('.host-card .import-result')?.innerText.includes('GMS 核验未完成')")
    await evaluate("void (window.confirm=window.savedConfirm)")
    check('Host-card import verifies an uploaded archive on its own host',
      gmsCommands.at(-1).name === 'fixture-host-import' && gmsCommands.at(-1).reference === importedGms.reference &&
      await evaluate("document.querySelector('.import-result').closest('.host-card').innerText.includes('fixture.invalid')"))
    checkRejected = false
    await wait("document.querySelector('.import-result button:enabled')")
    await click('.import-result button')
    await wait("document.querySelector('.host-card .import-result')?.innerText.includes('预装 GMS') && !document.querySelector('.host-card .import-result button') && document.querySelector('.host-card .import-result').closest('.host-card').getAttribute('aria-busy') === 'false'")
    check('Retrying GMS verification from a host card never repeats the import',
      gmsCommands.filter(c => c.name === 'fixture-host-import').length === 2 && importCount === uploadsBeforeHostImport + 1)
    await click('.host-card [aria-label=移除主机]')
    await wait('document.querySelector(".modal-body")?.innerText.includes("服务器和云机")')
    await click('.modal-foot button:first-child')
    await wait('!document.querySelector(".modal-backdrop")')
    check('Cancel removal preserves both hosts', await evaluate("document.querySelectorAll('.host-card').length === 2"))
    for (const count of [1, 0]) {
      await click('.host-card [aria-label=移除主机]')
      await wait('document.querySelector(".modal-foot button.danger")')
      await click('.modal-foot button.danger')
      await wait("document.querySelectorAll('.host-card').length === " + count)
      check('Remove host writes ' + count + ' remaining hosts', persisted.hosts.length === count)
    }
    await evaluate("location.hash = '/cloud'")
    await wait('document.body.innerText.includes("暂无主机")')
    await click('[aria-label=新建云机]')
    await wait('document.querySelector("#entry-name")')
    check('Empty workspace offers host setup', await evaluate("document.querySelector('.modal-head').innerText.includes('添加主机')"))
    check('No Vue or renderer errors', errors.length === 0)
    for (const name of ['failure.png', 'failure.json']) fs.rmSync(path.join(output, name), { force: true })
    const report = { test_double: true, live_host_contacted: false, checks, errors, requests, screenshots: fs.readdirSync(output).filter(name => name.endsWith('.png') && name !== 'failure.png') }
    fs.writeFileSync(path.join(output, 'verification.json'), JSON.stringify(report, null, 2))
    console.log(JSON.stringify({ passed: checks.length, output, errors }))
    completed = true
    app.exit(0)
  } catch (error) {
    await shot('failure').catch(() => {})
    fs.writeFileSync(path.join(output, 'failure.json'), JSON.stringify({ error: String(error), checks, errors }, null, 2))
    console.error(error)
    completed = true
    app.exit(1)
  }
}).catch(error => { console.error(error); app.exit(1) })
