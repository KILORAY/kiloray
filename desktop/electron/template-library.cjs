// A catalog stays outside the app bundle, user profile and Git checkout.
const path = require('node:path')
const os = require('node:os')
const fs = require('node:fs/promises')
const {createHash, randomUUID} = require('node:crypto')
const {request, resolveTarget} = require('./image-build.cjs')
const directory = path.join(os.homedir(), 'Library/Application Support/KILORAY-Templates')
const file = path.join(directory, 'library.json')
const hash = bytes => createHash('sha256').update(bytes).digest('hex')
const limit = 16 * 1024 ** 2
function parse(bytes) {
  if (bytes.length > limit) throw Error('模板库超过 16 MiB')
  const {format, templates} = JSON.parse(bytes.toString())
  if (format !== 1 || !Array.isArray(templates) || !templates.length || templates.length > 5000)
    throw Error('无效的模板库')
  const names = new Set(), ids = new Set()
  for (const r of templates) {
    if (!/^[\w-]{1,128}\.zip$/.test(r.name) || !/^[1-9]\d?$/.test(r.version) ||
        !['brand','model','label','name','version','sha256','original'].every(k =>
          typeof r[k] === 'string' && r[k].length && r[k].length <= 160) ||
        !/^[a-f0-9]{64}$/.test(r.original) || typeof r.data !== 'string' || r.data.length > 100000 ||
        hash(Buffer.from(r.data,'base64')) !== r.sha256 || ids.has(r.sha256.slice(0,24)) || names.has(r.name))
      throw Error('模板内容损坏或重复')
    names.add(r.name)
    ids.add(r.sha256.slice(0,24))
  }
  return templates
}
async function read() {
  try { return parse(await fs.readFile(file)) }
  catch (e) { if (e.code === 'ENOENT') return []; throw e }
}
function publicRows(rows) {
  return rows.map(({name,version,label,brand,model,original,sha256}) =>
    ({name,version,label,brand,model,original,sha256}))
}
async function download(url, digest) {
  const src = new URL(url)
  if (src.protocol !== 'https:' || src.username || src.password || !/^[a-f0-9]{64}$/.test(digest))
    throw Error('请填写 HTTPS 地址和模板库 SHA-256')
  const response = await fetch(src, {redirect:'error', signal:AbortSignal.timeout(60000)})
  if (!response.ok) throw Error('模板库下载失败')
  const parts = []
  let size = 0
  for await (const part of response.body) {
    if ((size += part.length) > limit) throw Error('模板库过大')
    parts.push(part)
  }
  const bytes = Buffer.concat(parts)
  if (hash(bytes) !== digest) throw Error('模板库摘要不符，原库已保留')
  const next = parse(bytes)
  const merged = new Map((await read()).map(r=>[r.name,r]))
  for (const row of next) {
    if (merged.has(row.name) && merged.get(row.name).sha256 !== row.sha256)
      throw Error('有同名不同内容的模板，原库已保留')
    merged.set(row.name,row)
  }
  const data = Buffer.from(JSON.stringify({format:1, templates:[...merged.values()]}))
  const result = publicRows(parse(data))
  await fs.mkdir(directory, {recursive:true, mode:0o700})
  const tmp = file+'.'+randomUUID()
  try {
    await fs.writeFile(tmp,data,{mode:0o600,flag:'wx'})
    await fs.rename(tmp,file)
  } finally { await fs.rm(tmp,{force:true}) }
  return result
}
function matches(row, item) {
  return item && [row.sha256,row.original].some(d=>item.adiID==='import-'+d.slice(0,24)) &&
    String(item.aosp_version)===row.version && item.brand===row.brand && item.model===row.model
}
async function sync(target, rows, progress=()=>{}, send=request) {
  async function list() {
    const data = await send(target,'/v1/get_adi_list')
    if (!Array.isArray(data?.list)) throw Error('无法确认主机模板清单')
    return new Map(data.list.map(i=>[i.adiName,i]))
  }
  const existing = await list()
  const known = new Set([...existing.values()].map(i=>i.adiID))
  let skipped = 0, count = 0
  for (const row of rows) {
    if (matches(row,existing.get(row.name))) skipped++
    else if (!existing.has(row.name) && !known.has('import-'+row.sha256.slice(0,24))) {
      const boundary = 'kiloray-'+randomUUID()
      const body = Buffer.concat([
        Buffer.from('--'+boundary+'\r\nContent-Disposition: form-data; name="adiZip"; filename="'+row.name+'"\r\nContent-Type: application/zip\r\n\r\n'),
        Buffer.from(row.data,'base64'),Buffer.from('\r\n--'+boundary+'--\r\n')
      ])
      try {
        await send(target,'/v1/import_adi',{headers:{'Content-Type':'multipart/form-data; boundary='+boundary,
          'Content-Length':body.length}, body:[body],finished:()=>{}})
      } catch { /* Final readback also covers lost upload receipts. */ }
    }
    progress(++count,rows.length)
  }
  const after = await list()
  const failed = rows.filter(r=>!matches(r,after.get(r.name))).map(r=>r.label)
  return {verified:rows.length-failed.length,skipped,failed}
}
function register({ipcMain,getMainWindow,getHosts,remoteBase}) {
  const pending = new Set()
  ipcMain.handle('templates:library',async(event,op,arg)=>{
    const win=getMainWindow()
    if (!win || win.isDestroyed() || event.sender!==win.webContents || event.senderFrame!==win.webContents.mainFrame)
      throw Error('请从主窗口操作')
    if (op==='policy') {
      const config=path.join(directory,'auto.json')
      let entries
      try { entries=JSON.parse(await fs.readFile(config,'utf8')) }
      catch(e){ if(e.code!=='ENOENT')throw e; entries=[] }
      if (arg) {
        const h=getHosts().find(h=>h.ip===arg.ip && h.port===arg.port && h.id===arg.id)
        if (!h || !h.ip.endsWith('.kiloray.invalid')) throw Error('自动同步仅支持已配对主机')
        const key=h.id+'/'+h.ip+':'+h.port
        entries=entries.filter(i=>i!==key)
        if(arg.enabled) entries.push(key)
        const tmp=config+'.'+randomUUID()
        await fs.writeFile(tmp,JSON.stringify(entries),{mode:0o600,flag:'wx'})
        await fs.rename(tmp,config)
      }
      return entries
    }
    if (op==='list') return publicRows(await read())
    if (op==='download') return download(arg.url,arg.digest)
    if (op!=='sync') throw Error('未知模板操作')
    const target=resolveTarget(arg.host,getHosts(),remoteBase)
    const key=arg.host.ip+':'+arg.host.port
    if (pending.has(key)) throw Error('此主机正在同步')
    pending.add(key)
    try {
      const names=new Set(arg.names)
      const rows=(await read()).filter(r=>names.has(r.name))
      if (!rows.length || rows.length!==names.size) throw Error('请刷新模板库')
      return await sync(target,rows,(done,total)=>{
        if (!win.isDestroyed()) win.webContents.send('templates:progress',done,total)
      })
    } finally { pending.delete(key) }
  })
}
module.exports = {register, read, parse, sync, matches, publicRows}
