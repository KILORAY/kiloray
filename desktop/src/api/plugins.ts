import { apiRequest, pairedId } from './client'
import type { DeviceItem, HostRecord } from '../types'

export const permissionLabels = {
  'battery.read': '读取电池',
  'screen.hash': '检测画面变化',
  'screen.read': '读取页面控件和文字',
  'input.touch': '点击与滑动',
  'input.key': '操作系统按键',
  'input.text': '输入文字',
  'app.open': '打开应用',
} as const
export type PluginPermission = keyof typeof permissionLabels
export type PluginInput = { label: string } & (
  | { type: 'integer'; default: number; min: number; max: number }
  | { type: 'boolean'; default: boolean }
  | { type: 'string'; default: string }
)
export type PluginParams = Record<string, string | boolean | number>
export interface PluginManifest {
  sdkVersion: 1
  id: string
  version: string
  name: string
  kind: 'workflow' | 'node'
  platforms: NonNullable<DeviceItem['os_type']>[]
  permissions: PluginPermission[]
  inputs: Record<string, PluginInput>
  limits: { timeoutMs: number; maxCalls: number }
}
export interface InstalledPlugin {
  publisher: string
  digest: string
  manifest: PluginManifest
  trusted: boolean
}
export interface PluginRunOptions {
  id: string
  devices: readonly string[]
  grants: readonly string[]
  params: Record<string, unknown>
  limit?: number
}
export interface PluginBatch {
  id: string
  name: string
  version: string
  host: HostRecord
  error?: string
  plugin: { digest: string; publisher: string; id: string; version: string; grants: PluginPermission[] }
  jobs: {
    device: string; name: string; step: string; status: string; message: unknown
    duration_ms?: number; reads: number; fallback: boolean; logs: string[]
  }[]
}

const MAX_BYTES = 65536
const sha256 = /^[a-f0-9]{64}$/
const has = (obj: object, key: string) => Object.prototype.hasOwnProperty.call(obj, key)
const validLabel = (s: string) => typeof s === 'string' && !!s.trim() && [...s].length <= 80 &&
  !/[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff]/u.test(s)

function ensure(ok: unknown, message = '插件清单格式不正确'): asserts ok {
  if (!ok) throw Object.assign(new Error(message), { rejected: true })
}

function isObject(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value) &&
    (Object.getPrototypeOf(value) === null || Object.getPrototypeOf(value) === Object.prototype)
}

function checkFingerprint(value: string) {
  ensure(typeof value === 'string' && sha256.test(value), '需要完整的小写 SHA-256 指纹')
}

function checkBatchId(id: string) {
  ensure(typeof id === 'string' && /^[a-zA-Z0-9_-]{12,80}$/.test(id), '批次编号无效')
}

function parseField(spec: PluginInput, raw: unknown, form: boolean) {
  const invalid = '请检查参数「' + spec.label + '」'
  if (spec.type === 'integer') {
    const n = form && typeof raw === 'string' && /^-?(0|[1-9][0-9]*)$/.test(raw) ? Number(raw) : raw
    ensure(typeof n === 'number' && Number.isSafeInteger(n) && n >= spec.min && n <= spec.max,
      invalid + '，请输入 ' + spec.min + ' 至 ' + spec.max + ' 的整数')
    return n
  }
  if (spec.type === 'boolean') {
    ensure(typeof raw === 'boolean', invalid)
    return raw
  }
  ensure(spec.type === 'string' && typeof raw === 'string' && raw.length <= 4096 &&
    [...raw].length <= 2048 && !/[\0\ud800-\udfff]/u.test(raw), invalid + '，最多 2048 字符')
  return raw
}

// The host is authoritative. Check untrusted response fields before rendering controls or asking for grants.
function validateManifest(m: PluginManifest) {
  ensure(m && m.sdkVersion === 1 && Object.keys(m).length === 9 && validLabel(m.name))
  ensure(typeof m.id === 'string' && m.id.length <= 128 &&
    /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*(?:\.[a-z][a-z0-9]*(?:-[a-z0-9]+)*){2,}$/.test(m.id))
  ensure(typeof m.version === 'string' && m.version.length <= 64 && /^(0|[1-9]\d*)(\.(0|[1-9]\d*)){2}$/.test(m.version))
  ensure(m.kind === 'node' || m.kind === 'workflow')
  ensure(m.limits && Object.keys(m.limits).length === 2 && Number.isInteger(m.limits.timeoutMs) &&
    m.limits.timeoutMs >= 500 && m.limits.timeoutMs <= 120000 && Number.isInteger(m.limits.maxCalls) &&
    m.limits.maxCalls >= 1 && m.limits.maxCalls <= 256)
  validatePluginControls(m)
}

type PluginControls = Pick<PluginManifest, 'platforms' | 'permissions' | 'inputs'>

export function validatePluginControls(m: PluginControls) {
  ensure(Array.isArray(m.platforms) && m.platforms.length && new Set(m.platforms).size === m.platforms.length &&
    m.platforms.every(p => p === 'android' || p === 'ios'))
  ensure(Array.isArray(m.permissions) && new Set(m.permissions).size === m.permissions.length &&
    m.permissions.every(p => typeof p === 'string' && has(permissionLabels, p) &&
      (!m.platforms.includes('ios') || ['screen.hash', 'input.touch', 'input.key'].includes(p))), '插件声明了不支持的权限')
  ensure(isObject(m.inputs) && Object.keys(m.inputs).length <= 32)
  for (const [key, spec] of Object.entries(m.inputs)) {
    ensure(/^[a-zA-Z][a-zA-Z0-9_]{0,63}$/.test(key) && !(key in Object.prototype) && key !== 'prototype')
    ensure(spec && validLabel(spec.label) && Object.keys(spec).length === (spec.type === 'integer' ? 5 : 3))
    if (spec.type === 'integer') ensure(Number.isSafeInteger(spec.min) && Number.isSafeInteger(spec.max))
    parseField(spec, spec.default, false)
  }
}

export function pluginDefaults(m: PluginManifest): PluginParams {
  validateManifest(m)
  return inputDefaults(m)
}

function inputDefaults(m: PluginControls): PluginParams {
  return Object.fromEntries(Object.entries(m.inputs).map(([key, spec]) => [key, spec.default]))
}

export function parsePluginParams(m: PluginManifest, values: Record<string, unknown>): PluginParams {
  validateManifest(m)
  return parseControlValues(m, values)
}

export function parseControlValues(m: PluginControls, values: Record<string, unknown>): PluginParams {
  validatePluginControls(m)
  const result = inputDefaults(m)
  ensure(isObject(values) && Object.keys(values).every(k => has(m.inputs, k)), '运行参数包含未声明的字段')
  for (const [key, value] of Object.entries(values)) result[key] = parseField(m.inputs[key], value, true)
  // Python compact() on the host uses ASCII-escaped JSON, including both UTF-16 units of astral text.
  ensure(JSON.stringify(result).replace(/[^\x00-\x7e]/g, '000000').length <= 8192, '运行参数合计过大')
  return result
}

export function selectPlugin(plugins: readonly InstalledPlugin[], digest: string) {
  return digest ? plugins.find(p => p.digest === digest) : plugins[0]
}

async function call<T>(host: HostRecord, body: object): Promise<T> {
  ensure(pairedId(host.ip), '请先配对主机')
  const reply = await apiRequest<T>(host.ip, '/v1/automation', body, { port: host.port, timeoutMs: 20000 })
  if (reply.code !== 200)
    throw Object.assign(Error(reply.msg || '主机插件服务请求失败'), { rejected: reply.code >= 400 && reply.code < 500 })
  return reply.data
}

function validateRecord(record: InstalledPlugin): InstalledPlugin {
  ensure(record && typeof record.trusted === 'boolean', '主机返回的插件记录无效')
  checkFingerprint(record.digest)
  checkFingerprint(record.publisher)
  validateManifest(record.manifest)
  return record
}

export async function listPlugins(host: HostRecord): Promise<InstalledPlugin[]> {
  const data = await call<{plugins: InstalledPlugin[]}>(host, { op: 'plugin.list' })
  ensure(Array.isArray(data?.plugins), '无法读取主机插件列表，请检查服务端版本')
  return data.plugins.map(validateRecord)
}

export async function installPlugin(host: HostRecord, publisher: string, file: Blob): Promise<InstalledPlugin> {
  checkFingerprint(publisher)
  ensure(file.size > 0 && file.size <= MAX_BYTES, '插件包须为 1 至 65536 字节')
  const bytes = new Uint8Array(await file.arrayBuffer())
  ensure(bytes.length === file.size, '读取插件包失败')
  let raw = ''
  for (const byte of bytes) raw += String.fromCharCode(byte)
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
    n => n.toString(16).padStart(2, '0')).join('')
  const installed = await call<Omit<InstalledPlugin, 'trusted'>>(host, {
    op: 'plugin.install', publisher, bundle: btoa(raw),
  })
  ensure(installed?.publisher === publisher && installed.digest === digest, '主机安装回执不符，请刷新核对')
  return validateRecord({ ...installed, trusted: true })
}

export async function removePlugin(host: HostRecord, digest: string): Promise<boolean> {
  checkFingerprint(digest)
  const result = await call<{digest: string; removed: boolean}>(host, { op: 'plugin.remove', digest })
  ensure(result?.digest === digest && typeof result.removed === 'boolean', '移除回执不符，请刷新核对')
  return result.removed
}

export function pluginRunBody(plugin: InstalledPlugin, options: PluginRunOptions) {
  validateRecord(plugin)
  ensure(plugin.trusted, '发布者未获信任，请联系主机管理员')
  const { id, devices, grants, params, limit = 2 } = options
  const { manifest: m, digest } = plugin
  checkBatchId(id)
  ensure(Number.isInteger(limit) && limit >= 1 && limit <= 3, '并发数应为 1 至 3')
  ensure(Array.isArray(devices) && devices.length > 0 && devices.length <= 32 && new Set(devices).size === devices.length &&
    devices.every(d => typeof d === 'string' && /^(KILO|IOS)[A-F0-9]{20}$/.test(d) &&
      m.platforms.includes(d.startsWith('IOS') ? 'ios' : 'android')), '请选择 1 至 32 台兼容且不重复的云机')
  ensure(Array.isArray(grants) && grants.length === m.permissions.length && m.permissions.every(p => grants.includes(p)),
    '请仅授权该插件声明的全部权限')
  return { op: 'plugin.run', digest, id, devices: [...devices], grants: [...m.permissions],
    params: parsePluginParams(m, params), limit }
}

async function batch(host: HostRecord, body: {id: string; op: string; digest?: string}): Promise<PluginBatch> {
  const result = await call<Omit<PluginBatch, 'host'>>(host, body)
  if (result?.id !== body.id || !result.plugin || result.plugin.digest !== result.version ||
      (body.digest && result.version !== body.digest) || !Array.isArray(result.jobs)) {
    throw Error('未确认插件回执，请用原批次编号核对')
  }
  return { ...result, host }
}

export function runPlugin(host: HostRecord, plugin: InstalledPlugin, options: PluginRunOptions) {
  return batch(host, pluginRunBody(plugin, options))
}

export function pluginStatus(host: HostRecord, id: string) {
  checkBatchId(id)
  return batch(host, { op: 'status', id })
}
