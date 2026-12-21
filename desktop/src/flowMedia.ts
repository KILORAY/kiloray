import { apiRequest, apiUploadFile, pairedId } from './api/client'
import type { DeviceItem } from './types'

export const mediaLimit = 32
const directory = '/sdcard/DCIM/KILORAY'
const formats: Record<string,string> = {
  jpg:'image/jpeg', jpeg:'image/jpeg', png:'image/png', gif:'image/gif', webp:'image/webp',
  heic:'image/heic', heif:'image/heif', mp4:'video/mp4', mov:'video/quicktime', m4v:'video/x-m4v'
}
export const mediaAccept = Object.keys(formats).map(k => '.' + k).join(',')
export interface MediaItem {
  file: File
  name: string
  mime: string
  state: 'ready' | 'uploading' | 'scanning' | 'done' | 'failed'
  uploaded: boolean
  error: string
}
interface MediaTarget {
  key: string
  ip: string
  port: number
  route: string
}

// Capture immutable routing values before any file selection or network work.
export function mediaTarget(device: DeviceItem | undefined, app: string): MediaTarget | undefined {
  if (!device || !app || device.state !== 'running' || (device.os_type && device.os_type !== 'android') ||
      !/^KILO[A-F0-9]{20}$/.test(device.db_id) || !pairedId(device.host_ip)) return
  const {host_ip:ip, host_port:port=18182, db_id:id, created} = device
  if (!Number.isInteger(port) || port < 1 || port > 65535) return
  return { key: JSON.stringify([ip, port, id, created, app]), ip, port, route: '/android_api/v2/' + id + '/file/' }
}

function matches(header: Uint8Array, ext: string) {
  const ascii = (start: number, length: number) => String.fromCharCode(...header.subarray(start, start + length))
  switch (ext) {
    case 'jpg': case 'jpeg': return ascii(0,3) === '\xff\xd8\xff'
    case 'png': return ascii(0,8) === '\x89PNG\r\n\x1a\n'
    case 'gif': return ['GIF87a','GIF89a'].includes(ascii(0,6))
    case 'webp': return ascii(0,4) === 'RIFF' && ascii(8,4) === 'WEBP'
    default: {
      if (ascii(4,4) !== 'ftyp') return false
      const brand = ascii(8,4)
      if (ext === 'heic' || ext === 'heif') return /^(heic|heix|hevc|hevx|mif1|msf1)$/.test(brand)
      return /^(isom|iso[2-9]|avc1|mp4[12]|M4V |MSNV|dash|qt  )$/.test(brand)
    }
  }
}

export async function prepareMedia(file: File): Promise<MediaItem> {
  // Leave room for multipart boundaries under the gateway's 512 MiB body limit.
  if (!file.size || file.size > 511 * 1024 ** 2) throw Error('请选择非空文件，单个文件最大 511 MiB')
  const ext = /^.+\.([a-z0-9]+)$/i.exec(file.name)?.[1].toLowerCase()
  if (!ext || !Object.hasOwn(formats, ext) || /[\\/\x00-\x1f]/.test(file.name)) throw Error('不支持此文件格式')
  const mime = formats[ext]
  if (file.type && file.type !== 'application/octet-stream' && file.type !== mime &&
      !(ext === 'm4v' && file.type === 'video/mp4')) throw Error('文件类型与后缀不符')
  const head = new Uint8Array(await file.slice(0, 16).arrayBuffer())
  if (head.length < 12 || !matches(head, ext)) throw Error('文件头与媒体格式不符')
  return {file, name:'kiloray-' + crypto.randomUUID() + '.' + ext, mime, state:'ready', uploaded:false, error:''}
}

export async function uploadMedia(target: MediaTarget, items: MediaItem[], current: () => boolean) {
  const queue = items.filter(item => item.state === 'ready' || item.state === 'failed')
  if (!queue.length || queue.length > mediaLimit || !current()) return
  let next = 0
  async function worker() {
    while (next < queue.length && current()) {
      const item = queue[next++]
      item.error = ''
      if (item.uploaded) continue
      item.state = 'uploading'
      const form = new FormData()
      form.append('dir_path', directory)
      // The random destination is unique to this selection. An explicit retry
      // after a lost receipt writes the same file instead of creating copies.
      form.append('overwrite', 'true')
      form.append('file', item.file, item.name)
      try {
        const reply = await apiUploadFile<{path: string; size: number}>(target.ip, target.route + 'import', form, target.port)
        if (!current()) return
        if (reply.code !== 200 || reply.data?.path !== directory + '/' + item.name || reply.data.size !== item.file.size) {
          item.error = reply.code === 409 ? '设备忙，请稍后重试' : '未确认上传，请重试'
          item.state = 'failed'
          continue
        }
        item.uploaded = true
        item.state = 'scanning'
      } catch {
        if (!current()) return
        item.state = 'failed'
        item.error = '上传中断，请检查连接后重试'
      }
    }
  }
  await Promise.all([worker(), worker()])
  const uploaded = queue.filter(item => item.uploaded)
  if (!uploaded.length || !current()) return
  for (const item of uploaded) item.state = 'scanning'
  let verified = false
  try {
    const response = await apiRequest<boolean>(target.ip, target.route + 'media_scan', {
      paths: uploaded.map(item => directory + '/' + item.name),
      mime_types: uploaded.map(item => item.mime)
    }, {port: target.port})
    verified = response.code === 200 && response.data === true
  } catch { /* Leave the original files in place for a scan-only retry. */ }
  if (!current()) return
  for (const item of uploaded) {
    item.state = verified ? 'done' : 'failed'
    item.error = verified ? '' : '文件已传，请重试图库扫描'
  }
}
