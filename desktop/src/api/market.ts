import type { PluginManifest } from './plugins'

export interface MarketOffer extends Pick<PluginManifest, 'platforms' | 'permissions' | 'inputs'> {
  id: string
  productId: string
  name: string
  author: string
  description: string
  version: string
  publisher: string
  revision: number
  mode: string
  concurrency: number
  priceCents: number
}

export interface MarketState {
  user: { id: string; name: string } | null
  offers: MarketOffer[]
  licenses: {
    id: string; active: boolean; mode: string; concurrency: number
    activeLeases: number; remaining: number | null
  }[]
}

export type MarketJob = {
  id: string; ip: string; device: string; name: string; created?: string
  status: 'queued' | 'issuing' | 'connecting' | 'running' | 'stopping' | 'reconnecting' |
    'failed' | 'unknown' | 'cancelled' | 'success'
  step: string; calls: number; started?: number; finished?: number; error?: string; result?: unknown
}

export interface MarketBatch {
  id: string; offerId: string; name: string; jobs: MarketJob[]; limit: number
}

const messages: Record<string, string> = {
  LOGIN_REQUIRED: '登录已过期，请重新登录', BAD_CREDENTIALS: '用户名或密码错误',
  FACTOR_REQUIRED: '请输入动态验证码或恢复码', BAD_FACTOR: '验证码无效',
  INVALID_INPUT: '请检查输入内容', FORBIDDEN: '请检查账号和插件授权',
  UNAVAILABLE: '插件市场暂时不可用', CONFLICT: '插件已变更，请刷新市场',
  RATE_LIMIT: '请求过于频繁，请稍后重试', NETWORK: '无法连接插件市场',
  TIMEOUT: '连接插件市场超时', INVALID_RESPONSE: '插件市场响应异常',
  CAPACITY: '已达到并发上限', EXHAUSTED: '已用完授权次数', DISCONNECTED: '主机连接中断，执行状态待确认',
  CANCELLED: '已取消', BUSY: '当前任务尚未结束', HOST_REJECTED: '执行失败，请检查主机和授权', NO_HOST: '主机暂不可用',
}

export function marketError(code: string): string {
  if (Object.hasOwn(messages, code)) return messages[code]
  return /[\u4e00-\u9fff]/.test(code) ? code : messages.HOST_REJECTED
}

type Actions = {
  snapshot: MarketState; login: MarketState; logout: MarketState; acquire: MarketState
  start: MarketBatch; status: MarketBatch | null; cancel: MarketBatch | null; clear: null
}

export async function market<K extends keyof Actions>(action: K, payload?: object): Promise<Actions[K]> {
  // Electron IPC can only clone plain objects. Keep reactive proxies in the renderer.
  const reply = await window.kilorayDesktop?.market?.(action, payload && JSON.parse(JSON.stringify(payload)))
  if (!reply?.ok) throw new Error(reply?.code || 'NETWORK')
  return reply.value as Actions[K]
}
