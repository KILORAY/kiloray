'use strict'
const { test } = require('node:test')
const assert = require('node:assert/strict')
const { setImmediate: tick } = require('node:timers/promises')
const { registerMarket } = require('../electron/market-ipc.cjs')

const appUrl = route => 'file:///fixture/index.html#' + route
const ip = 'a'.repeat(32) + '.kiloray.invalid'
const offer = {
  id: '1'.repeat(24), productId: 'app.example.battery', name: '只读巡检', version: '1.0.0',
  revision: 3, publisher: '2'.repeat(64), permissions: ['battery.read'],
  platforms: ['android'], delivery: 'hosted', mode: 'free'
}
const license = { id: offer.id, mode: offer.mode, active: true, concurrency: 1, activeLeases: 0 }
const device = n => ({ ip, device: 'KILO' + String(n).padStart(20, '0'), name: '设备 ' + n })
const request = {
  id: offer.id, productId: offer.productId, version: offer.version, publisher: offer.publisher,
  revision: offer.revision, grants: offer.permissions, params: { tag: 'private-parameter' }, devices: [device(1)]
}
const ok = value => ({ ok: true, value })
const denied = code => ({ ok: false, code })
const error = code => Object.assign(Error('private upstream details'), { code })
function gate() {
  let release
  const pending = new Promise(resolve => { release = resolve })
  return { pending, release }
}

function fixture(t, overrides = {}) {
  const handlers = new Map()
  const ipcMain = { handle(name, fn) {
    assert.equal(handlers.has(name), false)
    handlers.set(name, fn)
  } }
  const senderFrame = { url: appUrl('/plugins') }
  const sender = { mainFrame: senderFrame }
  const main = { webContents: sender }
  const bridge = { base: 'http://127.0.0.1:12220/' + 'b'.repeat(64) }
  let user = { id: 'alice' }
  const state = () => ({ user, offers: [offer], licenses: user?.id === 'alice' ? [license] : [] })
  // No real keychain, network, Electron windows or persistent user data.
  const account = {
    snapshot: async () => state(),
    login: async ({ username }) => { user = { id: username }; return state() },
    logout: async () => { user = null; return state() },
    acquire: async () => state(),
    issue: async () => 'c'.repeat(64),
    ...overrides
  }
  for (const key of Object.keys(account)) t.mock.method(account, key)
  const fetch = t.mock.method(globalThis, 'fetch', async (_, options) => {
    const { id } = JSON.parse(options.body)
    return Response.json({ code: 200, data: {
      id, status: 'success', step: 'battery', calls: 1, result: { percent: 82 }
    } })
  })
  const lookup = t.mock.fn(key => key === ip ? bridge : null)
  const { shutdown } = registerMarket({ ipcMain, appUrl, getMainWindow: () => main, lookup, account })
  assert.deepEqual([...handlers.keys()], ['market:desktop'])
  const invoke = (action, payload, event = { sender, senderFrame }) =>
    handlers.get('market:desktop')(event, action, payload)
  return { sender, senderFrame, invoke, account, fetch, lookup, shutdown }
}

test('only the current main window on the plugins route can use any market IPC method', async t => {
  const { sender, senderFrame, invoke, account, lookup } = fixture(t)
  const other = { mainFrame: { url: senderFrame.url } }
  const forbidden = [
    { sender, senderFrame: null },
    { sender, senderFrame: { ...senderFrame } },
    { sender: other, senderFrame: other.mainFrame }
  ]
  for (const event of forbidden) {
    for (const action of ['status', 'cancel', 'snapshot', 'login', 'logout', 'acquire', 'start', 'clear']) {
      assert.deepEqual(await invoke(action, request, event), denied('FORBIDDEN'))
    }
  }
  for (const url of [appUrl('/cloud'), appUrl('/phone'), appUrl('/plugins2'), appUrl('/plugins/admin'),
    'https://fixture.invalid/index.html#/plugins']) {
    senderFrame.url = url
    assert.deepEqual(await invoke('start', request), denied('FORBIDDEN'))
  }
  assert.ok(Object.values(account).every(method => method.mock.callCount() === 0))
  assert.equal(lookup.mock.callCount(), 0)
  senderFrame.url = appUrl('/plugins?tab=market')
  assert.deepEqual(await invoke('status'), ok(null))
  assert.equal((await invoke('snapshot')).value.user.id, 'alice')
})

test('IPC actions are explicit; renderer cannot request raw tickets, host calls or session internals', async t => {
  const { invoke, account, fetch, lookup } = fixture(t)
  for (const action of ['issue', 'runWeb', 'hosted.run', 'shutdown', 'request', 'constructor', null, ['start']]) {
    assert.deepEqual(await invoke(action, request), denied('INVALID_INPUT'))
  }
  assert.ok(Object.values(account).every(method => method.mock.callCount() === 0))
  assert.equal(fetch.mock.callCount() + lookup.mock.callCount(), 0)
  assert.deepEqual(await invoke('start', { ...request, grants: [] }), denied('FORBIDDEN'))
  assert.deepEqual(await invoke('start', { ...request, revision: 1 }), denied('CONFLICT'))
  assert.equal(account.issue.mock.callCount(), 0)
})

test('start rechecks the account, serializes mutations and cannot double-issue during preflight', async t => {
  const wait = gate()
  const { invoke, account } = fixture(t, { snapshot: () => wait.pending })
  const starting = invoke('start', request)
  for (const action of ['start', 'login', 'logout', 'acquire', 'clear']) {
    assert.deepEqual(await invoke(action, request), denied('BUSY'))
  }
  const remounted = invoke('snapshot')
  assert.equal(account.snapshot.mock.callCount(), 1)
  assert.deepEqual(await invoke('status'), ok(null))
  const expired = { user: null, offers: [offer], licenses: [] }
  wait.release(expired)
  assert.deepEqual(await remounted, ok(expired))
  assert.deepEqual(await starting, denied('LOGIN_REQUIRED'))
  assert.equal(account.issue.mock.callCount(), 0)
  assert.deepEqual(await invoke('clear'), ok(null))
})

test('running batches block logout, replacement and clear; status, refresh and cancellation remain available', async t => {
  const wait = gate()
  const { invoke, account, fetch } = fixture(t, { issue: () => wait.pending })
  const started = await invoke('start', { ...request, devices: [device(1), device(2)] })
  assert.deepEqual(started.value.jobs.map(job => job.status), ['issuing', 'queued'])
  for (const action of ['logout', 'login', 'start', 'clear', 'acquire']) {
    assert.deepEqual(await invoke(action, request), denied('BUSY'))
  }
  assert.equal(account.logout.mock.callCount() + account.login.mock.callCount() + account.acquire.mock.callCount(), 0)
  assert.equal((await invoke('snapshot')).value.user.id, 'alice')
  assert.deepEqual(await invoke('status'), started)
  const cancelled = await invoke('cancel')
  assert.deepEqual(cancelled.value.jobs.map(job => job.status), ['stopping', 'cancelled'])
  assert.deepEqual(await invoke('logout'), denied('BUSY'))
  wait.release('c'.repeat(64))
  await tick()
  assert.deepEqual((await invoke('status')).value.jobs.map(job => job.status), ['cancelled', 'cancelled'])
  assert.equal(account.issue.mock.callCount(), 1)
  assert.equal(fetch.mock.callCount(), 0)
  assert.equal((await invoke('logout')).value.user, null)
  assert.deepEqual(await invoke('status'), ok(null))
})

test('results stay in the originating account and do not expose tickets, parameters or bridge URLs', async t => {
  const { invoke, fetch } = fixture(t)
  const started = await invoke('start', request)
  await tick()
  const finished = await invoke('status')
  assert.equal(fetch.mock.callCount(), 1)
  assert.equal(finished.value.id, started.value.id)
  assert.deepEqual(finished.value.jobs[0].result, { percent: 82 })
  assert.doesNotMatch(JSON.stringify([started, finished]), /private-parameter|ticket|c{64}|127\.0\.0\.1/)
  assert.equal((await invoke('logout')).value.user, null)
  assert.deepEqual(await invoke('status'), ok(null))
  assert.equal((await invoke('login', { username: 'bob' })).value.user.id, 'bob')
  assert.deepEqual(await invoke('status'), ok(null))
  assert.deepEqual(await invoke('start', { ...request, licenses: [license] }), denied('FORBIDDEN'))
  assert.equal(fetch.mock.callCount(), 1)
})

test('a new login clears stale results and failed logout still clears the previous batch', async t => {
  const { invoke } = fixture(t, { logout: async () => { throw error('NETWORK') } })
  await invoke('start', request)
  await tick()
  assert.equal((await invoke('status')).value.jobs[0].status, 'success')
  assert.deepEqual(await invoke('logout'), denied('NETWORK'))
  assert.deepEqual(await invoke('status'), ok(null))
  await invoke('start', request)
  await tick()
  assert.equal((await invoke('status')).value.jobs[0].status, 'success')
  await invoke('login', { username: 'bob' })
  assert.deepEqual(await invoke('status'), ok(null))
})

test('errors expose codes only and release the IPC lock for subsequent calls', async t => {
  const { invoke, account } = fixture(t, {
    login: async () => { throw error('BAD_CREDENTIALS') },
    snapshot: async () => { throw error('unexpected: private message') }
  })
  assert.deepEqual(await invoke('login', {}), denied('BAD_CREDENTIALS'))
  assert.deepEqual(await invoke('snapshot'), denied('INVALID_RESPONSE'))
  const order = { id: offer.id, revision: offer.revision, requestId: 'order-example' }
  assert.equal((await invoke('acquire', order)).ok, true)
  assert.deepEqual(account.acquire.mock.calls[0].arguments, [order])
})

test('application shutdown cancels queued and issuing jobs even if account logout fails', async t => {
  const wait = gate()
  const { invoke, account, shutdown, fetch } = fixture(t, {
    issue: () => wait.pending,
    logout: async () => { throw error('NETWORK') }
  })
  await invoke('start', { ...request, devices: [device(1), device(2)] })
  shutdown()
  wait.release('c'.repeat(64))
  await tick()
  assert.equal(account.logout.mock.callCount(), 1)
  assert.equal(account.issue.mock.callCount(), 1)
  assert.equal(fetch.mock.callCount(), 0)
})

test('concurrent snapshots on remount share one request and only release the lock once', async t => {
  const wait = gate()
  const { invoke, account } = fixture(t, { snapshot: () => wait.pending })
  const reads = [invoke('snapshot'), invoke('snapshot'), invoke('snapshot')]
  assert.equal(account.snapshot.mock.callCount(), 1)
  assert.deepEqual(await invoke('login', { username: 'bob' }), denied('BUSY'))
  const guest = { user: null, offers: [offer], licenses: [] }
  wait.release(guest)
  assert.deepEqual(await Promise.all(reads), [ok(guest), ok(guest), ok(guest)])
  assert.equal((await invoke('login', { username: 'bob' })).value.user.id, 'bob')
})

test('cancel during preflight prevents ticket issuance and preserves concurrent snapshot results', async t => {
  const wait = gate()
  const { invoke, account, fetch } = fixture(t, { snapshot: () => wait.pending })
  const starting = invoke('start', request)
  const remounted = invoke('snapshot')
  assert.deepEqual(await invoke('cancel'), ok(null))
  assert.deepEqual(await invoke('cancel'), ok(null))
  const alice = { user: { id: 'alice' }, offers: [offer], licenses: [license] }
  wait.release(alice)
  assert.deepEqual(await starting, denied('CANCELLED'))
  assert.deepEqual(await remounted, ok(alice))
  assert.equal(account.issue.mock.callCount() + fetch.mock.callCount(), 0)
  assert.deepEqual(await invoke('status'), ok(null))
  assert.equal((await invoke('start', request)).ok, true)
  await tick()
  assert.equal(account.issue.mock.callCount(), 1)
})

test('an expired snapshot forgets completed results even if the same user later returns', async t => {
  let user = { id: 'alice' }
  const { invoke } = fixture(t, { snapshot: async () => ({ user, offers: [offer], licenses: user ? [license] : [] }) })
  await invoke('start', request)
  await tick()
  assert.equal((await invoke('status')).value.jobs[0].status, 'success')
  user = null
  assert.equal((await invoke('snapshot')).value.user, null)
  assert.deepEqual(await invoke('status'), ok(null))
  assert.deepEqual(await invoke('cancel'), ok(null))
  user = { id: 'alice' }
  await invoke('snapshot')
  assert.deepEqual(await invoke('status'), ok(null))
})

test('expiry during a run cannot reveal late results or permit another login until work settles', async t => {
  let user = { id: 'alice' }
  const wait = gate()
  const { invoke } = fixture(t, {
    snapshot: async () => ({ user, offers: [offer], licenses: user ? [license] : [] }),
    issue: () => wait.pending
  })
  assert.equal((await invoke('start', request)).ok, true)
  user = null
  await invoke('snapshot')
  assert.deepEqual(await invoke('status'), ok(null))
  assert.deepEqual(await invoke('login', { username: 'bob' }), denied('BUSY'))
  wait.release('c'.repeat(64))
  await tick()
  assert.deepEqual(await invoke('status'), ok(null))
  assert.equal((await invoke('login', { username: 'bob' })).value.user.id, 'bob')
  assert.deepEqual(await invoke('status'), ok(null))
})
