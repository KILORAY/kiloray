// Upload a data-only recipe to a configured KILORAY host. The host already owns
// the base image, so no Docker executable, credentials or image archive is needed here.
const http = require('node:http')
const os = require('node:os')
const path = require('node:path')
const fs = require('node:fs/promises')
const { createReadStream } = require('node:fs')
const { randomUUID } = require('node:crypto')
const { pipeline } = require('node:stream/promises')

const MB = 1024 ** 2
const uncertain = '未能确认打包结果，请先刷新镜像列表并核对标签。'

function hasSystemApks(image) {
  const check = image.gms_system_apks
  return check?.image_id === image.image_id &&
    ['com.google.android.gms', 'com.google.android.gsf', 'com.android.vending'].every(name =>
      /^\/(?:system|product|system_ext|system\/product|system\/system_ext)\/priv-app\/(?:[^/]+\/)?[^/]+\.apk$/.test(check.packages?.[name]))
}

function request(host, endpoint, upload) {
  return new Promise((resolve, reject) => {
    const req = http.request({
      hostname: host.ip, port: host.port, path: (host.prefix || '') + endpoint, agent: false,
      method: upload ? 'POST' : 'GET', headers: upload?.headers
    }, async response => {
      try {
        let size = 0
        const buffers = []
        for await (const chunk of response) {
          if ((size += chunk.length) > 4 * MB) throw Error('主机响应过大')
          buffers.push(chunk)
        }
        const result = JSON.parse(Buffer.concat(buffers).toString('utf8'))
        if (response.statusCode !== 200 || result.code !== 200) {
          reject(Error(typeof result.msg === 'string' ? result.msg.slice(0, 400) : '主机无法打包镜像'))
          return
        }
        resolve(result.data)
      } catch { reject(Error(upload ? uncertain : '主机响应无效')) }
    })
    const fail = () => reject(Error(upload ? uncertain : '无法连接目标主机'))
    req.on('error', fail)
    req.setTimeout(upload ? 900000 : 15000, () => req.destroy(Error('连接超时')))
    if (upload) {
      req.once('finish', upload.finished)
      pipeline(upload.body, req).catch(fail)
    } else req.end()
  })
}

function form(manifest, assets, directory, finished) {
  const boundary = 'kiloray-' + randomUUID()
  const meta = Buffer.from(JSON.stringify(manifest))
  const parts = [{ name: 'kiloray.json', size: meta.length, data: meta },
    ...assets.map(({ name, item }) => ({ name, size: item.size }))]
  const tail = Buffer.from('--' + boundary + '--\r\n')
  const newline = Buffer.from('\r\n')
  let size = tail.length
  for (const part of parts) {
    part.header = Buffer.from('--' + boundary + '\r\nContent-Disposition: form-data; name="' +
      part.name + '"; filename="' + part.name + '"\r\nContent-Type: application/octet-stream\r\n\r\n')
    size += part.header.length + part.size + newline.length
  }
  async function* contents() {
    for (const part of parts) {
      yield part.header
      if (part.data) yield part.data
      else yield* createReadStream(path.join(directory, part.name))
      yield newline
    }
    yield tail
  }
  return {
    headers: { 'Content-Type': 'multipart/form-data; boundary=' + boundary, 'Content-Length': size, 'X-Kiloray-Build': '1' },
    body: contents(), size, finished
  }
}

function resolveTarget(host, hosts, remoteBase) {
  if (!host || typeof host.ip !== 'string' || !/^[a-zA-Z0-9._-]+$/.test(host.ip) ||
    !Number.isInteger(host.port) || host.port < 1 || host.port > 65535 ||
    !hosts.some(h => h.ip === host.ip && h.port === host.port)) throw Error('请重新选择已添加的主机')
  const target = { ip: host.ip, port: host.port }
  if (host.ip.toLowerCase().endsWith('.kiloray.invalid')) {
    const base = remoteBase?.(host.ip)
    if (!base) throw Error('公网主机尚未配对')
    const url = new URL(base)
    Object.assign(target, { ip: url.hostname, port: Number(url.port), prefix: url.pathname })
  }
  return target
}

async function buildImage({ host, hosts, manifest, assets, copyAsset, progress, remoteBase }) {
  const target = resolveTarget(host, hosts, remoteBase)
  progress('preparing')
  const health = await request(target, '/v1/heartbeat')
  if (manifest.include_gms && health?.gms_bundle_version !== 1) throw Error('请先升级主机以支持 Google 组件打包')
  if (manifest.include_gms && manifest.architecture === 'amd64' && health.gms_x86_base !== manifest.base) {
    throw Error('主机尚未支持该 x86_64 基础镜像的 Google 组件打包')
  }
  if (health?.image_build_version !== 1) throw Error('目标主机需要更新 KILORAY 服务才能直接打包')
  if (health.docker_status === false) throw Error('目标主机的容器服务未启动')
  const limit = health.image_upload_limit_mib === 4096 ? 4096 : 512
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'kiloray-upload-'))
  try {
    const upload = form(manifest, assets, directory, () => progress('building'))
    if (upload.size > limit * MB) throw Error('素材超过目标主机的 ' + limit + ' MiB 上传上限')
    for (const asset of assets) await copyAsset(asset.item, path.join(directory, asset.name))
    progress('uploading')
    const receipt = await request(target, '/v1/build_image', upload)
    progress('verifying')
    if (!receipt?.imported || !receipt.name || !/^sha256:[a-f0-9]{64}$/.test(receipt.image_id) ||
      receipt.reference !== manifest.tag || String(receipt.android) !== String(manifest.android)) throw Error(uncertain)
    let images
    try { images = await request(target, '/v1/get_img_list') } catch { throw Error(uncertain) }
    const profile = Array.isArray(images) && images.find(i => i.name === receipt.name && i.reference === manifest.tag &&
      i.image_id === receipt.image_id && i.imported === true && i.repository && !i.disabled)
    if (!profile) throw Error(uncertain)
    if (manifest.require_gms && (!hasSystemApks(receipt) || !hasSystemApks(profile))) {
      throw Error('主机未确认 GMS 系统组件，请核对镜像列表和服务版本')
    }
    return { name: receipt.name, reference: receipt.reference, image_id: receipt.image_id, imported: true }
  } finally { await fs.rm(directory, { recursive: true, force: true }) }
}

module.exports = { buildImage, request, resolveTarget }
