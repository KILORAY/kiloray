/** Coordinator tests use injected commands or a temporary local service script. */
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { coordinator, resolveServiceRoot } = require('../electron/local-services.cjs')

const ready = { vm: true, control: true, gateway: true }
const offline = { vm: false, control: false, gateway: false }

function fixture(run, root = '/fixture') {
  let clock = 0
  const actions = []
  const service = coordinator(root, async (dir, action, progress) => {
    assert.equal(dir, root)
    actions.push(action)
    return run(action, progress)
  }, () => clock)
  return { ...service, actions, advance(ms) { clock += ms } }
}

function gate() {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

test('resolveServiceRoot checks the project directory for both development and packaged layouts', t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-service-test-'))
  t.after(() => fs.rmSync(root, { recursive: true, force: true }))
  const here = path.join(root, 'desktop', 'electron')
  const resources = path.join(root, 'desktop', 'artifacts', 'KILORAY.app', 'Contents', 'Resources')
  const required = [
    'server/local_services.py', 'server/project_layout.py', 'server/host_services.py', 'server/server.py',
    'deploy/local/linux-runtime.yaml', 'deploy/local/start-linux-runtime.sh', 'deploy/local/prepare-linux-guest.sh'
  ]
  fs.mkdirSync(path.join(root, 'server'))
  fs.mkdirSync(path.join(root, 'deploy', 'local'), { recursive: true })
  // A stale flat checkout must not be used if the migrated tree is incomplete.
  for (const name of required) fs.writeFileSync(path.join(root, path.basename(name)), '')
  for (const name of required) fs.writeFileSync(path.join(root, name), '')
  assert.equal(resolveServiceRoot(false, null, here), root)
  assert.equal(resolveServiceRoot(true, resources), root)
  for (const name of required) {
    fs.unlinkSync(path.join(root, name))
    assert.equal(resolveServiceRoot(false, null, here), null)
    assert.equal(resolveServiceRoot(true, resources), null)
    fs.writeFileSync(path.join(root, name), '')
  }
})

test('service launcher uses the server entry point and keeps the project working directory', {
  skip: !fs.existsSync('/usr/bin/python3'),
}, async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-service-root-'))
  t.after(() => fs.rmSync(root, {recursive: true, force: true}))
  fs.mkdirSync(path.join(root, 'server'))
  fs.writeFileSync(path.join(root, 'local_services.py'), 'raise SystemExit(1)')
  fs.writeFileSync(path.join(root, 'server', 'local_services.py'), [
    'import json, sys',
    'from pathlib import Path',
    'print(json.dumps(dict(vm=Path.cwd()==Path(__file__).resolve().parents[1],',
    '                      control=sys.argv[1:]==["status"], gateway=True)))',
  ].join('\n'))
  const state = await coordinator(root).command('status')
  assert.equal(state.error, undefined)
  assert.equal(state.vm && state.control && state.gateway, true)
})

test('an absent environment cannot start services and invalid commands never reach the runner', async () => {
  const missing = fixture(() => ready, null)
  await missing.ensure()
  for (const action of ['status', 'start', 'restart']) {
    const state = await missing.command(action)
    assert.equal(state.available, false)
    assert.equal(state.busy, false)
    assert.equal(state.gateway, false)
  }
  assert.deepEqual(missing.actions, [])
  const service = fixture(() => ready)
  for (const action of ['stop', 'RESTART', 'start --force', null, undefined, ['status']]) {
    await assert.rejects(service.command(action), /不支持此操作/)
  }
  assert.deepEqual(service.actions, [])
})

test('concurrent health probes share a check, cache for 2500 ms and return independent snapshots', async () => {
  const pending = gate()
  const service = fixture(() => pending.promise)
  const reads = [service.command('status'), service.command('status'), service.ensure()]
  assert.deepEqual(service.actions, ['status'])
  pending.resolve(ready)
  const [first, other] = await Promise.all(reads)
  assert.equal(first.available, true)
  assert.equal(first.stage, '本机服务已就绪')
  first.logs.push('edited')
  first.vm = false
  service.advance(2499)
  assert.deepEqual(await service.command('status'), other)
  assert.deepEqual(service.actions, ['status'])
  service.advance(1)
  await service.ensure()
  assert.deepEqual(service.actions, ['status', 'status'])
  assert.equal((await service.command('status')).logs.length, 1)
})

test('a failed check clears readiness and a successful probe removes the error', async () => {
  let failing = false
  const service = fixture(() => {
    if (failing) throw Error('测试检查失败')
    return ready
  })
  await service.command('status')
  failing = true
  service.advance(2500)
  const status = await service.command('status')
  assert.equal(status.error, '测试检查失败')
  assert.equal(status.vm || status.control || status.gateway, false)
  failing = false
  service.advance(2500)
  const recovered = await service.command('status')
  assert.equal(recovered.error, undefined)
  assert.equal(recovered.gateway, true)
  assert.deepEqual(service.actions, ['status', 'status', 'status'])
})

test('manual restart waits for a pending probe and merges duplicate commands while exposing progress', async () => {
  const probe = gate(), started = gate(), restart = gate()
  const service = fixture((action, progress) => {
    if (action === 'status') return probe.promise
    progress('等待网关')
    started.resolve()
    return restart.promise
  })
  const check = service.command('status')
  const commands = [service.command('restart'), service.command('restart'), service.command('start')]
  assert.deepEqual(service.actions, ['status'])
  probe.resolve(ready)
  await check
  await started.promise
  const working = await service.command('status')
  assert.equal(working.busy, true)
  assert.equal(working.stage, '等待网关')
  assert.ok(working.logs.some(line => line.endsWith('重启本机管理服务')))
  await service.ensure()
  assert.deepEqual(service.actions, ['status', 'restart'])
  restart.resolve(ready)
  for (const state of await Promise.all(commands)) {
    assert.equal(state.busy, false)
    assert.equal(state.gateway, true)
    assert.equal(state.stage, '本机服务已就绪')
  }
})

test('concurrent recovery triggers cause one start, and a ready host stays untouched', async () => {
  const started = gate(), pending = gate()
  const service = fixture(action => {
    if (action === 'status') return { ...ready, gateway: false }
    started.resolve()
    return pending.promise
  })
  const tasks = [service.ensure(), service.ensure(), service.ensure()]
  await started.promise
  assert.deepEqual(service.actions, ['status', 'start'])
  pending.resolve(ready)
  await Promise.all(tasks)
  await service.ensure()
  assert.deepEqual(service.actions, ['status', 'start'])
  assert.equal((await service.command('status')).gateway, true)
})

test('automatic retry doubles from 15 seconds, caps at five minutes and resets after recovery', async () => {
  const delays = [15, 30, 60, 120, 240, 300, 300]
  let attempts = 0
  const service = fixture(action => {
    if (action === 'status') return offline
    attempts++
    if (attempts === delays.length + 1) return ready
    throw Error('启动失败')
  })
  const first = await service.ensure()
  assert.equal(first.error, '启动失败')
  assert.equal(first.busy, false)
  for (const [index, seconds] of delays.entries()) {
    service.advance(seconds * 1000 - 1)
    await service.ensure()
    assert.equal(attempts, index + 1)
    service.advance(1)
    await service.ensure()
    assert.equal(attempts, index + 2)
  }
  const restored = await service.command('status')
  assert.equal(restored.gateway, true)
  assert.equal(restored.error, undefined)
  service.advance(2500)
  await service.ensure()
  assert.equal(attempts, delays.length + 2)
  service.advance(15000)
  await service.ensure()
  assert.equal(attempts, delays.length + 3)
})

test('explicit restart can recover during backoff and progress logs stay bounded', async () => {
  const service = fixture((action, progress) => {
    if (action === 'status') return offline
    if (action === 'start') throw Error('启动失败')
    for (let i = 0; i < 100; i++) progress('阶段 ' + i)
    return ready
  })
  await service.ensure()
  const result = await service.command('restart')
  assert.deepEqual(service.actions, ['status', 'start', 'restart'])
  assert.equal(result.busy, false)
  assert.equal(result.error, undefined)
  assert.equal(result.gateway, true)
  assert.equal(result.logs.length, 80)
  assert.match(result.logs[0], /阶段 21$/)
  assert.match(result.logs.at(-1), /本机服务已就绪$/)
})
