'use strict'
const crypto = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')

const sha256 = bytes => crypto.createHash('sha256').update(bytes).digest('hex')
const cancelled = { state:'cancelled' }
const failure = error => ({ state:'error', error })
let exporting = false

function readKey(file, limit) {
  const { O_RDONLY, O_NOFOLLOW, O_NONBLOCK } = fs.constants
  const fd = fs.openSync(file, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
  try {
    const stat = fs.fstatSync(fd)
    if (!stat.isFile() || !stat.size || stat.size > limit) throw Error('key')
    const bytes = Buffer.alloc(limit + 1)
    const n = fs.readSync(fd, bytes)
    if (n !== stat.size) throw Error('key')
    return bytes.subarray(0, n).toString('utf8')
  } finally { fs.closeSync(fd) }
}

function sign(runtime, draft, privatePem) {
  const bundle = runtime.signBundle(draft.manifest, draft.source, privatePem)
  const publicPem = crypto.createPublicKey(privatePem).export({ type:'spki', format:'pem' })
  runtime.verifyBundle(bundle, publicPem)
  return { bundle, publicPem }
}

// Only native dialogs choose paths. The renderer never receives or supplies a
// filename for the private key, its contents, or an arbitrary script to sign.
async function publish({ win, trusted, dialog, shell, t, runtime }, request, mode) {
  if (exporting || !trusted()) return cancelled
  exporting = true
  let error = '请检查流程后重试'
  try {
    runtime ??= require('../dist/workflow-runtime.cjs')
    if (!['new', 'existing'].includes(mode) ||
        Object.keys(request).some(k => !['flow','id','name','version','labels'].includes(k))) return failure(error)
    const draft = runtime.flowPlugin(request)
    const base = draft.manifest.id + '-' + draft.manifest.version
    error = '请检查输出目录的写入权限'
    const output = await dialog.showOpenDialog(win, {
      title:t('选择插件导出目录'), buttonLabel:t('选择插件导出目录'),
      properties:['openDirectory','createDirectory','dontAddToRecent']
    })
    if (output.canceled || !trusted()) return cancelled
    const dir = path.join(output.filePaths[0],base)
    if (fs.existsSync(dir)) return failure('此版本已导出，请更改版本号或目录')
    const filters = [{ name:'Ed25519 · PKCS#8', extensions:['pem'] }]
    let keyFile
    if (mode === 'new') {
      const save = await dialog.showSaveDialog(win, {
        title:t('单独保存签名私钥'), message:t('私钥仅供自己保管，切勿上传或分享'),
        defaultPath:'KILORAY-private.pem', filters, properties:['dontAddToRecent']
      })
      if (save.canceled || !trusted()) return cancelled
      keyFile = save.filePath
      if (fs.existsSync(keyFile)) return failure('私钥文件已存在，请换名或使用已有私钥')
      // A new key cannot be placed inside the not-yet-created release folder.
      if (!fs.existsSync(path.dirname(keyFile))) return failure('私钥无法保存，请另选位置')
    } else {
      const selected = await dialog.showOpenDialog(win, {
        title:t('选择自己的签名私钥'), filters, properties:['openFile','dontAddToRecent']
      })
      if (selected.canceled || !trusted()) return cancelled
      keyFile = selected.filePaths[0]
    }
    error = '请选择有效的 Ed25519 私钥'
    const privatePem = mode === 'new'
      ? crypto.generateKeyPairSync('ed25519').privateKey.export({ type:'pkcs8', format:'pem' })
      : readKey(keyFile,runtime.MAX_KEY)
    const { bundle, publicPem } = sign(runtime, draft, privatePem)
    error = '请检查输出目录的写入权限'
    fs.mkdirSync(dir,{ mode:0o700 })
    // The submission form accepts file names of up to 160 characters.
    const filename = (base.length > 154 ? 'plugin-' + draft.manifest.version : base) + '.kplug'
    const packet = path.join(dir,filename)
    const write = { flag:'wx', mode:0o600 }
    const created = []
    try {
      const save = (file, data) => {
        const fd = fs.openSync(file, write.flag, write.mode)
        created.push(file)
        try { fs.writeFileSync(fd,data) } finally { fs.closeSync(fd) }
      }
      save(packet,bundle)
      save(path.join(dir,'public.pem'),publicPem)
      if (mode === 'new') {
        error = '私钥无法保存，请另选位置'
        save(keyFile,privatePem)
      }
    } catch {
      // Only unlink files created exclusively during this failed operation.
      for (const file of created) { try { fs.unlinkSync(file) } catch {} }
      try { fs.rmdirSync(dir) } catch {}
      return failure(error)
    }
    try { shell.showItemInFolder(packet) } catch {}
    return { state:'saved', publisher:sha256(publicPem), digest:sha256(bundle), filename }
  } catch {
    return failure(error)
  } finally { exporting = false }
}

module.exports = { publish }
