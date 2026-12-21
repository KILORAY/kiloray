const test = require('node:test')
const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const source = readFileSync(path.join(__dirname, '../src/api/imageProfiles.ts'), 'utf8')
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } })
function apiWith(apiRequest) {
  const api = {}
  new Function('exports', 'require', compiled.outputText)(api, name => {
    if (name === '@/i18n') return { t: (key, vars = {}) => key.replace(/\{(\w+)\}/g, (_, token) => vars[token]) }
    assert.equal(name, '@/api/client')
    return { apiRequest }
  })
  return api
}

const image_id = 'sha256:' + '1'.repeat(64)
const apk_sha256 = createHash('sha256').update(
  readFileSync(path.join(__dirname, '../../resources/translation-probe/Arm64Probe.apk'))).digest('hex')
const host = { ip: 'fixture.invalid', port: 17222 }
const base = { name: 'base', reference: 'redroid/redroid:16.0.0_64only-latest', repository: 'base',
  architecture: 'x86_64', android: '16', validated: true }
const receipt = { image_id, bridge: 'digitalis', bridge_library: 'libberberis_arm64.so',
  apk_sha256, apk_abi: 'arm64-v8a', guest_abi: 'x86_64', jni_result_verified: true, checked_at: 1234567 }
const verified = { ...base, name: 'translated', reference: 'example/translated:16', repository: 'arm',
  image_id, arm_translation: 'digitalis', arm_translation_check: receipt }
const pending = { ...verified, arm_translation_ready: false, arm_translation_check: undefined, validated: false }

test('A null catalog is empty only on a successful request', async () => {
  assert.deepEqual(await apiWith(async () => ({code: 200, data: null})).listImages(host), [])
  for (const res of [{code: 503, data: null}, {code: 200}, {code: 200, data: {}}]) {
    await assert.rejects(apiWith(async () => res).listImages(host))
  }
})

test('ARM64 labels, creation choices and explicit selections agree', () => {
  const { creationImages, imageDescription, imageOption, usableImage } = apiWith()
  assert.match(imageDescription(base), /基础镜像 · 无 ARM 转译/)
  assert.match(imageOption(verified), /Digitalis · ARM64 转译已验证/)
  assert.match(imageDescription(pending), /转译待验证/)
  const chosen = creationImages([base, pending, verified])
  assert.deepEqual(chosen.images, [base, verified])
  assert.equal(chosen.choice, verified)
  assert.equal(creationImages([base, verified], base.repository).choice, base)
  assert.equal(creationImages([base, pending], pending.repository).choice, undefined)
  assert.equal(creationImages([base, verified], 'missing').choice, undefined)
  assert.equal(creationImages([pending]).choice, undefined)
  assert.equal(usableImage({ ...verified, arm_translation: null }), false)
  const native = { ...base, name: 'hal', repository: 'hal', architecture: 'arm64', native_runtime: true }
  assert.equal(creationImages([base, native]).choice, native)
  assert.doesNotMatch(imageOption(native), /转译/)
})

test('image list and creation use the same blockers and only report configured GPU nodes', () => {
  const { creationBlocker, creationImages, renderingLabel } = apiWith()
  for (const image of [base, verified, pending, { ...base, disabled: true }, { ...base, repository: '' },
    { ...base, native_runtime: true, validated: false }]) {
    assert.equal(!creationBlocker(image), creationImages([image]).choice === image)
  }
  assert.match(creationBlocker(pending), /转译/)
  assert.equal(renderingLabel(base), '')
  assert.match(renderingLabel({gpu:'host', gpu_node:'/dev/dri/renderD129'}), /配置.*renderD129/)
  assert.doesNotMatch(renderingLabel({gpu:'host', gpu_node:'/tmp/file'}), /tmp/)
  assert.match(renderingLabel({gpu:'guest'}), /软件/)
})

test('only a successful image-, ABI-, bridge- and APK-specific probe allows translation', () => {
  const { arm64Verified, usableImage } = apiWith()
  assert.equal(arm64Verified(verified), true)
  assert.equal(arm64Verified({ ...verified, arm_translation_ready: true }), true)
  assert.equal(arm64Verified({ ...verified, architecture: 'amd64' }), true)
  for (const changed of [
    { image_id: 'sha256:' + 'a'.repeat(64) }, { arm_translation: 'ndk' }, { architecture: 'arm64' },
    { validated: false }, { disabled: true }, { arm_translation_ready: false }, { android: '15' },
    { arm_translation_check: undefined }, { arm_translation_ready: true, arm_translation_check: null },
    ...[{ image_id: 'another' }, { bridge: 'houdini' }, { bridge_library: 'libhoudini.so' },
      { apk_abi: 'x86_64' }, { guest_abi: 'arm64' }, { jni_result_verified: 1 }, { jni_result_verified: false },
      { apk_sha256: '0'.repeat(64) }, { checked_at: 0 }, { android: '14' }].map(change =>
      ({ arm_translation_check: { ...receipt, ...change } }))
  ]) {
    assert.equal(arm64Verified({ ...verified, ...changed }), false)
    assert.equal(usableImage({ ...verified, ...changed }), false)
  }
})

test('NDK and Houdini require an exact Android 12–17 receipt, legacy receipts are Android 16 only', () => {
  const { arm64Verified } = apiWith()
  for (const [bridge, bridge_library] of [['ndk', 'libndk_translation.so'], ['houdini', 'libhoudini.so']]) {
    for (let version = 11; version <= 18; version++) {
      const android = String(version)
      const check = { ...receipt, bridge, bridge_library }
      const profile = { ...verified, android, arm_translation: bridge, arm_translation_check: check }
      assert.equal(arm64Verified(profile), version === 16)
      assert.equal(arm64Verified({ ...profile, arm_translation_check: { ...check, android } }), version >= 12 && version <= 17)
    }
  }
})

test('manual check posts only the selected profile on the selected host, refuses stale or invalid replies', async () => {
  let result = verified
  const api = apiWith(async (ip, url, body, options) => {
    assert.equal(ip, host.ip)
    assert.equal(url, '/v1/verify_translation')
    assert.deepEqual(body, { name: pending.name, reference: pending.reference })
    assert.equal(options.port, host.port)
    return { code: 200, data: result }
  })
  const resultAfterCheck = await api.verifyTranslation(host, pending)
  assert.deepEqual(resultAfterCheck, { ...verified, arm_translation_ready: true })
  assert.equal(api.usableImage({ ...pending, ...resultAfterCheck }), true)
  result = { ...verified, image_id: 'sha256:' + 'c'.repeat(64) }
  await assert.rejects(api.verifyTranslation(host, pending), /变更/)
  result = pending
  await assert.rejects(api.verifyTranslation(host, pending), /未确认/)
})

test('online menu distinguishes 8.1, standard, 64-only and translated sources even when tags match', async () => {
  const x64 = { android: '16', architecture: 'x86_64', reference: base.reference }
  const entries = [{ ...x64, arm_translation: 'digitalis' }, x64, { ...x64, reference: 'redroid/redroid:16.0.0-latest' },
    { ...x64, android: '8', reference: 'redroid/redroid:8.1.0-latest' }]
  const api = apiWith(async (ip, url, body, options) => {
    assert.equal(url, '/v1/image_sources')
    assert.equal(ip, host.ip)
    assert.equal(body, undefined)
    assert.equal(options.port, host.port)
    return { code: 200, data: [...entries, { ...entries[0], android: '14' }, { ...entries[0], architecture: 'arm64' }] }
  })
  const actual = await api.listImageSources(host)
  assert.deepEqual(actual, entries)
  assert.equal(new Set(actual.map(api.sourceLabel)).size, 4)
  assert.match(api.sourceLabel(actual[3]), /8\.1/)
})

test('pull requires an explicit OCI version or digest and forwards only the designated bridge', async () => {
  const calls = []
  const api = apiWith(async (ip, url, body, options) => {
    assert.equal(ip, host.ip)
    assert.equal(url, '/v1/pull_image')
    assert.deepEqual(options, { port: host.port, timeoutMs: 1800000 })
    calls.push(body)
    return { code: 200, data: { name: body.name || 'auto', android: body.android, reference: body.reference,
      image_id, architecture: 'x86_64', imported: true, arm_translation: body.arm_translation } }
  })
  const preset = { android: '16', reference: base.reference, architecture: 'x86_64', arm_translation: 'digitalis' }
  const custom = { android: '14', reference: 'registry.example:5000/org/android:14.0-latest' }
  const digest = { android: '12', reference: 'registry.example/android@' + image_id }
  await api.pullImage(host, preset, '')
  await api.pullImage(host, custom, 'demo14')
  await api.pullImage(host, digest, '')
  assert.deepEqual(calls, [
    { name: '', android: '16', reference: base.reference, arm_translation: 'digitalis' },
    { ...custom, name: 'demo14' }, { ...digest, name: '' }
  ])
  for (const reference of ['example/android', 'example/android@sha256:123', 'https://example/image:latest',
    'registry.example:5000/org/img', 'example/android:latest;uname', 'user:pass@registry.example/base:14']) {
    await assert.rejects(api.pullImage(host, { android: '14', reference }, ''), /无效/)
  }
  assert.equal(calls.length, 3)
  await assert.rejects(apiWith(async () => ({ code: 200, data: { imported: true } })).pullImage(host, custom, ''), /无法确认/)
})

test('market recipes import the pinned manifest and only select an exact, confirmed host profile', async () => {
  const digest = require('../../resources/redroid-images.json')['16.0.0_64only-latest'].amd64
  const recipe = { base: 'redroid/redroid@' + digest, android: 16, architecture: 'amd64' }
  const profile = { ...base, name: 'pinned16', reference: recipe.base, imported: true, image_id }
  const calls = []
  let result = profile
  const api = apiWith(async (ip, route, body, opts) => {
    assert.equal(ip, host.ip)
    assert.equal(opts.port, host.port)
    assert.equal(route, '/v1/pull_image')
    calls.push(body)
    return { code: 200, data: result }
  })
  const run = catalog => api.importRecipeBase(host, recipe, async () => catalog)
  for (const reference of [base.reference, 'redroid/redroid@sha256:123', 'example/base@' + digest]) {
    await assert.rejects(api.importRecipeBase(host, { ...recipe, base: reference }, async () => []), /无效/)
  }
  assert.equal(calls.length, 0)
  assert.equal(await run([base, profile]), 'pinned16')
  assert.deepEqual(calls, [{ reference: recipe.base, android: '16', name: '' }])
  for (const rows of [undefined, [], [profile, profile], [{ ...base, image_id: digest }],
    ...[{ name: 'changed' }, { reference: base.reference }, { android: '15' }, { disabled: true },
      { image_id: undefined }, { image_id: digest }, { architecture: 'arm64' }].map(diff => [{ ...profile, ...diff }])
  ]) await assert.rejects(run(rows), /核对镜像列表/)
  for (const diff of [{ reference: base.reference }, { architecture: 'arm64' }, { android: '15' }]) {
    result = { ...profile, ...diff }
    await assert.rejects(run([profile]), /核对镜像列表/)
  }
})

test('only POST /v1/pull_image extends the remote timeout', t => {
  const { forward } = require('../electron/secure-transport.cjs')
  const http = require('node:http')
  const timeouts = []
  t.mock.method(http, 'request', () => ({ setTimeout(ms) { timeouts.push(ms) }, on() {} }))
  for (const [method, route] of [['POST', '/v1/pull_image'], ['GET', '/v1/pull_image'], ['POST', '/v1/import_image']]) {
    forward({ method, headers: {}, once() {}, pipe() {} }, { once() {} }, { options: {} }, route)
  }
  assert.deepEqual(timeouts, [1800000, 900000, 900000])
})
