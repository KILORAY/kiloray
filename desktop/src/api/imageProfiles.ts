import { t } from '@/i18n'
import { apiRequest } from '@/api/client'
import type { HostRecord, ImageRecipe } from '@/types'

export interface ImageProfile {
  name: string
  reference?: string
  repository?: string
  android: string
  architecture?: string
  gpu?: string
  gpu_node?: string
  arm_translation?: string | null
  arm_translation_ready?: boolean
  arm_translation_check?: {
    android?: string | number
    image_id: string
    bridge: string
    bridge_library: string
    guest_abi: string
    apk_abi: string
    apk_sha256: string
    jni_result_verified: boolean
    checked_at: number
  }
  native_runtime?: boolean
  imported?: boolean
  image_id?: string
  gms_system_apks?: { image_id: string; packages: Record<string, string> }
  gms_check?: GmsCheck
  kiloray_defaults?: { locale?: string; country?: string; timezone?: string; launcher?: string; wallpaper?: boolean }
  validated?: boolean
  disabled?: boolean
}

export const translationBridges = [
  { id: 'digitalis', name: 'Digitalis', library: 'libberberis_arm64.so' },
  { id: 'ndk', name: 'NDK', library: 'libndk_translation.so' },
  { id: 'houdini', name: 'Houdini', library: 'libhoudini.so' }
] as const
const probeSha256 = '94d547ca814b614627fb73492d862fdacd60e5f98e8859c3a3fccf2aed3bc2ba'

export function imageArchitecture(image: Pick<ImageProfile, 'architecture'>) {
  const arch = typeof image.architecture === 'string' ? image.architecture.toLowerCase() : undefined
  return arch === 'aarch64' ? 'arm64' : arch === 'amd64' ? 'x86_64' : arch
}

export function supportsBridge(id: string, android: string | number) {
  if (id === 'digitalis') return String(android) === '16'
  return (id === 'ndk' || id === 'houdini') && /^1[2-7]$/.test(String(android))
}

// A successful boot alone doesn't prove that an ARM64-only APK executed JNI.
export function arm64Verified(image: ImageProfile) {
  const check = image.arm_translation_check
  const bridge = translationBridges.find(b => b.id === image.arm_translation)
  return !!check && !!bridge && !image.disabled && image.validated === true &&
    (image.arm_translation_ready === undefined || image.arm_translation_ready === true) &&
    (image.architecture === 'x86_64' || image.architecture === 'amd64') && supportsBridge(bridge.id, image.android) &&
    String(check.android === undefined ? '16' : check.android) === String(image.android) &&
    typeof image.image_id === 'string' && /^sha256:[0-9a-f]{64}$/.test(image.image_id) &&
    check.image_id === image.image_id && check.bridge === bridge.id && check.bridge_library === bridge.library &&
    check.guest_abi === 'x86_64' && check.apk_abi === 'arm64-v8a' && check.jni_result_verified === true &&
    check.apk_sha256 === probeSha256 &&
    Number.isSafeInteger(check.checked_at) && check.checked_at > 0
}

export function translationLabel(image: ImageProfile) {
  if (!image.arm_translation) return imageArchitecture(image) === 'x86_64' ? t('无 ARM 转译') : ''
  const bridge = translationBridges.find(b => b.id === image.arm_translation)
  return [bridge?.name, arm64Verified(image) ? t('ARM64 转译已验证') : t('ARM64 转译待验证')].filter(Boolean).join(' · ')
}

export function imageDescription(image: ImageProfile) {
  if (image.arm_translation) return translationLabel(image)
  const kind = image.imported ? t('自定义镜像') : image.native_runtime ? 'Native HAL' : t('基础镜像')
  return [kind, translationLabel(image)].filter(Boolean).join(' · ')
}

export function renderingLabel(image: ImageProfile) {
  if (image.gpu === 'guest') return t('渲染配置 · 软件')
  if (image.gpu !== 'host') return ''
  const node = /^\/dev\/dri\/(renderD[0-9]+)$/.exec(image.gpu_node ?? '')
  return node ? t('渲染配置 · 宿主机 GPU（{node}）', { node: node[1] }) : t('渲染配置 · 宿主机 GPU')
}

export function creationBlocker(image: ImageProfile) {
  if (image.disabled) return t('镜像已停用')
  if (!image.repository) return t('缺少建机引用')
  if (image.native_runtime && !image.validated) return t('系统启动待验证')
  if (!usableImage(image)) return t('ARM64 转译待核验')
  return ''
}

export function usableImage(image: ImageProfile) {
  return !image.disabled && (!image.native_runtime || image.validated === true) &&
    (((image.arm_translation == null || image.arm_translation === '') && image.arm_translation_check === undefined) ||
      arm64Verified(image))
}

export function imageOption(image: ImageProfile) {
  return ['Android ' + image.android, image.name, imageArchitecture(image), translationLabel(image),
    image.native_runtime && 'Native HAL', image.imported && !image.validated && t('启动未验证')]
    .filter(Boolean).join(' · ')
}

export function creationImages(catalog: ImageProfile[], requested?: string) {
  const images = catalog.filter(i => !creationBlocker(i))
  // Never silently switch to another profile if an explicit choice is no longer available.
  const choice = requested ? images.find(i => i.repository === requested) :
    images.find(arm64Verified) || images.find(i => i.native_runtime && i.validated) ||
    images.find(i => i.validated) || images.find(i => !i.imported) || images[0]
  return { images, choice }
}

export async function verifyTranslation(host: HostRecord, image: ImageProfile) {
  const { name, reference, image_id, arm_translation } = image
  if (!name || !reference || !image_id || !arm_translation || image.disabled ||
      imageArchitecture(image) !== 'x86_64' || !supportsBridge(arm_translation, image.android)) {
    throw Error(t('此镜像无法核验 ARM64 转译'))
  }
  const { code, msg, data } = await apiRequest<ImageProfile>(host.ip, '/v1/verify_translation',
    { name, reference }, { port: host.port, timeoutMs: 620000 })
  if (code !== 200) throw Error(msg || t('转译核验失败'))
  if (data?.name !== name || data.reference !== reference || data.image_id !== image_id ||
      data.arm_translation !== arm_translation || String(data.android) !== String(image.android)) {
    throw Error(t('镜像已变更，请刷新后重试'))
  }
  if (!arm64Verified(data)) throw Error(t('未确认 ARM64 转译结果'))
  // The verification endpoint returns the raw profile without the catalog's derived readiness flag.
  return { ...data, arm_translation_ready: true, repository: image.repository }
}

export interface ImageSource {
  compressed_bytes?: number
  android: string
  reference: string
  architecture?: string
  arm_translation?: string | null
}

export function sourceLabel(source: ImageSource) {
  const version = source.reference.includes(':8.1.') ? '8.1' : source.android
  return ['Android ' + version, imageArchitecture(source),
    source.reference.includes('_64only') ? t('仅 64 位') : t('标准版'),
    source.arm_translation && t('Digitalis ARM64 转译')].filter(Boolean).join(' · ')
}

export function validPullReference(reference: string) {
  const suffix = /(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}(?:@sha256:[a-f0-9]{64})?|@sha256:[a-f0-9]{64})$/
  const repository = /^(?:[a-z0-9.-]+:[0-9]+\/)?[a-z0-9]+(?:(?:[._]|__|-+|\/)[a-z0-9]+)*$/
  return typeof reference === 'string' && reference.length <= 255 && suffix.test(reference) &&
    repository.test(reference.replace(suffix, ''))
}

function validSource(source: ImageSource) {
  return !!source && /^[1-9][0-9]?$/.test(String(source.android)) && validPullReference(source.reference) &&
    (!source.arm_translation || source.arm_translation === 'digitalis' &&
      supportsBridge('digitalis', source.android) && imageArchitecture(source) === 'x86_64')
}

export async function listImageSources(host: HostRecord) {
  const { code, msg, data } = await apiRequest<ImageSource[]>(host.ip, '/v1/image_sources', undefined,
    { port: host.port, timeoutMs: 15000 })
  if (code !== 200 || !Array.isArray(data)) throw Error(msg || t('无法获取在线镜像'))
  return data.filter(validSource)
}

export async function pullImage(host: HostRecord, source: ImageSource, name: string) {
  if (!validSource(source)) throw Error(t('镜像版本或引用无效'))
  const { reference, arm_translation } = source
  const android = String(source.android)
  const { code, msg, data } = await apiRequest<ImageProfile>(host.ip, '/v1/pull_image',
    { name, reference, android, ...(arm_translation && { arm_translation }) }, { port: host.port, timeoutMs: 1800000 })
  if (code !== 200) throw Error(msg || t('下载镜像失败'))
  if (data?.imported !== true || !data.name || (name && data.name !== name) ||
      String(data.android) !== android || !data.reference || !data.image_id || !/^sha256:[0-9a-f]{64}$/.test(data.image_id) ||
      (data.arm_translation || '') !== (arm_translation || '') ||
      (source.architecture && imageArchitecture(data) !== imageArchitecture(source))) {
    throw Error(t('无法确认下载结果，请核对镜像列表'))
  }
  return data
}

// The Docker image ID is the config hash, not the registry manifest digest.
// Never substitute a mutable tag (even one from the built-in catalog).
export function pinnedRecipeBase(reference: string) {
  return /^redroid\/redroid@sha256:[a-f0-9]{64}$/.test(reference)
}

export async function importRecipeBase(host: HostRecord, recipe: Pick<ImageRecipe, 'base' | 'android' | 'architecture'>,
  refresh: () => Promise<ImageProfile[] | undefined>) {
  if (!pinnedRecipeBase(recipe.base)) throw Error(t('镜像版本或引用无效'))
  const source = { reference: recipe.base, android: String(recipe.android), architecture: recipe.architecture }
  const result = await pullImage(host, source, '')
  if (result.reference !== source.reference) throw Error(t('无法确认下载结果，请核对镜像列表'))
  const matches = (await refresh())?.filter(image => image.reference === source.reference)
  const image = matches?.[0]
  if (!image || matches?.length !== 1 || image.name !== result.name || image.image_id !== result.image_id ||
      String(image.android) !== source.android || imageArchitecture(image) !== imageArchitecture(source) ||
      image.arm_translation || !usableImage(image)) {
    throw Error(t('无法确认下载结果，请核对镜像列表'))
  }
  return image.name
}

export const gmsComponents = [
  { id: 'com.google.android.gms', get name() { return t('Google Play 服务') } },
  { id: 'com.google.android.gsf', get name() { return t('Google 服务框架') } },
  { id: 'com.android.vending', get name() { return t('Google Play 商店') } }
] as const

export interface GmsCheck {
  image_id: string
  packages: Record<string, string>
  missing: string[]
  complete: boolean
}

export interface ImageImportReceipt {
  target: string
  checkGms: boolean
  reference?: string
  imageId?: string
}

// Never verify a different catalog entry if a tag changed after the upload.
export function importedProfile(catalog: ImageProfile[], name: string, receipt: ImageImportReceipt) {
  const image = catalog.find(img => img.name === name)
  if (!image || !receipt.reference || receipt.reference !== image.reference ||
      (image.image_id && receipt.imageId && image.image_id !== receipt.imageId)) return
  return image
}

export function gmsCheckError(error: unknown) {
  return error instanceof Error && !(error instanceof TypeError || error instanceof DOMException)
    ? error.message : t('无法确认核验结果')
}

export interface GmsStatus {
  booted: boolean
  packages: Record<string, { installed: boolean; enabled: boolean; system: boolean; version: string }>
  store_launchable: boolean
  crashes?: {
    readable: boolean
    total: number | null
    packages: Record<string, number> | null
    advanced_protection: number | null
  }
}

export function crashSummary(data: GmsStatus) {
  const c = data.crashes
  if (!c) return ''
  const count = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
  const unavailable = t('崩溃记录不可用')
  if (c.readable !== true || !count(c.total) || !count(c.advanced_protection) ||
      c.advanced_protection > c.total || !c.packages) return unavailable
  const counts = gmsComponents.map(({ id }) => c.packages![id])
  if (!counts.every(count) || counts.reduce((a, b) => a + b, 0) !== c.total) return unavailable
  return t('崩溃记录') + ' ' + c.total + (c.advanced_protection ? ' · AdvancedProtection ' + c.advanced_protection : '')
}

const systemApk = /^\/(?:system|product|system_ext|system\/product|system\/system_ext)\/priv-app\/(?:[^/\x00-\x1f]+\/)?[^/\x00-\x1f]+\.apk$/
function validReport(report?: GmsCheck) {
  if (!report || typeof report.image_id !== 'string' || !/^sha256:[0-9a-f]{64}$/.test(report.image_id) ||
      !Array.isArray(report.missing) || !report.packages || Array.isArray(report.packages) ||
      typeof report.packages !== 'object' || report.complete !== (report.missing.length === 0)) return false
  const missing = new Set(report.missing)
  const paths = Object.values(report.packages)
  if (missing.size !== report.missing.length || missing.size + paths.length !== gmsComponents.length ||
      new Set(paths).size !== paths.length) return false
  return gmsComponents.every(({ id }) => missing.has(id) ? !(id in report.packages) :
    typeof report.packages[id] === 'string' && systemApk.test(report.packages[id]) && !/\/\.{1,2}\//.test(report.packages[id]))
}

// A newer check supersedes any previous build receipt, even when incomplete.
export function gmsCheck(image: ImageProfile): GmsCheck | undefined {
  if (image.disabled || (image.native_runtime && !image.validated)) return
  const legacy = image.gms_system_apks
  const report = image.gms_check !== undefined ? image.gms_check :
    legacy ? { ...legacy, missing: [], complete: true } : undefined
  return report?.image_id === image.image_id && validReport(report) ? report : undefined
}

export function gmsKind(image: ImageProfile) {
  const report = gmsCheck(image)
  return !report ? 'unchecked' : report.complete ? 'complete' :
    report.missing.length === gmsComponents.length ? 'absent' : 'partial'
}

export function gmsLabel(image: ImageProfile) {
  const report = gmsCheck(image)
  return !report ? t('GMS 未核验') : report.complete ? t('预装 GMS') : report.missing.length === gmsComponents.length ?
    t('未预装 GMS') : 'GMS ' + (gmsComponents.length - report.missing.length) + '/' + gmsComponents.length
}

export async function checkGmsImage(host: HostRecord, image: ImageProfile) {
  if (!image.name || !image.reference) throw Error(t('主机未提供镜像引用'))
  const res = await apiRequest<GmsCheck>(host.ip, '/v1/check_gms_image',
    { name: image.name, reference: image.reference }, { port: host.port, timeoutMs: 620000 })
  if (res.code === 404) throw Error(t('镜像已不可用或主机不支持 GMS 核验'))
  if (res.code === 501) throw Error(t('主机不支持镜像 GMS 核验'))
  if (res.code !== 200) throw Error(res.msg || t('无法核验 GMS'))
  if (!validReport(res.data)) throw Error(t('主机未返回完整的 GMS 核验结果'))
  if (image.image_id && res.data.image_id !== image.image_id) throw Error(t('镜像已变更，请刷新列表'))
  return res.data
}

export async function readGmsStatus(host: HostRecord, id: string) {
  const res = await apiRequest<GmsStatus>(host.ip, '/android_api/v1/gms_status/' + encodeURIComponent(id),
    undefined, { port: host.port, timeoutMs: 60000 })
  if (res.code === 404 || res.code === 501) return { legacy: await readGmsVersions(host, id) }
  if (res.code !== 200) throw Error(res.msg || t('无法读取云机 GMS 状态'))
  const data = res.data
  if (typeof data?.booted !== 'boolean' || typeof data.store_launchable !== 'boolean' ||
    !gmsComponents.every(({ id }) => {
      const app = data.packages?.[id]
      return typeof app?.installed === 'boolean' && typeof app.enabled === 'boolean' &&
        typeof app.system === 'boolean' && typeof app.version === 'string'
    })) throw Error(t('主机未返回完整的云机 GMS 状态'))
  return { data }
}

export async function readGmsVersions(host: HostRecord, id: string) {
  const base = '/android_api/v2/' + encodeURIComponent(id) + '/'
  const options = { port: host.port, timeoutMs: 15000 }
  const state = await apiRequest<{ packages: Record<string, boolean> }>(
    host.ip, base + 'google/get_enabled', undefined, options)
  if (state.code !== 200 || !state.data?.packages) throw Error(state.msg || t('无法读取 Google 组件状态'))
  const packages = state.data.packages
  return Promise.all(gmsComponents.map(async ({ id }) => {
    const enabled = packages[id]
    if (typeof enabled !== 'boolean') return t('未检测到')
    let version = t('版本未知')
    try {
      const info = await apiRequest<{ package_name: string; version_name?: string; version_code?: number }>(
        host.ip, base + 'package/info?package_name=' + id, undefined, options)
      if (info.code === 200 && info.data?.package_name === id) {
        if (info.data.version_name && info.data.version_name !== 'null') version = info.data.version_name
        else if (info.data.version_code) version = '#' + info.data.version_code
      }
    } catch { /* One package may not respond. Retain independently read enablement. */ }
    return version + ' · ' + (enabled ? t('已启用') : t('已停用'))
  }))
}

export async function listImages(host: HostRecord) {
  const res = await apiRequest<ImageProfile[]>(host.ip, '/v1/get_img_list', undefined, { port: host.port })
  if (res.code !== 200) throw new Error(res.msg || t('镜像列表不可用'))
  // Some hosts return a successful null catalog on an empty host.
  if (res.data === null) return []
  if (!Array.isArray(res.data)) throw new Error(t('镜像列表不可用'))
  return res.data
}

export async function pruneImages(host: HostRecord) {
  if (!confirm(t('清理「{host}」上的悬空镜像？此操作无法撤销。', { host: host.name }))) return false
  const res = await apiRequest(host.ip, '/v1/prune_images', undefined, { port: host.port })
  if (res.code !== 200) throw new Error(res.msg || t('清理失败'))
  if (!res.data?.pruned) throw new Error(t('主机未确认清理结果'))
  return true
}
