'use strict'

// Main process only. No Chromium cookie jar, profile files or configurable upstream.
const https = require('node:https')
const origin = 'https://o0o0o0o0o0o0.xyz'
const isRecord = x => x !== null && typeof x === 'object' && !Array.isArray(x)
const matches = (value, pattern) => typeof value === 'string' && pattern.test(value)
const token = x => matches(x, /^[a-f0-9]{64}$/)
const workId = x => matches(x, /^[a-f0-9]{24}$/)

const messages = {
  LOGIN_REQUIRED: '请登录插件市场',
  BAD_CREDENTIALS: '账号或密码错误',
  FACTOR_REQUIRED: '请输入动态码或恢复码',
  BAD_FACTOR: '动态码或恢复码无效',
  INVALID_INPUT: '请检查输入内容',
  FORBIDDEN: '请检查账号和插件授权',
  UNAVAILABLE: '插件市场暂时不可用',
  CONFLICT: '状态已更新，请刷新后重试',
  RATE_LIMIT: '请求过于频繁，请稍后再试',
  NETWORK: '无法连接插件市场',
  TIMEOUT: '连接插件市场超时',
  INVALID_RESPONSE: '插件市场返回异常'
}

const isMarketError = code => typeof code === 'string' && Object.hasOwn(messages, code)

function failure(code, status) {
  return Object.assign(new Error(messages[code]), { code, status })
}

function check(ok, code = 'INVALID_RESPONSE') {
  if (!ok) throw failure(code)
}

function refused(path, status, body) {
  const codes = { 400: 'INVALID_INPUT', 401: 'LOGIN_REQUIRED', 403: 'FORBIDDEN',
    409: 'CONFLICT', 413: 'INVALID_INPUT', 429: 'RATE_LIMIT' }
  if (path === '/api/creator/login') {
    if (status === 401) return failure('BAD_CREDENTIALS', status)
    if (status === 400 && body.factor) return failure('BAD_FACTOR', status)
  }
  return failure(codes[status] || 'UNAVAILABLE', status)
}

// Re-encode before sending a result over IPC. Preserve valid screenshot hashes,
// but never accept a reflected ticket, bridge key or a wire-level continuation.
function publicResult(value, secrets = []) {
  let text
  try {
    text = JSON.stringify(value, (key, item) => {
      if (typeof item === 'number') check(Number.isFinite(item))
      if (/^(?:ticket|run|csrf|session|token|authorization|cookie)$/i.test(key)) {
        check(typeof item !== 'string' || !/[0-9a-f]{64}/i.test(item))
      }
      return item
    })
  } catch { throw failure('INVALID_RESPONSE') }
  check(text !== undefined && Buffer.byteLength(text) <= 4096)
  const lower = text.toLowerCase()
  check(!secrets.some(secret => secret && lower.includes(secret.toLowerCase())))
  return JSON.parse(text)
}

// Cookie and CSRF proof must rotate together at login. Ignore unrelated cookies.
function credentials(headers, data) {
  const entries = (headers['set-cookie'] || []).filter(s => s.startsWith('__Host-KiloCreator='))
  check(entries.length === 1 && token(data.csrf))
  const [cookie, ...attrs] = entries[0].split(/;\s*/)
  check(/^__Host-KiloCreator=[0-9a-f]{64}$/.test(cookie) && attrs.includes('Secure') &&
    attrs.includes('HttpOnly') && attrs.includes('Path=/') && !attrs.some(a => /^domain=/i.test(a)))
  return { cookie, csrf: data.csrf }
}

function request(path, auth, body) {
  const maxResponse = path.startsWith('/api/hosted/') ? 8192 : 4 * 1024 * 1024
  const headers = { Accept: 'application/json', Origin: origin, 'User-Agent': 'KILORAY Desktop' }
  if (auth) headers.Cookie = auth.cookie
  let bytes
  if (body) {
    try { bytes = Buffer.from(JSON.stringify(body)) } catch { throw failure('INVALID_INPUT') }
    check(bytes.length <= (path === '/api/hosted/ticket' ? 16384 : 4096), 'INVALID_INPUT')
    headers['Content-Type'] = 'application/json'
    headers['Content-Length'] = bytes.length
    if (auth) headers['X-CSRF-Token'] = auth.csrf
  }
  return new Promise((resolve, reject) => {
    // Bound DNS, connection and the full response, including a slow body.
    const signal = AbortSignal.timeout(path === '/api/hosted/start' ? 130000 : 20000)
    const failed = () => reject(failure(signal.aborted ? 'TIMEOUT' : 'NETWORK'))
    try {
      const req = https.request(origin + path, {
        method: body ? 'POST' : 'GET', headers, signal, rejectUnauthorized: true
      }, res => {
        res.on('error', failed)
        if (res.statusCode !== 200) {
          // Never follow redirects or pass through text that may contain sensitive fields.
          reject(refused(path, res.statusCode, body))
          return res.destroy()
        }
        const chunks = []
        let size = 0
        function invalid() {
          reject(failure('INVALID_RESPONSE'))
          res.destroy()
        }
        if (!/^application\/json(?:;|$)/i.test(res.headers['content-type'] || '') ||
            Number(res.headers['content-length']) > maxResponse) return invalid()
        res.on('data', chunk => {
          size += chunk.length
          if (size > maxResponse) return invalid()
          chunks.push(chunk)
        })
        res.on('end', () => {
          try {
            const data = JSON.parse(Buffer.concat(chunks).toString('utf8'))
            if (!isRecord(data)) return invalid()
            resolve({ data, headers: res.headers })
          } catch { invalid() }
        })
      })
      req.on('error', failed)
      req.end(bytes)
    } catch { failed() }
  })
}

// Drop fields outside the SDK input schema, including anything nested under
// an otherwise public offer. Only primitive defaults belong in the renderer.
function publicInputs(inputs) {
  const fields = Object.entries(inputs)
  check(fields.length <= 32)
  return Object.fromEntries(fields.map(([key, spec]) => {
    check(/^[a-zA-Z][a-zA-Z0-9_]{0,63}$/.test(key) && !(key in Object.prototype) && key !== 'prototype' &&
      isRecord(spec) && typeof spec.label === 'string' && spec.label.length <= 160)
    const { type, label, default: initial, min, max } = spec
    if (type === 'integer') {
      check(Number.isSafeInteger(min) && Number.isSafeInteger(max) && Number.isSafeInteger(initial) &&
        min <= initial && initial <= max)
      return [key, { type, label, default: initial, min, max }]
    }
    check((type === 'boolean' && typeof initial === 'boolean') ||
      (type === 'string' && typeof initial === 'string' && initial.length <= 4096))
    return [key, { type, label, default: initial }]
  }))
}

const isPlan = x => ['free', 'permanent', 'subscription', 'usage'].includes(x)
const count = n => Number.isSafeInteger(n) && n >= 0
const permissionsV1 = new Set(['battery.read', 'screen.hash', 'screen.read', 'input.touch', 'input.key', 'input.text', 'app.open'])

// /commerce/me also contains private ledger, payment and per-device lease details.
// Project only the same public offer fields and aggregate license data we display.
function view(auth, data) {
  check(Array.isArray(data.offers) && (!auth || Array.isArray(data.licenses)))
  const offers = data.offers.map(item => {
    check(isRecord(item) && workId(item.id) && item.delivery === 'hosted' && item.kind === 'plugin' &&
      token(item.publisher) && isRecord(item.inputs) && Array.isArray(item.permissions) &&
      Array.isArray(item.platforms) && Number.isSafeInteger(item.revision) && item.revision > 0 &&
      Number.isSafeInteger(item.concurrency) && item.concurrency > 0)
    const { id, name, version, kind, delivery, productId, author, description, inputs, platforms,
      permissions, publisher, mode, priceCents, days, uses, concurrency, revision } = item
    check([name, version, productId, author, description].every(field => typeof field === 'string') &&
      name.length <= 160 && version.length <= 64 && productId.length <= 128 &&
      author.length <= 120 && description.length <= 2000 &&
      permissions.length <= permissionsV1.size && permissions.every(p => permissionsV1.has(p)) &&
      new Set(permissions).size === permissions.length && platforms.length >= 1 && platforms.length <= 2 &&
      platforms.every(p => p === 'android' || p === 'ios') && isPlan(mode) && [days, uses, priceCents].every(count))
    return { id, name, version, kind, delivery, productId, author, description, inputs: publicInputs(inputs),
      platforms, permissions, publisher, mode, priceCents, days, uses, concurrency, revision }
  })
  const licenses = (auth ? data.licenses : []).map(row => {
    check(isRecord(row) && workId(row.id) && typeof row.active === 'boolean' &&
      Number.isSafeInteger(row.concurrency) && row.concurrency > 0 &&
      Number.isSafeInteger(row.activeLeases) && row.activeLeases >= 0)
    const { id, name, mode, concurrency, remaining, expires, active, activeLeases } = row
    check(typeof name === 'string' && name.length <= 160 && isPlan(mode) && count(remaining) && count(expires))
    return { id, name, mode, concurrency, remaining, expires, active, activeLeases }
  })
  const result = { user: auth ? { ...auth.user } : null, offers, licenses }
  if (auth) {
    const text = JSON.stringify(result).toLowerCase()
    check(!text.includes(auth.csrf) && !text.includes(auth.cookie.split('=')[1]))
  }
  return result
}

function createMarketAccount() {
  let session = null
  let changing = false

  function signedIn() {
    check(session, 'LOGIN_REQUIRED')
    return session
  }

  async function authorized(auth, path, body) {
    check(auth === session, 'LOGIN_REQUIRED')
    try {
      const { data } = await request(path, auth, body)
      // A pending request must not hand a previous account's ticket to a later session.
      check(auth === session, 'LOGIN_REQUIRED')
      return data
    } catch (err) {
      if (err.code === 'LOGIN_REQUIRED' && session === auth) session = null
      throw err
    }
  }

  async function snapshot() {
    if (session) {
      const auth = session
      try { return view(auth, await authorized(auth, '/api/commerce/me')) }
      catch (err) { if (err.code !== 'LOGIN_REQUIRED' || session) throw err }
    }
    return view(null, (await request('/api/commerce/offers')).data)
  }

  async function login(fields) {
    check(!changing && !session, 'CONFLICT')
    check(isRecord(fields), 'INVALID_INPUT')
    const { username, password, code } = fields
    check(matches(username, /^[A-Za-z0-9][A-Za-z0-9._-]{2,39}$/) && typeof password === 'string' &&
      password.length <= 256 && [...password.trim()].length >= 10 && [...password].length <= 128 &&
      !/[\ud800-\udfff]/u.test(password), 'BAD_CREDENTIALS')
    const form = { username, password }
    if (code != null && code !== '') {
      check(matches(code, /^(?:[0-9]{6}|[a-fA-F0-9]{24})$/), 'BAD_FACTOR')
      form.factor = code
    }
    changing = true
    try {
      const proof = await request('/api/creator/auth')
      const guest = credentials(proof.headers, proof.data)
      const { data, headers } = await request('/api/creator/login', guest, form)
      if (data.needsFactor === true) throw failure('FACTOR_REQUIRED')
      const auth = credentials(headers, data)
      check(auth.cookie !== guest.cookie && matches(data.user?.id, /^[0-9a-f]{32}$/) &&
        typeof data.user.name === 'string' && data.user.name.length > 0 && data.user.name.length <= 120)
      auth.user = { id: data.user.id, name: data.user.name }
      try {
        const state = view(auth, (await request('/api/commerce/me', auth)).data)
        session = auth
        return state
      } catch (err) {
        await request('/api/creator/logout', auth, {}).catch(() => {})
        throw err
      }
    } finally { changing = false }
  }

  async function logout() {
    check(!changing, 'CONFLICT')
    const previous = session
    session = null
    changing = true
    try {
      if (previous) {
        try { await request('/api/creator/logout', previous, {}) }
        catch (err) { if (err.code !== 'LOGIN_REQUIRED') throw err }
      }
      return await snapshot()
    } finally { changing = false }
  }

  async function acquire(fields) {
    const auth = signedIn()
    check(isRecord(fields), 'INVALID_INPUT')
    const { id, revision, requestId } = fields
    check(workId(id) && Number.isSafeInteger(revision) && revision > 0 &&
      matches(requestId, /^[A-Za-z0-9_.:-]{8,96}$/), 'INVALID_INPUT')
    // Check the current server price. /order atomically enforces that exact revision.
    const state = view(auth, await authorized(auth, '/api/commerce/me'))
    const offer = state.offers.find(item => item.id === id)
    check(offer && offer.revision === revision, 'CONFLICT')
    check(offer.mode === 'free' && offer.priceCents === 0, 'FORBIDDEN')
    if (state.licenses.some(item => item.id === id && item.active)) return state
    const { order } = await authorized(auth, '/api/commerce/order', { id, revision, requestId })
    check(order?.id === id && order.amountCents === 0 && order.status === 'paid')
    return view(auth, await authorized(auth, '/api/commerce/me'))
  }

  async function issue(fields) {
    const auth = signedIn()
    check(isRecord(fields), 'INVALID_INPUT')
    const { id, platform, grants, params } = fields
    check(workId(id) && ['android', 'ios'].includes(platform) && isRecord(params) &&
      Array.isArray(grants) && grants.every(g => typeof g === 'string'), 'INVALID_INPUT')
    const data = await authorized(auth, '/api/hosted/ticket', { id, platform, grants, params })
    check(token(data.ticket) && data.expiresIn === 300)
    return data.ticket
  }

  async function runWeb(fields) {
    const auth = signedIn()
    check(Array.isArray(fields?.grants) && fields.grants.length === 0, 'FORBIDDEN')
    const ticket = await issue(fields)
    check(session === auth, 'LOGIN_REQUIRED')
    // /start consumes the ticket. Do not retry an ambiguous result.
    const { data } = await request('/api/hosted/start', null, { ticket, deviceId: 'web' })
    check(session === auth, 'LOGIN_REQUIRED')
    check(Object.hasOwn(data, 'result') && Object.keys(data).length === 1)
    return publicResult(data.result, [ticket, auth.csrf, auth.cookie.split('=')[1]])
  }

  return { login, logout, snapshot, acquire, issue, runWeb }
}

module.exports = { createMarketAccount, isMarketError, publicResult }
