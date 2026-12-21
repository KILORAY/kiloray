'use strict'
const { test } = require('node:test')
const assert = require('node:assert/strict')
const https = require('node:https')
const { EventEmitter } = require('node:events')
const { Readable } = require('node:stream')
const { createMarketAccount } = require('../electron/market-account.cjs')

const origin = 'https://o0o0o0o0o0o0.xyz'
const name = '__Host-KiloCreator='
const cookie = s => name + s.repeat(64)
const proof = s => ({ 'set-cookie': [cookie(s) + '; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=43200'] })
const user = { id: '1'.repeat(32), name: '插件测试' }
const login = { username: 'test.developer', password: 'test fixture only' }
const offer = { id: '2'.repeat(24), name: '读取电池', version: '1.0.0', kind: 'plugin',
  delivery: 'hosted', productId: 'org.example.battery', author: user.name, description: '只读',
  inputs: {}, platforms: ['android'], permissions: ['battery.read'], publisher: '3'.repeat(64),
  mode: 'free', priceCents: 0, days: 0, uses: 0, concurrency: 4, revision: 1 }
const license = { id: offer.id, name: offer.name, mode: 'free', concurrency: 4,
  remaining: 0, expires: 0, active: true, activeLeases: 0 }
const anonymous = { user: null, offers: [offer], licenses: [] }
const approved = { ...anonymous, user, licenses: [license] }
const guestReply = { headers: proof('a'), data: { user: null, csrf: 'b'.repeat(64) } }
const loginReply = { headers: proof('c'), data: { user: { ...user, username: login.username },
  csrf: 'd'.repeat(64), security: { email: 'private@invalid.test' }, items: ['my private submission'] } }
const me = { data: { ...approved, withdrawals: [{}], orders: [{ orderId: 'private' }],
  licenses: [{ ...license, leases: [{ leaseId: 'private' }] }], offers: [{ ...offer, ownerId: 'private' }] } }
const order = { id: offer.id, revision: 1, requestId: 'test-request-1' }
const job = { id: offer.id, platform: 'android', grants: ['battery.read'], params: {} }
const ticketReply = { data: { ticket: 'f'.repeat(64), expiresIn: 300 } }

// Mock only Node's HTTPS boundary. The cookie, origin and body code under test stays intact.
function fixture(t, ...responses) {
  const calls = []
  t.mock.method(https, 'request', (url, options, respond) => {
    const req = new EventEmitter()
    req.end = bytes => {
      calls.push({ url, ...options, body: bytes && JSON.parse(bytes.toString()) })
      const response = responses.shift()
      if (typeof response === 'function') return response(req, reply)
      function reply({ data, headers, raw, status = 200 }) {
        const stream = Readable.from([Buffer.from(raw ?? JSON.stringify(data ?? {}))])
        stream.statusCode = status
        stream.headers = { 'content-type': 'application/json; charset=utf-8', ...headers }
        respond(stream)
      }
      reply(response)
    }
    return req
  })
  t.after(() => {
    for (const { url, method, headers, body, rejectUnauthorized, signal } of calls) {
      assert.ok(url.startsWith(origin + '/api/'))
      assert.equal(headers.Origin, origin)
      assert.equal(rejectUnauthorized, true)
      assert.ok(signal instanceof AbortSignal)
      if (method === 'POST') {
        assert.equal(headers['Content-Type'], 'application/json')
        assert.equal(headers['Content-Length'], Buffer.byteLength(JSON.stringify(body)))
      } else assert.equal(method, 'GET')
    }
    assert.equal(responses.length, 0)
  })
  return { account: createMarketAccount(), calls }
}

test('login rotates cookie and CSRF as a pair, projects private responses and logs out', async t => {
  const { account, calls } = fixture(t, { data: anonymous }, guestReply, loginReply, me,
    ticketReply, { data: { user: null } }, { data: anonymous })
  assert.deepEqual(await account.snapshot(), anonymous)
  assert.deepEqual(await account.login({ ...login, server: 'ignored', cookie: 'ignored' }), approved)
  await assert.rejects(account.login(login), { code: 'CONFLICT' })
  assert.equal(await account.issue(job), ticketReply.data.ticket)
  assert.deepEqual(await account.logout(), anonymous)
  await assert.rejects(account.issue(job), { code: 'LOGIN_REQUIRED' })
  assert.deepEqual(calls.map(c => c.url.slice(origin.length)), [
    '/api/commerce/offers', '/api/creator/auth', '/api/creator/login', '/api/commerce/me',
    '/api/hosted/ticket', '/api/creator/logout', '/api/commerce/offers'
  ])
  assert.deepEqual(calls.map(c => c.headers.Cookie), [
    undefined, undefined, cookie('a'), cookie('c'), cookie('c'), cookie('c'), undefined
  ])
  assert.deepEqual(calls.map(c => c.headers['X-CSRF-Token']), [
    undefined, undefined, guestReply.data.csrf, undefined, loginReply.data.csrf, loginReply.data.csrf, undefined
  ])
  assert.deepEqual(calls[2].body, login)
  assert.deepEqual(calls[4].body, job)
  assert.deepEqual(calls[5].body, {})
})

test('requires a factor when requested, never stores password between login attempts', async t => {
  const { account, calls } = fixture(t, guestReply, { data: { user: null, needsFactor: true } },
    guestReply, { status: 400 }, guestReply, loginReply, me)
  await assert.rejects(account.login(login), { code: 'FACTOR_REQUIRED' })
  await assert.rejects(account.issue(job), { code: 'LOGIN_REQUIRED' })
  await assert.rejects(account.login({ ...login, code: 'wrong' }), { code: 'BAD_FACTOR' })
  await assert.rejects(account.login({ ...login, code: '123456' }), { code: 'BAD_FACTOR' })
  assert.deepEqual(calls.at(-1).body, { ...login, factor: '123456' })
  assert.deepEqual(await account.login({ ...login, code: 'a'.repeat(24) }), approved)
  assert.deepEqual(calls.at(-2).body, { ...login, factor: 'a'.repeat(24) })
})

test('rejects ambiguous cookies, missing csrf, unchanged cookies and malformed responses', async t => {
  const duplicate = [...proof('a')['set-cookie'], ...proof('b')['set-cookie']]
  const { account } = fixture(t, { ...guestReply, headers: { 'set-cookie': duplicate } },
    { ...guestReply, data: { csrf: '' } }, guestReply, { ...loginReply, headers: proof('a') },
    guestReply, loginReply, { data: { licenses: null } }, {})
  for (let attempt = 0; attempt < 4; attempt++) {
    await assert.rejects(account.login(login), { code: 'INVALID_RESPONSE' })
    await assert.rejects(account.issue(job), { code: 'LOGIN_REQUIRED' })
  }
})

test('refuses paid, stale and duplicate orders, submits only current free revisions', async t => {
  const unlicensed = { data: { ...anonymous, licenses: [] } }
  const { account, calls } = fixture(t, guestReply, loginReply, unlicensed,
    { data: { licenses: [], offers: [{ ...offer, mode: 'usage', priceCents: 100 }] } },
    unlicensed, unlicensed, { data: { order: { ...order, amountCents: 0, status: 'paid' } } }, me, me)
  await account.login(login)
  await assert.rejects(account.acquire({ ...order, mode: 'free' }), { code: 'FORBIDDEN' })
  await assert.rejects(account.acquire({ ...order, revision: 2 }), { code: 'CONFLICT' })
  assert.deepEqual(await account.acquire({ ...order, priceCents: 55 }), approved)
  assert.deepEqual(await account.acquire(order), approved)
  assert.deepEqual(calls.filter(c => c.url.endsWith('/order')).map(c => c.body), [order])
})

test('expired login, failed logout and received error text cannot expose account data', async t => {
  const bad = { status: 401, data: { error: login.password } }
  const { account } = fixture(t, guestReply, bad, guestReply, loginReply, me, bad,
    { data: anonymous }, guestReply, loginReply, me, { status: 503 })
  await assert.rejects(account.login(login), e => e.code === 'BAD_CREDENTIALS' && !e.message.includes(login.password))
  await account.login(login)
  assert.deepEqual(await account.snapshot(), anonymous)
  await assert.rejects(account.issue(job), { code: 'LOGIN_REQUIRED' })
  await account.login(login)
  await assert.rejects(account.logout(), { code: 'UNAVAILABLE' })
  await assert.rejects(account.acquire(order), { code: 'LOGIN_REQUIRED' })
})

test('drops an in-flight ticket when its session has logged out', async t => {
  let resolveTicket
  const { account } = fixture(t, guestReply, loginReply, me,
    (_, respond) => { resolveTicket = () => respond(ticketReply) }, {}, { data: anonymous })
  await account.login(login)
  const pending = account.issue(job)
  await account.logout()
  resolveTicket()
  await assert.rejects(pending, { code: 'LOGIN_REQUIRED' })
})

test('rejects malformed data, oversized bodies and redirects without retry', async t => {
  const { account, calls } = fixture(t, guestReply, loginReply, me,
    { headers: { 'content-type': 'text/html' } }, { raw: '{' },
    { headers: { 'content-length': '50000000' } }, { raw: 'x'.repeat(4 * 1024 * 1024 + 1) },
    { data: { ticket: 'invalid' } }, { status: 302, headers: { location: 'https://example.invalid' } })
  await account.login(login)
  await assert.rejects(account.issue({ ...job, params: { text: 'x'.repeat(16384) } }), { code: 'INVALID_INPUT' })
  for (let i = 0; i < 5; i++) await assert.rejects(account.issue(job), { code: 'INVALID_RESPONSE' })
  await assert.rejects(account.issue(job), { code: 'UNAVAILABLE', status: 302 })
  assert.equal(calls.length, 9)
})

test('web runs accept no device grants and neither leak continuations nor replay timed-out starts', async t => {
  const durations = []
  const controller = new AbortController()
  t.mock.method(AbortSignal, 'timeout', ms => { durations.push(ms); return controller.signal })
  const { account, calls } = fixture(t, guestReply, loginReply, me,
    ticketReply, { data: { result: { done: true } } }, ticketReply, { data: { run: 'private', op: 'input' } },
    ticketReply, req => { controller.abort(); req.emit('error', Error(login.password)) })
  await account.login(login)
  await assert.rejects(account.runWeb(job), { code: 'FORBIDDEN' })
  const web = { ...job, grants: [] }
  assert.deepEqual(await account.runWeb(web), { done: true })
  await assert.rejects(account.runWeb(web), { code: 'INVALID_RESPONSE' })
  await assert.rejects(account.runWeb(web), e => e.code === 'TIMEOUT' && !e.message.includes(login.password))
  const starts = calls.filter(c => c.url.endsWith('/start'))
  assert.equal(starts.length, 3)
  assert.equal(durations.filter(ms => ms === 130000).length, 3)
  for (const c of starts) {
    assert.deepEqual(c.body, { ticket: ticketReply.data.ticket, deviceId: 'web' })
    assert.equal(c.headers.Cookie, undefined)
    assert.equal(c.headers['X-CSRF-Token'], undefined)
  }
})

test('catalog metadata has no session, private fields or nested runtime objects', async t => {
  const input = { type: 'integer', label: '采样间隔', default: 2, min: 1, max: 10 }
  const fields = { ...offer, inputs: { interval: { ...input, private: 'private' } } }
  const bad = [
    { description: loginReply.data.csrf },
    { description: cookie('c') },
    { permissions: ['unknown'] },
    { inputs: { interval: { ...input, default: { password: 'private' } } } },
    { inputs: { constructor: input } },
  ]
  const { account } = fixture(t, guestReply, loginReply, me, { data: { ...approved, offers: [fields] } },
    ...bad.map(change => ({ data: { ...approved, offers: [{ ...offer, ...change }] } })))
  await account.login(login)
  assert.deepEqual((await account.snapshot()).offers[0].inputs, { interval: input })
  for (let i = 0; i < bad.length; i++) await assert.rejects(account.snapshot(), { code: 'INVALID_RESPONSE' })
})

test('web results reject reflected credentials, nested continuations and oversized UTF-8', async t => {
  const digest = '5'.repeat(64)
  const unsafe = [
    { log: ['reflected ' + ticketReply.data.ticket.toUpperCase()] },
    { [ticketReply.data.ticket]: 'property' },
    { details: { run: digest } },
    { log: loginReply.data.csrf },
    { log: cookie('c') },
    '中'.repeat(1500),
    'x'.repeat(9000)
  ]
  const { account } = fixture(t, guestReply, loginReply, me,
    ...unsafe.flatMap(result => [ticketReply, { data: { result } }]),
    ticketReply, { data: { result: { screenshotHash: digest } } })
  await account.login(login)
  const args = { ...job, grants: [] }
  for (let i = 0; i < unsafe.length; i++) await assert.rejects(account.runWeb(args), { code: 'INVALID_RESPONSE' })
  assert.deepEqual(await account.runWeb(args), { screenshotHash: digest })
})
