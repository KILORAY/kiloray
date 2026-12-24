'use strict'
const test = require('node:test')
const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const main = path.resolve(__dirname, '../electron/main.cjs')

// No Electron process, saved hosts, credentials or services are touched.
function launch({ primary = true, enroll = false, platform = 'linux', args = [] } = {}) {
  const windows = [], errors = [], handlers = new Map()
  const ipcMain = Object.assign(new EventEmitter(), { handle: (name, fn) => handlers.set(name, fn) })
  const app = Object.assign(new EventEmitter(), {
    isPackaged: false, getPath: () => '/fixture', setName() {}, setPath() {},
    requestSingleInstanceLock: () => primary, exit(code) { this.exitCode = code },
    whenReady: () => Promise.resolve(), getVersion: () => '1', setAboutPanelOptions() {}, focus() {}
  })
  let finish
  const restored = new Promise(resolve => { finish = resolve })
  class Window extends EventEmitter {
    constructor(options) {
      super()
      this.options = options
      this.webContents = Object.assign(new EventEmitter(), { setWindowOpenHandler() {} })
      this.focuses = 0
      windows.push(this)
    }
    isDestroyed() { return !!this.destroyed }
    isMinimized() { return !!this.minimized }
    restore() { this.minimized = false }
    show() {}
    focus() { this.focuses++ }
    loadURL(url) { this.url = url }
  }
  const modules = {
    electron: { app, BrowserWindow: Window, ipcMain, nativeTheme: new EventEmitter(), screen: new EventEmitter(),
      Menu: { setApplicationMenu() {}, buildFromTemplate() {} } },
    'node:fs': { existsSync: () => false },
    './profile.cjs': { locateProfile: directory => ({ directory, file: '/fixture/kiloray-store.json' }) },
    './remote-hosts.cjs': { registerRemoteHosts: () => ({ restore: () => restored }) },
    './market-ipc.cjs': { registerMarket: () => ({ shutdown() {} }) },
    './local-services.cjs': { registerLocalServices() {} },
    './local-inventory.cjs': require('../electron/local-inventory.cjs'),
    './image-recipe.cjs': { registerImageRecipe() {} }
  }
  vm.runInNewContext(readFileSync(main, 'utf8'), {
    __dirname: path.dirname(main), process: { argv: enroll ? ['--pair-stdin'] : args, platform, env: {} },
    console: { error: message => errors.push(message) },
    require(name) { return modules[name] || (name.startsWith('node:') ? require(name) : {}) }
  })
  return { app, windows, finish, handlers, errors }
}

test('only macOS insets the native controls inside the rounded sidebar', async () => {
  for (const platform of ['darwin', 'win32', 'linux']) {
    const { windows, finish } = launch({ platform })
    finish()
    await new Promise(resolve => setImmediate(resolve))
    const { titleBarStyle, trafficLightPosition } = windows[0].options
    if (platform === 'darwin') {
      assert.equal(titleBarStyle, 'hiddenInset')
      assert.deepEqual({ ...trafficLightPosition }, { x: 26, y: 24 })
    } else {
      assert.equal(titleBarStyle ?? 'default', 'default')
      assert.equal(trafficLightPosition, undefined)
    }
  }
})

test('repeated launch, minimization and Dock activation share one initialized main window', async () => {
  const { app, windows, finish, handlers } = launch()
  await Promise.resolve()
  await new Promise(resolve => setImmediate(resolve))
  app.emit('second-instance')
  assert.equal(windows.length, 0)
  finish()
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(windows.length, 1)
  const win = windows[0]
  assert.match(win.url, /#\/cloud$/)
  win.minimized = true
  app.emit('second-instance')
  app.emit('activate')
  assert.equal(win.minimized, false)
  assert.equal(win.focuses, 3)
  assert.equal(windows.length, 1)
  assert.throws(() => handlers.get('store:set')({ sender: {} }, {}), /仅主窗口/)
  win.destroyed = true
  app.emit('activate')
  win.emit('closed')
  app.emit('second-instance')
  assert.equal(windows.length, 2)
  assert.equal(windows[1].focuses, 2)
})

test('a second process cannot open a window or silently accept a stdin pairing', async () => {
  for (const enroll of [false, true]) {
    const { app, windows, errors } = launch({ primary: false, enroll })
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(app.exitCode, enroll ? 1 : 0)
    assert.equal(errors.length, enroll ? 1 : 0)
    assert.equal(windows.length, 0)
  }
})

test('pairing opens the matching GitHub Linux release only from the main window', async () => {
  const { registerRemoteHosts } = require('../electron/remote-hosts.cjs')
  const handlers = new Map(), opened = []
  const appUrl = () => 'file:///fixture/index.html'
  const frame = { url: appUrl() + '#/host' }
  const sender = { mainFrame: frame }
  registerRemoteHosts({
    app: Object.assign(new EventEmitter(), { getPath: () => '/fixture' }),
    ipcMain: { on() {}, handle: (name, fn) => handlers.set(name, fn) },
    shell: { openExternal: async url => { opened.push(url) } },
    appUrl, getMainWindow: () => ({ webContents: sender, isDestroyed: () => false })
  })
  const download = handlers.get('remote:installer')
  await assert.rejects(download({ sender, senderFrame: { ...frame } }), /仅主窗口/)
  await assert.rejects(download({ sender: { ...sender }, senderFrame: frame }), /仅主窗口/)
  await download({ sender, senderFrame: frame }, 'https://fixture.invalid/ignored')
  const { version } = require('../package.json')
  assert.deepEqual(opened, [`https://github.com/KILORAY/kiloray/releases/download/v${version}/kiloray-linux.run`])
})

test('phone windows and unrelated routes cannot read the workspace inventory', async () => {
  const { windows, finish, handlers } = launch()
  finish()
  await new Promise(resolve => setImmediate(resolve))
  const sender = windows[0].webContents
  const senderFrame = sender.mainFrame = { url: windows[0].url }
  const list = handlers.get('workspace:inventory')
  assert.throws(() => list({ sender, senderFrame }), /仅资源池/)
  senderFrame.url = senderFrame.url.replace('#/cloud', '#/resources')
  assert.throws(() => list({ sender: { mainFrame: senderFrame }, senderFrame }), /仅资源池/)
  assert.throws(() => list({ sender, senderFrame: { ...senderFrame } }), /仅资源池/)
})

test('resource startup opens the workspace directly in the main window', async () => {
  const { windows, finish } = launch({ args: ['--resources'] })
  finish()
  await new Promise(resolve => setImmediate(resolve))
  assert.match(windows[0].url, /#\/resources$/)
})
