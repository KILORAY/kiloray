import {ref,reactive} from 'vue'
import type { HostRecord } from '@/types'
export interface TemplateInfo {
  name:string; version:string; label:string; brand:string; model:string; sha256:string; original:string
}
export const localTemplates = ref<TemplateInfo[]>([])
export const pendingSync = ref('')
export const statuses = reactive<Record<string,string>>({})
export const automaticHosts=ref<string[]>([])
export async function readLibrary() {
  automaticHosts.value = await window.kilorayDesktop?.templates?.('policy') || []
  localTemplates.value = await window.kilorayDesktop?.templates?.('list') || []
}
export function titleOf(row:any) {
  const label=localTemplates.value.find(t=>t.name===row.adiName && t.model===row.model)?.label || row.model_name
  return label && label!==row.model ? label+' · '+row.model : row.brand+' '+row.model
}
export const autoKey=(h:HostRecord)=>h.id+'/'+h.ip+':'+h.port
let queue=Promise.resolve()
export function syncLibrary(h:HostRecord, items:TemplateInfo[]) {
  const task=queue.then(()=>send(h,items))
  queue=task.then(()=>{},()=>{})
  return task
}
async function send(h:HostRecord,items:TemplateInfo[]) {
  const key=autoKey(h)
  const api=window.kilorayDesktop
  if (!api?.templates || !items.length) throw Error('请先确认模板库和同步状态')
  pendingSync.value=autoKey(h)
  statuses[key]='正在核对主机模板…'
  let stop: (() => void) | undefined
  try {
    stop = api.onTemplateProgress?.((done, total) => { statuses[key] = '正在同步 ' + done + ' / ' + total })
    const r=await api.templates('sync',{host:{ip:h.ip,port:h.port},names:items.map(i=>i.name)})
    statuses[key]='已核对 '+r.verified+' 条 · 跳过已有 '+r.skipped+' 条'+
      (r.failed.length?' · 未确认 '+r.failed.length+' 条（'+r.failed.slice(0,3).join('、')+'）':'')
    window.dispatchEvent(new Event('templates-updated'))
    return r
  } catch(e) {
    statuses[key]='同步失败，请检查连接后重试'
    throw e
  } finally { pendingSync.value=''; stop?.() }
}
