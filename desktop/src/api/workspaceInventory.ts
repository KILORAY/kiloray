import type { PhoneEntry } from '@/utils/numberInventory'

export interface NumberRecord {
  id: string
  phone: string
  apiHost: string
  apiHint: string
  country: string
  group: string
  status: string
}
export interface EmailRecord {
  id?: string
  name?: string
  domains?: string[]
  endpoint?: string
  apiToken?: string
  enabled?: boolean
  email?: string
  group: string
}
export interface Inventory { numbers: NumberRecord[]; emails: EmailRecord[] }
export type InventoryChange =
  | { numberImports: PhoneEntry[] }
  | { numberRemoveId: string }
  | { emails: EmailRecord[] }
export type InventoryResponse = { code: number; data?: Inventory; msg?: string }

// A renderer can reload after a build while macOS keeps the previous main process alive.
const restartRequired = (): InventoryResponse => ({ code: 503, msg: '请完全退出 KILORAY 后重新打开' })

export async function workspaceInventory(change?: InventoryChange): Promise<InventoryResponse> {
  const request = window.kilorayDesktop?.workspaceInventory
  if (!request) return restartRequired()
  try {
    return await request(change)
  } catch (error) {
    const message = String(error)
    if (message.includes('No handler registered') && message.includes('workspace:inventory')) return restartRequired()
    if (message.includes('仅资源池可访问工作空间资源')) return { code: 403, msg: '请重新进入资源池' }
    return { code: 500, msg: '资源池连接中断' }
  }
}
