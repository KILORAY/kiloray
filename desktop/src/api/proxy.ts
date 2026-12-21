import { apiRequest } from './client'
import type { ProxyNode, DeviceItem } from '@/types'

export function proxyPayload(node: ProxyNode) {
  const protoMap: Record<string, string> = { ss: 'shadowsocks', ssr: 'shadowsocksr' }
  const payload: Record<string, any> = {
    engineType: 0,
    proxyType: 'proxy',
    proxyName: protoMap[node.protocol] || node.protocol,
    ip: node.host,
    port: node.port
  }
  if (['socks5', 'http', 'https'].includes(node.protocol)) {
    if (node.username) payload.account = node.username
    if (node.password) payload.password = node.password
  } else if (['ss', 'ssr'].includes(node.protocol)) {
    payload.cipher = node.extra?.cipher || 'aes-256-gcm'
    payload.password = node.password || ''
  } else {
    payload.uuid = node.password || ''
    if (node.extra?.servername) payload.servername = node.extra.servername
  }
  return payload
}

type ProxyTarget = Pick<DeviceItem, 'db_id' | 'host_ip' | 'host_port'>

export function setProxy(device: ProxyTarget, node: ProxyNode | null) {
  return applyProxy(device, node ? proxyPayload(node) : undefined)
}

export async function applyProxy(device: ProxyTarget, payload?: ReturnType<typeof proxyPayload>) {
  const opts = { port: device.host_port || 18182, timeoutMs: 60000 }
  const path = (action: string) => '/android_api/v1/proxy_' + action + '/' + device.db_id
  const result = await apiRequest(device.host_ip, path(payload ? 'set' : 'stop'), payload, opts)
  if (result.code !== 200) throw Error('设置失败')

  const read = await apiRequest(device.host_ip, path('get'), undefined, opts)
  if (read.code !== 200 || read.data?.db_id !== device.db_id || !('proxy_config' in read.data)) {
    throw Error('无法核对云机')
  }
  const config = read.data.proxy_config
  if (!payload) {
    if (config !== null && config?.enabled !== false) throw Error('未确认关闭代理')
    return
  }
  if (config?.enabled !== true || config.proxyMode !== 'proxy' ||
      ['ip', 'port', 'proxyName'].some(key => String(config[key]) !== String(payload[key]))) {
    throw Error('代理状态不一致')
  }
}
