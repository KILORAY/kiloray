const test = require('node:test')
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const source = readFileSync(path.join(__dirname, '../src/api/imageProfiles.ts'), 'utf8')
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } })
function apiWith(apiRequest) {
  const api = {}
  new Function('exports', 'require', compiled.outputText)(api, name => {
    if (name === '@/i18n') return { t: key => key }
    assert.equal(name, '@/api/client')
    return { apiRequest }
  })
  return api
}

const image_id = 'sha256:' + '1'.repeat(64)
const packages = {
  'com.google.android.gms': '/product/priv-app/Gms/Gms.apk',
  'com.google.android.gsf': '/system/priv-app/Gsf.apk',
  'com.android.vending': '/system/product/priv-app/Play/Play.apk'
}
const full = { image_id, packages, missing: [], complete: true }
const image = { name: 'fixture', reference: 'fixture/image:16', image_id, gms_system_apks: { image_id, packages } }
const host = { ip: 'fixture.invalid', port: 17222 }

test('crash summaries distinguish unavailable, incomplete and healthy observations', () => {
  const { crashSummary } = apiWith()
  const counts = Object.fromEntries(Object.keys(packages).map(id => [id, 0]))
  const clean = { readable: true, total: 0, advanced_protection: 0, packages: counts }
  assert.equal(crashSummary({}), '')
  assert.equal(crashSummary({ crashes: clean }), '崩溃记录 0')
  for (const change of [{ readable: false }, { total: 1 }, { packages: {} }, { total: -1 }, { advanced_protection: 1 }]) {
    assert.equal(crashSummary({ crashes: { ...clean, ...change } }), '崩溃记录不可用')
  }
})

test('both import paths require the exact catalog profile and receipt before checking GMS', () => {
  const { importedProfile } = apiWith()
  const receipt = { reference: image.reference, imageId: image.image_id }
  assert.equal(importedProfile([image], image.name, receipt), image)
  assert.equal(importedProfile([image], 'other-profile', receipt), undefined)
  assert.equal(importedProfile([image], image.name, { ...receipt, reference: 'fixture/changed:16' }), undefined)
  assert.equal(importedProfile([image], image.name, { ...receipt, imageId: 'sha256:' + 'a'.repeat(64) }), undefined)
})

test('only a complete current digest and three distinct privileged APKs allow a GMS requirement', () => {
  const api = apiWith()
  assert.equal(api.gmsKind(image), 'complete')
  assert.equal(api.gmsKind({ ...image, gms_check: full }), 'complete')
  const invalid = [
    { ...full, image_id: 'sha256:' + '2'.repeat(64) },
    { ...full, complete: false }, { ...full, packages: {} }, { ...full, missing: ['com.android.vending'] },
    ...['/data/app/Play.apk', '/system/priv-app/../Play.apk', packages['com.google.android.gms']].map(value =>
      ({ ...full, packages: { ...packages, 'com.android.vending': value } }))
  ]
  for (const gms_check of invalid) assert.equal(api.gmsKind({ ...image, gms_check }), 'unchecked')
  const absent = { image_id, packages: {}, missing: Object.keys(packages), complete: false }
  assert.equal(api.gmsKind({ ...image, gms_check: absent }), 'absent')
  assert.equal(api.gmsKind({ ...image, disabled: true }), 'unchecked')
})

test('the exact host and reference are checked and changed or malformed replies are rejected', async () => {
  let data = full
  const api = apiWith(async (ip, url, body, options) => {
    assert.equal(ip, host.ip)
    assert.equal(url, '/v1/check_gms_image')
    assert.deepEqual(body, { name: image.name, reference: image.reference })
    assert.deepEqual(options, { port: host.port, timeoutMs: 620000 })
    return { code: 200, data }
  })
  assert.deepEqual(await api.checkGmsImage(host, image), full)
  data = { ...full, image_id: 'sha256:' + '2'.repeat(64) }
  await assert.rejects(api.checkGmsImage(host, image), /变更/)
  data = { ...full, missing: ['com.android.vending'] }
  await assert.rejects(api.checkGmsImage(host, image), /完整/)
})

test('runtime errors are not treated as missing packages or a trigger for a legacy retry', async () => {
  let code = 502
  const attempts = []
  const api = apiWith(async (ip, url, body, options) => {
    assert.equal(ip, host.ip)
    assert.equal(options.port, host.port)
    assert.equal(body, undefined)
    attempts.push(url)
    if (url.endsWith('/google/get_enabled')) return { code: 200, data: { packages: {} } }
    return { code, msg: 'unavailable', data: { booted: true, store_launchable: true, packages: {} } }
  })
  await assert.rejects(api.readGmsStatus(host, 'GUEST'), /unavailable/)
  code = 200
  await assert.rejects(api.readGmsStatus(host, 'GUEST'), /完整/)
  assert.deepEqual(attempts, Array(2).fill('/android_api/v1/gms_status/GUEST'))
  code = 501
  assert.deepEqual((await api.readGmsStatus(host, 'GUEST')).legacy, Array(3).fill('未检测到'))
  assert.equal(attempts.at(-1), '/android_api/v2/GUEST/google/get_enabled')
})
