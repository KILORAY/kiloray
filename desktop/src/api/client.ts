import type { DeviceItem } from '../types'

// Only a paired host can address the authenticated loopback bridge. An alias
// with missing credentials must never fall through to a DNS or plain HTTP request.
export function isRemoteHost(ip: string) {
  return /(?:^|\.)kiloray\.invalid\.*$/i.test(ip.trim())
}

export function pairedId(ip: string) {
  return /^([a-f0-9]{32})\.kiloray\.invalid$/i.exec(ip)?.[1]?.toLowerCase()
}

export function baseUrl(ip: string, port = 18182): string {
  if (isRemoteHost(ip)) {
    const bridge = pairedId(ip) && window.kilorayDesktop?.remoteBase?.(ip)
    if (!bridge || !/^http:\/\/127\.0\.0\.1:\d+\/[\w.-]+$/.test(bridge)) throw new Error('请重新配对公网主机')
    return bridge
  }
  return `http://${ip}:${port}`
}

export function streamUrl(ip: string, port: number, preview = false, maxSize?: number): string {
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('投屏端口无效')
  const socket = isRemoteHost(ip)
    ? baseUrl(ip).replace(/^http:/, 'ws:') + '/_kiloray/ws/' + port
    : `ws://${ip}:${port}`
  if (preview) return socket + '/preview'
  if (maxSize === undefined) return socket
  if (!Number.isInteger(maxSize) || maxSize < 128 || maxSize > 4096) throw new Error('投屏尺寸无效')
  return socket + (isRemoteHost(ip) ? '' : '/') + '?max_size=' + maxSize
}

export async function downloadBackup(device: DeviceItem) {
  const { host_ip: ip, host_port: port, db_id: id } = device
  const desktop = window.kilorayDesktop
  if (!desktop) throw new Error('请使用桌面客户端导出备份')
  if (isRemoteHost(ip)) {
    await desktop.exportRemoteBackup(ip, id)
    return
  }
  await desktop.openExternal(baseUrl(ip, port) + '/backup/export?db_id=' + encodeURIComponent(id))
}

export interface ApiResp<T = any> {
  code: number
  data: T
  msg: string
}

export async function apiRequest<T = any>(
  ip: string,
  path: string,
  body?: any,
  opts?: { port?: number; method?: string; timeoutMs?: number; idempotencyKey?: string }
): Promise<ApiResp<T>> {
  const port = opts?.port ?? 18182
  const method = opts?.method ?? (body !== undefined ? 'POST' : 'GET')
  const headers: Record<string, string> = {}
  if (body !== undefined && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
  }
  if (opts?.idempotencyKey) {
    headers['Idempotency-Key'] = opts.idempotencyKey
  }
  const res = await fetch(`${baseUrl(ip, port)}${path}`, {
    method,
    redirect: 'error',
    headers,
    body: body === undefined ? undefined : body instanceof FormData ? body : JSON.stringify(body),
    signal: AbortSignal.timeout(opts?.timeoutMs ?? 60000)
  })
  return (await res.json()) as ApiResp<T>
}

export async function apiUploadFile<T = any>(
  ip: string,
  path: string,
  form: FormData,
  port = 18182,
  timeoutMs = 300000
): Promise<ApiResp<T>> {
  const res = await fetch(`${baseUrl(ip, port)}${path}`, {
    method: 'POST',
    redirect: 'error',
    body: form,
    signal: AbortSignal.timeout(timeoutMs)
  })
  return (await res.json()) as ApiResp<T>
}

export function base64ToBlob(b64: string, mime = 'application/octet-stream'): Blob {
  const bin = atob(b64)
  const arr = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i)
  return new Blob([arr], { type: mime })
}
