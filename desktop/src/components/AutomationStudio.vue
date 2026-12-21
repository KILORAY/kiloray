<template>
  <div class="studio">
    <div class="desk" :class="{ wide: !showPreview, expanded: guided && expanded }">
      <FlowBuilder v-if="guided" ref="builder" :focused="expanded" :preview="preview" :devices="androidDevices"
        :sample="sample" :busy="busy" :submitting="busy" :host="d => owner(d)?.name || d.host_ip"
        @expand="expanded = !expanded" @preview="preview = !preview" @apps="openPicker"
        @history="panel = 'history'" @run="run($event.trial, $event)" />
      <section v-show="!guided" class="panel-card writer" :aria-label="$t('脚本编辑')">
        <header class="row">
          <input v-model="title" :aria-label="$t('工作流名称')" :placeholder="$t('未命名脚本')" maxlength="80" class="name grow" />
          <button class="ghost sm" @click="panel = 'library'"><Library :size="15"/>{{ $t('脚本库') }}</button>
          <button class="sm" :title="host ? $t('保存到 {host}', {host: host.name}) : $t('无可用主机')" :disabled="!host || busy" @click="save">{{ $t('保存版本') }}</button>
        </header>
        <div class="row helpers">
          <select :aria-label="$t('示例工作流')" value="" @change="useExample">
            <option value="" disabled>{{ $t('新建 / 示例') }}</option>
            <option v-for="(_, n) in examples" :key="n" :value="n">{{ $t(n) }}</option>
          </select>
          <select :aria-label="$t('插入代码')" value="" @change="insertSnippet">
            <option value="" disabled>{{ $t('插入代码') }}</option>
            <option v-for="(_, n) in snippets" :key="n" :value="n">{{ $t(n) }}</option>
          </select>
          <button class="sm" :disabled="!sample" @click="openPicker">{{ $t('打开应用') }}</button>
          <button v-for="(code,name) in shortcuts" :key="name" class="ghost sm" :title="code" @click="insert(code)">{{ $t(name) }}</button>
          <button v-if="previous" class="ghost sm" @click="undo">{{ $t('撤销载入') }}</button>
          <button class="ghost sm settings" @click="panel = 'options'"><SlidersHorizontal :size="15"/>{{ $t('参数') }}</button>
        </div>
        <ScriptEditor ref="editor" :device-key="appDevice" :load-apps="loadApps" v-model="source" @selection="hasSelection = $event" @batch="panel = 'batch'"/>
        <div class="row runbar">
          <button class="ghost sm" @click="panel = 'history'"><History :size="15"/>{{ $t('运行记录') }}</button>
          <div class="grow"></div>
          <button :disabled="busy || !available.length" @click="panel = 'batch'">{{ $t('批量运行') }}{{ targets.length ? ' · ' + targets.length : '' }}</button>
          <button class="primary" :disabled="busy || !sample || !source.trim()" @click="run(true)"><Play :size="14"/>{{ hasSelection ? $t('试跑选区') : $t('单机试跑') }}</button>
        </div>
      </section>
      <section v-if="showPreview" class="panel-card monitor" :aria-label="$t('云机预览')">
        <header class="row">
          <Smartphone :size="16"/>
          <select v-model="sampleKey" class="grow" :aria-label="$t('试跑云机')">
            <option value="">{{ previewDevices.length ? $t('选择试跑云机') : $t('暂无在线云机') }}</option>
            <option v-if="sampleKey && !sample" :value="sampleKey" disabled>{{ $t('所选云机不可用') }}</option>
            <option v-for="d in previewDevices" :key="devKey(d)" :value="devKey(d)">{{ d.name || d.db_id }} · {{ owner(d)?.name }}</option>
          </select>
          <button v-if="guided" class="sm" :disabled="!builder?.canTrial" @click="builder?.trial()">{{ $t('试跑') }}</button>
          <button :aria-label="$t('打开独立窗口')" :title="$t('打开独立窗口')" class="ghost sm" :disabled="!sample" @click="openPhone"><Maximize2 :size="15"/></button>
        </header>
        <AutomationScreen v-if="active && sample" :key="devKey(sample) + '/' + sample.created" :device="sample" :guided="guided" @insert="insert" @node="insertNode"/>
        <div v-else class="offline">
          <MonitorPlay :size="32"/>
          <span>{{ previewDevices.length ? $t('选择一台云机开始预览') : $t('请连接支持自动化的主机并启动云机') }}</span>
        </div>
      </section>
    </div>
    <p v-if="appError && !panel" role="alert">{{ appError }}</p>
    <p v-if="notice" role="status">{{ $t(notice) }}</p>
    <div v-for="x in uncertain" :key="x.body.id" class="row">
      {{ x.host.name }} {{ $t('未确认回执') }} <button @click="reconcile(x)">{{ $t('核对原批次') }}</button>
    </div>
    <Teleport to="#app">
      <div v-if="panel" v-dialog="close" class="modal-backdrop" @click.self="close">
        <div class="modal sheet">
          <div class="modal-head">{{ $t(panels[panel]) }}<button class="ghost" :aria-label="$t('关闭')" @click="close"><X :size="17"/></button></div>
          <div class="modal-body">
            <template v-if="panel === 'apps'">
              <div class="row">
                <input v-model="search" ref="appSearch" :aria-label="$t('搜索应用')" class="grow" :placeholder="$t('搜索中文名、应用名或包名')" @keydown.enter.prevent="matches.length === 1 && pick(matches[0])"/>
                <button :disabled="loadingApps || !sample" @click="loadApps(true)">{{ $t('刷新') }}</button>
              </div>
              <small>{{ sample?.name }} · {{ $t('选择后插入包名，运行脚本时才会打开应用') }}</small>
              <p v-if="loadingApps" role="status">{{ $t('正在读取云机应用…') }}</p>
              <p v-else-if="appError" role="alert">{{ appError }}</p>
              <p v-else-if="!matches.length">{{ catalog.length ? $t('没有匹配的应用') : $t('未找到可启动的应用') }}</p>
              <div v-else class="app-list">
                <button v-for="item in matches" class="ghost" :key="item.package_name" @click="pick(item)">
                  <img v-if="item.icon" width="32" height="32" alt="" :src="iconURL(item)"/>
                  <Smartphone v-else :size="32"/>
                  <span>{{ displayName(item) }}<small>{{ item.package_name }}</small></span>
                </button>
              </div>
            </template>
            <template v-else-if="panel === 'batch'">
              <div class="row">
                <select v-model="group" :aria-label="$t('设备分组')" class="grow">
                  <option value="">{{ $t('所有分组') }}</option>
                  <option v-for="g in store.groups" :key="g.id" :value="g.id">{{ g.name }}</option>
                </select>
                <button class="sm" @click="selected = filtered.map(devKey)">{{ $t('全选在线') }}</button>
                <button class="sm" @click="selected = []">{{ $t('清空') }}</button>
              </div>
              <div class="devices">
                <div v-for="d in filtered" :key="devKey(d)" class="device">
                  <label><input type="checkbox" v-model="selected" :value="devKey(d)"/>{{ d.name || d.db_id }}</label>
                  <small>{{ owner(d)?.name }}</small>
                  <input v-if="selected.includes(devKey(d))" class="mono" :aria-label="$t('{name} 参数', {name: d.name})" :placeholder="$t('单机参数（可选）')" v-model="overrides[devKey(d)]"/>
                </div>
                <p v-if="!filtered.length">{{ $t('本组没有在线云机') }}</p>
              </div>
              <label>{{ $t('每台主机并发') }} <select v-model.number="limit"><option v-for="n in 3" :key="n" :value="n">{{ n }}</option></select></label>
            </template>
            <template v-else-if="panel === 'options'">
              <label for="studio-params">{{ $t('公共运行参数 · JSON') }}</label>
              <textarea id="studio-params" v-model="params" class="mono" :aria-label="$t('公共运行参数')" rows="3"/>
              <p>{{ $t('每台设备可单独覆盖参数。脚本、参数和记录会保存在目标主机，请勿写入密码。') }}</p>
              <details><summary>{{ $t('脚本说明与快捷键') }}</summary>
                <p>{{ $t('单机试跑会操作真实云机，有选区时只运行选区。用 return 返回非空值。⌘ Enter 打开批量运行。') }}</p>
                <p>{{ $t('用 step("名称", async () => { … }) 保存步骤结果，名称要唯一。用 check(条件, "原因") 检查结果。') }}</p>
                <p>{{ $t('readPage() 读取一次页面。用 page.has("文字")、page.first("文字", "备选") 或 page.findAll({ resource_id: "…" }) 匹配。页面变化后重新读取。') }}</p>
                <p>{{ $t('Android 支持 openApp、waitFor、tap、readPage、input、back、battery；Android 与 iOS 通用 tapPoint、swipe、swipeUp、home、pressKey、screenshotHash、waitForChange、sleep 和 log。等待单位为毫秒。') }}</p>
                <p>{{ $t('每次最长 10 分钟，最多 1000 次调用。暂停或停止会等当前操作返回。未确认的写操作需人工核对。') }}</p>
              </details>
            </template>
            <template v-else>
              <div class="row">
                <select class="grow" v-model="hostId" :aria-label="$t('脚本库主机')">
                  <option v-for="h in hosts" :value="h.id" :key="h.id">{{ h.name }}</option>
                </select>
                <button :disabled="!host" @click="refresh">{{ $t('刷新') }}</button>
              </div>
              <template v-if="panel === 'library'">
                <p v-if="!scripts.length">{{ $t('此主机暂无已保存版本') }}</p>
                <button v-for="s in scripts" :key="s.version" class="record" :disabled="busy" @click="loadScript(s.version)">{{ s.name }} <small>{{ s.version.slice(0,8) }}</small></button>
              </template>
              <template v-else>
                <p v-if="!history.length">{{ $t('此主机暂无运行记录') }}</p>
                <button v-for="s in history" :key="s.id" class="record" :disabled="busy" @click="loadBatch(s.id)">
                  {{ s.active ? $t('运行中') + ' · ' : '' }}{{ s.name }} <small>{{ new Date(s.submitted * 1000).toLocaleString(locale) }}</small>
                </button>
              </template>
            </template>
            <p v-if="appError && !panel" role="alert">{{ appError }}</p>
    <p v-if="notice" role="status">{{ $t(notice) }}</p>
          </div>
          <div class="modal-foot" v-if="panel === 'batch'">
            <button @click="close">{{ $t('取消') }}</button>
            <button class="primary" :disabled="busy || !!uncertain.length || !targets.length || !source.trim()" @click="run(false)">{{ $t('运行所选 · {count}', {count:targets.length}) }}</button>
          </div>
        </div>
      </div>
    </Teleport>
    <section class="panel-card pad results" v-for="b in batches" :key="b.id">
      <div class="row">
        <strong class="grow">{{ b.host.name }} · {{ b.name }} · {{ b.version.slice(0, 8) }}</strong>
        <small
          >{{ b.jobs.filter((j: Job) => j.status === 'done').length }} / {{ b.jobs.length }} {{ $t('已完成') }}</small
        >
        <button class="sm" v-for="a in commands(b.jobs)" :key="a" @click="action(b, a)">
          {{ $t(actions[a]) }}
        </button>
      </div>
      <p v-if="b.error" role="alert">{{ $t(b.error) }}</p>
      <details v-for="j in b.jobs" :key="j.device">
        <summary>
          {{ j.name }}　{{ $t(status[j.status] || j.status) }}　{{ j.step }}　{{
            j.duration_ms != null ? j.duration_ms + ' ms' : ''
          }}
          · {{ $t('读取次数 {count}', {count:j.reads}) }} {{ j.fallback ? '· ' + $t('兼容模式') : '' }}
        </summary>
        <pre>{{ j.message }}</pre>
        <p v-for="(entry, i) in j.logs" :key="i">{{ entry }}</p>
        <div class="row">
          <button class="sm" v-for="a in commands([j])" :key="a" @click="action(b, a, j.device)">
            {{ $t(actions[a]) }}
          </button>
          <button v-if="j.status === 'review'" @click="action(b, 'ack', j.device)">
            {{ $t('已人工核对，终止此任务') }}
          </button>
        </div>
      </details>
    </section>
  </div>
</template>
<script setup lang="ts">
import { locale,t } from '@/i18n'
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { History, Library, Maximize2, MonitorPlay, Play, SlidersHorizontal, Smartphone, X } from 'lucide-vue-next'
import { matchingApps, iconURL, displayName, launchCode, type Launcher } from '@/automationApps'
import ScriptEditor from './ScriptEditor.vue'
import AutomationScreen from './AutomationScreen.vue'
import FlowBuilder from './FlowBuilder.vue'
import { apiRequest, isRemoteHost } from '@/api/client'
import { useAppStore } from '@/stores/appStore'
import { devKey } from '@/deviceKey'
import type { HostRecord, DeviceItem } from '@/types'
type Job = {
  device: string
  name: string
  step: string
  status: string
  message: unknown
  duration_ms?: number
  reads: number
  fallback: boolean
  logs: string[]
}
type Batch = { id: string; name: string; version: string; jobs: Job[]; host: HostRecord; error?: string }
type Attempt = { host: HostRecord; body: Record<string, any> }
const examples: Record<string, string> = {
  空白脚本: 'return true',
  电池巡检: `const info = await step("读取电池", async () => {
  const b = await battery()
  check(b.present && b.level >= 0, "电池不可用")
  return b.level
})
if (info < params.min) return "电量偏低 · " + info + "%"
return "正常 · " + info + "%"`,
  设置页检查: `await step("进入设置", async () => {
  await openApp("设置")
  check(await waitFor("应用", 8000), "设置页未就绪")
  return true
})
const page = await readPage()
const entry = page.first("应用", "应用和通知")
check(entry, "未找到应用入口")
return entry`,
  条件与重试: `for (let i = 1; i <= 3; i++) {
  const page = await readPage()
  if (page.has("应用")) return "找到入口"
  log("第 " + i + " 次未找到")
  await sleep(500)
}
throw Error("检查当前页面")`,
}
const snippets = {
  步骤: 'await step("新步骤", async () => {\n  return true\n})',
  判断: 'if ((await readPage()).has("应用")) {\n  log("已找到")\n}',
  等待: 'check(await waitFor("应用", 5000), "等待超时")',
  日志: 'log(device.name)',
  返回: 'return true',
}
const props = defineProps<{ active: boolean; guided: boolean }>()
const builder = ref<InstanceType<typeof FlowBuilder>>()
const preview = ref(false)
const expanded = ref(false)
const showPreview = computed(() => props.active && (!props.guided || preview.value))
watch(() => props.guided, () => { expanded.value = false })
function insertNode(kind: string, selector: Record<string,string>, label: string) {
  builder.value?.fromScreen(kind, selector, label)
}
const store = useAppStore()
const route = useRoute()
const hasSelection = ref(false)
const shortcuts = { '等 1 秒':'await sleep(1000)', 上滑:'await swipeUp()', 返回:'await back()', 主页:'await home()' }
const panels = { apps:'打开应用', batch:'批量运行', library:'脚本库', history:'运行记录', options:'运行参数' }
const panel = ref<keyof typeof panels>()
function close() { panel.value = undefined }
function insertSnippet(e:Event) { insert(snippets[choice(e) as keyof typeof snippets]) }
async function openPhone() {
  const d = sample.value
  if (!d) return
  try {
    await window.kilorayDesktop?.openPhoneWindow({ hostIp:d.host_ip, port:d.host_port, dbId:d.db_id, name:d.name, width:Number(d.width), height:Number(d.height) })
  } catch { notice.value = '独立窗口打开失败，请重试' }
}
const title = ref('电池巡检'),
  source = ref(examples[title.value]),
  params = ref('{"min":30}'),
  editor = ref<InstanceType<typeof ScriptEditor>>()
const previous = ref<{ name: string; source: string }>(),
  selected = ref<string[]>([]),
  group = ref(''),
  overrides = ref<Record<string, string>>({})
const notice = ref(''),
  busy = ref(false),
  limit = ref(2),
  hostId = ref(''),
  sampleKey = ref(String(route.query.device || ''))
const hosts = computed(() =>
  store.hosts.filter((h) => isRemoteHost(h.ip) && store.health[h.id]?.automation_version === 1),
)
const host = computed(() => hosts.value.find((h) => h.id === hostId.value))
const owner = (d: DeviceItem) =>
  hosts.value.find((h) => h.ip === d.host_ip && h.port === (d.host_port || 18182))
const available = computed(() => store.devices.filter(d => owner(d) && d.state === 'running'))
const androidDevices = computed(() => available.value.filter(d => d.os_type !== 'ios' && !d.db_id.startsWith('IOS')))
const previewDevices = computed(() => props.guided ? androidDevices.value : available.value)
const filtered = computed(() => available.value.filter(d => !group.value || (store.deviceGroups[devKey(d)] || 'default') === group.value))
const targets = computed(() => filtered.value.filter(d => selected.value.includes(devKey(d))))
const sample = computed(() => previewDevices.value.find(d => devKey(d) === sampleKey.value))
const appDevice = computed(()=>sample.value ? devKey(sample.value)+'/'+sample.value.created : '')
const catalog = ref<Launcher[]>([]), search=ref(''), loadingApps=ref(false), appError=ref('')
const matches = computed(()=>matchingApps(catalog.value,search.value))
let pending:Promise<Launcher[]>|undefined
let generation=0, expires=0
watch(appDevice,()=>{
  generation++
  catalog.value=[]
  pending=undefined
  expires=0
  loadingApps.value=false
  appError.value=''
  if(panel.value==='apps') close()
},{flush:'sync'})
async function loadApps(force=false):Promise<Launcher[]> {
  const d=sample.value, h=d && owner(d)
  if(!d || !h) return []
  if(pending) return pending
  if(!force && Date.now()<expires) return catalog.value
  const request=generation
  loadingApps.value=true
  appError.value=''
  pending=call(h,'apps',{device:d.db_id}).then(data=>{
    if(request!==generation) return []
    if(!Array.isArray(data.apps)) throw Error('主机未提供应用列表，请更新服务端')
    catalog.value=(data.apps as Launcher[]).sort((a,b)=>displayName(a).localeCompare(displayName(b),locale.value))
    expires=Date.now()+30000
    return catalog.value
  }).catch(e=>{
    if(request===generation) {
      appError.value=t('应用读取失败，请在「打开应用」中刷新')+' · '+t(e.message)
      expires=0
      catalog.value=[]
    }
    return []
  }).finally(()=>{
    if(request===generation) { pending=undefined; loadingApps.value=false }
  })
  return pending
}
const appSearch = ref<HTMLInputElement>()
function openPicker() {
  search.value=''
  panel.value='apps'
  void loadApps()
  nextTick(()=>appSearch.value?.focus())
}
function pick(app:Launcher) {
  close()
  if (props.guided) builder.value?.picked(app)
  else nextTick(()=>insert('await '+launchCode(app)))
}
const batches = ref<Batch[]>([]),
  uncertain = ref<Attempt[]>([]),
  scripts = ref<any[]>([]),
  history = ref<any[]>([])
const actions: Record<string, string> = { pause: '暂停', resume: '继续', retry: '重试失败项', stop: '停止' }
const status: Record<string, string> = {
  queued: '排队中',
  running: '执行中',
  done: '完成',
  paused: '已暂停',
  waiting: '等待设备',
  stopped: '已停止',
  failed: '失败',
  closed: '已核对终止',
  review: '需核对',
  stopping: '正在停止',
  pausing: '正在暂停',
}
function commands(jobs: Job[]) {
  const states = jobs.map((j) => j.status)
  return Object.keys(actions).filter((a) =>
    states.some((s) =>
      (
        ({
          pause: ['queued', 'running', 'waiting'],
          resume: ['paused', 'waiting'],
          retry: ['failed', 'stopped'],
          stop: ['queued', 'running', 'paused', 'waiting', 'pausing'],
        }) as Record<string, string[]>
      )[a].includes(s),
    ),
  )
}
function replace(name: string, text: string) {
  previous.value = { name: title.value, source: source.value }
  title.value = name
  source.value = text
}
function undo() {
  if (previous.value) {
    title.value = previous.value.name
    source.value = previous.value.source
    previous.value = undefined
  }
}
function choice(e: Event) {
  const s = e.target as HTMLSelectElement
  const v = s.value
  s.value = ''
  return v
}
function useExample(e: Event) {
  const id = choice(e)
  replace(id, examples[id])
}
function insert(text: string) {
  editor.value?.insert(text)
}
async function call(h: HostRecord, op: string, data: object = {}) {
  const r = await apiRequest(h.ip, '/v1/automation', { op, ...data }, { port: h.port, timeoutMs: 20000 })
  if (r.code !== 200)
    throw Object.assign(Error(r.msg || '主机请求失败'), { rejected: r.code >= 400 && r.code < 500 })
  return r.data
}
async function guarded(fn: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  notice.value = ''
  try {
    await fn()
  } catch (e) {
    notice.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
async function refresh() {
  const h = host.value
  if (!h) return
  try {
    const r = await call(h, 'list')
    if (h.id === hostId.value) {
      scripts.value = r.scripts
      history.value = r.batches
    }
  } catch {
    notice.value = '无法刷新脚本库，请检查主机连接'
  }
}
watch(
  hosts,
  (list) => {
    if (!list.some((h) => h.id === hostId.value)) hostId.value = list[0]?.id || ''
  },
  { immediate: true },
)
watch(
  hostId,
  () => {
    scripts.value = []
    history.value = []
    refresh()
  },
  { immediate: true },
)
watch(available, list => {
  if (!sampleKey.value && list.length) sampleKey.value = devKey(list[0])
}, { immediate:true })
watch(() => sample.value && owner(sample.value)?.id, id => {
  if (id) hostId.value = id
}, { immediate:true })
watch(panel, p => { if (p === 'library' || p === 'history') refresh() })
watch(group, () => { selected.value = [] })
function save() {
  guarded(async () => {
    const s = await call(host.value!, 'save', { name: title.value, source: source.value })
    notice.value = t('已保存版本 {version}', {version:s.version.slice(0, 8)})
    await refresh()
  })
}
function loadScript(id:string) {
  guarded(async () => {
    const s = await call(host.value!, 'script', { id })
    replace(s.name, s.source)
    close()
  })
}
function loadBatch(id:string) {
  guarded(async () => {
    const h = host.value!
    batches.value = [{ ...(await call(h, 'status', { id })), host: h }]
    close()
    showResults()
  })
}
function parse(s: string) {
  const obj = JSON.parse(s || '{}')
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) throw Error('运行参数需要 JSON 对象')
  return obj
}
async function submit(x: Attempt) {
  try {
    const b = await call(x.host, 'run', x.body)
    if (!batches.value.some((old) => old.id === b.id)) batches.value.push({ ...b, host: x.host })
    uncertain.value = uncertain.value.filter((y) => y.body.id !== x.body.id)
  } catch (e) {
    notice.value = (e as Error).message
    if ((e as any).rejected) uncertain.value = uncertain.value.filter((y) => y.body.id !== x.body.id)
    else if (!uncertain.value.some((y) => y.body.id === x.body.id)) uncertain.value.push(x)
  }
}
function reconcile(x: Attempt) {
  guarded(async () => {
    await submit(x)
    await refresh()
  })
}
function showResults() {
  nextTick(() => document.querySelector('.studio .results')?.scrollIntoView({ block: 'nearest' }))
}
function run(one: boolean, flow?: {name:string; source:string; devices:DeviceItem[]; params?:Record<string,unknown>}) {
  guarded(async () => {
    const list = flow?.devices ?? (one && sample.value ? [sample.value] : targets.value)
    if (flow) expanded.value = false
    if (!list.length || (one && !sample.value)) throw Error('请先选择设备')
    const text = flow?.source ?? (one ? editor.value?.selectedText() || source.value : source.value)
    const requests = hosts.value.flatMap((h) => {
      const devices = list.filter((d) => owner(d)?.id === h.id)
      if (!devices.length) return []
      const custom = flow ? {} : Object.fromEntries(devices.map((d) => [d.db_id, parse(overrides.value[devKey(d)])]))
      return [
        {
          host: h,
          body: {
            id: crypto.randomUUID(),
            devices: devices.map((d) => d.db_id),
            limit: limit.value,
            name: flow ? flow.name.trim() || '未命名流程' : title.value,
            source: text,
            params: flow ? flow.params ?? {} : parse(params.value),
            overrides: custom,
          },
        },
      ]
    })
    batches.value = []
    close()
    await Promise.all(requests.map(submit))
    showResults()
    await refresh()
  })
}
function action(b: Batch, op: string, device?: string) {
  guarded(async () => {
    Object.assign(b, await call(b.host, op, { id: b.id, device }), { error: '' })
  })
}
let polling = false
const timer = window.setInterval(async () => {
  if (polling || busy.value) return
  polling = true
  try {
    await Promise.all(
      batches.value
        .filter(
          (b) =>
            b.error ||
            b.jobs.some((j) => ['running', 'queued', 'waiting', 'pausing', 'stopping'].includes(j.status)),
        )
        .map(async (b) => {
          try {
            const r = await call(b.host, 'status', { id: b.id })
            if (!busy.value) Object.assign(b, r, { error: '' })
          } catch {
            b.error = '连接中断，保留批次并自动重连'
          }
        }),
    )
  } finally {
    polling = false
  }
}, 1200)
onUnmounted(() => clearInterval(timer))
</script>
<style scoped>
.studio { display:grid; gap:12px; }
.desk { display:grid; grid-template-columns:minmax(0,1fr) clamp(296px,32%,430px); gap:16px; height:clamp(410px,calc(100dvh - 178px),1140px); }
.writer,.monitor { display:grid; padding:0; min-height:0; overflow:hidden; }
.writer { grid-template-rows:auto auto minmax(0,1fr) auto; grid-template-columns:minmax(0,1fr); }
.monitor { grid-template-rows:auto minmax(0,1fr); grid-template-columns:minmax(0,1fr); }
.row,.device,label,.offline { display:flex; align-items:center; flex-wrap:wrap; gap:8px; min-width:0; }
header,.helpers,.runbar { padding:12px 14px; }
.name { font-size:16px; font-weight:600; background:transparent; border-color:transparent; padding:5px; }
.name:hover { border-color:var(--border); }
.row > :not(.grow) { flex:none; }
.grow { flex:1; min-width:0; }
.monitor select { text-overflow:ellipsis; }
.helpers { padding-top:0; }
.helpers select { width:auto; font-size:12px; min-height:28px;padding:4px 7px; }
.settings { margin-left:auto; }
.app-list { overflow:auto; max-height:48vh; }
.app-list button { display:flex; width:100%; gap:12px; justify-content:flex-start; text-align:left; }
.app-list span { overflow-wrap:anywhere; white-space:normal; }
.app-list small { display:block; margin:2px 0; }
.offline { color:var(--muted); flex-direction:column; text-align:center; justify-content:center; padding:20px; }
.device { padding:8px 0; border-bottom:1px solid var(--border); }
.device input.mono { flex:1; width:8rem; min-width:105px; }
select,input { max-width:100%; }
label,summary { cursor:pointer; }
small,p { color:var(--muted); overflow-wrap:anywhere; margin:5px 0; }
.record { justify-content:space-between; overflow-wrap:anywhere; }
.sheet .modal-body > * { flex-shrink:0; }
.results { padding:14px 18px; }
.results details { padding:10px 0; border-top:1px solid var(--border); }
.results pre { white-space:pre-wrap; overflow-wrap:anywhere; }
@container (max-width:760px) {
  .desk { grid-template-columns:minmax(0,1fr) 273px; gap:8px; }
  .row { gap:4px; }
  header,.runbar { padding:9px; }
  .helpers { padding:0 9px 9px; }
  button { padding-inline:7px; }
  .runbar .grow { display:none; }
  .row > button {font-size:12px;}
  .runbar { justify-content:space-between; }
}
@container (max-width:570px) {
  .desk { grid-template-columns:minmax(0,1fr); height:auto; grid-template-rows:400px 590px; }
}
.desk.wide { grid-template-columns:minmax(0,1fr); grid-template-rows:minmax(0,1fr); height:calc(100dvh - 178px); min-height:410px; }
.desk.expanded { position:fixed; inset:0; z-index:90; height:100dvh; padding:12px; background:var(--bg); overflow:auto; }
</style>
