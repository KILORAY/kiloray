// Run with Electron against the existing dist/. Only a disposable paired-host fixture is visible.
'use strict'
const { app, BrowserWindow, ipcMain, nativeTheme, protocol, session } = require('electron')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const manifest = require('../../plugin-sdk/examples/battery-check/manifest.json')

const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-plugins-'))
app.setPath('userData', profile)
app.setPath('sessionData', profile)
app.commandLine.appendSwitch('disable-background-networking')
app.dock?.hide()
app.once('quit', () => fs.rmSync(profile, { recursive: true, force: true }))

const nodeId = '0123456789abcdef0123456789abcdef'
const host = {
  id: 'fixture', name: '插件测试主机', pairedAddress: 'fixture.invalid',
  ip: nodeId + '.kiloray.invalid', port: 17443, nodeId,
}
ipcMain.handle('ui-test:store', () => ({ hosts: [host], settings: { discoverLan: false } }))
ipcMain.handle('ui-test:persist', (_, data) => data)

const ids = ['A', 'B'].map(letter => 'KILO' + letter.repeat(20))
const phones = ids.map((id, i) => ({
  id, db_id: id, name: '测试云机 0' + (i + 1), width: '480', height: '854',
  os_type: 'android', state: 'running', created: 'fixture-' + i, aosp_version: '16',
}))
const publisher = 'a'.repeat(64)
const digest = 'b'.repeat(64)
const threshold = 75
const levels = [82, 61]
const errors = []
const runs = []
let lists = 0, polls = 0

function batch(id, done) {
  return {
    id, version: digest, name: manifest.name,
    plugin: { digest, publisher, id: manifest.id, version: manifest.version, grants: manifest.permissions },
    jobs: phones.map(({ db_id, name }, i) => ({
      device: db_id, name, logs: [], reads: 0, fallback: false, step: done ? '读取电量' : '',
      status: done ? 'done' : 'queued', duration_ms: done ? 52 + i : undefined,
      message: done ? { level: levels[i], ok: levels[i] >= threshold } : '',
    })),
  }
}

async function fixture(request) {
  const url = new URL(request.url)
  // The paired alias is routed here by ui-fixture-preload.cjs. No socket is opened.
  assert.equal(url.origin, 'http://127.0.0.1:58208')
  assert.ok(url.pathname.startsWith('/fixture-only/'))
  const route = url.pathname.slice('/fixture-only'.length)
  if (request.method === 'GET') {
    if (route === '/v1/heartbeat') return { version: 'fixture', automation_version: 1, plugin_sdk_version: 1 }
    if (route === '/v1/get_hardware_cfg' || route === '/v1/systeminfo') return { node_id: nodeId }
    if (route === '/ios_api/v1/list') return { list: [] }
    if (route.startsWith('/container_api/v1/get_android_detail/')) return {}
  }
  assert.equal(request.method, 'POST')
  if (route === '/container_api/v1/get_db') return { list: phones }
  assert.equal(route, '/v1/automation')
  const body = await request.json()
  if (body.op === 'list') return { scripts: [], batches: [] }
  if (body.op === 'plugin.list') {
    assert.deepEqual(body, { op: 'plugin.list' })
    lists++
    return { plugins: [{ publisher, digest, manifest, trusted: true }] }
  }
  if (body.op === 'plugin.run') {
    runs.push(body)
    assert.equal(runs.length, 1)
    assert.match(body.id, /^[a-zA-Z0-9_-]{12,80}$/)
    // Explicitly reject any extra fields, including source, publisher and undeclared inputs.
    assert.deepEqual(body, {
      op: 'plugin.run', digest, id: body.id, devices: ids,
      grants: ['battery.read'], params: { min: threshold }, limit: 2,
    })
    return batch(body.id, false)
  }
  assert.equal(runs.length, 1)
  assert.deepEqual(body, { op: 'status', id: runs[0].id })
  polls++
  return batch(body.id, true)
}

async function main() {
  nativeTheme.themeSource = 'dark'
  session.defaultSession.webRequest.onBeforeRequest(
    { urls: ['ws://*/*', 'wss://*/*', 'https://*/*'] }, (_, done) => done({ cancel: true }))
  protocol.handle('http', async request => {
    try {
      return Response.json({ code: 200, data: await fixture(request) })
    } catch (error) {
      errors.push(error)
      return Response.json({ code: 403, msg: 'Unexpected fixture request' }, { status: 403 })
    }
  })
  const win = new BrowserWindow({
    show: false, width: 1420, height: 858, titleBarStyle: 'hiddenInset', trafficLightPosition: { x: 26, y: 24 },
    webPreferences: { backgroundThrottling: false, preload: path.join(__dirname, 'ui-fixture-preload.cjs') },
  })
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  win.webContents.on('console-message', event => {
    if (event.level === 'error') errors.push(new Error(event.message))
  })
  const evaluate = (fn, ...args) =>
    win.webContents.executeJavaScript('(' + fn.toString() + ')(...' + JSON.stringify(args) + ')')
  async function until(description, fn, ...args) {
    for (let i = 0; i < 200; i++) {
      if (errors.length) throw errors[0]
      if (await evaluate(fn, ...args)) return
      await new Promise(resolve => setTimeout(resolve, 50))
    }
    const detail = await evaluate(() => document.querySelector('.automation')?.innerText.slice(0, 600))
    throw Error('Timed out waiting for ' + description + '\n' + detail)
  }
  async function clickLabel(container, label) {
    await until(label, (root, text) => {
      const btn = [...document.querySelectorAll(root + ' button')].find(b => b.textContent.trim() === text)
      if (!btn || btn.matches(':disabled') || !btn.getClientRects().length) return false
      btn.click()
      return true
    }, container, label)
  }

  await win.loadFile(path.join(__dirname, '../dist/index.html'), { hash: '/automation' })
  await until('standalone plugin navigation', () => document.querySelector('.nav-item[href="#/plugins"]')?.textContent.trim() === '插件')
  await evaluate(() => document.querySelector('.nav-item[href="#/plugins"]').click())
  await until('sidebar activation', () => location.hash === '#/plugins' &&
    document.querySelector('.nav-item.active')?.textContent.trim() === '插件' &&
    document.querySelector('.topbar h1')?.textContent === '插件')
  await clickLabel('.plugin-hub', '安装插件')
  assert.ok(await evaluate(() => document.querySelector('#plugin-file')?.accept === '.kplug' &&
    document.querySelector('#plugin-key')?.maxLength === 64))
  await clickLabel('.modal', '取消')
  await evaluate(() => document.querySelector('.plugin-hub [aria-label="更改插件市场地址"]').click())
  await until('official plugin URL',()=>document.querySelector('input[aria-label="市场地址"]')?.value==='https://o0o0o0o0o0o0.xyz/plugins')
  await clickLabel('.modal', '使用本机市场 · 8787')
  assert.equal(await evaluate(() => document.querySelector('input[aria-label="市场地址"]').value),'http://127.0.0.1:8787/plugins')
  await clickLabel('.modal','取消')
  await evaluate(() => document.querySelector('.nav-item[href="#/automation"]').click())
  await evaluate(() => document.querySelector('.nav-item[href="#/plugins"]').click())
  await until('battery plugin form', () =>
    location.hash === '#/plugins' &&
    document.querySelector('.plugin-hub input[aria-label="最低电量"]:enabled') &&
    document.querySelector('.plugin-hub input[data-permission="battery.read"]') &&
    document.querySelector('.plugin-hub button[data-plugin-run]') !== null)
  assert.ok(lists > 0)
  await clickLabel('.plugin-hub', '全选在线')
  await until('selected both Android devices', () => document.querySelectorAll('.plugin-hub .devices input:checked').length === 2)
  const initial = await evaluate(() => ({
    min: document.querySelector('.plugin-hub input[aria-label="最低电量"]').value,
    granted: document.querySelector('.plugin-hub input[data-permission="battery.read"]').checked,
    disabled: document.querySelector('.plugin-hub button[data-plugin-run]').disabled,
  }))
  assert.deepEqual(initial, { min: String(manifest.inputs.min.default), granted: false, disabled: true })
  await evaluate(min => {
    document.querySelector('.plugin-hub input[data-permission="battery.read"]').click()
    const field = document.querySelector('.plugin-hub input[aria-label="最低电量"]')
    field.value = String(min)
    field.dispatchEvent(new Event('input', { bubbles: true }))
    field.dispatchEvent(new Event('change', { bubbles: true }))
  }, threshold)
  await until('enabled plugin run', () => !!document.querySelector('.plugin-hub button[data-plugin-run]:enabled'))
  await evaluate(async () => {
    await document.fonts.ready
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
  })
  assert.equal(runs.length, 0, 'Selection or granting permission must not run a plugin')
  const output = path.join(__dirname, '../artifacts/plugins/battery-check.png')
  fs.mkdirSync(path.dirname(output), { recursive: true })
  const image = await win.webContents.capturePage()
  assert.ok(!image.isEmpty())
  fs.writeFileSync(output, image.resize({ width: 1420 }).toPNG())

  await evaluate(() => document.querySelector('.plugin-hub button[data-plugin-run]').click())
  await until('both completed results', () => {
    const text = document.querySelector('[data-plugin-results]')?.textContent || ''
    return text.includes('已完成') && text.includes('82') && text.includes('61')
  })
  const result = await evaluate(() => document.querySelector('[data-plugin-results]').textContent)
  for (const { name } of phones) assert.ok(result.includes(name), 'Missing result for ' + name)
  assert.match(result, /82% · 电量充足/)
  assert.match(result, /61% · 低于设定值/)
  assert.equal(runs.length, 1)
  assert.ok(polls >= 1)
  assert.deepEqual(errors, [])
  console.log('PASS · fixture.invalid · 2 Android devices, explicit grant, plugin.run, status and results')
  console.log(output)
}

app.whenReady().then(main).then(() => app.exit(0), error => {
  console.error(error)
  app.exit(1)
})
