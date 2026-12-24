const { app, BrowserWindow, ipcMain, dialog, shell, Menu, nativeTheme, screen, clipboard, powerMonitor } = require('electron')
const { openPhoneWindow } = require('./open-phone.cjs')
const { fitChangedDisplay } = require('./phone-window.cjs')
const path = require('node:path')
const fs = require('node:fs')
const { discoverLanHosts } = require('./discovered-hosts.cjs')
const net = require('node:net')

app.setName('KILORAY')
const iconPath = path.join(__dirname, '..', 'dist', 'brand', 'kiloray-icon.png')
let profile
try {
  profile = require('./profile.cjs').locateProfile(app.getPath('userData'),
    app.commandLine?.hasSwitch('user-data-dir') ? undefined : app.getPath('appData'))
  if (profile.directory !== app.getPath('userData')) app.setPath('userData', profile.directory)
} catch {
  dialog.showErrorBox('KILORAY', '无法确认本地配置，原文件已保留。请检查配置目录或用 --user-data-dir 指定目录。')
  app.exit(1)
  throw Error('KILORAY profile unavailable')
}

let mainWindow = null
const enrollHosts = process.argv.includes('--pair-stdin')
const primaryInstance = app.requestSingleInstanceLock()
if (!primaryInstance) {
  if (enrollHosts) console.error('请在客户端的添加主机窗口完成配对')
  app.exit(enrollHosts ? 1 : 0)
}
let remoteHosts
require('./image-recipe.cjs').registerImageRecipe({
  ipcMain, dialog, shell, translate: menuText, getMainWindow: () => mainWindow, getHosts: () => readStore().hosts,
  remoteBase: ip => remoteHosts?.lookup(ip)?.base
})
const phoneWindows = new Map()
// Only the wall needs to know which device has the active control window.
let focusUpdate
function updateWallFocus() {
  clearTimeout(focusUpdate)
  focusUpdate = setTimeout(() => {
    if (!mainWindow || mainWindow.isDestroyed()) return
    const focused = BrowserWindow.getFocusedWindow()
    const entry = [...phoneWindows].find(([, win]) => win === focused)
    mainWindow.webContents.send('wall:phone-focus', entry?.[0] || '')
  }, 180)
}
app.on('browser-window-focus', updateWallFocus)
app.on('browser-window-blur', updateWallFocus)
const syncGroups = new Map() // Master BrowserWindow -> current follower windows
const syncFollowerSpecs = new Map() // Master BrowserWindow -> lightweight control-only follower specs

function updateGroup(master, followers) {
  if (followers.size) syncGroups.set(master, followers)
  else syncGroups.delete(master)
  if (!master.isDestroyed() && !master.webContents.isLoadingMainFrame()) {
    master.webContents.send('phone:setSyncTargets', Array.from(followers.keys()))
  }
}

function updateFollowers(master, specs) {
  if (Array.isArray(specs) && specs.length) syncFollowerSpecs.set(master, specs)
  else syncFollowerSpecs.delete(master)
  if (!master.isDestroyed() && !master.webContents.isLoadingMainFrame()) {
    master.webContents.send('phone:setSyncFollowers', syncFollowerSpecs.get(master) || [])
  }
}

function detachWindow(win) {
  syncFollowerSpecs.delete(win)
  for (const [master, followers] of [...syncGroups]) {
    if (master === win) updateGroup(master, new Map())
    else for (const [key, target] of followers) {
      if (target === win) {
        followers.delete(key)
        updateGroup(master, followers)
      }
    }
  }
}

function assignGroup(win, keys, followerSpecs) {
  if (Array.isArray(followerSpecs)) updateFollowers(win, followerSpecs)
  if (!Array.isArray(keys)) return
  detachWindow(win)
  if (Array.isArray(followerSpecs)) updateFollowers(win, followerSpecs)
  const followers = new Map()
  for (const key of keys) {
    const target = phoneWindows.get(key)
    if (!target || target === win || target.isDestroyed()) continue
    detachWindow(target)
    followers.set(key, target)
  }
  updateGroup(win, followers)
}

function storeFile() {
  return profile.legacy && !fs.existsSync(profile.file) ? profile.legacy : profile.file
}

function defaultStore() {
  return {
    hosts: [
      { id: 'local-default', ip: '127.0.0.1', port: 18182, name: '本机 KILORAY', addedAt: Date.now() }
    ],
    groups: [
      { id: 'default', name: '默认分组' }
    ],
    deviceGroups: {}, // `${hostIp}:${dbId}` -> groupId
    proxies: [],      // saved proxy node pool
    backups: [],      // local backup archive metadata
    settings: {
      theme: 'system',
      streamFps: 30,
      streamBitrateMbps: 2,
      streamAudio: true,
      defaultWidth: 480,
      defaultHeight: 854,
      defaultDpi: 240,
      defaultMemory: 2048
    }
  }
}

function readStore() {
  const file = storeFile()
  try {
    if (fs.existsSync(file)) {
      const parsed = JSON.parse(fs.readFileSync(file, 'utf8'))
      for (const host of parsed.hosts || []) {
        if (host.id === 'local-default' && profile.localName && host.name === profile.localName) host.name = '本机 KILORAY'
        const connection = remoteHosts?.lookup(host.ip)
        if (connection) host.pairedAddress = connection.target.name
      }
      return { ...defaultStore(), ...parsed, settings: { ...defaultStore().settings, ...(parsed.settings || {}) } }
    }
  } catch { /* fallback to default */ }
  return defaultStore()
}

function writeStore(next) {
  // First save migrates the store. Leave the old file available for rollback.
  const file = profile.file
  fs.mkdirSync(path.dirname(file), { recursive: true })
  const tmp = file + '.tmp'
  fs.writeFileSync(tmp, JSON.stringify(next, null, 2), { encoding: 'utf8', mode: 0o600 })
  fs.renameSync(tmp, file)
  return next
}

function appUrl(hash = '') {
  if (process.env.VITE_DEV_SERVER_URL) {
    return new URL(process.env.VITE_DEV_SERVER_URL).href + (hash ? '#' + hash : '')
  }
  const indexHtml = path.join(__dirname, '..', 'dist', 'index.html')
  return require('node:url').pathToFileURL(indexHtml).href + (hash ? '#' + hash : '')
}

function createMainWindow() {
  const win = new BrowserWindow({
    title: 'KILORAY（千曜）',
    icon: iconPath,
    width: 1420,
    height: 900,
    minWidth: 760,
    minHeight: 560,
    ...(process.platform === 'darwin'
      ? {
          vibrancy: 'sidebar', visualEffectState: 'followWindow', backgroundColor: '#00000000',
          titleBarStyle: 'hiddenInset',
          // The sidebar starts 9 pt inside the window. Align Close with its logo.
          trafficLightPosition: { x: 26, y: 24 }
        }
      : { backgroundColor: nativeTheme.shouldUseDarkColors ? '#1b1a1c' : '#f8f7f6' }),
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      webSecurity: false
    }
  })
  mainWindow = win
  protectLocalWindow(win)
  win.on('closed', () => { if (mainWindow === win) mainWindow = null })
  const initialPage = process.argv.includes('--resources') ? '/resources'
    : process.argv.includes('--plugins') ? '/plugins' : '/cloud'
  win.loadURL(appUrl(initialPage))
}

function showMainWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) createMainWindow()
  if (mainWindow.isMinimized()) mainWindow.restore()
  mainWindow.show()
  mainWindow.focus()
  return mainWindow
}

function protectLocalWindow(win) {
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  win.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith(appUrl() + '#/')) event.preventDefault()
  })
}

function sendAppCommand(command) {
  const win = showMainWindow()
  const send = () => { if (!win.isDestroyed()) win.webContents.send('app:command', command) }
  if (win.webContents.isLoading()) win.webContents.once('did-finish-load', send)
  else send()
}

const menuLabels = require('./languages.json')
const menuLanguages = ['zh-CN', 'zh-TW', 'en', 'ja', 'ko', 'es', 'pt-BR']
let menuLanguage = 'zh-CN'
function menuText(key) {
  return menuLabels[key]?.[menuLanguages.indexOf(menuLanguage) - 1] || key
}
ipcMain.on('app:language', (event, code) => {
  if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents ||
      event.senderFrame !== event.sender.mainFrame || !(event.senderFrame.url === appUrl() || event.senderFrame.url.startsWith(appUrl() + '#/')) ||
      !menuLanguages.includes(code) || menuLanguage === code) return
  menuLanguage = code
  installAppMenu()
})
function installAppMenu() {
  const command = (label, action, accelerator) => ({ label, accelerator, click: () => sendAppCommand(action) })
  const navigation = [
    ['云机管理', '/cloud'], ['主机管理', '/host'], ['系统镜像', '/image'],
    ['机型模板', '/adi'], ['代理管理', '/proxy'], ['资源池', '/resources'], ['备份与恢复', '/backups'],
    ['自动化', '/automation'], ['插件', '/plugins'], ['远程连接', '/frp']
  ]
  const template = [
    ...(process.platform === 'darwin' ? [{ label: 'KILORAY', submenu: [
      { role: 'about' }, { type: 'separator' }, command('设置…', 'navigate:/general', 'Command+,'),
      { type: 'separator' }, { role: 'services' }, { type: 'separator' },
      { role: 'hide' }, { role: 'hideOthers' }, { role: 'unhide' }, { type: 'separator' }, { role: 'quit' }
    ] }] : []),
    { label: '文件', submenu: [command('新建云机…', 'create', 'CmdOrCtrl+N'), { type: 'separator' },
      ...(process.platform !== 'darwin' ? [command('设置…', 'navigate:/general', 'Ctrl+,'), { type: 'separator' }] : []), { role: 'close' }] },
    { label: '编辑', submenu: [{ role: 'undo' }, { role: 'redo' }, { type: 'separator' }, { role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' }] },
    { label: '显示', submenu: [command('搜索与快速跳转…', 'search', 'CmdOrCtrl+K'),
      command('切换侧栏', 'sidebar', 'CmdOrCtrl+Shift+S'), command('刷新主机与云机', 'refresh', 'CmdOrCtrl+R'),
      { type: 'separator' }, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' },
      { type: 'separator' }, { role: 'togglefullscreen' }] },
    { label: '前往', submenu: navigation.map(([label, route]) => command(label, `navigate:${route}`)) },
    { role: 'windowMenu' }
  ]
  function translate(items) {
    for (const item of items) {
      if (item.label) item.label = menuText(item.label)
      if (item.submenu) translate(item.submenu)
    }
  }
  translate(template)
  Menu.setApplicationMenu(Menu.buildFromTemplate(template))
}

ipcMain.handle('store:get', () => readStore())
require('./local-inventory.cjs').registerWorkspaceInventory({
  ipcMain, getMainWindow: () => mainWindow, url: appUrl('/resources'),
  file: path.join(app.getPath('userData'), 'workspace-inventory.bin'),
  safeStorage: require('electron').safeStorage
})
function requirePhoneFrame(event) {
  const win = BrowserWindow.fromWebContents(event.sender)
  if (!win || !Array.from(phoneWindows.values()).includes(win) || event.senderFrame !== event.sender.mainFrame ||
      !event.senderFrame.url.startsWith(appUrl('/phone?'))) throw Error('仅投屏窗口可同步剪贴板')
}
ipcMain.handle('phone:clipboard-read', event => {
  requirePhoneFrame(event)
  return clipboard.readText()
})
ipcMain.handle('phone:clipboard-write', (event, text) => {
  requirePhoneFrame(event)
  if (typeof text !== 'string' || Buffer.byteLength(text) > 1024 * 1024) throw Error('剪贴板文本过长')
  clipboard.writeText(text)
})
ipcMain.handle('store:set', (event, next) => {
  if (!mainWindow || mainWindow.isDestroyed() || mainWindow.webContents !== event.sender ||
      event.senderFrame !== event.sender.mainFrame || !event.senderFrame.url.startsWith(appUrl() + '#/')) {
    throw Error('仅主窗口可保存主机和设置')
  }
  if (!Array.isArray(next?.hosts) || !next.hosts.every(host => typeof host?.ip === 'string')) {
    throw Error('主机列表无效')
  }
  const before = readStore()
  const saved = writeStore(next)
  remoteHosts?.reconcile(before.hosts || [], saved.hosts || [])
  return saved
})
ipcMain.handle('host:discover', (event, ms, secureOnly) => {
  if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents ||
      event.senderFrame !== event.sender.mainFrame || !event.senderFrame.url.startsWith(appUrl() + '#/')) {
    throw Error('仅主窗口可扫描主机')
  }
  return discoverLanHosts(ms, secureOnly === true)
})
ipcMain.handle('phone:menu', (event, running, proxyCount, osType) => {
  if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents ||
      event.senderFrame !== event.sender.mainFrame || !event.senderFrame.url.startsWith(appUrl() + '#/')) return null
  const count = osType !== 'ios' && Number.isSafeInteger(proxyCount) && proxyCount > 0 ? proxyCount : 0
  const nodes = count && running === true ? readStore().proxies : []
  return require('./phone-menu.cjs').popupPhoneMenu(Menu, mainWindow, running === true, nodes, count, menuText, osType)
})
ipcMain.handle('phone:open', (_ev, opts) => openPhoneWindow(opts, {
  mainWindow, phoneWindows, assignGroup, detachWindow, appUrl, iconPath, protectLocalWindow
}))
ipcMain.handle('phone:setAlwaysOnTop', (ev, flag) => {
  const win = BrowserWindow.fromWebContents(ev.sender)
  if (win) win.setAlwaysOnTop(!!flag)
  return !!flag
})
ipcMain.on('phone:syncReady', ev => {
  const win = BrowserWindow.fromWebContents(ev.sender)
  ev.sender.send('phone:setSyncTargets', Array.from(syncGroups.get(win)?.keys() || []))
  ev.sender.send('phone:setSyncFollowers', syncFollowerSpecs.get(win) || [])
})
ipcMain.handle('phone:broadcastControl', (ev, payload) => {
  // Broadcast scrcpy control frame from master phone window to selected slave windows
  const { targets = [], packet } = payload || {}
  let sent = 0
  const followers = syncGroups.get(BrowserWindow.fromWebContents(ev.sender))
  if (!followers || !Array.isArray(packet) || packet.length > 65536) return { sent }
  for (const key of new Set(targets)) {
    const win = followers.get(key)
    if (win && !win.isDestroyed() && win.webContents.id !== ev.sender.id) {
      win.webContents.send('phone:syncControl', packet)
      sent++
    }
  }
  return { sent }
})
ipcMain.handle('workflow:export-plugin', (event, request, mode) => {
  const win = mainWindow
  const trusted = () => win && !win.isDestroyed() && win === mainWindow &&
    event.sender === win.webContents && event.senderFrame === event.sender.mainFrame &&
    (event.senderFrame.url === appUrl('/automation') || event.senderFrame.url.startsWith(appUrl('/automation?')))
  if (!trusted()) throw Error('仅自动化主窗口可导出插件')
  return require('./workflow-publisher.cjs').publish({ win, trusted, dialog, shell, t: menuText }, request, mode)
})

ipcMain.handle('dialog:pickFile', async (_ev, opts) => {
  const res = await dialog.showOpenDialog({
    properties: opts?.multi ? ['openFile', 'multiSelections'] : ['openFile'],
    filters: opts?.filters || [{ name: menuText('所有文件'), extensions: ['*'] }]
  })
  if (res.canceled) return []
  return res.filePaths.map((fp) => ({
    path: fp,
    name: path.basename(fp),
    size: fs.statSync(fp).size
  }))
})
ipcMain.handle('fs:readBase64', (_ev, filePath) => {
  return fs.readFileSync(filePath).toString('base64')
})
ipcMain.handle('dialog:saveBuffer', async (_ev, { defaultName, base64 }) => {
  const res = await dialog.showSaveDialog({ defaultPath: defaultName })
  if (res.canceled || !res.filePath) return { saved: false }
  fs.writeFileSync(res.filePath, Buffer.from(base64, 'base64'))
  return { saved: true, path: res.filePath }
})
ipcMain.handle('shell:openExternal', (_ev, url) => shell.openExternal(url))
ipcMain.handle('proxy:probeTcp', (_ev, { host, port, timeoutMs = 4000 }) => {
  return new Promise((resolve) => {
    const t0 = Date.now()
    const sock = net.createConnection({ host, port: Number(port), timeout: timeoutMs })
    let done = false
    const finish = (ok, error) => {
      if (done) return
      done = true
      try { sock.destroy() } catch { /* ignore */ }
      resolve({ ok, latencyMs: ok ? Date.now() - t0 : null, error: error || null })
    }
    sock.once('connect', () => finish(true))
    sock.once('timeout', () => finish(false, menuText('连接超时')))
    sock.once('error', (err) => finish(false, err.message))
  })
})

if (primaryInstance) app.whenReady().then(async () => {
  remoteHosts = require('./remote-hosts.cjs').registerRemoteHosts({
    app, ipcMain, safeStorage: require('electron').safeStorage, dialog, shell, appUrl,
    getMainWindow: () => mainWindow, getPhones: () => phoneWindows.values()
  })
  if (enrollHosts) {
    try {
      const count = await require('./pair-input.cjs').enroll(process.stdin, remoteHosts,
        () => fs.existsSync(storeFile()) ? JSON.parse(fs.readFileSync(storeFile(), 'utf8')) : defaultStore(), writeStore)
      console.log('已添加主机数', count)
    } catch {
      console.error('部分主机未能配对，请在主机管理中核对')
    }
  }
  await remoteHosts.restore(readStore().hosts || [])
  const market = require('./market-ipc.cjs').registerMarket({
    ipcMain, appUrl, getMainWindow: () => mainWindow, lookup: ip => remoteHosts.lookup(ip)
  })
  app.once('will-quit', market.shutdown)
  require('./local-services.cjs').registerLocalServices({ app, ipcMain, powerMonitor, getMainWindow: () => mainWindow, appUrl })
  screen.on('display-metrics-changed', (_ev, display, changed) => fitChangedDisplay(phoneWindows.values(), display, changed))
  if (process.platform === 'darwin' && !app.isPackaged && fs.existsSync(iconPath)) app.dock.setIcon(iconPath)
  app.setAboutPanelOptions({
    applicationName: 'KILORAY（千曜）',
    applicationVersion: app.getVersion(),
    version: '',
    copyright: 'KILORAY — 一机万象。',
    ...(fs.existsSync(iconPath) ? { iconPath } : {})
  })
  installAppMenu()
  // During pairing or keychain restoration the initial launch already owns
  // the pending window. Only handle additional launches once it is ready.
  app.on('second-instance', showMainWindow)
  app.on('activate', showMainWindow)
  showMainWindow()
  if (process.platform === 'darwin') app.focus({ steal: true })
  nativeTheme.on('updated', () => {
    for (const window of BrowserWindow.getAllWindows()) {
      if (process.platform === 'darwin' && window === mainWindow) continue
      window.setBackgroundColor(nativeTheme.shouldUseDarkColors ? '#1c1c1b' : '#f6f5f3')
    }
  })
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})
