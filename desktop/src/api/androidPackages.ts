import { t } from '../i18n'
import { apiUploadFile } from './client'

const extensions = ['.apk', '.xapk', '.apks', '.apkm']
export const androidPackageAccept = extensions.join(',')
export const androidPackageFormats = extensions.map(ext => ext.slice(1).toUpperCase()).join(' / ')

function isPackage(file: File) {
  return extensions.some(ext => file.name.toLowerCase().endsWith(ext))
}

export function splitDroppedFiles(files: File[]) {
  const packages: File[] = []
  const others: File[] = []
  for (const file of files) (isPackage(file) ? packages : others).push(file)
  return { packages, others }
}

export function readPackageSelection(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = '' // Allow picking the same package again after a failed install.
  return files
}

export async function installAndroidPackages(ip: string, port: number, ids: string[], files: File[]) {
  if (!files.length || !files.every(isPackage)) throw new Error(t('请选择安装包（{formats}）', { formats: androidPackageFormats }))
  // The gateway limits each multipart body to 512 MiB. Upload each original
  // File once per host and allow time for the host to install on each device in turn.
  const targets = ids.join(',')
  const timeoutMs = 150000 + ids.length * 240000
  for (const file of files) {
    const form = new FormData()
    form.append('db_ids', targets)
    form.append('file', file)
    const name = file.name.split(/[\\/]/).pop()
    // A lost response may follow a successful install. Never replay the request
    // or expose the authenticated bridge URL from a transport exception.
    const res = await apiUploadFile(ip, '/android_api/v1/upload_file_android_batch', form, port, timeoutMs)
      .catch(() => null)
    if (!res) throw new Error(`${name} · ${t('连接中断，结果未确认')}`)
    if (res.code !== 200) throw new Error(`${name} · ${res.msg || t('安装失败')}`)
  }
}
