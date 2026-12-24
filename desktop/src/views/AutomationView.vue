<template>
  <div class="page automation" :class="{ collection: mode === 'list' }">
    <WorkspaceTabs v-if="mode !== 'plugins'" v-model="editorMode" class="modebar"
      :items="editors" :label="$t('编辑模式')" />
    <WorkflowListView v-if="mode === 'list'" @edit-flow="openFlowForWorkflow" />
    <AutomationStudio v-if="visitedEditor" v-show="studioMode" :active="studioMode" :guided="guided" />
    <PluginWorkspace v-if="visitedPlugins" v-show="mode === 'plugins'" :active="mode === 'plugins'" />
    <div v-show="mode === 'single'" class="page-head">
      <div class="resource-tools">
        <Smartphone :size="17" />
        <select v-model="selectedId" :aria-label="$t('运行云机')" :disabled="busy || !!runningExec || !store.devices.length">
          <option value="" disabled>{{ $t('选择云机') }}</option>
          <option v-for="d in store.devices" :key="devKey(d)" :value="devKey(d)" :disabled="d.state !== 'running'">{{ d.name || d.db_id }} · {{ d.state === 'running' ? deviceAddress(d) : $t('已关机') }}</option>
        </select>
      </div>
      <div class="resource-tools">
        <span v-if="runningExec" class="execution-status" role="status">{{ runningExec.workflow_name }} · {{ $t('步骤数 {count}', { count: runningExec.records?.length || 0 }) }}</span>
        <button v-if="runningExec" class="danger" :disabled="busy || !target" @click="cancel"><Square :size="14" />{{ $t('停止') }}</button>
        <button v-else class="primary" :disabled="!canRun || (!codeMode && !doc.flow.length)" @click="execute()"><Play :size="14" />{{ $t('运行') }}</button>
      </div>
    </div>

    <div v-show="mode === 'single'" class="workspace">
      <section class="panel-card editor" :aria-label="$t('脚本编辑器')">
        <div class="editor-head">
          <input v-model="name" class="name-input" :aria-label="$t('脚本名称')" maxlength="256" :placeholder="$t('未命名脚本')" />
          <div class="resource-tools">
            <button v-if="previous" class="ghost" :aria-label="$t('撤销上次替换或删除')" @click="restore"><Undo2 :size="17" /></button>
            <select :aria-label="$t('脚本模板')" value="" @change="applyPreset">
              <option value="" disabled>{{ $t('模板') }}</option>
              <option v-for="(label, key) in templates" :key="key" :value="key">{{ $t(label) }}</option>
            </select>
            <button class="ghost" :aria-label="codeMode ? $t('可视化编辑') : $t('编辑 JSON')" :aria-pressed="codeMode" @click="toggleCode">
              <ListOrdered v-if="codeMode" :size="18" /><Code2 v-else :size="18" />
            </button>
          </div>
        </div>

        <textarea v-if="codeMode" v-model="source" class="mono script" spellcheck="false" :aria-label="$t('脚本 JSON')" />
        <ol v-else class="steps">
          <li v-for="(id, index) in doc.flow" :key="id" class="step-card" :data-index="index">
            <span class="order">{{ index + 1 }}</span>
            <div class="step-content">
              <div class="step-row">
                <div class="actions">
                  <WorkflowAction v-for="(action, i) in doc.steps[id].actions" :key="i" :action="action" :device="target"
                    :removable="doc.steps[id].actions.length > 1" :packages="packages" @packages="loadPackages"
                    @replace="path => doc.steps[id].actions[i] = newAction(path)"
                    @remove="checkpoint(); doc.steps[id].actions.splice(i, 1)" />
                </div>
                <div class="step-tools">
                  <button class="ghost sm" :aria-label="$t('运行此步')" :disabled="!canRun" @click="execute(id)">
                    <LoaderCircle v-if="testing === id" class="spin" :size="15" />
                    <Check v-else-if="tested === id" :size="15" /><Play v-else :size="15" />
                  </button>
                  <button class="ghost sm" :aria-label="$t('步骤设置')" :aria-expanded="expanded === id" @click="expanded = expanded === id ? '' : id"><SlidersHorizontal :size="15" /></button>
                </div>
              </div>
              <div v-if="expanded === id" class="step-details">
                <label>{{ $t('步骤 ID') }}<input class="mono" :value="id" :aria-label="$t('步骤 ID')" maxlength="64" @change="rename(id, $event)" /></label>
                <label>{{ $t('最多尝试') }}<input type="number" min="1" max="100" :aria-label="$t('最多尝试次数')" :value="doc.steps[id].loop?.max_count ?? 1" @change="updateLoop(id, 'max_count', $event)" /></label>
                <label>{{ $t('间隔（秒）') }}<input type="number" min="0" max="60" step=".1" :aria-label="$t('尝试间隔秒数')" :value="(doc.steps[id].loop?.interval || 0) / 1000" @change="updateLoop(id, 'interval', $event)" /></label>
                <select :aria-label="$t('在此步添加动作')" value="" :disabled="doc.steps[id].actions.length >= 64" @change="addGrouped(id, $event)">
                  <option value="" disabled>{{ $t('＋ 添加动作') }}</option>
                  <option v-for="[path, label] in actions" :key="path" :value="path">{{ $t(label) }}</option>
                </select>
              </div>
            </div>
            <div class="edit-tools">
              <button class="ghost sm" :aria-label="$t('上移步骤')" :disabled="index === 0" @click="move(index, -1)"><ArrowUp :size="15" /></button>
              <button class="ghost sm" :aria-label="$t('下移步骤')" :disabled="index === doc.flow.length - 1" @click="move(index, 1)"><ArrowDown :size="15" /></button>
              <button class="ghost danger sm" :aria-label="$t('删除步骤')" @click="remove(id)"><Trash2 :size="15" /></button>
            </div>
          </li>
          <li v-if="!doc.flow.length" class="empty"><ListOrdered :size="26" />{{ $t('空白脚本') }}</li>
        </ol>
      </section>

      <aside class="panel-card library" :aria-label="$t('脚本资源')">
        <div class="segmented" role="group" :aria-label="$t('资源类型')">
          <button v-for="(label, key) in tabs" :key="key" class="sm ghost" :aria-pressed="tab === key" @click="openTab(key)">{{ $t(label) }}</button>
        </div>

        <div v-if="tab === 'actions'" class="palette">
          <button v-for="([path, label], index) in actions" :key="path" class="action-button ghost"
            :aria-label="$t('添加{action}', { action: $t(label) })" :disabled="!codeMode && doc.flow.length >= 64" @click="append(path)">
            <span class="metal-icon"><component :is="icons[index]" :size="17" /></span>{{ $t(label) }}
            <Plus class="add" :size="15" />
          </button>
        </div>

        <div v-else class="records">
          <div class="records-head">
            <button v-if="detail" class="ghost" :aria-label="$t('返回记录')" @click="detail = null"><ChevronLeft :size="16" /></button>
            <strong>{{ detail?.workflow_name || $t(tabs[tab]) }}</strong>
            <button class="ghost" :aria-label="$t('刷新')" :disabled="!target" @click="refresh"><RefreshCw :size="15" /></button>
          </div>
          <div v-if="listError" role="alert" class="error">{{ $t(listError) }}</div>
          <template v-else-if="tab === 'scripts'">
            <div v-if="!scripts.length" class="empty">{{ $t('暂无脚本') }}</div>
            <button v-for="s in scripts" :key="s.id" class="record ghost" @click="loadScript(s.id)">
              <span><strong>{{ s.name }}</strong><small>{{ time(s.updated_at) }}</small></span><ArrowUpRight :size="15" />
            </button>
          </template>
          <template v-else-if="detail">
            <div class="record">
              <span>{{ status(detail.status) }}<small>{{ time(detail.start_time) }}</small></span>
              <span>{{ duration(detail) }}</span>
            </div>
            <div v-if="detail.error" class="error">{{ detail.error }}</div>
            <details v-for="(rec, i) in detail.records" :key="i">
              <summary>{{ Number(i) + 1 }} · {{ rec.step_id }} · {{ rec.succeed ? $t('成功') : $t('失败') }} · {{ rec.duration }} ms</summary>
              <div v-if="rec.error" class="error">{{ rec.error }}</div>
              <template v-for="(result, n) in rec.action_results" :key="n">
                <img v-if="typeof result === 'string' && /^data:image\/(png|jpeg|webp);base64,/.test(result)" :src="result" :alt="$t('截屏结果')" />
                <pre v-else class="mono">{{ JSON.stringify(result, null, 2) }}</pre>
              </template>
            </details>
          </template>
          <template v-else>
            <div v-if="!history.length" class="empty">{{ $t('暂无记录') }}</div>
            <button v-for="item in history" :key="item.execution_id" class="record ghost" @click="inspect(item.execution_id)">
              <span><strong>{{ item.workflow_name }}</strong><small>{{ time(item.start_time) }} · {{ duration(item) }}</small></span>
              <span class="badge" :class="{ err: item.error }">{{ status(item.status) }}</span>
            </button>
          </template>
        </div>
      </aside>
    </div>
  </div>
</template>

<script setup lang="ts">
import { locale,t } from '@/i18n'
import { deviceAddress } from '@/hostIdentity'
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  AppWindow, ArrowDown, ArrowUp, ArrowUpRight, Camera, Check, ChevronLeft, Clipboard,
  Clock3, Code2, Hand, Keyboard, List, ListOrdered, LoaderCircle, MousePointer2, Play,
  Plus, RefreshCw, ScanText, SlidersHorizontal, Smartphone, Square, Terminal, Trash2, Type, Undo2
} from 'lucide-vue-next'
import AutomationStudio from '@/components/AutomationStudio.vue'
import WorkspaceTabs from '@/components/WorkspaceTabs.vue'
import WorkflowListView from '@/components/WorkflowListView.vue'
import PluginWorkspace from '@/components/PluginWorkspace.vue'
import WorkflowAction from '@/components/WorkflowAction.vue'
import { devKey } from '@/deviceKey'
import { useAppStore } from '@/stores/appStore'
import { apiRequest } from '@/api/client'
import { actions, appendStep, example, fromSeconds, makeAction, renameStep, validateStep, visualWorkflow, type ActionPath } from '@/workflow'

const icons = [AppWindow, Clock3, MousePointer2, Hand, Type, Keyboard, Camera, ScanText, Clipboard, List, Terminal]
const templates = { blank: '空白脚本', settings_shot: '设置截屏', click_input: '点击并输入', clipboard_check: '剪贴板与机型' }
const tabs = { actions: '动作', scripts: '脚本库', history: '运行记录' }
const tab = ref<keyof typeof tabs>('actions')
const store = useAppStore()
const route = useRoute()
const editors = [
  {value:'list', label:'工作流列表'}, {value:'flow', label:'可视化编排'},
  {value:'script', label:'脚本编辑'}, {value:'single', label:'单机流程'}
] as const
const editorMode = ref<'list' | 'flow' | 'script' | 'single'>('list')
function openFlowForWorkflow(wf: { id: string; name: string }) {
  const planId = `wf-${wf.id}`
  try {
    const storage = 'kiloray.guided.v1'
    const raw = JSON.parse(localStorage.getItem(storage) || 'null')
    const plans = Array.isArray(raw?.plans) ? raw.plans : []
    if (!plans.some((p: { id?: string }) => p?.id === planId)) {
      plans.unshift({ id: planId, name: wf.name || '未命名流程', steps: [], targets: [], app: 'instagram' })
    }
    localStorage.setItem(storage, JSON.stringify({ plans, active: planId }))
  } catch { /* ignore storage failure */ }
  window.dispatchEvent(new CustomEvent('kiloray:select-flow-plan', { detail: { id: planId, name: wf.name } }))
  editorMode.value = 'flow'
}
const mode = computed(() => route.path === '/plugins' ? 'plugins' : editorMode.value)
const visitedEditor = ref(false)
const studioMode = computed(() => mode.value === 'flow' || mode.value === 'script')
const visitedPlugins = ref(false), guided = ref(false)
watch(mode, m => {
  if (m === 'plugins') visitedPlugins.value = true
  else if (m === 'flow' || m === 'script') visitedEditor.value = true
  if (m === 'flow' || m === 'script') guided.value = m === 'flow'
}, { immediate:true })
const selectedId = ref('')
const target = computed(() => store.devices.find(d => devKey(d) === selectedId.value && d.state === 'running'))
const packages = ref<string[]>([])
const name = ref('打开设置并返回')
const doc = ref(example())
const codeMode = ref(false)
const source = ref('')
const expanded = ref('')
const previous = ref<{ name: string; text: string; code: boolean }>()
const testing = ref('')
const tested = ref('')
const busy = ref(false)
const history = ref<any[]>([])
const scripts = ref<any[]>([])
const detail = ref<any>()
const runningExec = ref<any>()
const listError = ref('')
const canRun = computed(() => !!target.value && !busy.value && !runningExec.value)

function report(error: unknown) {
  store.notify(t(error instanceof Error ? error.message : String(error)), 'err')
}
function checkpoint() {
  previous.value = { name: name.value, text: codeMode.value ? source.value : JSON.stringify(doc.value), code: codeMode.value }
}
function restore() {
  const old = previous.value
  if (!old) return
  name.value = old.name
  codeMode.value = old.code
  if (old.code) source.value = old.text
  else doc.value = JSON.parse(old.text)
  expanded.value = ''
  previous.value = undefined
}
function toggleCode() {
  try {
    if (codeMode.value) doc.value = visualWorkflow(source.value)
    else source.value = JSON.stringify(doc.value, null, 2)
    expanded.value = ''
    codeMode.value = !codeMode.value
  } catch (e) { report(e) }
}
function newAction(path: ActionPath) {
  return makeAction(path, Number(target.value?.width) || 480, Number(target.value?.height) || 854)
}
function append(path: ActionPath) {
  if (codeMode.value) toggleCode()
  if (codeMode.value) return
  try {
    appendStep(doc.value, newAction(path))
    nextTick(() => {
      const row = document.querySelector<HTMLElement>('.automation .step-card:last-child')
      row?.scrollIntoView({ block: 'nearest' })
      row?.querySelector<HTMLElement>('.action-values input, .action-values select, .action-type:only-child')?.focus({ preventScroll: true })
    })
  } catch (e) { report(e) }
}
function addGrouped(id: string, event: Event) {
  const select = event.target as HTMLSelectElement
  doc.value.steps[id].actions.push(newAction(select.value as ActionPath))
  select.value = ''
}
function updateLoop(id: string, key: 'max_count' | 'interval', event: Event) {
  const input = event.target as HTMLInputElement
  const loop = doc.value.steps[id].loop ??= {}
  const next = key === 'interval' ? fromSeconds(input.value) : Number(input.value)
  if (next === '' || !Number.isInteger(next) || Number(input.value) < Number(input.min) || Number(input.value) > Number(input.max)) {
    input.value = String(key === 'interval' ? (loop.interval || 0) / 1000 : loop.max_count || 1)
  } else loop[key] = next
}
function rename(id: string, event: Event) {
  const input = event.target as HTMLInputElement
  try {
    const next = input.value.trim()
    renameStep(doc.value, id, next)
    expanded.value = next
  } catch (e) {
    input.value = id
    report(e)
  }
}
function move(index: number, delta: number) {
  const flow = doc.value.flow
  flow.splice(index + delta, 0, flow.splice(index, 1)[0])
}
function remove(id: string) {
  checkpoint()
  doc.value.flow.splice(doc.value.flow.indexOf(id), 1)
  delete doc.value.steps[id]
  if (expanded.value === id) expanded.value = ''
}
function applyPreset(event: Event) {
  const select = event.target as HTMLSelectElement
  const key = select.value as keyof typeof templates
  if (!key) return
  checkpoint()
  name.value = key === 'blank' ? '' : templates[key]
  doc.value = example(key, Number(target.value?.width) || 480, Number(target.value?.height) || 854)
  codeMode.value = false
  expanded.value = ''
  select.value = ''
  openTab('actions')
}

// Ignore late replies after a device change or navigation.
let generation = 0
let timer: number | undefined
let stopped = false
let requestId = 0
let loadingPackages = false
async function call(op: string, body?: unknown) {
  const d = target.value
  if (!d) throw Error('未选择运行中的云机')
  const res = await apiRequest(d.host_ip, '/android_api/v2/' + encodeURIComponent(d.db_id) + '/' + op, body, { port: d.host_port || 18182 })
  if (res.code !== 200) throw Error(res.msg || '请求失败')
  return res.data
}
async function loadPackages() {
  if (packages.value.length || !target.value || loadingPackages) return
  const current = generation
  loadingPackages = true
  try {
    const list = await call('package/list')
    if (current !== generation || !Array.isArray(list)) return
    packages.value = list.map(row => row.package_name).filter(pkg => pkg && pkg !== 'com.android.settings').sort()
  } catch (e) { if (current === generation) report(e) }
  finally { if (current === generation) loadingPackages = false }
}
async function execute(id?: string) {
  if (!canRun.value) return
  busy.value = true
  const current = generation
  try {
    if (id) {
      validateStep(doc.value.steps[id])
      tested.value = ''
      testing.value = id
      // The single-step preview does not apply automatic retries.
      const result = await call('workflow/run_step', { step_id: id, step: { actions: doc.value.steps[id].actions } })
      if (current !== generation) return
      if (!result?.succeed) throw Error(result?.error || '运行失败')
      tested.value = id
    } else {
      if (!codeMode.value) {
        doc.value.flow.forEach((step, i) => {
          try { validateStep(doc.value.steps[step]) }
          catch (e) { throw Error(t('第 {step} 步 · {reason}', { step: i + 1, reason: t((e as Error).message) })) }
        })
      }
      const content = codeMode.value ? JSON.parse(source.value) : doc.value
      const result = await call('workflow/execute', { name: name.value.trim() || '未命名脚本', content })
      if (current !== generation) return
      if (!result?.execution_id) throw Error('未收到运行编号')
      runningExec.value = result
      schedulePoll()
    }
  } catch (e) { if (current === generation) report(e) }
  finally { if (current === generation) { testing.value = ''; busy.value = false } }
}
async function cancel() {
  if (!target.value || busy.value || !runningExec.value) return
  const current = generation
  busy.value = true
  try {
    const result = await call('workflow/cancel', {})
    if (!result?.success && current === generation) throw Error(result?.message || '停止失败')
  } catch (e) { if (current === generation) report(e) }
  finally { if (current === generation) busy.value = false }
}
function schedulePoll() {
  window.clearTimeout(timer)
  timer = window.setTimeout(poll, 900)
}
async function poll() {
  if (!target.value || stopped) return
  const current = generation
  const last = runningExec.value?.execution_id
  try {
    const result = await call('workflow/current_execution')
    if (current !== generation || last !== runningExec.value?.execution_id) return
    if (result?.execution_id) {
      runningExec.value = result
      schedulePoll()
    } else if (last) {
      runningExec.value = undefined
      tab.value = 'history'
      await refresh()
      if (current === generation && tab.value === 'history') detail.value = history.value.find(row => row.execution_id === last)
    }
  } catch (e) {
    if (current === generation && last) {
      report(e)
      timer = window.setTimeout(poll, 5000)
    }
  }
}
function openTab(key: keyof typeof tabs) {
  tab.value = key
  detail.value = undefined
  refresh()
}
async function refresh() {
  const id = ++requestId
  listError.value = ''
  if (!target.value || tab.value === 'actions') return
  try {
    if (tab.value === 'scripts') {
      const data = await call('workflow/script_list', {})
      if (id === requestId) scripts.value = data?.scripts || []
    } else {
      const data = await call('workflow/execution_history', { limit: 30 })
      if (id !== requestId) return
      history.value = Array.isArray(data) ? data : data?.list || []
      if (detail.value) detail.value = history.value.find(row => row.execution_id === detail.value.execution_id)
    }
  } catch (e) { if (id === requestId) listError.value = (e as Error).message }
}
async function loadScript(scriptId: string) {
  const id = ++requestId
  try {
    const data = await call('workflow/script_detail', { id: scriptId })
    if (id !== requestId) return
    if (!data?.content) throw Error('未找到脚本')
    checkpoint()
    name.value = data.name || scriptId
    source.value = JSON.stringify(data.content, null, 2)
    try { doc.value = visualWorkflow(source.value); codeMode.value = false }
    catch { codeMode.value = true }
    expanded.value = ''
    openTab('actions')
  } catch (e) { if (id === requestId) report(e) }
}
async function inspect(executionId: string) {
  const id = ++requestId
  try {
    const data = await call('workflow/execution_get', { execution_id: executionId })
    if (id === requestId) detail.value = data
  } catch (e) { if (id === requestId) report(e) }
}
function status(value: string) {
  const labels: Record<string, string> = { PENDING: '等待中', RUNNING: '运行中', COMPLETED: '完成', FAILED: '失败', CANCELLED: '已停止', INTERRUPTED: '中断' }
  return t(labels[value] || value)
}
function duration(item: { start_time: number; end_time: number }) {
  if (!item.start_time || !item.end_time) return '—'
  const ms = Math.max(0, item.end_time - item.start_time)
  return ms < 1000 ? ms + ' ms' : (ms / 1000).toFixed(2) + ' ' + t('秒')
}
const time = (v?: number) => v ? new Date(v).toLocaleString(locale.value) : '—'

watch(doc, () => { tested.value = '' }, { deep: true })
watch(() => store.devices, devices => {
  if (!selectedId.value) {
    const first = devices.find(d => d.state === 'running')
    if (first) selectedId.value = devKey(first)
  }
}, { immediate: true })
watch(() => mode.value === 'single' && target.value && devKey(target.value), () => {
  generation++
  window.clearTimeout(timer)
  runningExec.value = detail.value = undefined
  busy.value = loadingPackages = false
  testing.value = tested.value = ''
  history.value = []
  scripts.value = []
  packages.value = []
  if (mode.value === 'single') { refresh(); poll() }
}, { immediate: true })
onUnmounted(() => {
  stopped = true
  generation++
  requestId++
  window.clearTimeout(timer)
})
</script>

<style scoped>
.automation { container-type:inline-size; }
.modebar { align-self:flex-start; max-width:100%; flex-wrap:wrap; }
.automation .page-head .resource-tools > select { width:min(25rem, 50vw); text-overflow:ellipsis; }
.execution-status { max-width:18rem; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; color:var(--muted); }
.workspace { display:grid; grid-template-columns:minmax(0,1fr) minmax(240px, 25%); gap:18px; align-items:start; }
.editor { padding:0; }
.editor-head, .step-card, .step-row, .step-tools, .edit-tools, .step-details, .records-head, .record { display:flex; align-items:center; }
.editor-head { flex-wrap:wrap; gap:12px; padding:16px 20px; border-bottom:1px solid var(--border); }
.name-input { background:transparent; border-color:transparent; padding:5px; font-size:1.24rem; font-weight:610; flex:1; min-width:min(160px, 100%); }
.name-input:is(:hover,:focus) { background:var(--well); }
.editor .resource-tools select { width:7rem; }
.script { display:block; margin:16px; padding:16px; width:calc(100% - 32px); min-height:55vh; font-size:.95rem; background:var(--well); border:0; }
.steps { list-style:none; margin:0; padding:4px 20px; }
.step-card { position:relative; gap:12px; }
.step-card + .step-card { border-top:1px solid var(--border); }
.order { flex:none; display:grid; place-items:center; align-self:flex-start; margin-top:21px; width:24px; height:24px; border-radius:50%; background:var(--well); color:var(--muted); font-size:.9rem; font-weight:570; font-variant-numeric:tabular-nums; }
.step-content, .actions { flex:1; min-width:0; }
.step-content { padding:16px 0; }
.step-row { gap:8px; }
.actions { display:grid; gap:10px; }
.step-tools button, .edit-tools button { padding:5px; color:var(--muted); }
.step-tools button[aria-expanded=true] { color:var(--fg); background:var(--selection); }
.edit-tools { padding-left:8px; border-left:1px solid var(--border); }
.edit-tools button.danger { color:var(--danger); }
.step-details { gap:10px; flex-wrap:wrap; margin-top:16px; }
.step-details label { flex:1; min-width:7rem; color:var(--muted); font-size:.9rem; }
.step-details label:first-child { flex:2; }
.step-details input { margin-top:4px; }
.step-details select { align-self:end; width:10rem; }
.library { padding:12px; display:flex; flex-direction:column; gap:12px; position:sticky; top:0; max-height:calc(100dvh - 158px); overflow:auto; }
.library .segmented { display:flex; padding:3px; background:var(--well); border-radius:12px; }
.segmented button { flex:auto; color:var(--muted); padding-inline:4px; }
.segmented button[aria-pressed=true] { background:var(--raised); color:var(--fg); box-shadow:var(--lift); }
.palette { display:grid; gap:4px; }
.action-button { justify-content:flex-start; gap:12px; padding:5px 9px; border-radius:12px; }
.action-button .metal-icon { width:29px; height:29px; border-radius:9px; }
.action-button .add { margin-left:auto; color:var(--muted); }
.empty { display:flex; justify-content:center; align-items:center; gap:10px; color:var(--muted); padding:40px 0; }
.records { min-width:0; overflow-wrap:anywhere; }
.records-head { gap:8px; padding-inline:8px; }
.records-head strong { flex:1; }
.record { width:100%; justify-content:space-between; text-align:left; padding:12px 8px; }
.record small { display:block; font-size:.87rem; color:var(--muted); }
.error { color:var(--danger); padding:8px; }
details { padding:10px 8px; border-top:1px solid var(--border); }
summary { cursor:pointer; }
details img { width:100%; }
pre { max-height:140px; overflow:auto; font-size:.9rem; }
.spin { animation:spin 1s linear infinite; }
@keyframes spin { to { transform:rotate(1turn) } }
@media (hover:hover) {
  .step-card:not(:hover, :focus-within) .edit-tools { opacity:0; }
  .action-button:not(:hover, :focus-visible) .add { opacity:.5; }
}
@container (max-width:1050px) {
  .step-card { gap:6px; }
  .steps { padding-inline:12px; }
  .step-row { flex-wrap:wrap; }
}
@container (max-width:860px) {
  .workspace { grid-template-columns:minmax(0, 1fr); }
  .library { position:static; max-height:none; }
  .palette { grid-template-columns:repeat(auto-fit,minmax(148px,1fr)); }
  .library .segmented { align-self:center; width:min(100%, 290px); }
}
@container (max-width:560px) {
  .step-card { flex-wrap:wrap; }
  .edit-tools { width:100%; justify-content:flex-end; border:0; padding-bottom:8px; }
  .step-card .edit-tools { opacity:1; }
}
</style>
