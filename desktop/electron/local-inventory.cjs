// The local address book is independent of every host. Imported addresses are
// inert metadata. Never resolve them or return their paths and queries over IPC.
const fs = require('node:fs')
const path = require('node:path')
const { createHash, randomUUID } = require('node:crypto')

class Invalid extends Error {
  constructor(code, message) { super(message); this.code = code }
}

function address(value, line) {
  const invalid = () => { throw new Invalid(400, `第 ${line} 行 API 地址无效`) }
  const authority = /^https?:\/\/([^/?#]+)/i.exec(value)?.[1]
  if (!authority || value.length > 8192 || authority.includes('@') || authority.endsWith(':')
    || /[\s\p{Cc}\\"]|%(?![a-f\d]{2})/iu.test(value)) invalid()
  let url
  try { url = new URL(value) } catch { invalid() }
  if (url.port === '0' || url.username || url.password) invalid()
  if (!url.hostname.startsWith('[')) {
    url.hostname = url.hostname.replace(/\.$/, '')
    if (url.hostname.length > 253 || url.hostname.split('.').some(label =>
      !/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(label))) invalid()
  }
  url.hash = ''
  return url
}

function text(value) { return typeof value === 'string' ? value.trim() : '' }

function inventory(data, body) {
  if (data?.version !== 1 || !Array.isArray(data.numbers) || !Array.isArray(data.emails)) throw Error()
  const phones = new Map(), endpoints = new Set(), ids = new Set()
  const numbers = []
  function add(row, index, stored) {
    const line = index + 1
    const phone = (Number.isSafeInteger(row?.phone) && row.phone > 0 ? String(row.phone) : text(row?.phone))
      .replace(/[ ()\u00a0\u3000-]/g, '')
    if (!/^\+?\d{5,15}$/.test(phone)) throw new Invalid(400, `第 ${line} 行号码无效`)
    const key = phone.replace(/^\+/, '')
    const apiUrl = text(row.apiUrl)
    const url = address(apiUrl, line)
    if (!stored && phones.get(key) === url.href) return
    if (phones.has(key) || endpoints.has(url.href)) throw new Invalid(409, `第 ${line} 行号码或 API 已关联`)
    const id = stored ? row.id : 'NUM' + randomUUID()
    if (!text(id) || ids.has(id)) throw Error()
    ids.add(id)
    phones.set(key, url.href)
    endpoints.add(url.href)
    const country = text(row.country), group = text(row.group)
    if (!stored) data.numbers.push({ id, phone, apiUrl, group, country })
    numbers.push({ id, phone, apiHost: url.hostname, apiHint: createHash('sha256').update(apiUrl).digest('hex').slice(0, 8),
      group, country, status: 'idle' })
  }

  const DOMAIN_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/

  function parseDomains(input, line) {
    const raw = Array.isArray(input) ? input : text(input).split(/[\s,;，；]+/)
    const out = [], seen = new Set()
    for (const item of raw) {
      const d = text(item).toLowerCase().replace(/^@+/, '').replace(/\/+$/, '')
      if (!d || seen.has(d)) continue
      if (!DOMAIN_RE.test(d)) throw new Invalid(400, `第 ${line} 行接码域名无效：${d}`)
      seen.add(d)
      out.push(d)
    }
    return out
  }

  function emails(rows) {
    return Array.from(rows, (row, index) => {
      const line = index + 1
      // Support Cloudflare Worker email OTP node objects alongside legacy plain email entries
      if (row && typeof row === 'object' && ('endpoint' in row || 'domains' in row || 'apiToken' in row)) {
        const id = text(row.id) || ('CFM' + randomUUID())
        const name = text(row.name) || `CF节点 ${line}`
        const enabled = row.enabled !== false
        const domains = parseDomains(row.domains ?? row.domain ?? [], line)
        const endpoint = text(row.endpoint).replace(/\/+$/, '')
        const apiToken = text(row.apiToken)
        if (endpoint) address(endpoint, line)
        if (enabled && (!domains.length || !endpoint || !apiToken)) {
          throw new Invalid(400, `第 ${line} 行 CF 邮箱节点请填完整域名、Worker 地址和 API Token`)
        }
        return { id, name, domains, endpoint, apiToken, enabled, group: text(row.group) }
      }
      const email = text(row?.email)
      if (!/^[^\s:@,;<>]+@[^\s:@,;<>]+$/u.test(email)) throw new Invalid(400, `第 ${line} 行邮箱地址无效`)
      const rec = { email, group: text(row.group) }
      if (row.enabled === false) rec.enabled = false
      return rec
    })
  }
  // Validate the existing file completely before applying even an unrelated edit.
  try {
    data.numbers.forEach((row, i) => add(row, i, true))
    data.emails = emails(data.emails)
  } catch { throw Error() }

  if (body != null) {
    if (typeof body !== 'object' || Array.isArray(body) || Object.keys(body).length !== 1)
      throw new Invalid(400, '每次只能提交一项操作')
    if (Array.isArray(body.numberImports) && body.numberImports.length) {
      if (Buffer.byteLength(JSON.stringify(body)) > 1024 * 1024) throw new Invalid(400, '数据超过 1 MB')
      for (const [i, row] of body.numberImports.entries()) add(row, i, false)
    } else if (text(body.numberRemoveId)) {
      const index = numbers.findIndex(n => n.id === body.numberRemoveId)
      if (index < 0) throw new Invalid(409, '号码不存在，请刷新列表')
      numbers.splice(index, 1)
      data.numbers.splice(index, 1)
    } else if (Array.isArray(body.emails)) {
      data.emails = emails(body.emails)
    } else throw new Invalid(400, '提交内容无效')
  }
  return { numberApiVersion: 1, numbers, emails: data.emails }
}

function write(file, encrypted) {
  if (!Buffer.isBuffer(encrypted) || !encrypted.length) throw Error()
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 })
  const temp = file + '.' + randomUUID()
  try {
    fs.writeFileSync(temp, encrypted, { flag: 'wx', mode: 0o600 })
    fs.renameSync(temp, file)
  } finally {
    fs.rmSync(temp, { force: true })
  }
}

function createLocalInventory({ file, safeStorage }) {
  return body => {
    try {
      let raw
      try { raw = fs.readFileSync(file) } catch (error) {
        if (error.code !== 'ENOENT') throw error
      }
      if (raw || body != null) {
        const backend = safeStorage?.getSelectedStorageBackend?.()
        if (!safeStorage?.isEncryptionAvailable?.() || backend === 'basic_text' || backend === 'unknown')
          return { code: 503, msg: '系统加密存储不可用' }
      }
      const stored = raw ? safeStorage.decryptString(raw) : undefined
      const data = raw ? JSON.parse(stored) : { version: 1, numbers: [], emails: [] }
      const result = inventory(data, body)
      if (body != null) {
        const updated = JSON.stringify(data)
        if (updated !== stored) write(file, safeStorage.encryptString(updated))
      }
      return { code: 200, data: result }
    } catch (error) {
      if (error instanceof Invalid) return { code: error.code, msg: error.message }
      return { code: 500, msg: '本机资源池读写失败，已保留原文件' }
    }
  }
}

function registerWorkspaceInventory({ ipcMain, getMainWindow, url, file, safeStorage }) {
  const inventory = createLocalInventory({ file, safeStorage })
  ipcMain.handle('workspace:inventory', (event, change) => {
    const main = getMainWindow()
    // Vue accepts /resources and /resources/ with an optional query. Keep the exact document and frame checks.
    const location = event.senderFrame?.url || ''
    if (!main || main.isDestroyed() || event.sender !== main.webContents || !event.senderFrame ||
        event.senderFrame !== event.sender.mainFrame || !location.startsWith(url) ||
        !/^\/?(?:\?.*)?$/.test(location.slice(url.length))) {
      throw Error('仅资源池可访问工作空间资源')
    }
    return inventory(change)
  })
}

module.exports = { createLocalInventory, registerWorkspaceInventory }
