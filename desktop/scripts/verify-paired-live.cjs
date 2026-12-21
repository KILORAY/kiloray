/**
 * Opt-in pairing check. Run Electron with this script and --paired-live.
 * Input is a single non-interactive pairing code on stdin. The test uses the
 * packaged preload and transport, a temporary simulated keychain and no devices
 * beyond the supplied host. No API that mutates device state is allowed.
 */
'use strict'
const { app, BrowserWindow, ipcMain, session } = require('electron')
const { randomBytes } = require('node:crypto')
const { pathToFileURL } = require('node:url')
const path = require('node:path')

async function readCode() {
  if (!process.argv.includes('--paired-live') || process.stdin.isTTY) throw Error('stdin required')
  let code = ''
  process.stdin.setEncoding('utf8')
  for await (const chunk of process.stdin) {
    code += chunk
    if (code.length > 4100) throw Error('invalid code')
  }
  if (!/^kiloray1\.[\w-]+$/.test(code.trim())) throw Error('invalid code')
  return code.trim()
}

async function pair({ html, electronDir, waitFor, evaluate, report, stage, getWall, getPhone }) {
  stage('pair_input')
  let code = await readCode()
  const { registerRemoteHosts } = require(path.join(electronDir, 'remote-hosts.cjs'))
  const scan = process.argv.includes('--lan-scan')
  if (!scan) ipcMain.handle('host:discover', () => [])
  if (scan) {
    const { discoverLanHosts } = require(path.join(electronDir, 'discovered-hosts.cjs'))
    const { host, port } = JSON.parse(Buffer.from(code.slice(9), 'base64url'))
    report.discovery = []
    ipcMain.handle('host:discover', async (_, ms) => {
      const matches = (await discoverLanHosts(ms, true)).filter(x => x.ip === host && x.port === port)
      report.discovery.push(matches.length)
      return matches
    })
  }
  // No OS keychain access. The temporary disk record is an unrelated random handle.
  const safeStorage = { isEncryptionAvailable: () => true, encryptString: () => randomBytes(32) }
  const local = session.fromPartition('pairing-panel', { cache: false })
  await local.setProxy({ mode: 'direct' })
  const win = new BrowserWindow({ show: false, width: 1200, height: 850, webPreferences: {
    session: local, preload: path.join(electronDir, 'preload.cjs'), nodeIntegration: false,
    contextIsolation: true, sandbox: true, backgroundThrottling: false, webSecurity: false
  } })
  win.setIgnoreMouseEvents(true)
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  win.webContents.on('will-navigate', event => event.preventDefault())
  win.webContents.on('console-message', e => e.preventDefault())
  const hosts = registerRemoteHosts({
    app, ipcMain, safeStorage, dialog: { showSaveDialog: async () => ({ canceled: true }) },
    appUrl: () => pathToFileURL(html).href, getMainWindow: () => getWall() || win,
    getPhones: () => [getPhone()].filter(Boolean)
  })
  // This placeholder has no corresponding credential. It prevents the app
  // from creating the usual default host and contacting a local 18182.
  const placeholder = { id: 'empty', ip: '0'.repeat(32) + '.kiloray.invalid', port: 18443, name: 'Empty', addedAt: 0 }
  let selected, base
  ipcMain.handle('store:get', () => ({ hosts: [selected || placeholder] }))
  ipcMain.handle('store:set', (_event, data) => {
    selected = data.hosts.find(h => hosts.lookup(h.ip))
    return data
  })
  ipcMain.handle('services:local', () => ({ available: false, logs: [] }))
  ipcMain.on('remote:base', (_event, ip) => {
    const host = hosts.lookup(ip)
    if (host) base = host.base
  })
  const paths = new Set(['/v1/heartbeat', '/v1/get_hardware_cfg', '/v1/systeminfo', '/ios_api/v1/list'])
  local.webRequest.onBeforeRequest({ urls: ['http://*/*', 'https://*/*', 'ws://*/*', 'wss://*/*'] }, (req, done) => {
    const route = base && req.url.startsWith(base + '/') ? req.url.slice(base.length) : ''
    if (req.method === 'GET' && paths.has(route) || req.method === 'POST' && route === '/container_api/v1/get_db') return done({})
    report.errors.push('unexpected_panel_request')
    done({ cancel: true })
  })
  stage('pair_panel')
  await win.loadFile(html, { hash: '/host' })
  if (!await waitFor(win, 'document.querySelector(".host-card")')) throw Error('startup')
  async function scanPanel() {
    const button = 'document.querySelector("button[aria-label=局域网自动扫描]")'
    if (!await waitFor(win, button + ' && !' + button + '.disabled')) throw Error('missing discovery')
    const count = report.discovery.length
    await evaluate(win, button + '.click()')
    if (!await waitFor(win, button + '.disabled') || !await waitFor(win, '!' + button + '.disabled', 25000) ||
        report.discovery.length !== count + 1 || report.discovery[count] !== 1) throw Error('discovery failed')
  }
  if (scan) {
    stage('scan_host')
    report.automaticDiscovery = await waitFor(win, 'document.querySelector(".lan-result button")')
    if (!report.automaticDiscovery) throw Error('automatic discovery')
    await scanPanel()
    if (!await waitFor(win, 'document.querySelectorAll(".lan-result").length === 1')) throw Error('duplicate')
    stage('scan_cloud')
    await evaluate(win, 'location.hash = "/cloud"')
    await scanPanel()
    await evaluate(win, 'document.querySelector(".tree-pane .lan-result").click()')
    if (!await waitFor(win, 'document.querySelector(".scan-info")')) throw Error('sidebar result')
    await evaluate(win, 'document.querySelector("form.modal .modal-foot button").click()')
    await evaluate(win, 'location.hash = "/host"')
    if (!await waitFor(win, 'document.querySelector(".lan-result button")')) throw Error('missing result')
    await evaluate(win, 'document.querySelector(".lan-result button").click()')
  } else {
    await evaluate(win, 'document.querySelector(".page-head .primary").click()')
    await waitFor(win, 'document.querySelector("form.modal .segmented")')
    await evaluate(win, 'document.querySelector("form.modal .segmented button:last-child").click()')
  }
  if (!await waitFor(win, 'document.activeElement?.id === "pairing-code"')) throw Error('pair field')
  stage('pair_submit')
  // insertText avoids the system clipboard, command-line arguments and scripts
  // containing the credential. Input is limited to the masked pairing field.
  await win.webContents.insertText(code)
  code = ''
  if (!await waitFor(win, 'document.querySelector("form.modal .primary:enabled")')) throw Error('pair input')
  await evaluate(win, 'document.querySelector("form.modal .primary").click()')
  await waitFor(win, '!document.querySelector("form.modal") || document.querySelector("form.modal [role=alert]")', 45000)
  if (!selected || !base || hosts.lookup(selected.ip)?.base !== base) throw Error('pairing')
  stage('pair_health')
  report.paired = true
  report.hostOnline = await waitFor(win, 'Array.from(document.querySelectorAll(".host-card")).some(c => c.querySelector(".host-head [aria-label=已配对]") && c.querySelector(".health")?.textContent.includes("在线"))')
  if (!report.hostOnline) throw Error('host panel')
  if (scan) {
    stage('scan_after_pairing')
    await scanPanel()
    report.deduplicated = await evaluate(win, '!document.querySelector(".lan-result") && document.querySelectorAll(".host-head [aria-label=已配对]").length === 2')
    if (!report.deduplicated) throw Error('paired duplicate')
  }
  win.destroy()
  return { root: base, ip: selected.ip, port: selected.port, close: hosts.close }
}
module.exports = { pair }
if (path.resolve(process.argv[1] || '') === __filename) {
  if (!process.argv.includes('--paired-live') || process.stdin.isTTY) {
    console.error('Use --paired-live and supply a code on stdin.')
    app.exit(2)
  } else require('./verify-live-wall.cjs')
}
