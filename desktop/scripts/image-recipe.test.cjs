const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const os = require('node:os')
const { execFileSync } = require('node:child_process')
const { registerImageRecipe } = require('../electron/image-recipe.cjs')

const recipe = { base: 'registry.local:5000/android:16', tag: 'kiloray/demo:v1', android: 16,
  architecture: 'arm64', apps: [], overlays: [], timezone: 'Asia/Shanghai' }

async function fixture(t) {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'kiloray-kit-'))
  t.after(() => fs.rm(dir, { recursive: true }))
  const win = { webContents: { mainFrame: {} }, isDestroyed: () => false }
  const event = { sender: win.webContents, senderFrame: win.webContents.mainFrame }
  const handlers = {}
  const ui = { dir, file: '', event, handlers,
    open: mode => handlers['image:open-recipe'](event, mode),
    pick: kind => handlers['image:pick-recipe-files'](event, kind),
    save: changes => handlers['image:export-recipe'](event, { ...recipe, ...changes })
  }
  registerImageRecipe({
    ipcMain: { handle(key, handler) { handlers[key] = handler } },
    getMainWindow: () => win,
    dialog: { async showOpenDialog(parent, options) {
      assert.equal(parent, win)
      return { canceled: !!ui.cancel, filePaths: [options.properties.includes('openDirectory')
        ? (options.properties.includes('createDirectory') ? dir : ui.revealed) : ui.file] }
    } },
    shell: { showItemInFolder(p) { ui.revealed = p } }
  })
  return ui
}

test('exports unique non-executed build kit and versioned defaults without leaking source paths', async t => {
  const ui = await fixture(t)
  ui.file = path.join(ui.dir, 'a $ (1).png')
  await fs.writeFile(ui.file, Buffer.from('89504e470d0a1a0a', 'hex'))
  const [wall] = await ui.pick('wallpaper')
  assert.deepEqual(Object.keys(wall), ['id', 'name', 'size'])
  ui.file = path.join(ui.dir, 'host file')
  await fs.writeFile(ui.file, 'test overlay')
  const [overlay] = await ui.pick('overlay')
  const options = { launcher: 'com.example/.Home', locale: 'zh-CN', wallpaper: wall.id,
    overlays: [{ id: overlay.id, target: '/vendor/bin/hw/example', executable: true }] }
  const { saved, path: dir } = await ui.save(options)
  assert.ok(saved)
  assert.equal(ui.revealed, dir)
  const dockerfile = await fs.readFile(path.join(dir, 'Dockerfile'), 'utf8')
  assert.ok(!dockerfile.includes(ui.dir))
  assert.match(dockerfile, /COPY --link .*vendor\/bin\/hw\/example/)
  assert.doesNotMatch(dockerfile, /--chmod/)
  assert.equal((await fs.stat(path.join(dir, 'asset-0'))).mode & 0o777, 0o644)
  assert.equal((await fs.stat(path.join(dir, 'asset-1'))).mode & 0o777, 0o755)
  assert.match(dockerfile, /system\/etc\/kiloray\/wallpaper/)
  const encoded = dockerfile.match(/app.kiloray.defaults="([^"]+)"/)[1]
  assert.deepEqual(JSON.parse(Buffer.from(encoded, 'base64')), {
    version: 1, android: 16, timezone: 'Asia/Shanghai', locale: 'zh', country: 'CN', launcher: 'com.example/.Home', wallpaper: true
  })
  const script = path.join(dir, 'build.command')
  assert.ok((await fs.stat(script)).mode & 0o100)
  execFileSync('/bin/bash', ['-n', script])
  assert.match(await fs.readFile(script, 'utf8'), /docker build --network=none .*--platform/)
  const manifest = await fs.readFile(path.join(dir, 'kiloray.json'), 'utf8')
  for (const secret of [ui.dir, wall.id, overlay.id]) assert.ok(!manifest.includes(secret))
  const reopened = await ui.open()
  const [newWall, newOverlay] = reopened.files
  assert.equal(newWall.name, wall.name)
  assert.notEqual(newWall.id, wall.id)
  assert.notEqual(newOverlay.id, overlay.id)
  assert.deepEqual(reopened.recipe, {
    ...recipe, ...options, country: undefined, wallpaper: newWall.id,
    overlays: [{ ...options.overlays[0], id: newOverlay.id }]
  })
  const reexport = await ui.save({ ...reopened.recipe, tag: 'kiloray/demo:v2' })
  assert.equal(await fs.readFile(path.join(reexport.path, 'Dockerfile'), 'utf8'), dockerfile)
  assert.notEqual((await ui.save({ launcher: 'com.example' })).path, dir)
})

test('standalone market JSON keeps the exact platform digest and never loads adjacent assets', async t => {
  const ui = await fixture(t)
  const digest = require('../../resources/redroid-images.json')['16.0.0_64only-latest'].arm64
  const manifest = { version: 1, base: 'redroid/redroid@' + digest, android: 16, architecture: 'arm64',
    tag: 'kiloray/test:v1', locale: 'zh', country: 'CN', timezone: 'Asia/Shanghai', assets: [] }
  ui.file = path.join(ui.dir, 'kiloray (1).json')
  await fs.writeFile(ui.file, JSON.stringify(manifest))
  const reopened = await ui.open('json')
  assert.deepEqual(reopened.files, [])
  assert.equal(reopened.recipe.base, manifest.base)
  assert.equal(reopened.recipe.timezone, manifest.timezone)
  assert.equal(reopened.recipe.architecture, manifest.architecture)
  await fs.writeFile(path.join(ui.dir, 'asset-0'), Buffer.from('89504e470d0a1a0a', 'hex'))
  const assets = [{ slot: 0, kind: 'wallpaper', name: 'example.png' }]
  await fs.writeFile(ui.file, JSON.stringify({ ...manifest, assets }))
  await assert.rejects(ui.open('json'), /打开构建包/)
  await fs.writeFile(ui.file, JSON.stringify({ ...manifest, architecture: 'other' }))
  await assert.rejects(ui.open('json'), /架构/)
  await fs.writeFile(ui.file, JSON.stringify(manifest) + ' '.repeat(128 * 1024))
  await assert.rejects(ui.open('json'))
  await fs.rename(ui.file, ui.file + '.real')
  await fs.symlink(ui.file + '.real', ui.file)
  await assert.rejects(ui.open('json'))
  await assert.rejects(ui.open('unexpected'))
  ui.cancel = true
  assert.equal(await ui.open('json'), null)
})

test('rejects non-main IPC, unpicked IDs, injection, duplicate tags and invalid defaults', async t => {
  const ui = await fixture(t)
  await assert.rejects(ui.handlers['image:export-recipe']({ ...ui.event, sender: {} }, recipe))
  await assert.rejects(ui.handlers['image:pick-recipe-files']({ ...ui.event, senderFrame: {} }, 'overlay'))
  for (const bad of [{ base: 'abc\nRUN bad' }, { tag: 'a:$(id)' }, { tag: recipe.base }, { tag: 'repository' },
    { apps: ['/tmp/secret.apk'] }, { android: 0 }, { architecture: '--foo' }, { launcher: 'com.example;cmd' },
    { timezone: 'Not/A_Zone' }, { locale: 'fr-FR', country: 'CN' }]) await assert.rejects(ui.save(bad))
  ui.cancel = true
  assert.equal(await ui.open(), null)
  assert.deepEqual(await ui.save({}), { saved: false })
  assert.deepEqual(await fs.readdir(ui.dir), [])
})

test('guards selected file identity, file kind, symlinks and overlay traversal', async t => {
  const ui = await fixture(t)
  ui.file = path.join(ui.dir, 'selected')
  await fs.writeFile(ui.file, 'a')
  const [{ id }] = await ui.pick('overlay')
  await assert.rejects(ui.save({ wallpaper: id }))
  const apply = target => ui.save({ overlays: [{ id, target, executable: false }] })
  for (const target of ['/system/etc/kiloray/test.conf', '/vendor/bin/../other', '/vendor/bin/\nbad',
    '/data/key', '/system/root', '/system/etc/foo.apk']) await assert.rejects(apply(target))
  await fs.writeFile(ui.file, 'changed')
  await assert.rejects(apply('/vendor/lib64/hw/example.so'))
  await fs.rename(ui.file, ui.file + '.real')
  await fs.symlink(ui.file + '.real', ui.file)
  await assert.rejects(ui.pick('overlay'))
  await assert.rejects(apply('/vendor/etc/init/test.rc'))
  assert.deepEqual((await fs.readdir(ui.dir)).sort(), ['selected', 'selected.real'])
})

test('GMS checks cannot be skipped through local export', async t => {
  const ui = await fixture(t)
  await assert.rejects(ui.save({ require_gms: true }), /GMS/)
  assert.deepEqual(await fs.readdir(ui.dir), [])
  const { path: dir } = await ui.save({ locale: 'en' })
  const metadata = path.join(dir, 'kiloray.json')
  const manifest = JSON.parse(await fs.readFile(metadata, 'utf8'))
  assert.equal(manifest.require_gms, undefined)
  await fs.writeFile(metadata, JSON.stringify({ ...manifest, include_gms: true, require_gms: true }))
  await assert.rejects(ui.open(), /手动选择加入 Google 服务/)
  await fs.writeFile(metadata, JSON.stringify({ ...manifest, require_gms: true }))
  assert.equal((await ui.open()).recipe.require_gms, true)
  await fs.writeFile(metadata, JSON.stringify({ ...manifest, require_gms: 'yes' }))
  await assert.rejects(ui.open(), /GMS/)
})

test('rejects a renamed file without an Android manifest', async t => {
  const ui = await fixture(t)
  ui.file = path.join(ui.dir, 'test.apk')
  await fs.writeFile(ui.file, 'bogus')
  const [file] = await ui.pick('apk')
  await assert.rejects(ui.save({ apps: [file.id] }), /APK/)
  assert.deepEqual(await fs.readdir(ui.dir), ['test.apk'])
})

test('a single APK gets an isolated application directory and a split APK is rejected', async t => {
  const ui = await fixture(t)
  ui.file = path.join(ui.dir, 'application.apk')
  // Minimal byte fixtures for the ZIP/AXML checks. No executable application.
  const entry = Buffer.from('AndroidManifest.xml')
  async function pick(split) {
    const manifest = Buffer.alloc(32)
    manifest.writeUInt32LE(0x00080003)
    manifest.writeUInt32LE(manifest.length, 4)
    if (split) manifest.write('\x05split\x00', 12)
    const local = Buffer.alloc(30), central = Buffer.alloc(46), end = Buffer.alloc(22)
    local.writeUInt32LE(0x04034b50)
    local.writeUInt16LE(entry.length, 26)
    central.writeUInt32LE(0x02014b50)
    central.writeUInt32LE(manifest.length, 20)
    central.writeUInt16LE(entry.length, 28)
    end.writeUInt32LE(0x06054b50)
    end.writeUInt32LE(central.length + entry.length, 12)
    end.writeUInt32LE(local.length + entry.length + manifest.length, 16)
    await fs.writeFile(ui.file, Buffer.concat([local, entry, manifest, central, entry, end]))
    return (await ui.pick('apk'))[0].id
  }
  const dir = (await ui.save({ apps: [await pick(false)], timezone: '' })).path
  assert.match(await fs.readFile(path.join(dir, 'Dockerfile'), 'utf8'), /\/system\/app\/Kiloray[a-f0-9]+\/base\.apk/)
  const reopened = await ui.open()
  assert.equal(reopened.recipe.apps[0], reopened.files[0].id)
  const clean = await ui.save({ ...reopened.recipe, apps: [], tag: 'kiloray/demo:v2' })
  const dockerfile = await fs.readFile(path.join(clean.path, 'Dockerfile'), 'utf8')
  assert.ok(dockerfile.startsWith('FROM ' + recipe.base + '\n'))
  assert.doesNotMatch(dockerfile, /COPY/)
  await assert.rejects(ui.save({ apps: [await pick(true)] }), /APK/)
})

test('opening rejects traversal, symlinks, invalid data and oversized kits', async t => {
  const ui = await fixture(t)
  ui.file = path.join(ui.dir, 'wall.png')
  await fs.writeFile(ui.file, Buffer.from('89504e470d0a1a0a', 'hex'))
  const [wall] = await ui.pick('wallpaper')
  const { path: dir } = await ui.save({ wallpaper: wall.id })
  const metadata = path.join(dir, 'kiloray.json')
  const asset = path.join(dir, 'asset-0')
  const manifest = JSON.parse(await fs.readFile(metadata, 'utf8'))
  for (const change of [{ slot: '../wall.png' }, { name: '../wall.png' }, { kind: 'constructor' }]) {
    await fs.writeFile(metadata, JSON.stringify({ ...manifest, assets: [{ ...manifest.assets[0], ...change }] }))
    await assert.rejects(ui.open())
  }
  await fs.writeFile(metadata, JSON.stringify(manifest))
  await fs.writeFile(asset, 'bad PNG')
  await assert.rejects(ui.open())
  await fs.truncate(asset, 8 * 1024 ** 2 + 1)
  await assert.rejects(ui.open())
  await fs.unlink(asset)
  await fs.symlink(ui.file, asset)
  await assert.rejects(ui.open())
  await fs.unlink(asset)
  await fs.copyFile(ui.file, asset)
  await fs.rename(metadata, metadata + '.real')
  await fs.symlink(metadata + '.real', metadata)
  await assert.rejects(ui.open())
  await fs.unlink(metadata)
  await fs.writeFile(metadata, JSON.stringify(manifest) + ' '.repeat(128 * 1024))
  await assert.rejects(ui.open())
})

test('GMS readback uses only the selected device and separates versions, policy and missing packages', async () => {
  const ts = require('typescript')
  const source = await fs.readFile(path.join(__dirname, '../src/api/imageProfiles.ts'), 'utf8')
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } })
  const api = {}
  const calls = []
  const host = { ip: 'host.invalid', port: 1234 }
  const device = 'KILO' + 'F'.repeat(20)
  const packages = { 'com.google.android.gms': true, 'com.google.android.gsf': false }
  let state = { code: 200, data: { packages } }
  async function apiRequest(ip, url, body, options) {
    calls.push({ ip, url, body, ...options })
    if (url.endsWith('/google/get_enabled')) return state
    const pkg = url.split('=')[1]
    if (pkg === 'com.android.vending') throw Error('timeout')
    return { code: 200, data: { package_name: pkg, version_name: packages[pkg] ? '1.0' : null, version_code: 12 } }
  }
  new Function('exports', 'require', compiled.outputText)(api, name => {
    if (name === '@/i18n') return { t: key => key }
    assert.equal(name, '@/api/client')
    return { apiRequest }
  })
  assert.deepEqual(await api.readGmsVersions(host, device), ['1.0 · 已启用', '#12 · 已停用', '未检测到'])
  assert.equal(calls.length, 3)
  packages['com.android.vending'] = true
  assert.equal((await api.readGmsVersions(host, device))[2], '版本未知 · 已启用')
  state = { code: 501, msg: 'unavailable' }
  await assert.rejects(api.readGmsVersions(host, device), /unavailable/)
  for (const call of calls) {
    assert.equal(call.ip, host.ip)
    assert.equal(call.port, host.port)
    assert.equal(call.body, undefined)
    assert.ok(call.url.startsWith('/android_api/v2/' + device + '/'))
    assert.match(call.url, /\/(google\/get_enabled|package\/info\?package_name=com\.[a-z.]+)$/)
  }
})
