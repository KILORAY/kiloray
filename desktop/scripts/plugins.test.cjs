const { test } = require('node:test')
const assert = require('node:assert/strict')
const { createHash, webcrypto } = require('node:crypto')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const host = { ip: 'a'.repeat(32) + '.kiloray.invalid', port: 17443, id: 'test' }
const publisher = 'f'.repeat(64)
const digest = '1'.repeat(64)
const manifest = require('../../plugin-sdk/examples/battery-check/manifest.json')
const plugin = { digest, publisher, trusted: true, manifest }
const options = { id: 'batch-123456', devices: ['KILO' + 'F'.repeat(20)], grants: ['battery.read'], params: {} }

function load(module, extra) {
  const source = readFileSync(path.join(__dirname, '../src/api', module + '.ts'), 'utf8')
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  })
  const exports = {}
  new Function('exports', ...Object.keys(extra), outputText)(exports, ...Object.values(extra))
  return exports
}

function setup(reply) {
  const requests = []
  const client = load('client', {
    window: { kilorayDesktop: { remoteBase: ip => ip === host.ip && 'http://127.0.0.1:12000/paired' } },
    fetch: async (url, init) => {
      assert.equal(url, 'http://127.0.0.1:12000/paired/v1/automation')
      assert.equal(init.method, 'POST')
      assert.equal(init.redirect, 'error')
      const payload = JSON.parse(init.body)
      requests.push(payload)
      return { json: async () => reply(payload) }
    },
  })
  const api = load('plugins', {
    require: name => { assert.equal(name, './client'); return client },
    crypto: webcrypto,
  })
  return { api, requests }
}

test('paired list retains distinct versions and never switches a missing digest silently', async () => {
  const older = { ...plugin, digest: '2'.repeat(64), trusted: false,
    manifest: { ...manifest, version: '0.9.1' } }
  const { api, requests } = setup(() => ({ code: 200, data: { plugins: [plugin, older] } }))
  const rows = await api.listPlugins(host)
  assert.deepEqual(requests, [{ op: 'plugin.list' }])
  assert.deepEqual(api.selectPlugin(rows, ''), plugin)
  assert.deepEqual(api.selectPlugin(rows, older.digest), older)
  assert.equal(api.selectPlugin(rows, '3'.repeat(64)), undefined)
  await assert.rejects(api.listPlugins({ ...host, ip: '127.0.0.1' }), /配对/)
  await assert.rejects(api.listPlugins({ ...host, ip: 'b'.repeat(32) + '.kiloray.invalid' }), /配对/)
  assert.equal(requests.length, 1)
})

test('strict manifest and input checks prevent spoofed labels or unrenderable permissions', async () => {
  const { api } = setup(() => ({ code: 200, data: { plugins: [{ ...plugin, trusted: 'yes' }] } }))
  await assert.rejects(api.listPlugins(host), /记录/)
  for (const change of [
    { sdkVersion: 2 }, { id: '../unsafe' }, { kind: 'native' }, { version: '01.0.0' }, { name: 'A\u202eB' },
    { limits: { timeoutMs: -1, maxCalls: 1 } }, { permissions: ['toString'] }, { permissions: ['shell'] },
    { permissions: ['battery.read', 'battery.read'] }, { platforms: ['android', 'ios'] },
    { inputs: { constructor: manifest.inputs.min } }, { inputs: JSON.parse('{"__proto__":{}}') },
    { inputs: { min: { ...manifest.inputs.min, default: '30' } } },
    { inputs: { min: { ...manifest.inputs.min, max: 25 } } },
  ]) assert.throws(() => api.pluginDefaults({ ...manifest, ...change }))
  assert.deepEqual(Object.keys(api.permissionLabels).sort(),
    ['app.open', 'battery.read', 'input.key', 'input.text', 'input.touch', 'screen.hash', 'screen.read'])
})

test('defaults, integer fields, checkboxes and strings preserve valid false/zero values', () => {
  const { api } = setup()
  const form = { ...manifest, inputs: {
    ...manifest.inputs, title: { type: 'string', label: '标题', default: '未命名' },
    enabled: { type: 'boolean', label: '启用', default: true },
  } }
  assert.deepEqual(api.pluginDefaults(form), { min: 30, title: '未命名', enabled: true })
  assert.deepEqual(api.parsePluginParams(form, { min: '0', enabled: false, title: '' }),
    { min: 0, title: '', enabled: false })
  for (const values of [{ min: '' }, { min: '1e2' }, { min: 1.5 }, { min: true }, { min: 101 },
    { enabled: 'false' }, { title: null }, { title: 'x'.repeat(2049) }, { invalid: 1 },
    { title: '值'.repeat(1400) }, { title: '\u0000' }, JSON.parse('{"__proto__":1}'), [], null]) {
    assert.throws(() => api.parsePluginParams(form, values))
  }
})

test('installation transmits original bytes and checks size, publisher and returned digest', async () => {
  const bytes = Buffer.alloc(65536, 0xff)
  const file = new Blob([bytes])
  const expected = { publisher, digest: createHash('sha256').update(bytes).digest('hex'), manifest }
  const { api, requests } = setup(() => ({ code: 200, data: expected }))
  for (const invalid of [new Blob([]), new Blob([bytes, 'x'])]) {
    await assert.rejects(api.installPlugin(host, publisher, invalid), /65536/)
  }
  await assert.rejects(api.installPlugin(host, 'unverified', file), /SHA-256/)
  assert.equal(requests.length, 0)
  assert.deepEqual(await api.installPlugin(host, publisher, file), { ...expected, trusted: true })
  assert.deepEqual(requests[0], { op: 'plugin.install', publisher, bundle: bytes.toString('base64') })
  await assert.rejects(api.installPlugin(host, publisher, new Blob(['modified'])), /回执/)
  await assert.rejects(api.installPlugin(host, digest, file), /回执/)
})

test('run and reconcile return the host and original batch, without any source code', async () => {
  const { api, requests } = setup(() => ({
    code: 200, data: { id: options.id, version: digest, plugin: { publisher, digest }, jobs: [] },
  }))
  const batch = await api.runPlugin(host, plugin, { ...options, params: { min: '41' }, source: 'ignored' })
  assert.equal(batch.host, host)
  assert.deepEqual(await api.pluginStatus(host, options.id), batch)
  assert.deepEqual(requests, [
    { op: 'plugin.run', digest, ...options, params: { min: 41 }, limit: 2 },
    { op: 'status', id: options.id },
  ])
})

test('run requires explicit exact grants, trust, matching platform and valid device count', () => {
  const { api, requests } = setup()
  for (const change of [
    { grants: [] }, { grants: ['shell'] }, { grants: ['battery.read', 'input.text'] },
    { grants: ['battery.read', 'battery.read'] }, { id: '' }, { devices: [] }, { limit: 4 },
    { devices: ['IOS' + 'A'.repeat(20)] }, { devices: ['invalid'] }, { devices: options.devices.concat(options.devices) },
    { devices: Array.from({ length: 33 }, (_, i) => 'KILO' + String(i).padStart(20, '0')) },
  ]) assert.throws(() => api.pluginRunBody(plugin, { ...options, ...change }))
  assert.throws(() => api.pluginRunBody({ ...plugin, trusted: false }, options), /信任/)
  const ios = { ...plugin, manifest: { ...manifest, permissions: [], platforms: ['ios'] } }
  assert.deepEqual(api.pluginRunBody(ios, { ...options, devices: ['IOS' + 'B'.repeat(20)], grants: [] }).grants, [])
  assert.equal(requests.length, 0)
})

test('rejection, missing batch proof and removal are never reported as successful runs', async () => {
  const { api, requests } = setup(({ op }) => {
    if (op === 'plugin.run') return { code: 403, msg: '发布者未获信任' }
    if (op === 'status') return { code: 200, data: { id: options.id, jobs: [] } }
    return { code: 200, data: { digest, removed: true } }
  })
  await assert.rejects(api.runPlugin(host, plugin, options), e => e.rejected && e.message === '发布者未获信任')
  await assert.rejects(api.pluginStatus(host, options.id), /核对/)
  assert.equal(await api.removePlugin(host, digest), true)
  assert.deepEqual(requests.at(-1), { op: 'plugin.remove', digest })
  await assert.rejects(api.removePlugin(host, publisher), /核对/)
})
