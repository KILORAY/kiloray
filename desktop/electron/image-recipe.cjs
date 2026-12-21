// Only the primary window can select files, export a kit or submit a validated
// recipe. Neither imported Dockerfiles nor scripts are executed by Electron.
const { randomUUID } = require('node:crypto')
const { constants, createWriteStream } = require('node:fs')
const fs = require('node:fs/promises')
const path = require('node:path')
const { pipeline } = require('node:stream/promises')
const { inflateRawSync } = require('node:zlib')

const MiB = 1024 ** 2
const kinds = {
  apk: { name: 'APK', extensions: ['apk'], max: 1024 },
  wallpaper: { name: '壁纸', extensions: ['jpeg', 'jpg', 'png'], max: 8 },
  overlay: { name: '系统文件', extensions: ['*'], max: 256 }
}
function check(ok, message) { if (!ok) throw new Error(message) }

function validRef(value, tagged) {
  if (typeof value !== 'string' || value.length > 255 || /[^a-zA-Z0-9._/@:-]/.test(value)) return false
  const ref = value.match(/^([^@]+)(@sha256:[a-f0-9]{64})?$/)
  if (!ref || (tagged && (ref[2] || value !== value.toLowerCase()))) return false
  const parts = ref[1].split('/')
  const final = parts.pop().match(/^([^:]+)(?::([\w][\w.-]{0,127}))?$/)
  if (!final || (tagged && !final[2])) return false
  if (parts[0]?.includes(':')) {
    const registry = parts.shift().match(/^([a-z0-9.-]+):([1-9][0-9]{0,4})$/)
    if (!registry || Number(registry[2]) > 65535 || !registry[1].split('.').every(s => /^[a-z0-9]+(-[a-z0-9]+)*$/.test(s))) return false
  }
  return [...parts, final[1]].every(s => /^[a-z0-9]+(?:(?:[.]|__?|-+)[a-z0-9]+)*$/.test(s))
}

function validTarget(target) {
  if (typeof target !== 'string' || target.length > 512 || !target.startsWith('/') ||
      !target.slice(1).split('/').every(s => /^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,254}$/.test(s))) return false
  if (/^\/system\/etc\/kiloray(?:\/|$)/.test(target)) return false
  return /^\/(system|vendor)\/bin\/.+/.test(target) ||
    /^\/(system|vendor)\/etc\/init\/.+\.rc$/.test(target) ||
    /^\/(system|vendor)\/etc\/.+\.(xml|conf|cfg|json|ini|prop|txt|pb|toml|yaml|yml)$/.test(target) ||
    /^\/vendor\/lib(?:64)?\/hw\/[^/]+\.so$/.test(target)
}

function defaults(recipe) {
  const data = { version: 1, android: recipe.android }
  const formats = {
    launcher: /^[A-Za-z]\w*(?:\.[A-Za-z]\w*)+(?:\/\.?[a-zA-Z_][a-zA-Z0-9_$.]*)?$/,
    locale: /^[a-zA-Z]{2,3}(?:[-_][a-zA-Z0-9]{2,8})*$/,
    country: /^[a-zA-Z]{2}$/,
    timezone: /^[a-zA-Z0-9_+.-]+(?:\/[a-zA-Z0-9_+.-]+)*$/
  }
  for (const [key, pattern] of Object.entries(formats)) {
    const value = recipe[key]
    if (value === undefined || value === '') continue
    check(typeof value === 'string' && value.length <= 255 && pattern.test(value), '无效的镜像设置 ' + key)
    data[key] = value
  }
  if (data.timezone) {
    try { new Intl.DateTimeFormat('en', { timeZone: data.timezone }) }
    catch { throw new Error('无效的时区') }
  }
  if (data.country) data.country = data.country.toUpperCase()
  const pair = data.locale?.match(/^(.+)[-_]([a-zA-Z]{2})$/)
  if (pair) {
    check(!data.country || data.country === pair[2].toUpperCase(), '语言和地区不一致')
    data.locale = pair[1]
    data.country = pair[2].toUpperCase()
  }
  if (recipe.wallpaper) data.wallpaper = true
  return data
}

// Check the root manifest in memory. This does not verify signing or ABI compatibility.
async function checkApk(file, size) {
  const end = Buffer.alloc(Math.min(size, 65557))
  await file.read(end, 0, end.length, size - end.length)
  const pos = end.lastIndexOf('PK\x05\x06')
  const error = '请选择独立安装的 APK 文件'
  check(pos >= 0 && pos + 22 <= end.length, error)
  const bytes = end.readUInt32LE(pos + 12)
  const offset = end.readUInt32LE(pos + 16)
  check(bytes > 0 && bytes <= 16 * MiB && offset + bytes <= size, error)
  const directory = Buffer.alloc(bytes)
  await file.read(directory, 0, bytes, offset)
  let manifest = false
  for (let p = 0; p < bytes;) {
    check(p + 46 <= bytes && directory.readUInt32LE(p) === 0x02014b50, error)
    const length = directory.readUInt16LE(p + 28)
    const name = directory.toString('utf8', p + 46, p + 46 + length)
    if (name === 'AndroidManifest.xml') {
      const method = directory.readUInt16LE(p + 10)
      const length = directory.readUInt32LE(p + 20)
      const start = directory.readUInt32LE(p + 42)
      check(!manifest && [0, 8].includes(method) && length > 0 && length <= 16 * MiB, error)
      const local = Buffer.alloc(30)
      await file.read(local, 0, 30, start)
      const body = start + 30 + local.readUInt16LE(26) + local.readUInt16LE(28)
      check(local.readUInt32LE() === 0x04034b50 && body + length <= offset, error)
      const raw = Buffer.alloc(length)
      await file.read(raw, 0, length, body)
      const xml = method === 8 ? inflateRawSync(raw, { maxOutputLength: 16 * MiB }) : raw
      check(xml.length >= 8 && xml.readUInt32LE() === 0x00080003 && xml.readUInt32LE(4) === xml.length, error)
      // Android binary XML stores short strings as length-prefixed UTF-8 or UTF-16.
      for (const key of ['split', 'uses-split', 'configForSplit']) {
        const text = String.fromCharCode(key.length) + key + '\0'
        check(!xml.includes(Buffer.from(text)) && !xml.includes(Buffer.from(text, 'utf16le')), error)
      }
      manifest = true
    }
    p += 46 + length + directory.readUInt16LE(p + 30) + directory.readUInt16LE(p + 32)
    check(p <= bytes, error)
  }
  check(manifest, error)
}

function identity(stat) { return [stat.dev, stat.ino, stat.size, stat.mtimeMs, stat.ctimeMs].join(':') }

async function chooseFile(input, kind, name = path.basename(input)) {
  const def = kinds[kind]
  check(typeof name === 'string' && name.length > 0 && name.length <= 255 &&
    !/[\\/\x00-\x1f\x7f]/.test(name) && name !== '.' && name !== '..', '文件名无效')
  check(kind === 'overlay' || def.extensions.includes(path.extname(name).slice(1).toLowerCase()), '文件类型不符')
  const source = path.join(await fs.realpath(path.dirname(input)), path.basename(input))
  const stat = await fs.lstat(source)
  check(stat.isFile() && stat.size > 0 && stat.size <= def.max * MiB, '请选择非空普通文件，最大 ' + def.max + ' MiB')
  return { id: randomUUID(), name, size: stat.size, kind, source, identity: identity(stat) }
}

async function validateAndCopyAsset(item, output) {
  const file = await fs.open(item.source, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
  const message = '源文件已更改，请重新选择'
  try {
    check(identity(await file.stat()) === item.identity, message)
    if (item.kind === 'apk') await checkApk(file, item.size)
    if (item.kind === 'wallpaper') {
      const header = Buffer.alloc(8)
      await file.read(header, 0, 8, 0)
      check(header.toString('hex') === '89504e470d0a1a0a' || header.toString('hex').startsWith('ffd8ff'), '壁纸应为 PNG 或 JPEG')
    }
    if (output) {
      await pipeline(file.createReadStream({ autoClose: false, start: 0, end: item.size - 1 }),
        createWriteStream(output, { flags: 'wx', mode: 0o600 }))
      check((await fs.stat(output)).size === item.size, message)
    }
    check(identity(await file.stat()) === item.identity, message)
  } finally { await file.close() }
}

function plan(recipe, selected) {
  const { base, tag, android, architecture, apps, overlays } = recipe
  check(recipe.include_gms === undefined || typeof recipe.include_gms === 'boolean', 'GMS 选项无效')
  const gmsBase = (architecture === 'arm64' && base === 'redroid/redroid:16.0.0_64only-latest') ||
    (architecture === 'amd64' && base === 'kiloray/android16-x86_64-digitalis:75f62f9202b7')
  check(!recipe.include_gms || (recipe.require_gms === true && android === 16 && gmsBase),
    '加入 Google 服务需要匹配的 Android 16 ARM64 或 x86_64 Digitalis 基础镜像')
  check(recipe.require_gms === undefined || typeof recipe.require_gms === 'boolean', 'GMS 检查选项无效')
  check(validRef(base, false) && validRef(tag, true), '请检查 Docker 引用与新镜像标签')
  const original = base.split('@')[0]
  check(tag !== original && tag !== original + ':latest', '新标签不能与基础镜像相同')
  check(['arm64', 'amd64'].includes(architecture) && Number.isInteger(android) && android >= 1 && android <= 99, '无效的架构或 Android 版本')
  check(Array.isArray(apps) && Array.isArray(overlays) && apps.length <= 32 && overlays.length <= 32, '最多 32 个应用及 32 个系统文件')
  const data = defaults(recipe)
  const assets = []
  function add(id, kind, target, executable = false) {
    const item = selected.get(id)
    check(item && item.kind === kind, '请选择有效的本地文件')
    check(!assets.some(a => a.item.identity === item.identity || a.target === target ||
      a.target.startsWith(target + '/') || target.startsWith(a.target + '/')), '重复文件或目标路径冲突')
    assets.push({ item, name: 'asset-' + assets.length, target, mode: executable ? '0755' : '0644' })
  }
  for (const id of apps) add(id, 'apk', '/system/app/Kiloray' + randomUUID().replaceAll('-', '') + '/base.apk')
  if (recipe.wallpaper) add(recipe.wallpaper, 'wallpaper', '/system/etc/kiloray/wallpaper')
  for (const overlay of overlays) {
    check(validTarget(overlay?.target) && typeof overlay.executable === 'boolean', '系统文件路径或权限无效')
    add(overlay.id, 'overlay', overlay.target, overlay.executable)
  }
  const encoded = Buffer.from(JSON.stringify(data)).toString('base64')
  const dockerfile = [
    'FROM ' + base,
    // Never set --chmod=0644 on COPY. It can remove search permission from
    // BuildKit-created directories containing APKs, configuration and wallpaper.
    ...assets.map(a => 'COPY --link ' + JSON.stringify([a.name, a.target])),
    'LABEL app.kiloray.defaults="' + encoded + '"', ''
  ].join('\n')
  const { launcher, locale, country, timezone } = recipe
  const manifest = {
    version: 1, base, tag, android, architecture, launcher, locale, country, timezone,
    ...(recipe.include_gms ? { include_gms: true } : {}),
    ...(recipe.require_gms ? { require_gms: true } : {}),
    assets: assets.map(({ item, target, mode }, slot) => ({
      slot, kind: item.kind, name: item.name,
      ...(item.kind === 'overlay' ? { target, executable: mode === '0755' } : {})
    }))
  }
  return { assets, dockerfile, manifest }
}

async function openRecipe(input, selected, standalone) {
  const invalid = '无效的 KILORAY 构建包'
  const info = await fs.lstat(input)
  if (standalone) check(info.isFile() && /\.json$/i.test(input), invalid)
  else check(info.isDirectory(), '请选择普通目录')
  const dir = standalone ? null : await fs.realpath(input)
  const file = await fs.open(standalone ? input : path.join(dir, 'kiloray.json'), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
  let data
  try {
    const stat = await file.stat()
    check(stat.isFile() && stat.size > 0 && stat.size <= 128 * 1024, invalid)
    const bytes = Buffer.alloc(stat.size)
    check((await file.read(bytes, 0, bytes.length, 0)).bytesRead === bytes.length &&
      identity(await file.stat()) === identity(stat), invalid)
    try { data = JSON.parse(bytes.toString('utf8')) }
    catch { throw new Error(invalid) }
  } finally { await file.close() }
  check(data?.version === 1 && Array.isArray(data.assets) && data.assets.length <= 65, invalid)
  // A single-file selection never grants access to adjacent files.
  check(!standalone || data.assets.length === 0, '含附件的配方请使用「打开构建包」选择整个目录')
  const { base, tag, android, architecture, launcher, locale, country, timezone } = data
  const recipe = { base, tag, android, architecture, launcher, locale, country, timezone, apps: [], overlays: [] }
  check(data.include_gms === undefined || data.include_gms === false, '请在主机打包界面手动选择加入 Google 服务')
  if (data.require_gms !== undefined) recipe.require_gms = data.require_gms
  const pending = new Map()
  for (const [slot, asset] of data.assets.entries()) {
    check(asset?.slot === slot && typeof asset.name === 'string' &&
      typeof asset.kind === 'string' && Object.hasOwn(kinds, asset.kind), invalid)
    // Never interpret a name in the manifest as a path, even a relative one.
    const source = path.join(dir, 'asset-' + slot)
    const item = await chooseFile(source, asset.kind, asset.name)
    check(item.source === source, invalid)
    pending.set(item.id, item)
    if (item.kind === 'apk') recipe.apps.push(item.id)
    else if (item.kind === 'wallpaper') {
      check(!recipe.wallpaper, invalid)
      recipe.wallpaper = item.id
    } else recipe.overlays.push({ id: item.id, target: asset.target, executable: asset.executable })
  }
  plan(recipe, pending)
  for (const item of pending.values()) await validateAndCopyAsset(item)
  for (const item of pending.values()) selected.set(item.id, item)
  return { recipe, files: [...pending.values()].map(({ id, name, size }) => ({ id, name, size })) }
}

function buildScript({ base, tag, architecture }, archive) {
  return [
    '#!/bin/bash', 'set -euo pipefail', 'cd -P -- "$(dirname -- "$0")"',
    "base='" + base + "'", "tag='" + tag + "'", "platform='linux/" + architecture + "'", "archive='../" + archive + "'",
    'if [[ -e "$archive" || -L "$archive" ]]; then echo "归档文件已存在" >&2; exit 1; fi',
    'actual=$(docker image inspect --format "{{.Os}}/{{.Architecture}}" "$base")',
    'if [[ "$actual" != "$platform" ]]; then echo "基础镜像架构不符" >&2; exit 1; fi',
    'if docker image inspect "$tag" >/dev/null 2>&1; then echo "新标签已存在" >&2; exit 1; fi',
    'DOCKER_BUILDKIT=1 docker build --network=none --pull=false --platform "$platform" -t "$tag" .',
    'tmp=$(mktemp ../.kiloray-XXXXXX)', "trap 'unlink \"$tmp\"' EXIT",
    'docker save "$tag" | gzip -c > "$tmp"',
    'ln -n "$tmp" "$archive"', 'echo "$archive"',
    'if (( $(wc -c < "$archive") >= 536870912 )); then echo "归档超过 512 MiB，请核对目标主机导入上限" >&2; fi', ''
  ].join('\n')
}

function registerImageRecipe({ ipcMain, dialog, shell, translate = key => key, getMainWindow, getHosts = () => [], remoteBase }) {
  const selections = new WeakMap()
  let busy = false
  function handle(channel, action) {
    ipcMain.handle(channel, async (event, input) => {
      const win = getMainWindow()
      check(win && !win.isDestroyed() && event.sender === win.webContents && event.senderFrame === win.webContents.mainFrame, '仅允许主窗口操作')
      check(!busy, '当前已有导出或选择操作')
      if (!selections.has(event.sender)) selections.set(event.sender, new Map())
      busy = true
      try { return await action(win, selections.get(event.sender), input) }
      finally { busy = false }
    })
  }
  handle('image:pick-recipe-files', async (win, selected, kind) => {
    check(typeof kind === 'string' && Object.hasOwn(kinds, kind), '不支持的文件类型')
    const result = await dialog.showOpenDialog(win, {
      properties: kind === 'wallpaper' ? ['openFile'] : ['openFile', 'multiSelections'], filters: [{ ...kinds[kind], name: translate(kinds[kind].name) }]
    })
    if (result.canceled) return []
    check(result.filePaths.length <= (kind === 'wallpaper' ? 1 : 32), '选择的文件过多')
    const items = await Promise.all(result.filePaths.map(file => chooseFile(file, kind)))
    for (const item of items) selected.set(item.id, item)
    return items.map(({ id, name, size }) => ({ id, name, size }))
  })
  handle('image:open-recipe', async (win, selected, mode) => {
    check(mode === undefined || mode === 'json', '无效的 KILORAY 构建包')
    const standalone = mode === 'json'
    const result = await dialog.showOpenDialog(win, standalone
      ? { title: translate('打开配方'), properties: ['openFile'], filters: [{ name: 'JSON', extensions: ['json'] }] }
      : { title: translate('打开构建包'), properties: ['openDirectory'] })
    return result.canceled ? null : openRecipe(result.filePaths[0], selected, standalone)
  })
  handle('image:build-recipe', async (win, selected, { recipe, host }) => {
    const { buildImage } = require('./image-build.cjs')
    const planForHost = plan(recipe, selected)
    return buildImage({
      host, hosts: getHosts(), remoteBase, ...planForHost, copyAsset: validateAndCopyAsset,
      progress(stage) {
        if (!win.isDestroyed()) win.webContents.send('image:build-progress', stage)
      }
    })
  })
  handle('image:export-recipe', async (win, selected, recipe) => {
    check(!recipe.require_gms, 'GMS 组件检查仅支持主机打包并导入')
    const { assets, dockerfile, manifest } = plan(recipe, selected)
    const result = await dialog.showOpenDialog(win, { title: translate('导出构建包'), properties: ['openDirectory', 'createDirectory'] })
    if (result.canceled) return { saved: false }
    const parent = result.filePaths[0]
    check((await fs.lstat(parent)).isDirectory(), '请选择普通目录')
    const dir = await fs.mkdtemp(path.join(await fs.realpath(parent), 'KILORAY-'))
    const archive = path.basename(dir) + '.tar.gz'
    const write = (name, text, mode = 0o600) => fs.writeFile(path.join(dir, name), text, { flag: 'wx', mode })
    try {
      for (const asset of assets) {
        const destination = path.join(dir, asset.name)
        await validateAndCopyAsset(asset.item, destination)
        await fs.chmod(destination, Number.parseInt(asset.mode, 8))
      }
      await write('kiloray.json', JSON.stringify(manifest, null, 2) + '\n')
      await write('Dockerfile', dockerfile)
      await write('.dockerignore', ['*', '!Dockerfile', ...assets.map(a => '!' + a.name), ''].join('\n'))
      await write('build.command', buildScript(recipe, archive), 0o700)
      await write('README.md', [
        '# KILORAY 镜像构建包', '',
        '基础镜像 `' + recipe.base + '` 必须已在本地，并且与 Android ' + recipe.android + ' 和 linux/' + recipe.architecture + ' 一致。',
        '仅使用可信的完整 APK 与系统文件。请先检查 Dockerfile，系统文件会替换目标路径。宿主不验证 APK 签名或设备兼容性。',
        '使用支持 COPY --link 的 Docker BuildKit，在此目录手动运行 `./build.command`。',
        '构建完成后目标标签为 `' + recipe.tag + '`，归档位于上一级目录 `' + archive + '`。',
        '再次编辑时，在定制镜像中选择「打开构建包」，选中包含 kiloray.json 的此目录。移除自选应用后重新导出，新镜像将从基础镜像重新构建。',
        '导入请求上限见目标主机的导入窗口，包含表单开销。壁纸和启动器需要支持镜像预设的 KILORAY 宿主，在新建云机时应用。请先验证空白机启动。', ''
      ].join('\n'))
    } catch (error) {
      await fs.rm(dir, { recursive: true })
      throw error
    }
    shell.showItemInFolder(dir)
    return { saved: true, path: dir }
  })
}

module.exports = { registerImageRecipe }
