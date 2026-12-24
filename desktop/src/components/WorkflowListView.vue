<template>
  <div class="wf-list-wrap">
    <div class="collection-tools">
      <div class="collection-filters">
        <label class="resource-search">
          <Search :size="15" />
          <input type="search" v-model.trim="query" :placeholder="$t('搜索工作流名称、应用或分组')" :aria-label="$t('搜索工作流')" />
        </label>
        <select v-model="groupFilter" :aria-label="$t('按分组筛选')">
          <option value="">{{ $t('全部分组') }}</option>
          <option v-for="g in groups" :key="g" :value="g">{{ g }}</option>
        </select>
        <select v-model="statusFilter" :aria-label="$t('按状态筛选')">
          <option value="all">{{ $t('全部状态') }}</option>
          <option value="running">{{ $t('托管运行中') }}</option>
          <option value="idle">{{ $t('空闲') }}</option>
        </select>
      </div>
      <div class="collection-actions">
        <input hidden ref="flowFileInput" type="file" accept=".json,.kiloray-flow.json" @change="onImportFlowFile" />
        <button @click="flowFileInput?.click()"><Upload :size="15" />{{ $t('导入模板') }}</button>
        <button class="primary" @click="openCreate"><Plus :size="15" />{{ $t('新建托管工作流') }}</button>
      </div>
    </div>

    <div v-if="filtered.length" class="panel-card resource-list">
      <table class="table">
        <thead>
          <tr>
            <th>{{ $t('工作流') }}</th>
            <th>{{ $t('平台 / 宿主机') }}</th>
            <th>{{ $t('托管策略') }}</th>
            <th>{{ $t('实时槽位与统计') }}</th>
            <th>{{ $t('状态') }}</th>
            <th class="action">{{ $t('操作') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="wf in filtered" :key="wf.id">
            <td>
              <div class="resource-title">
                <span class="metal-icon"><Workflow :size="17" /></span>
                <div class="wf-title">
                  <strong>{{ wf.name }}</strong>
                  <span class="sub">{{ kindLabel(wf.kind) }} · {{ String(wf.appId || 'instagram').toUpperCase() }} · {{ wf.group || $t('默认分组') }}</span>
                </div>
              </div>
            </td>
            <td>
              <div class="group-label">{{ platformLabel(wf.platform) }} · {{ totalConcurrency(wf) }} {{ $t('槽位') }}</div>
              <div class="app-label mono">{{ hostsSummary(wf) }}</div>
            </td>
            <td>
              <div class="tags">
                <span v-if="wf.autoRebuildOnError" class="badge">{{ $t('遇错自动重建') }}</span>
                <span v-if="wf.warmPoolSize > 0" class="badge">{{ $t('预热槽') }}×{{ wf.warmPoolSize }}</span>
                <span v-if="wf.features.proxy" class="badge">{{ $t('代理池') }}</span>
                <span v-if="wf.features.emailBind" class="badge">{{ $t('CF邮箱') }}</span>
                <span v-if="wf.features.backup" class="badge ok">{{ $t('轻量备份') }}</span>
              </div>
            </td>
            <td class="targets">
              <div v-if="runnerOf(wf.id)">
                <span>{{ $t('成功') }} {{ runnerOf(wf.id)!.success_count }} / {{ $t('失败') }} {{ runnerOf(wf.id)!.failure_count }}</span>
                <div class="app-label" v-if="runnerOf(wf.id)!.slots?.length">
                  {{ runnerOf(wf.id)!.slots.map((s) => `#${s.slot}:${stageLabel(s.stage)}`).join(' · ') }}
                </div>
                <div class="app-label err-text" v-if="runnerOf(wf.id)!.tripped">
                  {{ runnerOf(wf.id)!.tripped_reason }}
                </div>
              </div>
              <div v-else-if="rowErrorMap[wf.id] || wf.lastError" class="app-label err-text">{{ rowErrorMap[wf.id] || wf.lastError }}</div>
              <div v-else-if="hasLegacyHostLimits(wf)" class="app-label err-text">{{ $t('历史主机缺少 ID，请先编辑重新绑定确认') }}</div>
              <span v-else>{{ $t('开启后自动建机循环') }}</span>
            </td>
            <td>
              <span class="badge" :class="runnerOf(wf.id)?.running ? 'ok' : (runnerOf(wf.id)?.tripped || rowErrorMap[wf.id] || wf.lastError || hasLegacyHostLimits(wf)) ? 'err' : ''">
                {{ runnerOf(wf.id)?.running ? $t('24h 托管中') : runnerOf(wf.id)?.tripped ? $t('已熔断') : (rowErrorMap[wf.id] || wf.lastError) ? $t('操作失败') : hasLegacyHostLimits(wf) ? $t('需重绑主机') : $t('空闲') }}
              </span>
            </td>
            <td>
              <div class="row-tools">
                <button v-if="!runnerOf(wf.id)?.running" class="sm primary" :disabled="Boolean(busyMap[wf.id])" :title="$t('开启自动托管')" @click="startManaged(wf)"><Play :size="14" /></button>
                <button v-else class="sm danger" :disabled="Boolean(busyMap[wf.id])" :title="$t('停止并回收云机')" @click="stopManaged(wf)"><Square :size="14" /></button>
                <button class="sm" :disabled="Boolean(busyMap[wf.id])" :title="$t('配置')" @click="editWf(wf)"><SlidersHorizontal :size="14" /></button>
                <button class="sm" :disabled="Boolean(busyMap[wf.id])" :title="$t('导出单文件模板')" @click="exportFlowFile(wf)"><Download :size="14" /></button>
                <button class="sm" :disabled="Boolean(busyMap[wf.id])" :title="$t('编辑自定义流程')" @click="emit('edit-flow', wf)"><Pencil :size="14" /></button>
                <button class="sm danger" :disabled="Boolean(busyMap[wf.id])" :title="$t('删除')" @click="removeWf(wf)"><Trash2 :size="14" /></button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="resource-empty" role="status">
      <span class="metal-icon"><Workflow :size="28" /></span>
      <strong>{{ workflows.length ? $t('没有匹配的工作流') : $t('暂无托管工作流') }}</strong>
      <p class="sub">{{ $t('开启工作流后将自动创建云机、挂代理、执行任务、备份并在成功或异常时自动重建回收') }}</p>
      <button v-if="workflows.length" @click="query = groupFilter = ''; statusFilter = 'all'">{{ $t('清除筛选') }}</button>
      <button v-else class="primary" @click="openCreate"><Plus :size="15" />{{ $t('新建托管工作流') }}</button>
    </div>

    <!-- 新建 / 编辑托管工作流（默认极简 4 项 + 高级设置折叠） -->
    <div v-if="modalOpen" class="modal-backdrop" v-dialog="() => modalOpen = false" @click.self="modalOpen = false">
      <div class="modal" style="width:min(600px,95vw)">
        <div class="modal-head"><span>{{ editingId ? $t('配置托管工作流') : $t('新建托管工作流') }}</span></div>
        <div class="modal-body">
          <!-- 1. 名称与模板类型 -->
          <div class="row">
            <div class="field"><label>{{ $t('工作流名称') }}</label><input v-model.trim="form.name" :placeholder="$t('例如：多机巡检与自动化任务')" /></div>
            <div class="field"><label>{{ $t('分组') }}</label><input v-model.trim="form.group" :placeholder="$t('默认分组')" /></div>
          </div>
          <div class="row">
            <div class="field">
              <label>{{ $t('工作流模板') }}</label>
              <select v-model="form.kind">
                <option value="custom">{{ $t('可视化编排 / JS 脚本任务') }}</option>
                <option value="register">{{ $t('环境初始化与自动配置') }}</option>
                <option value="warmup">{{ $t('定时巡检与持续运行') }}</option>
                <option value="restore_only">{{ $t('批量快照恢复任务') }}</option>
              </select>
            </div>
            <div class="field">
              <label>{{ $t('目标场景') }}</label>
              <select v-model="form.appId">
                <option value="general">{{ $t('通用自动化') }}</option>
                <option value="testing">{{ $t('应用兼容性测试') }}</option>
                <option value="inspection">{{ $t('设备巡检') }}</option>
                <option value="custom">{{ $t('自定义应用') }}</option>
              </select>
            </div>
          </div>

          <!-- 2. 运行平台 + 多宿主机并行与单机并发槽位（使用含端口的唯一标识） -->
          <div class="row">
            <div class="field">
              <label>{{ $t('运行平台') }}</label>
              <select v-model="form.platform">
                <option value="android">Android</option>
                <option value="ios">iOS (原生 UIKit 控件树)</option>
                <option value="both">{{ $t('Android + iOS 双端混跑') }}</option>
              </select>
            </div>
            <div class="field">
              <label>{{ $t('自动建机镜像（留空使用宿主机默认认证镜像）') }}</label>
              <input v-model.trim="form.image" class="mono" placeholder="kiloray/android16-gms-cert:v1" />
            </div>
          </div>
          <div class="field">
            <label>{{ $t('目标宿主机与每主机并发槽位（可多选多台主机同时执行）') }}</label>
            <div class="host-grid">
              <div v-for="h in onlineHosts" :key="hostStableKey(h)" class="host-opt" :class="{ active: isHostSelected(h) }">
                <label class="host-check">
                  <input type="checkbox" :checked="isHostSelected(h)" @change="toggleHost(h)" />
                  <span class="host-name">{{ h.name || h.ip }}</span>
                  <small class="mono">{{ h.ip }}:{{ h.port || 18182 }}</small>
                </label>
                <div class="host-slots" v-if="isHostSelected(h)">
                  <input type="number" min="1" max="12" :value="getHostCount(h)" @input="setHostCount(h, Number(($event.target as HTMLInputElement).value))" />
                  <span>{{ $t('槽位') }}</span>
                </div>
              </div>
              <div v-if="!onlineHosts.length" class="sub">{{ $t('当前没有已连接的宿主机') }}</div>
            </div>
          </div>

          <div class="field">
            <label>{{ $t('托管能力开关（Android / iOS 共用资源池）') }}</label>
            <div class="checks">
              <label><input type="checkbox" v-model="form.features.proxy" />{{ $t('代理池独立出口') }}</label>
              <label><input type="checkbox" v-model="form.features.numberPool" />{{ $t('号码池接码') }}</label>
              <label><input type="checkbox" v-model="form.features.emailBind" />{{ $t('CF 邮箱节点') }}</label>
              <label><input type="checkbox" v-model="form.features.twoFactor" />{{ $t('自动开 2FA') }}</label>
              <label><input type="checkbox" v-model="form.features.avatar" />{{ $t('随机头像') }}</label>
              <label><input type="checkbox" v-model="form.features.backup" />{{ $t('自动轻量备份') }}</label>
              <label><input type="checkbox" v-model="form.features.authenticity" />{{ $t('自动真机加固') }}</label>
            </div>
          </div>

          <!-- 4. 高级托管参数（折叠） -->
          <details class="adv-box">
            <summary>{{ $t('高级设置（预热槽、自动重建、熔断阈值与养号参数）') }}</summary>
            <div class="adv-body">
              <div class="row">
                <div class="field"><label>{{ $t('预热备用槽 (Warm Pool)') }}</label><input v-model.number="form.warmPoolSize" type="number" min="0" max="4" /></div>
                <div class="field"><label>{{ $t('连续失败熔断阈值') }}</label><input v-model.number="form.maxConsecutiveFailures" type="number" min="1" max="50" /></div>
                <div class="field"><label>{{ $t('养号时长 (秒)') }}</label><input v-model.number="form.warmupDurationSec" type="number" min="60" max="7200" /></div>
                <div class="field"><label>{{ $t('冷却 (小时)') }}</label><input v-model.number="form.warmupCooldownHours" type="number" min="1" max="168" /></div>
              </div>
              <div class="checks">
                <label><input type="checkbox" v-model="form.autoRebuildOnError" />{{ $t('遇到风控/异常自动销毁重建云机') }}</label>
                <label><input type="checkbox" v-model="form.autoRecycleOnSuccess" />{{ $t('成功后自动回收重建云机') }}</label>
                <label><input type="checkbox" v-model="form.continuousLoop" />{{ $t('24 小时自动循环') }}</label>
              </div>
            </div>
          </details>
          <div v-if="formError" class="err-text" role="alert" style="font-size:12.5px">{{ formError }}</div>
        </div>
        <div class="modal-foot">
          <button @click="modalOpen = false">{{ $t('取消') }}</button>
          <button class="primary" :disabled="saving" @click="saveWf">{{ saving ? $t('保存中…') : $t('保存工作流') }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { Search, Plus, Workflow, Play, Square, Pencil, SlidersHorizontal, Trash2, Upload, Download } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { apiRequest } from '@/api/client'

export interface HostLimit {
  hostId?: string
  ip: string
  port: number
  count: number
}

export interface ManagedWorkflow {
  id: string
  name: string
  group: string
  kind: 'register' | 'warmup' | 'warmup_and_follow' | 'follower_dm' | 'restore_only' | 'custom'
  appId: 'general' | 'testing' | 'inspection' | 'custom'
  platform: 'android' | 'ios' | 'both'
  hostIp?: string
  hostLimits: HostLimit[]
  image: string
  concurrency: number
  warmPoolSize: number
  autoRebuildOnError: boolean
  autoRecycleOnSuccess: boolean
  continuousLoop: boolean
  maxConsecutiveFailures: number
  warmupDurationSec: number
  warmupCooldownHours: number
  lastError?: string
  features: {
    proxy: boolean
    numberPool: boolean
    emailBind: boolean
    twoFactor: boolean
    avatar: boolean
    backup: boolean
    authenticity: boolean
  }
}

interface RunnerStatus {
  workflow_id: string
  running: boolean
  success_count: number
  failure_count: number
  tripped: boolean
  tripped_reason: string
  slots: Array<{ slot: number; platform: string; device_id: string; stage: string; message: string }>
}

const VALID_APPS = new Set(['general', 'testing', 'inspection', 'custom'])
const VALID_KINDS = new Set(['register', 'warmup', 'warmup_and_follow', 'follower_dm', 'restore_only', 'custom'])
const VALID_PLATFORMS = new Set(['android', 'ios', 'both'])

const emit = defineEmits<{ (e: 'edit-flow', wf: ManagedWorkflow): void }>()
const store = useAppStore()
const STORAGE_KEY = 'kiloray.managed.workflow.list.v2'

function hostStableKey(h: { id?: string; ip: string; port?: number }): string {
  return `${h.ip}:${h.port || 18182}`
}

function normalizeLimit(raw: any): HostLimit | null {
  if (!raw || typeof raw !== 'object') return null
  const ip = typeof raw.ip === 'string' ? raw.ip.trim() : ''
  if (!ip) return null
  const port = Number.isInteger(Number(raw.port)) && Number(raw.port) > 0 ? Number(raw.port) : 18182
  const count = Math.max(1, Math.min(12, Math.floor(Number(raw.count) || 2)))
  const rawHostId = typeof raw.hostId === 'string' ? raw.hostId.trim() : ''
  const hostId = rawHostId && rawHostId !== `${ip}:${port}` ? rawHostId : undefined
  return hostId ? { hostId, ip, port, count } : { ip, port, count }
}

function normalizeWorkflow(raw: any): ManagedWorkflow | null {
  if (!raw || typeof raw !== 'object') return null
  const name = typeof raw.name === 'string' ? raw.name.trim() : ''
  if (!name) return null
  const appIdRaw = typeof raw.appId === 'string' ? raw.appId.trim().toLowerCase() : ''
  const appId = (VALID_APPS.has(appIdRaw) ? appIdRaw : 'general') as ManagedWorkflow['appId']
  const kindRaw = typeof raw.kind === 'string' ? raw.kind.trim() : ''
  const kind = (VALID_KINDS.has(kindRaw) ? kindRaw : 'register') as ManagedWorkflow['kind']
  const platRaw = typeof raw.platform === 'string' ? raw.platform.trim().toLowerCase() : ''
  const platform = (VALID_PLATFORMS.has(platRaw) ? platRaw : 'android') as ManagedWorkflow['platform']
  const f = raw.features && typeof raw.features === 'object' ? raw.features : {}
  const limits: HostLimit[] = Array.isArray(raw.hostLimits)
    ? raw.hostLimits.map(normalizeLimit).filter((x: HostLimit | null): x is HostLimit => Boolean(x))
    : (typeof raw.hostIp === 'string' && raw.hostIp.trim()
        ? [{ hostId: `${raw.hostIp.trim()}:18182`, ip: raw.hostIp.trim(), port: 18182, count: Math.max(1, Number(raw.concurrency) || 2) }]
        : [])
  return {
    id: typeof raw.id === 'string' && raw.id.trim() ? raw.id.trim() : ('mwf-' + Date.now().toString(36)),
    name,
    group: typeof raw.group === 'string' ? raw.group.trim() : '',
    kind,
    appId,
    platform,
    hostIp: limits[0]?.ip || '',
    hostLimits: limits,
    image: typeof raw.image === 'string' ? raw.image.trim() : '',
    concurrency: limits.reduce((s, x) => s + x.count, 0) || Math.max(1, Number(raw.concurrency) || 2),
    warmPoolSize: Math.max(0, Math.min(4, Number(raw.warmPoolSize ?? 1) || 0)),
    autoRebuildOnError: raw.autoRebuildOnError !== false,
    autoRecycleOnSuccess: raw.autoRecycleOnSuccess !== false,
    continuousLoop: raw.continuousLoop !== false,
    maxConsecutiveFailures: Math.max(1, Math.min(50, Number(raw.maxConsecutiveFailures) || 5)),
    warmupDurationSec: Math.max(60, Math.min(7200, Number(raw.warmupDurationSec) || 1800)),
    warmupCooldownHours: Math.max(1, Math.min(168, Number(raw.warmupCooldownHours) || 20)),
    lastError: typeof raw.lastError === 'string' && raw.lastError.trim() ? raw.lastError.trim() : undefined,
    features: {
      proxy: f.proxy !== false,
      numberPool: f.numberPool !== false,
      emailBind: f.emailBind !== false,
      twoFactor: f.twoFactor !== false,
      avatar: f.avatar !== false,
      backup: f.backup !== false,
      authenticity: f.authenticity !== false
    }
  }
}

const workflows = ref<ManagedWorkflow[]>((() => {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null')
    if (!Array.isArray(raw)) return []
    return raw.map((item) => {
      try { return normalizeWorkflow(item) } catch { return null }
    }).filter((x): x is ManagedWorkflow => Boolean(x))
  } catch { return [] }
})())

function persistList(nextList: ManagedWorkflow[]): boolean {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(nextList))
    return true
  } catch {
    return false
  }
}

const query = ref('')
const groupFilter = ref('')
const statusFilter = ref<'all' | 'running' | 'idle'>('all')
const runnerMap = reactive<Record<string, RunnerStatus>>({})
const rowErrorMap = reactive<Record<string, string>>({})
const busyMap = reactive<Record<string, boolean>>({})
const flowFileInput = ref<HTMLInputElement | null>(null)
const saving = ref(false)
const formError = ref('')
const onlineHosts = computed(() => store.hosts)
const groups = computed(() => [...new Set(workflows.value.map((w) => w.group).filter(Boolean))])
const filtered = computed(() => workflows.value.filter((w) => {
  if (groupFilter.value && w.group !== groupFilter.value) return false
  const isRun = Boolean(runnerMap[w.id]?.running)
  if (statusFilter.value === 'running' && !isRun) return false
  if (statusFilter.value === 'idle' && isRun) return false
  const q = query.value.toLowerCase()
  return !q || [w.name, w.group, w.appId, w.kind, w.platform].join(' ').toLowerCase().includes(q)
}))

function runnerOf(id: string): RunnerStatus | undefined {
  return runnerMap[id]
}

function hasLegacyHostLimits(wf: ManagedWorkflow): boolean {
  const limits = resolvedHostLimits(wf)
  return limits.some((lim) => {
    const port = lim.port || 18182
    return !lim.hostId || lim.hostId === `${lim.ip}:${port}`
  })
}

// Strict host matcher: NEVER fall back to an unrelated host or a reused IP:port with a different hostId.
// When requireHostId=true (for destructive/remote mutations), legacy records missing hostId must be rebound first.
function findExactHost(limit: HostLimit, requireHostId = false) {
  const targetPort = limit.port || 18182
  const hasStrictId = Boolean(limit.hostId && limit.hostId !== `${limit.ip}:${targetPort}`)
  if (requireHostId && !hasStrictId) return undefined
  const matches = store.hosts.filter((h) => {
    const port = h.port || 18182
    if (hasStrictId) {
      return Boolean(h.id) && h.id === limit.hostId && h.ip === limit.ip && port === targetPort
    }
    return h.ip === limit.ip && port === targetPort
  })
  return matches.length === 1 ? matches[0] : undefined
}

function resolvedHostLimits(wf: ManagedWorkflow): HostLimit[] {
  if (Array.isArray(wf.hostLimits) && wf.hostLimits.length) {
    return wf.hostLimits.map((x) => ({ ...x }))
  }
  if (wf.hostIp) return [{ ip: wf.hostIp, port: 18182, count: wf.concurrency || 2 }]
  return []
}

function totalConcurrency(wf: ManagedWorkflow): number {
  const limits = resolvedHostLimits(wf)
  return limits.reduce((sum, x) => sum + (Number(x.count) || 1), 0) || wf.concurrency || 1
}

function hostsSummary(wf: ManagedWorkflow): string {
  const limits = resolvedHostLimits(wf)
  if (!limits.length) return t('未选主机')
  if (limits.length === 1) {
    const h = findExactHost(limits[0])
    return h ? `${h.name || h.ip}:${h.port || 18182}` : `${limits[0].ip}:${limits[0].port || 18182}`
  }
  return `${limits.length} 台主机 (` + limits.map((x) => `${x.ip}:${x.port || 18182}×${x.count}`).join(', ') + ')'
}

function isHostSelected(h: { id?: string; ip: string; port?: number }): boolean {
  const key = hostStableKey(h)
  return form.hostLimits.some((x) => `${x.ip}:${x.port || 18182}` === key || (h.id && x.hostId === h.id))
}

function getHostCount(h: { id?: string; ip: string; port?: number }): number {
  const key = hostStableKey(h)
  return form.hostLimits.find((x) => `${x.ip}:${x.port || 18182}` === key || (h.id && x.hostId === h.id))?.count ?? 2
}

function toggleHost(h: { id?: string; ip: string; port?: number }) {
  const key = hostStableKey(h)
  const idx = form.hostLimits.findIndex((x) => `${x.ip}:${x.port || 18182}` === key || (h.id && x.hostId === h.id))
  if (idx >= 0) {
    form.hostLimits.splice(idx, 1)
  } else {
    form.hostLimits.push(h.id ? { hostId: h.id, ip: h.ip, port: h.port || 18182, count: 2 } : { ip: h.ip, port: h.port || 18182, count: 2 })
  }
}

function setHostCount(h: { id?: string; ip: string; port?: number }, val: number) {
  const key = hostStableKey(h)
  const item = form.hostLimits.find((x) => `${x.ip}:${x.port || 18182}` === key || (h.id && x.hostId === h.id))
  if (item) item.count = Math.max(1, Math.min(12, Math.floor(val || 1)))
}

function platformLabel(p: string) {
  return { android: 'Android', ios: 'iOS', both: 'Android + iOS' }[p] || p
}

function kindLabel(k: string) {
  return {
    register: '环境初始化',
    warmup: '定时巡检',
    warmup_and_follow: '批量编排',
    follower_dm: '批量互动',
    restore_only: '快照恢复',
    custom: '自编工作流'
  }[k] || k
}

function stageLabel(s: string) {
  return {
    creating_device: '建机中',
    hardening: '真机加固',
    executing: '执行中',
    backing_up: '轻量备份',
    recycling: '回收中',
    rebuilding: '重建中',
    completed: '完成',
    failed: '失败'
  }[s] || s
}

const modalOpen = ref(false)
const editingId = ref('')
const form = reactive<ManagedWorkflow>({
  id: '',
  name: '',
  group: '默认分组',
  kind: 'custom',
  appId: 'general',
  platform: 'android',
  hostIp: '',
  hostLimits: [],
  image: '',
  concurrency: 2,
  warmPoolSize: 1,
  autoRebuildOnError: true,
  autoRecycleOnSuccess: true,
  continuousLoop: true,
  maxConsecutiveFailures: 5,
  warmupDurationSec: 1800,
  warmupCooldownHours: 20,
  features: { proxy: true, numberPool: true, emailBind: true, twoFactor: true, avatar: true, backup: true, authenticity: true }
})

function openCreate() {
  editingId.value = ''
  formError.value = ''
  const defaultLimits: HostLimit[] = onlineHosts.value.map((h) => (
    h.id ? { hostId: h.id, ip: h.ip, port: h.port || 18182, count: 2 } : { ip: h.ip, port: h.port || 18182, count: 2 }
  ))
  Object.assign(form, {
    id: '', name: '', group: '默认分组', kind: 'custom', appId: 'general',
    platform: 'android', hostIp: defaultLimits[0]?.ip || '', hostLimits: defaultLimits, image: '',
    concurrency: defaultLimits.reduce((s, x) => s + x.count, 0) || 2,
    warmPoolSize: 1, autoRebuildOnError: true, autoRecycleOnSuccess: true,
    continuousLoop: true, maxConsecutiveFailures: 5, warmupDurationSec: 1800, warmupCooldownHours: 20,
    features: { proxy: true, numberPool: true, emailBind: true, twoFactor: true, avatar: true, backup: true, authenticity: true }
  })
  modalOpen.value = true
}

function editWf(wf: ManagedWorkflow) {
  editingId.value = wf.id
  formError.value = hasLegacyHostLimits(wf) ? t('检测到历史主机记录缺少唯一 ID，请核对勾选主机后保存以完成重新绑定') : ''
  const clone = JSON.parse(JSON.stringify(wf))
  // Migrate legacy limits onto current matching hosts only after user explicitly saves in the modal
  clone.hostLimits = JSON.parse(JSON.stringify(resolvedHostLimits(wf))).map((lim: HostLimit) => {
    const matched = findExactHost(lim, false)
    return matched?.id ? { ...lim, hostId: matched.id, port: matched.port || 18182 } : lim
  })
  delete clone.lastError
  Object.assign(form, clone)
  modalOpen.value = true
}

async function syncToHosts(wf: ManagedWorkflow): Promise<{ ok: number; failed: string[] }> {
  const limits = resolvedHostLimits(wf)
  let ok = 0
  const failed: string[] = []
  await Promise.all(limits.map(async (item) => {
    const label = `${item.ip}:${item.port || 18182}`
    const host = findExactHost(item, true)
    if (!host) {
      failed.push(`${label} (原主机不存在、缺少主机 ID 或不唯一)`)
      return
    }
    try {
      const res = await apiRequest(host.ip, '/v1/managed_workflows', { ...wf, concurrency: item.count }, { port: host.port || 18182 })
      if (res.code === 200) ok += 1
      else failed.push(`${label} (${res.msg || 'HTTP ' + res.code})`)
    } catch (err) {
      failed.push(`${label} (${String(err)})`)
    }
  }))
  return { ok, failed }
}

async function saveWf() {
  formError.value = ''
  if (!form.name.trim()) { formError.value = t('请输入工作流名称'); return }
  if (!form.hostLimits.length) { formError.value = t('请至少选择一台目标宿主机'); return }
  saving.value = true
  try {
    const total = form.hostLimits.reduce((s, x) => s + (Number(x.count) || 1), 0)
    const next: ManagedWorkflow = JSON.parse(JSON.stringify({
      ...form,
      hostIp: form.hostLimits[0]?.ip || '',
      concurrency: total,
      lastError: undefined,
      id: editingId.value || ('mwf-' + Date.now().toString(36))
    }))
    const nextList = editingId.value
      ? workflows.value.map((w) => w.id === editingId.value ? next : w)
      : [next, ...workflows.value]

    // Honest local persistence: never claim saved or close modal if storage fails.
    if (!persistList(nextList)) {
      formError.value = t('本地存储写入失败，已保留当前未保存内容')
      store.notify(formError.value, 'err')
      return
    }
    workflows.value = nextList
    delete rowErrorMap[next.id]

    const sync = await syncToHosts(next)
    modalOpen.value = false
    if (sync.failed.length) {
      const msg = t('本地已保存，但远端同步失败：{detail}', { detail: sync.failed.join('; ') })
      rowErrorMap[next.id] = msg
      const withErr = workflows.value.map((w) => w.id === next.id ? { ...w, lastError: msg } : w)
      if (persistList(withErr)) workflows.value = withErr
      store.notify(msg, 'err')
    } else {
      store.notify(t('托管工作流已保存并同步至 {n} 台主机', { n: sync.ok }), 'ok')
    }
  } finally {
    saving.value = false
  }
}

async function removeWf(wf: ManagedWorkflow) {
  if (busyMap[wf.id]) return
  if (!confirm(t('确定删除该工作流？'))) return
  if (busyMap[wf.id]) return
  busyMap[wf.id] = true
  try {
    // Storage preflight: verify localStorage is writable BEFORE sending any remote delete request.
    if (!persistList(workflows.value)) {
      const msg = t('本地存储不可写，已中止删除且未向任何主机发送请求')
      rowErrorMap[wf.id] = msg
      store.notify(msg, 'err')
      return
    }

    const limits = resolvedHostLimits(wf)
    // Phase 1 preflight: resolve ALL remaining target hosts strictly (including hostId) BEFORE sending any delete request.
    const resolvedTargets: Array<{ item: HostLimit; label: string; host: NonNullable<ReturnType<typeof findExactHost>> }> = []
    const missing: string[] = []
    for (const item of limits) {
      const label = `${item.ip}:${item.port || 18182}`
      const hasStrictId = Boolean(item.hostId && item.hostId !== label)
      if (!hasStrictId) {
        missing.push(`${label} (历史记录缺少主机 ID，请先编辑重新绑定)`)
        continue
      }
      const host = findExactHost(item, true)
      if (!host) {
        missing.push(`${label} (原主机不存在、ID 已变化或不唯一)`)
      } else {
        resolvedTargets.push({ item, label, host })
      }
    }
    if (missing.length) {
      const msg = t('删除已中止，未发送任何远端删除请求：{detail}', { detail: missing.join('; ') })
      rowErrorMap[wf.id] = msg
      const withErr = workflows.value.map((w) => w.id === wf.id ? { ...w, lastError: msg } : w)
      if (persistList(withErr)) workflows.value = withErr
      store.notify(msg, 'err')
      return
    }

    // Phase 2: checkpoint immediately after EACH host confirms deletion; abort immediately if local persistence fails.
    const failedDetails: string[] = []
    let currentLimits: HostLimit[] = [...limits]
    let currentWf: ManagedWorkflow = { ...wf, hostLimits: [...limits] }
    let storageFailed = false

    for (const { item, label, host } of resolvedTargets) {
      // Idempotent precheck: if host status already confirms workflow no longer exists there, skip duplicate DELETE.
      let alreadyDeleted = false
      try {
        const stRes = await apiRequest(host.ip, `/v1/managed_workflows/status?id=${encodeURIComponent(wf.id)}`, undefined, { method: 'GET', port: host.port || 18182 })
        if (stRes.code === 200 && Array.isArray(stRes.data?.workflows) && !stRes.data.workflows.some((x: { id?: string }) => x?.id === wf.id)) {
          alreadyDeleted = true
        }
      } catch { /* fall through to explicit delete */ }

      if (!alreadyDeleted) {
        try {
          const res = await apiRequest(host.ip, '/v1/managed_workflows/delete', { id: wf.id }, { port: host.port || 18182 })
          if (res.code !== 200) {
            failedDetails.push(`${label} (${res.msg || 'HTTP ' + res.code})`)
            continue
          }
        } catch (err) {
          failedDetails.push(`${label} (${String(err)})`)
          continue
        }
      }

      // Host confirmed deleted: remove it from remaining limits and persist checkpoint IMMEDIATELY before moving to next host.
      const nextRemaining = currentLimits.filter((x) => x !== item)
      const nextList = nextRemaining.length
        ? workflows.value.map((w) => w.id === wf.id ? {
            ...currentWf,
            hostLimits: nextRemaining,
            hostIp: nextRemaining[0]?.ip || '',
            concurrency: nextRemaining.reduce((s, x) => s + (Number(x.count) || 1), 0)
          } : w)
        : workflows.value.filter((w) => w.id !== wf.id)

      if (!persistList(nextList)) {
        storageFailed = true
        const msg = t('本地存储写入失败，已停止后续删除（{label} 已在远端删除，但本地记录未更新）', { label })
        rowErrorMap[wf.id] = msg
        store.notify(msg, 'err')
        break
      }
      workflows.value = nextList
      currentLimits = nextRemaining
      if (nextRemaining.length) {
        currentWf = nextList.find((w) => w.id === wf.id) || currentWf
      }
    }

    if (storageFailed) {
      return
    }

    if (currentLimits.length) {
      const msg = t('部分主机删除失败，已移除已成功目标，仅保留待重试主机：{detail}', { detail: failedDetails.join('; ') })
      rowErrorMap[wf.id] = msg
      const withErr = workflows.value.map((w) => w.id === wf.id ? { ...w, lastError: msg } : w)
      if (persistList(withErr)) {
        workflows.value = withErr
      }
      store.notify(msg, 'err')
      return
    }

    delete runnerMap[wf.id]
    delete rowErrorMap[wf.id]
    store.notify(t('工作流已删除'), 'ok')
  } finally {
    delete busyMap[wf.id]
  }
}

async function startManaged(wf: ManagedWorkflow) {
  if (busyMap[wf.id]) return
  busyMap[wf.id] = true
  try {
    const limits = resolvedHostLimits(wf)
    if (!limits.length) { store.notify(t('请先选择至少一台在线宿主机'), 'err'); return }
    const sync = await syncToHosts(wf)
    if (sync.failed.length && !sync.ok) {
      rowErrorMap[wf.id] = t('同步失败：{detail}', { detail: sync.failed.join('; ') })
      store.notify(rowErrorMap[wf.id], 'err')
      return
    }
    let startedHosts = 0
    const startErrors: string[] = []
    await Promise.all(limits.map(async (item) => {
      const label = `${item.ip}:${item.port || 18182}`
      const host = findExactHost(item, true)
      if (!host) { startErrors.push(`${label} (原主机不存在、缺少主机 ID 或不唯一)`); return }
      try {
        const res = await apiRequest(host.ip, '/v1/managed_workflows/start', { id: wf.id }, { port: host.port || 18182 })
        if (res.code === 200) startedHosts += 1
        else startErrors.push(`${label} (${res.msg || 'HTTP ' + res.code})`)
      } catch (err) {
        startErrors.push(`${label} (${String(err)})`)
      }
    }))
    await pollRunners()
    if (startErrors.length) {
      rowErrorMap[wf.id] = startErrors.join('; ')
    } else {
      delete rowErrorMap[wf.id]
    }
    store.notify(
      startedHosts
        ? t('已在 {n} 台宿主机开启「{name}」自动建机托管循环', { n: startedHosts, name: wf.name })
        : t('启动失败：{detail}', { detail: startErrors.join('; ') }),
      startedHosts && !startErrors.length ? 'ok' : 'err'
    )
  } finally {
    delete busyMap[wf.id]
  }
}

async function stopManaged(wf: ManagedWorkflow) {
  if (busyMap[wf.id]) return
  busyMap[wf.id] = true
  try {
    const errors: string[] = []
    await Promise.all(resolvedHostLimits(wf).map(async (item) => {
      const label = `${item.ip}:${item.port || 18182}`
      const host = findExactHost(item, true)
      if (!host) { errors.push(`${label} (原主机不存在、缺少主机 ID 或不唯一)`); return }
      try {
        const res = await apiRequest(host.ip, '/v1/managed_workflows/stop', { id: wf.id }, { port: host.port || 18182 })
        if (res.code !== 200) errors.push(`${label} (${res.msg || 'HTTP ' + res.code})`)
      } catch (err) {
        errors.push(`${label} (${String(err)})`)
      }
    }))
    if (!errors.length && runnerMap[wf.id]) runnerMap[wf.id].running = false
    if (errors.length) {
      rowErrorMap[wf.id] = errors.join('; ')
      store.notify(t('停止异常：{detail}', { detail: errors.join('; ') }), 'err')
    } else {
      delete rowErrorMap[wf.id]
      store.notify(t('已停止「{name}」全部宿主机托管并触发云机回收', { name: wf.name }), 'ok')
    }
  } finally {
    delete busyMap[wf.id]
  }
}

function exportFlowFile(wf: ManagedWorkflow) {
  const bundle = {
    schema: 'kiloray.flow.v1',
    version: 1,
    exportedAt: Math.floor(Date.now() / 1000),
    workflow: { ...wf, id: undefined, hostIp: '', hostLimits: [] }
  }
  const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${wf.name.replace(/[^\w\u4e00-\u9fa5-]+/g, '_')}.kiloray-flow.json`
  a.click()
  URL.revokeObjectURL(url)
}

async function onImportFlowFile(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  try {
    const parsed = JSON.parse(await file.text())
    const src = parsed?.workflow || parsed
    if (!src || typeof src !== 'object') throw Error(t('模板格式无效'))
    if (typeof src.name !== 'string' || !src.name.trim()) throw Error(t('模板缺少有效的 name 字段'))
    if (typeof src.appId !== 'string' || !VALID_APPS.has(src.appId.trim().toLowerCase())) {
      throw Error(t('模板缺少有效的 appId 字段 (general/testing/inspection/custom)'))
    }
    const defaultLimits: HostLimit[] = onlineHosts.value.map((h) => (
      h.id ? { hostId: h.id, ip: h.ip, port: h.port || 18182, count: 2 } : { ip: h.ip, port: h.port || 18182, count: 2 }
    ))
    const imported = normalizeWorkflow({
      ...src,
      id: 'mwf-' + Date.now().toString(36),
      hostLimits: defaultLimits
    })
    if (!imported) throw Error(t('工作流模板校验失败'))
    const nextList = [imported, ...workflows.value]
    if (!persistList(nextList)) {
      throw Error(t('本地存储写入失败，模板未导入'))
    }
    workflows.value = nextList
    const sync = await syncToHosts(imported)
    if (sync.failed.length) {
      rowErrorMap[imported.id] = t('本地已导入，远端同步失败：{detail}', { detail: sync.failed.join('; ') })
      store.notify(rowErrorMap[imported.id], 'err')
    } else {
      store.notify(t('已导入工作流模板「{name}」', { name: imported.name }), 'ok')
    }
  } catch (err) {
    store.notify(err instanceof Error ? err.message : String(err), 'err')
  }
}

let pollTimer: number | null = null
async function pollRunners() {
  const uniqueLimits = new Map<string, HostLimit>()
  for (const wf of workflows.value) {
    for (const lim of resolvedHostLimits(wf)) {
      uniqueLimits.set(`${lim.ip}:${lim.port || 18182}`, lim)
    }
  }
  const aggregated: Record<string, RunnerStatus> = {}
  await Promise.all([...uniqueLimits.values()].map(async (lim) => {
    const host = findExactHost(lim)
    if (!host) return
    try {
      const res = await apiRequest(host.ip, '/v1/managed_workflows/status', undefined, { method: 'GET', port: host.port || 18182 })
      if (res.code === 200 && res.data?.runners) {
        for (const [wid, st] of Object.entries(res.data.runners as Record<string, RunnerStatus>)) {
          const prev = aggregated[wid]
          if (!prev) {
            aggregated[wid] = { ...st, slots: [...(st.slots || [])] }
          } else {
            prev.running = prev.running || st.running
            prev.success_count += st.success_count || 0
            prev.failure_count += st.failure_count || 0
            prev.tripped = prev.tripped || st.tripped
            if (st.tripped_reason && !prev.tripped_reason) prev.tripped_reason = st.tripped_reason
            prev.slots.push(...(st.slots || []))
          }
        }
      }
    } catch { /* ignore transient poll failure */ }
  }))
  for (const wid of Object.keys(runnerMap)) {
    if (!aggregated[wid]) delete runnerMap[wid]
  }
  Object.assign(runnerMap, aggregated)
}

onMounted(() => {
  pollRunners()
  pollTimer = window.setInterval(pollRunners, 4000)
})
onBeforeUnmount(() => {
  if (pollTimer !== null) clearInterval(pollTimer)
})
</script>

<style scoped>
.wf-list-wrap { display:flex; flex:1; min-height:0; flex-direction:column; gap:16px; }
.wf-list-wrap .table { min-width:780px; }
.wf-list-wrap .table td { padding-inline:10px; }
.wf-list-wrap .resource-title { min-width:150px; }
.wf-title strong,.group-label { overflow-wrap:anywhere; }
.app-label { font-size:.86rem; color:var(--muted); }
.err-text { color: var(--danger, #ff453a); }
.targets { color:var(--muted); font-size:.9rem; }
.wf-list-wrap .row-tools button { padding:4px; }
.wf-list-wrap .tags .badge { background:none; padding:0; color:var(--muted); font-size:.88rem; }
.tags .badge:not(:last-child)::after { content:'·'; }
.wf-list-wrap .resource-empty { min-height:240px; }
.wf-title { display: grid; gap: 2px; }
.wf-title .sub { font-size: 12px; color: var(--muted); }
.tags { display: flex; gap: 5px; flex-wrap: wrap; }
.checks { display: flex; gap: 12px; flex-wrap: wrap; font-size: 12.5px; }
.checks label { display: flex; align-items: center; gap: 5px; cursor: pointer; }
.checks input { width: auto; }
.adv-box { border: 1px solid var(--border); border-radius: 10px; padding: 8px 12px; background: var(--well); }
.adv-box summary { cursor: pointer; font-size: 12.5px; color: var(--muted); user-select: none; }
.adv-body { display: grid; gap: 10px; margin-top: 10px; }
.host-grid { display: grid; gap: 6px; max-height: 156px; overflow-y: auto; }
.host-opt { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 7px 10px; border-radius: 8px; border: 1px solid var(--border); background: var(--well); font-size: 12.5px; }
.host-opt.active { border-color: var(--accent, #0a84ff); }
.host-check { display: flex; align-items: center; gap: 8px; cursor: pointer; flex: 1; min-width: 0; }
.host-check input { width: auto; }
.host-name { font-weight: 500; }
.host-check small { color: var(--muted); }
.host-slots { display: flex; align-items: center; gap: 5px; }
.host-slots input { width: 58px; padding: 3px 6px; text-align: center; }
.table .action { width: 184px; text-align: center; }
</style>
