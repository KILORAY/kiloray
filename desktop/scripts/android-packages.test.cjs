const assert = require('node:assert/strict')
const path = require('node:path')
const test = require('node:test')

let server, android
test.before(async () => {
  const { createServer } = await import('vite')
  server = await createServer({ root: path.resolve(__dirname, '..'), configFile: false, appType: 'custom',
    server: { middlewareMode: true, watch: null, ws: false, hmr: false },
    optimizeDeps: { noDiscovery: true } })
  android = await server.ssrLoadModule('/src/api/androidPackages.ts')
})
test.after(async () => server?.close())

const archives = ['app.apk', 'game.XAPK', 'one.aPkS', 'two.APKM'].map(name => new File([name], name))

test('picker and drop recognize the same packages and leave other files for Download', () => {
  const others = ['app.apk.txt', 'photo.jpg', 'other.zip'].map(name => new File([], name))
  assert.equal(android.androidPackageAccept, '.apk,.xapk,.apks,.apkm')
  assert.equal(android.androidPackageFormats, 'APK / XAPK / APKS / APKM')
  const input = { files: archives, value: archives[0].name }
  const selected = android.readPackageSelection({ currentTarget: input })
  assert.equal(input.value, '', 'a failed package may be picked again')
  const dropped = android.splitDroppedFiles([...selected, ...others])
  assert.deepEqual(dropped.packages.map(f => f.name), archives.map(f => f.name))
  assert.deepEqual(dropped.others.map(f => f.name), others.map(f => f.name))
})

test('uploads one original archive at a time for all devices with a per-device timeout budget', async t => {
  const timeout = t.mock.method(AbortSignal, 'timeout', () => new AbortController().signal)
  let active = 0
  let peak = 0
  const fetch = t.mock.method(globalThis, 'fetch', async () => {
    peak = Math.max(peak, ++active)
    await new Promise(resolve => setImmediate(resolve))
    active--
    return Response.json({ code: 200, msg: 'success' })
  })
  await android.installAndroidPackages('fixture.invalid', 18182, ['one', 'two'], archives)
  assert.equal(peak, 1)
  assert.equal(fetch.mock.callCount(), archives.length)
  for (const [i, call] of fetch.mock.calls.entries()) {
    const [url, { method, body }] = call.arguments
    assert.equal(url, 'http://fixture.invalid:18182/android_api/v1/upload_file_android_batch')
    assert.equal(method, 'POST')
    assert.equal(body.get('db_ids'), 'one,two')
    const files = body.getAll('file')
    assert.equal(files.length, 1)
    assert.equal(files[0], archives[i])
    assert.equal(timeout.mock.calls[i].arguments[0], 150000 + 2 * 240000)
  }
})

test('invalid package selections fail before upload', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', () => assert.fail('unexpected upload'))
  for (const files of [[], [...archives, new File([], 'other.zip')]]) {
    await assert.rejects(android.installAndroidPackages('fixture.invalid', 18182, ['one'], files), /APKS.*APKM/)
  }
  assert.equal(fetch.mock.callCount(), 0)
})

test('names the failed archive, preserves Android diagnostics and stops the batch', async t => {
  const msg = 'INSTALL_FAILED_NO_MATCHING_ABIS: arm64-v8a / x86_64'
  for (const status of [200, 422]) {
    const fetch = t.mock.method(globalThis, 'fetch', async (_, { body }) => body.get('file') === archives[0]
      ? Response.json({ code: 200 }) : Response.json({ code: 422, msg }, { status }))
    await assert.rejects(android.installAndroidPackages('fixture.invalid', 18182, ['one'], archives),
      { message: `game.XAPK · ${msg}` })
    assert.equal(fetch.mock.callCount(), 2)
    fetch.mock.restore()
  }
})

test('a lost receipt is never retried and does not expose credentials or paths', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => {
    throw new Error('failed to fetch http://127.0.0.1:8181/private-key/')
  })
  const files = [new File([], 'C:\\private-folder\\demo.apk'), ...archives]
  await assert.rejects(android.installAndroidPackages('fixture.invalid', 18182, ['private-device'], files), error => {
    assert.match(error.message, /^demo\.apk · .+/)
    assert.doesNotMatch(error.message, /private|fixture|127\.0\.0\.1/)
    return true
  })
  assert.equal(fetch.mock.callCount(), 1)
})
