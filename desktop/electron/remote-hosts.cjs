'use strict'
const crypto = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')
const http = require('node:http')
const https = require('node:https')
const tls = require('node:tls')
const { pipeline } = require('node:stream/promises')
const { streamPath, forward, upgrade, fail, reject } = require('./secure-transport.cjs')

const alias = /^[a-f0-9]{32}\.kiloray\.invalid$/
function parsePair(code) {
  if (typeof code !== 'string' || code.length > 4096 || !/^kiloray1\.[\w-]+$/.test(code)) throw Error('配对码格式不正确')
  try {
    const { host, port, cert, token } = JSON.parse(Buffer.from(code.slice(9), 'base64url').toString())
    if (typeof host !== 'string' || !/^[a-z0-9.-]{1,253}$/.test(host) || host.endsWith('.kiloray.invalid') ||
        !Number.isInteger(port) || port < 1024 || port > 65535 || typeof token !== 'string' ||
        !/^[\w-]{43}$/.test(token) || typeof cert !== 'string') throw Error()
    const certificate = new crypto.X509Certificate(cert)
    if (certificate.ca || cert.trim() !== certificate.toString().trim()) throw Error()
    return {
      name: host, auth: token,
      options: { hostname: host, port, ca: cert, minVersion: 'TLSv1.2', rejectUnauthorized: true,
        checkServerIdentity(name, peer) {
          if (peer.fingerprint256 !== certificate.fingerprint256) return Error('主机证书不一致')
          return tls.checkServerIdentity(name, peer)
        }
      }
    }
  } catch { throw Error('配对码无效，请重新复制') }
}

function readRemote(target, pathname, timeout = 12000) {
  return new Promise((resolve, reject) => {
    const req = https.get({ ...target.options, path: pathname, agent: false, signal: AbortSignal.timeout(timeout),
      headers: { Authorization: 'Bearer ' + target.auth } }, res => {
      if (res.statusCode === 200) return resolve(res)
      res.destroy()
      reject(Error(res.statusCode === 401 ? '配对码已失效' : '公网服务未就绪'))
    })
    req.on('error', () => reject(Error('无法建立加密连接，请检查主机地址、端口和证书')))
  })
}

async function identify(target) {
  const response = await readRemote(target, '/v1/get_hardware_cfg')
  let data = ''
  for await (const chunk of response.setEncoding('utf8')) {
    data += chunk
    if (data.length > 1024 * 1024) throw Error('主机信息过大')
  }
  const result = JSON.parse(data)
  const id = result?.data?.node_id
  if (result.code !== 200 || typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) throw Error('主机身份无效')
  return id
}

// Browser clients never receive the reusable credential or decide the destination.
// A fresh loopback capability belongs to one host and expires on deletion or exit.
async function bridge(target) {
  const key = '/' + crypto.randomBytes(32).toString('hex')
  const peers = new Set()
  let authority
  function route(req) {
    if (req.headers.host !== authority || !req.url.startsWith(key + '/') ||
        ![undefined, 'null', 'file://'].includes(req.headers.origin)) return ''
    return req.url.slice(key.length)
  }
  const server = http.createServer({ requestTimeout: 900000 }, (req, res) => {
    const url = route(req)
    if (!url) return fail(res, 403)
    forward(req, res, target, url)
  })
  server.on('connection', socket => {
    peers.add(socket)
    socket.once('close', () => peers.delete(socket))
  })
  server.on('upgrade', (req, socket, head) => {
    socket.on('error', () => socket.destroy())
    const url = route(req)
    if (!streamPath.test(url)) return reject(socket, 403)
    upgrade(req, socket, head, target, url)
  })
  await new Promise((resolve, reject) => {
    server.on('error', reject)
    server.listen(0, '127.0.0.1', resolve)
  })
  authority = '127.0.0.1:' + server.address().port
  return { base: 'http://' + authority + key, target, close() {
    server.close()
    for (const socket of peers) socket.destroy()
  } }
}

function registry(directory, safeStorage) {
  const active = new Map()
  const filename = ip => path.join(directory, ip + '.bin')
  function checkStorage() {
    if (!safeStorage.isEncryptionAvailable() ||
        (process.platform === 'linux' && safeStorage.getSelectedStorageBackend?.() === 'basic_text')) {
      throw Error('系统钥匙串不可用，无法安全保存配对码')
    }
  }
  async function pair(input, saveHost, discovered) {
    const code = typeof input === 'string' ? input.trim() : ''
    const target = parsePair(code)
    if (discovered) {
      const digest = new crypto.X509Certificate(target.options.ca).fingerprint256.replaceAll(':', '').toLowerCase()
      if (discovered.ip !== target.name || discovered.port !== target.options.port ||
          discovered.fingerprint !== digest) throw Error('配对码与扫描结果不符，请重新扫描')
    }
    const nodeId = await identify(target)
    checkStorage()
    const ip = nodeId + '.kiloray.invalid'
    const record = { ip, nodeId, port: target.options.port, name: target.name }
    const connection = await bridge(target)
    const temp = filename(ip) + '.' + crypto.randomUUID()
    const previous = temp + '.previous'
    try {
      fs.mkdirSync(directory, { recursive: true, mode: 0o700 })
      fs.writeFileSync(temp, safeStorage.encryptString(JSON.stringify({ ip, code })), { flag: 'wx', mode: 0o600 })
      // Startup enrollment writes the catalog synchronously. Keep the old
      // sealed credential and bridge until this host is safely recorded.
      const replacing = saveHost && fs.existsSync(filename(ip))
      if (replacing) fs.linkSync(filename(ip), previous)
      fs.renameSync(temp, filename(ip))
      try {
        saveHost?.(record)
      } catch (error) {
        if (replacing) fs.renameSync(previous, filename(ip))
        else fs.unlinkSync(filename(ip))
        throw error
      }
      active.get(ip)?.close()
      active.set(ip, connection)
    } catch (e) {
      connection.close()
      fs.rmSync(temp, { force: true })
      throw Error('无法保存配对信息')
    } finally {
      fs.rmSync(previous, { force: true })
    }
    return record
  }
  async function restore(hosts) {
    for (const { ip } of hosts) {
      if (!alias.test(ip) || active.has(ip)) continue
      try {
        checkStorage()
        const stored = JSON.parse(safeStorage.decryptString(fs.readFileSync(filename(ip))))
        if (stored.ip !== ip) continue
        const target = parsePair(stored.code)
        active.set(ip, await bridge(target))
      } catch { /* Locked keychain or removed pairing: stay offline. Never fall back to plaintext. */ }
    }
  }
  function reconcile(before, after) {
    for (const { ip } of before) {
      if (!alias.test(ip) || after.some(h => h.ip === ip)) continue
      active.get(ip)?.close()
      active.delete(ip)
      fs.rmSync(filename(ip), { force: true })
    }
  }
  function close() {
    for (const item of active.values()) item.close()
    active.clear()
  }
  return { pair, restore, reconcile, close, lookup: ip => active.get(ip) }
}

function registerRemoteHosts({ app, ipcMain, safeStorage, dialog, appUrl, getMainWindow, getPhones }) {
  const hosts = registry(path.join(app.getPath('userData'), 'remote-hosts'), safeStorage)
  function trusted(event, mainOnly = false) {
    const main = getMainWindow()
    const mainSender = main && !main.isDestroyed() && main.webContents === event.sender
    const phone = !mainOnly && [...getPhones()].some(win => !win.isDestroyed() && win.webContents === event.sender)
    return (mainSender || phone) && event.senderFrame === event.sender.mainFrame &&
      event.senderFrame.url.startsWith(appUrl() + '#/')
  }
  ipcMain.on('remote:base', (event, ip) => {
    event.returnValue = trusted(event) && typeof ip === 'string' ? hosts.lookup(ip)?.base || null : null
  })
  ipcMain.handle('remote:pair', async (event, code, discovered) => {
    if (!trusted(event, true)) throw Error('仅主窗口可配对')
    return hosts.pair(code, undefined, discovered)
  })
  ipcMain.handle('remote:installer', async event => {
    if (!trusted(event, true)) throw Error('仅主窗口可导出安装包')
    const name = 'kiloray-linux.run'
    const source = app.isPackaged ? path.join(process.resourcesPath, name)
      : path.join(__dirname, '../artifacts/linux', name)
    if (!fs.existsSync(source)) throw Error('当前版本未附带 Linux 安装包')
    const result = await dialog.showSaveDialog(getMainWindow(), { defaultPath: name })
    if (result.canceled || !result.filePath) return { saved: false }
    if (result.filePath !== source) await fs.promises.copyFile(source, result.filePath)
    return { saved: true }
  })
  ipcMain.handle('remote:backup', async (event, ip, id) => {
    if (!trusted(event, true) || !hosts.lookup(ip) || !/^KILO[A-F0-9]{20}$/.test(id)) throw Error('无效的备份目标')
    const selected = await dialog.showSaveDialog(getMainWindow(), { defaultPath: id + '.tar' })
    if (selected.canceled || !selected.filePath) return { saved: false }
    const file = selected.filePath
    const temp = file + '.' + crypto.randomUUID() + '.tmp'
    try {
      const response = await readRemote(hosts.lookup(ip).target, '/backup/export?db_id=' + id, 900000)
      if (response.headers['content-type'] !== 'application/octet-stream') {
        response.destroy()
        throw Error('备份未生成')
      }
      await pipeline(response, fs.createWriteStream(temp, { mode: 0o600, flags: 'wx' }))
      if (!response.complete || !fs.statSync(temp).size) throw Error('备份传输未完成')
      fs.renameSync(temp, file)
      return { saved: true }
    } finally { fs.rmSync(temp, { force: true }) }
  })
  app.once('before-quit', hosts.close)
  return hosts
}
module.exports = { registerRemoteHosts, parsePair, registry, bridge, identify }
