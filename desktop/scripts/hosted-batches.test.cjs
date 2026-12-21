'use strict'
const { test } = require('node:test')
const assert = require('node:assert/strict')
const { setImmediate: tick } = require('node:timers/promises')
const { createBatches } = require('../electron/hosted-batches.cjs')

const host = (key = 'a') => key.repeat(32) + '.kiloray.invalid'
const endpoint = key => 'http://127.0.0.1:12220/' + key.repeat(64)
const offer = {
  id: '1'.repeat(24), productId: 'app.example.battery', name: '巡检', version: '1.1.0',
  revision: 2, publisher: '2'.repeat(64), permissions: ['battery.read'],
  platforms: ['android'], delivery: 'hosted', mode: 'free'
}
const grant = { id: offer.id, active: true, mode: 'free', concurrency: 4, activeLeases: 0 }
const accountState = { user: { id: 'test' }, offers: [offer], licenses: [grant] }
const command = {
  id: offer.id, publisher: offer.publisher, productId: offer.productId, version: offer.version,
  revision: offer.revision, grants: offer.permissions, params: { query: 'test-private-parameter' }
}
const device = (n, ip = host(), prefix = 'KILO') => ({
  device: prefix + String(n).padStart(20, '0'), name: '设备 ' + n, ip, created: '2026-12-21 00:00:00'
})
const batch = count => ({ ...command, devices: Array.from({ length: count }, (_, i) => device(i + 1)) })
const tickets = n => 'f'.repeat(56) + String(n).padStart(8, '0')
const error = code => Object.assign(Error('private message'), { code })
const complete = id => ({ id, status: 'success', calls: 2, step: 'battery', result: { percent: 82 } })
const turn = async () => { await tick() }
async function until(check) {
  for (let i = 0; i < 50 && !check(); i++) await tick()
  assert.ok(check(), 'expected scheduler transition')
}

function fixture({ issue, web, request, delay, useFetch } = {}) {
  const hosts = new Map([[host(), { base: endpoint('b') }], [host('c'), { base: endpoint('d') }]])
  const issues = [], requests = [], webRuns = []
  const account = {
    issue: async input => {
      issues.push(input)
      return issue ? issue(input) : tickets(issues.length)
    },
    runWeb: async input => { webRuns.push(input); return web(input) }
  }
  const engine = createBatches({
    account, lookup: ip => hosts.get(ip), delay: delay || turn,
    call: useFetch ? undefined : async (base, body) => {
      requests.push({ base, body })
      return request ? request(body, base) : complete(body.id)
    },
  })
  async function finished() {
    await until(() => !engine.busy())
    return engine.view().jobs
  }
  return { ...engine, finished, requests, issues, hosts, webRuns }
}

test('preflight checks every target, pinned version, exact grants and current license before issuing', () => {
  const engine = fixture()
  function denied(code, changes, state) {
    assert.throws(() => engine.start({ ...batch(2), ...changes }, { ...accountState, ...state }), { code })
  }
  denied('LOGIN_REQUIRED', {}, { user: null })
  for (const change of [{ revision: 3 }, { version: '2.0.0' }, { publisher: 'e'.repeat(64) }, { productId: 'app.example.other' }]) {
    denied('CONFLICT', change)
  }
  denied('CONFLICT', {}, { offers: [{ ...offer, delivery: 'download' }] })
  denied('FORBIDDEN', { grants: [] })
  denied('FORBIDDEN', { grants: ['battery.read', 'input.touch'] })
  denied('FORBIDDEN', {}, { licenses: [] })
  denied('FORBIDDEN', {}, { licenses: [{ ...grant, active: false }] })
  denied('FORBIDDEN', {}, { licenses: [{ ...grant, mode: 'usage' }] })
  denied('CAPACITY', {}, { licenses: [{ ...grant, activeLeases: 4 }] })
  denied('EXHAUSTED', {}, {
    offers: [{ ...offer, mode: 'usage' }], licenses: [{ ...grant, mode: 'usage', remaining: 1 }]
  })
  denied('INVALID_INPUT', { params: { text: 'x'.repeat(8193) } })
  denied('INVALID_INPUT', batch(257))
  for (const devices of [[], [device(1), device(1)], [device(1), device(2, 'localhost')],
    [device(1), device(2, host(), 'IOS')], [{ ...device(1), device: '' }]]) {
    denied('INVALID_INPUT', { devices })
  }
  denied('NO_HOST', { devices: [device(1), device(2, host('f'))] })
  assert.equal(engine.view(), null)
  assert.equal(engine.issues.length, 0)
  assert.equal(engine.requests.length, 0)
})

test('only available slots issue tickets; jobs keep their own status and results when finishing out of order', async () => {
  const paused = []
  const engine = fixture({
    request: ({ id, op, ticket }) => op === 'hosted.run'
      ? { id, status: 'running', step: 'battery', calls: 1, ticket, result: 'unconfirmed' }
      : { ...complete(id), result: { id, percent: 82 } },
    delay: () => new Promise(resolve => paused.push(resolve))
  })
  const first = engine.start(batch(3), { ...accountState, licenses: [{ ...grant, activeLeases: 2 }] })
  assert.equal(first.limit, 2)
  assert.equal(engine.issues.length, 2)
  assert.equal(first.jobs[2].status, 'queued')
  assert.throws(() => engine.start(batch(1), accountState), { code: 'BUSY' })
  engine.clear()
  assert.ok(engine.busy())
  await until(() => paused.length === 2)
  const state = engine.view()
  assert.equal(state.jobs[0].status, 'running')
  assert.equal(state.jobs[0].calls, 1)
  assert.equal(state.jobs[0].step, 'battery')
  assert.equal(state.jobs[0].result, undefined)
  assert.equal(new Set(state.jobs.map(j => j.id)).size, 3)
  assert.ok(state.jobs.every(j => /^[a-f0-9]{32}$/.test(j.id)))
  assert.deepEqual(engine.issues[0], {
    id: offer.id, grants: ['battery.read'], params: command.params, platform: 'android'
  })
  assert.deepEqual(engine.requests[0].body, {
    id: first.jobs[0].id, op: 'hosted.run', device: device(1).device, ticket: tickets(1),
    expected: { productId: offer.productId, version: offer.version, publisher: offer.publisher,
      platform: 'android', grants: ['battery.read'], created: device(1).created }
  })
  paused[1]()
  await until(() => paused.length === 3)
  assert.deepEqual(engine.view().jobs.map(j => j.status), ['running', 'success', 'running'])
  paused[2]()
  paused[0]()
  const jobs = await engine.finished()
  assert.equal(engine.issues.length, 3)
  assert.deepEqual(jobs.map(j => j.device), batch(3).devices.map(d => d.device))
  assert.ok(jobs.every(j => j.status === 'success' && j.result.id === j.id && j.calls === 2 && j.finished >= j.started))
  assert.deepEqual(engine.requests.filter(r => r.body.op === 'hosted.run').map(r => r.body.ticket),
    [tickets(1), tickets(2), tickets(3)])
  for (const { body } of engine.requests.filter(r => r.body.op === 'hosted.status')) {
    assert.deepEqual(Object.keys(body).sort(), ['id', 'op'])
  }
  for (const view of [first, state, engine.view()]) {
    const serialized = JSON.stringify(view)
    assert.doesNotMatch(serialized, /ticket|unconfirmed|test-private-parameter|127\.0\.0\.1|f{56}/)
  }
  engine.clear()
  assert.equal(engine.view(), null)
})

test('caps parallel work across hosts and derives platform from each device ID', async () => {
  const engine = fixture()
  const state = { ...accountState,
    offers: [{ ...offer, permissions: ['screen.hash'], platforms: ['android', 'ios'] }],
    licenses: [{ ...grant, concurrency: 20 }] }
  // A caller-provided platform cannot override the actual device OS.
  const input = { ...batch(6), grants: ['screen.hash'], platform: 'android' }
  input.devices[0] = device(2, host('c'), 'IOS')
  input.devices[2] = device(2, host('c'))
  const result = engine.start(input, state)
  assert.equal(result.limit, 4)
  assert.equal(engine.issues.length, 4)
  const jobs = await engine.finished()
  assert.ok(jobs.every(j => j.status === 'success'))
  assert.equal(jobs.length, 6)
  assert.deepEqual(engine.issues.map(r => r.platform), ['ios', ...Array(5).fill('android')])
  assert.deepEqual(engine.requests.map(r => r.base), ['d', 'b', 'd', 'b', 'b', 'b'].map(endpoint))
  assert.equal(engine.requests[0].body.expected.platform, 'ios')
})

test('cancelling during ticket issue never starts a device or issues the queued work', async () => {
  let release
  const engine = fixture({ issue: () => new Promise(resolve => { release = resolve }) })
  engine.start(batch(3), { ...accountState, licenses: [{ ...grant, concurrency: 1 }] })
  assert.deepEqual(engine.cancel().jobs.map(j => j.status), ['stopping', 'cancelled', 'cancelled'])
  release(tickets(1))
  assert.ok((await engine.finished()).every(j => j.status === 'cancelled'))
  assert.equal(engine.issues.length, 1)
  assert.equal(engine.requests.length, 0)
})

test('a running cancellation sends only a job id, then polls until confirmation', async () => {
  const engine = fixture({ request: ({ id, op }) =>
    ({ id, status: op === 'hosted.status' ? 'cancelled' : 'running' }) })
  const { jobs } = engine.start(batch(1), accountState)
  await until(() => engine.view().jobs[0].status === 'running')
  engine.cancel()
  engine.cancel()
  assert.equal((await engine.finished())[0].status, 'cancelled')
  assert.deepEqual(engine.requests.slice(1).map(r => r.body), [
    { op: 'hosted.cancel', id: jobs[0].id }, { op: 'hosted.status', id: jobs[0].id }
  ])
})

test('a lost start response is reconciled by status alone; a wrong job id is never accepted', async () => {
  let n = 0
  const engine = fixture({ request: ({ id }) => {
    if (++n === 1) throw error('DISCONNECTED')
    if (n === 2) return { ...complete('wrong-id'), result: 'unrelated' }
    return complete(id)
  } })
  engine.start(batch(1), accountState)
  const [job] = await engine.finished()
  assert.equal(job.status, 'success')
  assert.deepEqual(job.result, { percent: 82 })
  assert.deepEqual(engine.requests.map(r => r.body.op), ['hosted.run', 'hosted.status', 'hosted.status'])
  assert.equal(engine.issues.length, 1)
})

test('a changed pairing stops all follow-up traffic, reports unknown and halts the queue', async () => {
  const engine = fixture({ request: ({ id }) => {
    engine.hosts.set(host(), { base: endpoint('d') })
    return { id, status: 'running' }
  } })
  engine.start(batch(2), { ...accountState, licenses: [{ ...grant, concurrency: 1 }] })
  const [first, next] = await engine.finished()
  assert.equal(first.status, 'unknown')
  assert.equal(first.error, 'DISCONNECTED')
  assert.equal(next.status, 'cancelled')
  assert.equal(engine.requests.length, 1)
  assert.equal(engine.issues.length, 1)
})

test('isolates host failures but halts queued work on session expiry', async () => {
  const serial = { ...accountState, licenses: [{ ...grant, concurrency: 1 }] }
  const engine = fixture({ request: ({ id, device: dbId }) => dbId === device(1).device
    ? { id, status: 'failed', error: '云机不可用或已更换', result: 'partial result' } : complete(id) })
  engine.start(batch(2), serial)
  const [failed, ok] = await engine.finished()
  assert.equal(failed.status, 'failed')
  assert.equal(failed.result, undefined)
  assert.equal(ok.status, 'success')
  const expired = fixture({ issue: () => { throw error('LOGIN_REQUIRED') } })
  expired.start(batch(2), serial)
  assert.deepEqual((await expired.finished()).map(j => j.status), ['failed', 'cancelled'])
  assert.equal(expired.issues.length, 1)
  assert.equal(expired.requests.length, 0)
  assert.doesNotMatch(JSON.stringify(expired.view()), /private message/)
})

test('the transport only posts to the paired loopback route, rejects redirects and never passes upstream messages', async t => {
  const calls = []
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    calls.push({ url, options })
    return Response.json({ code: 429, msg: 'private message' })
  })
  const engine = fixture({ useFetch: true })
  engine.start(batch(1), accountState)
  const [job] = await engine.finished()
  assert.equal(job.error, 'CAPACITY')
  assert.equal(job.status, 'failed')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, endpoint('b') + '/v1/automation')
  assert.equal(calls[0].options.method, 'POST')
  assert.equal(calls[0].options.redirect, 'error')
  assert.equal(calls[0].options.headers['Content-Type'], 'application/json')
  assert.equal(JSON.parse(calls[0].options.body).ticket, tickets(1))
  assert.doesNotMatch(JSON.stringify(engine.view()), /private message|127\.0\.0\.1|f{56}/)
  engine.hosts.set(host(), { base: 'https://example.invalid' })
  engine.start(batch(1), accountState)
  assert.equal((await engine.finished())[0].error, 'NO_HOST')
  assert.equal(calls.length, 1)
})

test('zero-grant workflow uses the hosted web runner alone and cannot target devices', async () => {
  const engine = fixture({ web: async () => 0 })
  const state = { ...accountState, offers: [{ ...offer, permissions: [] }] }
  assert.throws(() => engine.start({ ...batch(1), grants: [] }, state), { code: 'INVALID_INPUT' })
  assert.throws(() => engine.start({ ...batch(0), grants: [], platform: 'ios' }, state), { code: 'INVALID_INPUT' })
  engine.start({ ...batch(0), grants: [] }, state)
  const [row] = await engine.finished()
  assert.equal(row.status, 'success')
  assert.equal(row.result, 0)
  assert.equal(engine.requests.length + engine.issues.length, 0)
  assert.deepEqual(engine.webRuns, [{ id: offer.id, params: command.params, grants: [], platform: 'android' }])
})

test('dual-platform zero-grant workflow passes the explicitly selected OS to the web runner', async () => {
  const engine = fixture({ web: ({ platform }) => ({ os: platform }) })
  const state = { ...accountState, offers: [{ ...offer, permissions: [], platforms: ['android', 'ios'] }] }
  const input = { ...batch(0), grants: [] }
  for (const platform of [undefined, null, 'other', ['ios']]) {
    assert.throws(() => engine.start({ ...input, platform }, state), { code: 'INVALID_INPUT' })
  }
  assert.equal(engine.webRuns.length, 0)
  for (const platform of ['ios', 'android']) {
    engine.start({ ...input, platform }, state)
    const [row] = await engine.finished()
    assert.equal(row.status, 'success')
    assert.deepEqual(row.result, { os: platform })
  }
  assert.deepEqual(engine.webRuns.map(spec => spec.platform), ['ios', 'android'])
  assert.equal(engine.issues.length + engine.requests.length, 0)
})

test('never exposes a reflected ticket, bridge key, private host error or invalid progress fields', async () => {
  const invalid = [
    { value: [tickets(1).toUpperCase()] },
    { [tickets(1)]: true },
    { details: endpoint('b') },
    { run: '7'.repeat(64) },
    '字'.repeat(1500)
  ]
  for (const result of invalid) {
    const engine = fixture({
      request: ({ id, op }) => op === 'hosted.run'
        ? { id, status: 'running', step: tickets(1), calls: 9999 }
        : { id, status: 'success', result }
    })
    engine.start(batch(1), accountState)
    await until(() => engine.view().jobs[0].status === 'running')
    const [progress] = engine.view().jobs
    assert.equal(progress.step, '')
    assert.equal(progress.calls, 0)
    const [job] = await engine.finished()
    assert.equal(job.status, 'failed')
    assert.equal(job.error, 'INVALID_RESPONSE')
    assert.equal(job.result, undefined)
    assert.doesNotMatch(JSON.stringify(job), /f{56}|127\.0\.0\.1/i)
  }
  for (const unknown of ['private internal context', tickets(1), { secret: tickets(1) }]) {
    const engine = fixture({ request: ({ id }) => ({ id, status: 'failed', error: unknown }) })
    engine.start(batch(1), accountState)
    assert.equal((await engine.finished())[0].error, 'HOST_REJECTED')
    const refusal = fixture({ issue: () => { throw error(unknown) } })
    refusal.start(batch(1), accountState)
    assert.equal((await refusal.finished())[0].error, 'HOST_REJECTED')
  }
})

test('rejects oversized host envelopes, including streaming responses, and never replays start', async t => {
  const calls = []
  t.mock.method(globalThis, 'fetch', async (_, options) => {
    const body = JSON.parse(options.body)
    calls.push(body.op)
    const headers = { 'content-type': 'application/json' }
    if (calls.length === 1) headers['content-length'] = '500000'
    return new Response(JSON.stringify({ code: 200, data: complete(body.id), padding: 'x'.repeat(32768) }), { headers })
  })
  const engine = fixture({ useFetch: true })
  engine.start(batch(1), accountState)
  assert.equal((await engine.finished())[0].status, 'unknown')
  assert.deepEqual(calls, ['hosted.run', ...Array(4).fill('hosted.status')])
})
