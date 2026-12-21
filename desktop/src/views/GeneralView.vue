<template>
  <div class="page">
    <div class="settings" :class="{ diagnostics: showLogs }">
      <div class="segmented" role="group" :aria-label="$t('设置分类')">
        <button :aria-pressed="!showLogs" @click="hideLogs"><SlidersHorizontal :size="15"/>{{ $t('默认参数') }}</button>
        <button :aria-pressed="showLogs" @click="openLogs"><Activity :size="15"/>{{ $t('主机日志') }}</button>
      </div>
      <form v-if="!showLogs" class="settings-form" @submit.prevent="saveSettings">
        <section class="panel-card language-setting">
          <label for="ui-language">
            <Languages :size="18" aria-hidden="true" /><span>{{ $t('界面语言') }}</span>
            <select id="ui-language" :value="preference" @change="chooseLanguage(($event.target as HTMLSelectElement).value)">
              <option value="auto">{{ $t('跟随系统') }}</option>
              <option v-for="[code,name] in languages" :key="code" :value="code" :lang="code">{{ name }}</option>
            </select>
          </label>
        </section>
        <section v-for="section in sections" :key="section.title" class="panel-card">
          <div class="resource-title">
            <span class="metal-icon"><component :is="section.icon" :size="19" /></span>
            <h2>{{ $t(section.title) }}</h2>
          </div>
          <label v-for="item in section.items" :key="item.key">
            <span>{{ $t(item.name) }}</span>
            <input v-model.number="draft[item.key]" :aria-label="$t(item.name)" type="number" :min="item.min" :max="item.max" :step="item.step" required />
            <span class="unit">{{ item.unit }}</span>
          </label>
          <label v-if="section.title === '投屏'">{{ $t('音频') }}<input v-model="draft.streamAudio" type="checkbox" role="switch" /></label>
        </section>
        <div class="resource-tools">
          <button v-if="changed" class="ghost" type="button" :disabled="saving" @click="Object.assign(draft,store.settings)">{{ $t('撤销') }}</button>
          <button class="primary" :disabled="!changed || saving">{{ saving ? $t('保存中') : $t('保存') }}</button>
        </div>
      </form>
      <div v-else class="logs">
        <div class="log-bar">
          <div class="resource-tools">
            <select v-model="hostId" :aria-label="$t('日志主机')">
              <option v-for="h in store.hosts" :key="h.id" :value="h.id">{{ hostLabel(h) }}</option>
              <option v-if="hasServices" value="local">{{ $t('本机服务') }}</option>
            </select>
          </div>
          <div class="resource-tools search-tools">
            <div class="resource-search">
              <Search :size="15" />
              <input v-model.trim="search" type="search" :aria-label="$t('搜索日志')" :placeholder="local ? $t('搜索服务日志') : $t('路径、编号或原因')" @keydown.enter="searchId" />
            </div>
            <button class="sm ghost" :aria-label="$t('刷新日志')" @click="loadLogs" :disabled="loading"><RefreshCw :class="{ spinning: loading }" :size="15" /></button>
          </div>
        </div>
        <div class="log-bar">
          <div class="segmented filters" role="group" :aria-label="$t('日志状态')">
            <button :aria-pressed="!errorsOnly" @click="errorsOnly = false">{{ $t('全部') }} {{ total }}</button>
            <button :aria-label="$t('异常日志')" :aria-pressed="errorsOnly" @click="errorsOnly = true"><CircleAlert :size="14" />{{ $t('异常') }} {{ errorCount }}</button>
          </div>
          <div v-if="!local" class="resource-tools path-filter">
            <select v-model="filterPath" :aria-label="$t('接口路径')">
              <option value="">{{ $t('全部接口 ·') }} {{ paths.length }}</option>
              <option v-for="[path, count] in paths" :value="path" :key="path">{{ path }} · {{ count }}</option>
            </select>
          </div>
        </div>
        <div class="panel-card resource-list">
          <div v-if="logError" class="resource-empty issue" role="alert">{{ $t(logError) }}</div>
          <div v-else-if="local && visibleLines.length" class="local-lines mono" role="log" :aria-label="$t('本机服务日志')">
            <div v-for="(line, index) in visibleLines" :key="index" :class="{ issue: errorLine(line) }">{{ line }}</div>
          </div>
          <table class="table" v-else-if="!local && visibleLogs.length" :aria-label="$t('主机请求记录')">
            <thead><tr><th>{{ $t('时间') }}</th><th>{{ $t('方法') }}</th><th>{{ $t('接口') }}</th><th>{{ $t('状态') }}</th><th>{{ $t('耗时') }}</th><th><span class="sr-only">{{ $t('详情') }}</span></th></tr></thead>
            <tbody>
              <tr v-for="r in visibleLogs" :key="r.id" @click="inspect(r.id)">
                <td>{{ new Date(r.timestamp).toLocaleTimeString(locale) }}</td>
                <td>{{ r.method }}</td>
                <td class="mono">{{ r.path }}<small v-if="r.reason" class="issue">{{ r.reason }}</small></td>
                <td><span class="badge" :class="{err:failed(r)}">{{ r.code }}</span></td>
                <td>{{ r.duration_ms }} ms</td>
                <td><button class="sm ghost" :aria-label="$t('日志详情') + ' ' + r.id" @click.stop="inspect(r.id)"><ChevronRight :size="16" /></button></td>
              </tr>
            </tbody>
          </table>
          <div v-else class="resource-empty" role="status">
            {{ loading ? $t('读取中…') : search || filterPath || errorsOnly ? $t('无匹配记录') : $t('暂无日志') }}
            <button v-if="canSearchId" @click="searchId">{{ $t('按编号查找') }}</button>
          </div>
        </div>
        <div v-if="detailId" class="modal-backdrop" v-dialog="closeDetail" @click.self="closeDetail">
          <div class="modal log-detail" :aria-label="$t('请求详情')">
            <div class="modal-head">
              <div class="resource-title"><span class="metal-icon"><Activity :size="18" /></span>{{ $t('请求详情') }}</div>
              <button class="ghost" :aria-label="$t('关闭请求详情')" @click="closeDetail"><X :size="16" /></button>
            </div>
            <div class="modal-body">
              <div v-if="detailError" role="alert" class="issue">{{ $t(detailError) }}</div>
              <dl v-else-if="detail">
                <div><dt>{{ $t('请求编号') }}</dt><dd class="mono">{{ detail.id }}</dd></div>
                <div><dt>{{ $t('时间') }}</dt><dd>{{ new Date(detail.timestamp).toLocaleString(locale) }}</dd></div>
                <div><dt>{{ $t('接口') }}</dt><dd class="mono">{{ detail.method }} {{ detail.path }}</dd></div>
                <div><dt>{{ $t('状态') }}</dt><dd><span class="badge" :class="{err:failed(detail)}">{{ detail.code }}</span></dd></div>
                <div><dt>{{ $t('耗时') }}</dt><dd>{{ detail.duration_ms }} ms</dd></div>
                <div v-if="detail.reason || failed(detail)"><dt>{{ $t('原因') }}</dt><dd :class="{issue:detail.reason}">{{ detail.reason || $t('未上报') }}</dd></div>
              </dl>
              <div v-else role="status">{{ $t('读取中…') }}</div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { hostLabel } from '@/hostIdentity'
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { chooseLanguage, languages, preference, locale } from '@/i18n'
import { Languages, RefreshCw, SlidersHorizontal, Activity, MonitorPlay, Smartphone, ChevronRight, CircleAlert, Search, X } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { apiRequest } from '@/api/client'

const store = useAppStore()
interface Entry {
  id: string
  timestamp: number
  method: string
  path: string
  code: number
  duration_ms: number
  reason?: string
}
interface Stats { total: number; errors: number; by_path: Record<string, number> }
const logs = ref<Entry[]>([])
const stats = ref<Stats>()
const hasServices = !!window.kilorayDesktop?.localServices
const route = useRoute()

const sections = [
  { title: '新建云机', icon: Smartphone, items: [
    { key: 'defaultWidth', name: '宽度', unit: 'px', min: 128, max: 4096, step: 1 },
    { key: 'defaultHeight', name: '高度', unit: 'px', min: 128, max: 4096, step: 1 },
    { key: 'defaultDpi', name: '像素密度', unit: 'DPI', min: 72, max: 640, step: 1 },
    { key: 'defaultMemory', name: '单台内存上限', unit: 'MiB', min: 512, max: 65536, step: 1 }
  ] },
  { title: '投屏', icon: MonitorPlay, items: [
    { key: 'streamFps', name: '帧率', unit: 'FPS', min: 1, max: 120, step: 1 },
    { key: 'streamBitrateMbps', name: '码率', unit: 'Mbps', min: 0.1, max: 50, step: 0.1 }
  ] }
] as const
const draft = reactive({ ...store.settings })
const saving = ref(false)
const changed = computed(() => JSON.stringify(draft) !== JSON.stringify(store.settings))
async function saveSettings() {
  if (!changed.value || saving.value) return
  const previous = { ...store.settings }
  saving.value = true
  try {
    Object.assign(store.settings, draft)
    await store.persist()
  } catch {
    Object.assign(store.settings, previous)
    store.notify('保存失败', 'err')
  } finally { saving.value = false }
}
const showLogs = ref(false)
const loading = ref(false)
const logError = ref('')
const hostId = ref(store.activeHost?.id || 'local')
const local = computed(() => hostId.value === 'local')
const lines = ref<string[]>([])
const search = ref('')
const errorsOnly = ref(false)
const filterPath = ref('')
const detail = ref<Entry>()
const detailError = ref('')
const detailId = ref('')
let request = 0, detailRequest = 0

function errorLine(value: string) {
  return /\b(error|failed|failure|exception|fatal|panic|timeout|denied)\b|错误|失败|异常|超时|拒绝/i.test(value)
}
function failed(row: Entry) { return row.code >= 400 || row.code <= 0 }
const total = computed(() => local.value ? lines.value.length : stats.value?.total ?? logs.value.length)
const errorCount = computed(() => local.value ? lines.value.filter(errorLine).length : stats.value?.errors ?? logs.value.filter(failed).length)
const paths = computed(() => {
  const counts = new Map<string, number>(Object.entries(stats.value?.by_path || {}))
  if (!counts.size) for (const item of logs.value) counts.set(item.path, (counts.get(item.path) || 0) + 1)
  return [...counts.entries()].sort((a, b) => b[1] - a[1])
})
const needle = computed(() => search.value.toLowerCase())
const visibleLogs = computed(() => logs.value.filter(row => (!errorsOnly.value || failed(row)) &&
  (!filterPath.value || row.path === filterPath.value) &&
  [row.id, row.path, row.method, row.code, row.reason].join(' ').toLowerCase().includes(needle.value)))
const visibleLines = computed(() => lines.value.filter(value => (!errorsOnly.value || errorLine(value)) &&
  value.toLowerCase().includes(needle.value)))
const canSearchId = computed(() => !loading.value && !local.value && /^[a-f0-9]{12}$/i.test(search.value))
function searchId() { if (canSearchId.value) inspect(needle.value) }

watch(() => store.loaded, () => {
  Object.assign(draft, store.settings)
  hostId.value = store.activeHost?.id || 'local'
})
watch([() => route.query.logs, () => store.loaded], ([target, loaded]) => {
  if (!loaded || typeof target !== 'string') return
  if ((target === 'local' && hasServices) || store.hosts.some(h => h.id === target)) {
    hostId.value = target
    showLogs.value = true
  }
}, { immediate: true })
watch(() => store.hosts, hosts => {
  if (!local.value && !hosts.some(h => h.id === hostId.value)) hostId.value = store.activeHost?.id || 'local'
})
watch([showLogs, hostId], () => {
  closeDetail()
  search.value = filterPath.value = ''
  errorsOnly.value = false
  if (showLogs.value) loadLogs()
  else request++
}, { immediate: true })
function openLogs() { showLogs.value = true }
function hideLogs() { showLogs.value = false }

async function loadLogs() {
  const current = ++request
  loading.value = true
  logError.value = ''
  stats.value = undefined
  logs.value = []
  lines.value = []
  try {
    if (local.value) {
      const state = await window.kilorayDesktop!.localServices('status')
      if (current !== request) return
      lines.value = state.logs.filter(line => typeof line === 'string')
      if (!lines.value.length && state.error) logError.value = state.error
      return
    }
    const host = store.hosts.find(h => h.id === hostId.value)
    if (!host) throw Error('未找到当前主机')
    const options = { port: host.port, timeoutMs: 8000 }
    const [recent, counts] = await Promise.all([
      apiRequest<{list: Entry[]}>(host.ip, '/interface_logs/recent?limit=500', undefined, options),
      apiRequest<Stats>(host.ip, '/interface_logs/stats', undefined, options).catch(() => null)
    ])
    if (current !== request) return
    if (recent.code !== 200 || !Array.isArray(recent.data?.list)) throw Error('无法读取主机日志')
    logs.value = recent.data.list
    if (counts?.code === 200 && counts.data?.by_path) stats.value = counts.data
    if (filterPath.value && !paths.value.some(([key]) => key === filterPath.value)) filterPath.value = ''
  } catch {
    if (current === request) logError.value = local.value ? '无法读取本机服务日志' : '无法读取主机日志'
  } finally {
    if (current === request) loading.value = false
  }
}

function closeDetail() {
  detailRequest++
  detailId.value = ''
  detail.value = undefined
  detailError.value = ''
}
async function inspect(id: string) {
  const host = store.hosts.find(h => h.id === hostId.value)
  if (!host || !id || local.value) return
  closeDetail()
  const current = detailRequest
  detailId.value = id
  try {
    const result = await apiRequest<Entry>(host.ip, '/interface_logs/detail?id=' + encodeURIComponent(id), undefined,
      { port: host.port, timeoutMs: 8000 })
    if (current !== detailRequest) return
    if (result.code === 404) detailError.value = '该记录已过期或不存在'
    else if (result.code !== 200 || result.data?.id !== id) detailError.value = '无法核对请求详情'
    else detail.value = result.data
  } catch {
    if (current === detailRequest) detailError.value = '无法读取请求详情'
  }
}
</script>

<style scoped>
.settings { width:min(100%, 740px); margin:0 auto; }
.segmented { margin:0 auto 22px; width:fit-content; }
.settings-form { display:grid; gap:18px; }
.settings-form .panel-card { padding:0 22px 6px; }
.resource-title { padding:16px 0; }
.settings-form label { display:flex; min-height:49px; align-items:center; gap:10px; border-top:1px solid var(--border); }
.settings-form .language-setting { padding-block:6px; }
.settings-form .language-setting label { border:0; font-weight:550; }
#ui-language { margin-left:auto; max-width:60%; min-width:155px; font-weight:400; }
.settings-form input { margin-left:auto; }
.settings-form input[type=number] { font-variant-numeric:tabular-nums; width:105px; padding:5px 7px; text-align:right; background:var(--well); border:none; }
.unit { color:var(--muted); min-width:38px; font-size:.9rem; }
.settings-form .resource-tools { justify-content:flex-end; }
.settings-form .primary { min-width:76px; }
.settings.diagnostics { width:min(100%, 1000px); }
.log-bar { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; margin-bottom:13px; }
.log-bar .resource-tools { max-width:100%; }
.log-bar select { max-width:min(335px,100%); text-overflow:ellipsis; }
.search-tools .resource-search { flex:1; min-width:0; }
.filters { margin:0; }
.filters button { padding-inline:13px; }
.logs .resource-list { max-height:calc(100dvh - 278px); min-height:120px; }
.logs .resource-empty { min-height:160px; }
.logs .table { font-variant-numeric:tabular-nums; }
.logs .table tr { cursor:pointer; }
.logs .table td { padding:9px 12px; }
.logs .table td:last-child { padding-right:10px; }
.logs .table .mono { width:50%; }
.logs .issue { color:var(--danger); }
.logs small { display:block; padding-top:3px; font: .93rem/1.4 -apple-system, sans-serif; }
.local-lines { padding:9px 18px; font-size:.95rem; }
.local-lines div { padding:9px 0; white-space:pre-wrap; }
.local-lines div + div { border-top:1px solid var(--border); }
.log-detail .resource-title { padding:0; }
.log-detail dl { margin:0; }
.log-detail dl div { display:grid; grid-template-columns:84px minmax(0,1fr); padding:10px 0; }
.log-detail dl div + div { border-top:1px solid var(--border); }
.log-detail dd { margin:0; overflow-wrap:anywhere; }
.log-detail dt { color:var(--muted); }
.spinning { animation:spin 1s linear infinite; }
@keyframes spin { to { transform:rotate(360deg); } }
.logs .mono { overflow-wrap:anywhere; }
.logs .table td:not(.mono) { white-space:nowrap; }
</style>
