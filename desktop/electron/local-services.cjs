// The desktop owns health checks, not the lifetime of the user's Android guests.
const { spawn } = require('node:child_process')
const path = require('node:path')
const fs = require('node:fs')
const { createInterface } = require('node:readline')

const localService = 'server/local_services.py'

function resolveServiceRoot(packaged, resources, here = __dirname) {
  const root = packaged ? path.resolve(resources, '../../../../..') : path.resolve(here, '../..')
  const required = [
    localService, 'server/project_layout.py', 'server/host_services.py', 'server/server.py',
    'deploy/local/linux-runtime.yaml', 'deploy/local/start-linux-runtime.sh', 'deploy/local/prepare-linux-guest.sh'
  ]
  return required.every(name => fs.existsSync(path.join(root, name))) ? root : null
}

function invoke(root, action, progress) {
  return new Promise((resolve, reject) => {
    // Finder and a normal terminal have different PATHs. Only add known binary directories.
    const env = { ...process.env, PATH: ['/usr/bin', '/bin', '/usr/sbin', '/sbin', '/opt/homebrew/bin',
      '/usr/local/bin', '/Applications/Docker.app/Contents/Resources/bin'].join(':') }
    delete env.PYTHONPATH
    delete env.PYTHONHOME
    const child = spawn('/usr/bin/python3', [path.join(root, localService), action],
      { cwd: root, env, stdio: ['ignore', 'pipe', 'ignore'], timeout: action === 'status' ? 14000 : 1100000 })
    let result
    const lines = createInterface({ input: child.stdout })
    lines.on('line', line => {
      try {
        const item = JSON.parse(line)
        if (item.stage) progress(item.stage)
        else result = item
      } catch { /* ignore unstructured system messages */ }
    })
    child.once('error', () => reject(Error('无法运行本机服务管理器')))
    child.once('close', code => {
      if (code !== 0 || !result || result.error) return reject(Error(result?.error || '本机服务检查未完成'))
      resolve(result)
    })
  })
}

function coordinator(root, run = invoke, now = Date.now) {
  const state = { available: !!root, busy: false, vm: false, control: false, gateway: false,
    stage: root ? '检查本机服务' : '未找到本机运行环境', logs: [] }
  let watching, operation, failures = 0, retryAt = 0, checkedAt = -Infinity
  const snapshot = () => ({ ...state, logs: [...state.logs] })
  function log(stage) {
    state.stage = stage
    const time = new Date(now()).toLocaleTimeString('zh-CN', { hour12: false })
    state.logs = [...state.logs.slice(-79), time + '  ' + stage]
  }
  function update(data) {
    const wasReady = state.vm && state.control && state.gateway
    state.vm = data.vm === true
    state.control = data.control === true
    state.gateway = data.gateway === true
    checkedAt = now()
    if (state.vm && state.control && state.gateway) {
      if (!wasReady && state.stage !== '本机服务已就绪') log('本机服务已就绪')
      state.error = undefined
      state.stage = '本机服务已就绪'
      failures = 0
      retryAt = 0
    } else if (!state.error) {
      const reason = !state.vm ? '虚拟机未就绪' : !state.control ? '控制服务未就绪' : '网关未就绪'
      if (reason !== state.stage) log(reason)
    }
  }
  async function inspect() {
    if (!root || operation || now() - checkedAt < 2500) return snapshot()
    if (!watching) watching = run(root, 'status', log).then(update).catch(e => {
      update({})
      state.error = e.message
    }).finally(() => { watching = null })
    await watching
    return snapshot()
  }
  async function command(action) {
    if (action === 'status') return inspect()
    if (!['start', 'restart'].includes(action)) throw Error('不支持此操作')
    if (!root) return snapshot()
    if (operation) return operation
    state.busy = true
    operation = (async () => {
      if (watching) await watching
      state.error = undefined
      log(action === 'restart' ? '重启本机管理服务' : '检查本机运行环境')
      try {
        update(await run(root, action, log))
      } catch (e) {
        checkedAt = -Infinity
        retryAt = now() + Math.min(300000, 15000 * 2 ** Math.min(5, failures++))
        state.error = e.message
        log(e.message)
      } finally {
        state.busy = false
      }
      return snapshot()
    })().finally(() => { operation = null })
    return operation
  }
  async function ensure() {
    if (!root || operation) return
    const status = await inspect()
    if (!operation && now() >= retryAt && !(status.vm && status.control && status.gateway)) return command('start')
  }
  return { ensure, command }
}

function registerLocalServices({ app, ipcMain, powerMonitor, getMainWindow, appUrl }) {
  const root = process.platform === 'darwin' && resolveServiceRoot(app.isPackaged, process.resourcesPath)
  const controller = coordinator(root)
  const ensure = () => controller.ensure().then(result => {
    if (!result?.vm || !result.control || !result.gateway) return
    const win = getMainWindow()
    if (win && !win.isDestroyed()) win.webContents.send('app:command', 'refresh')
  }).catch(() => {})
  ipcMain.handle('services:local', (event, action) => {
    const win = getMainWindow()
    if (!win || win.isDestroyed() || event.sender !== win.webContents ||
        event.senderFrame !== event.sender.mainFrame || !event.senderFrame.url.startsWith(appUrl() + '#/')) {
      throw Error('仅主窗口可管理本机服务')
    }
    return controller.command(action)
  })
  if (!root) return
  const timer = setInterval(ensure, 20000)
  timer.unref()
  powerMonitor.on('resume', ensure)
  app.once('before-quit', () => {
    clearInterval(timer)
    powerMonitor.removeListener('resume', ensure)
  })
  ensure()
}
module.exports = { coordinator, resolveServiceRoot, registerLocalServices }
