<template>
  <div class="plugin-hub">
    <div class="page-head">
      <div class="resource-tools">
        <Server :size="16" />
        <select v-model="hostId" :aria-label="$t('插件主机')" :disabled="!!pending || busy || !hosts.length">
          <option v-if="!hosts.length" value="">{{ $t('暂无支持插件的在线主机') }}</option>
          <option v-for="h in hosts" :value="h.id" :key="h.id">{{ hostLabel(h) }}</option>
        </select>
        <button class="ghost sm" :aria-label="$t('刷新插件')" :disabled="!!pending || busy || loading || !host" @click="refresh()">
          <RefreshCw :class="{ spin: loading }" :size="15" />
        </button>
      </div>
      <div class="resource-tools">
        <PluginMarketLink/>
        <button class="primary" :disabled="!host || !!pending || busy" @click="dialog = 'install'"><PackagePlus :size="16" />{{ $t('安装插件') }}</button>
      </div>
    </div>
    <p v-if="error && !dialog" role="alert">{{ errorMessage }}</p>
    <section v-if="!plugins.length" class="panel-card empty-state">
      <LoaderCircle v-if="loading" class="spin" :size="28" />
      <Blocks v-else :size="30" />
      <strong>{{ $t(loading ? '正在读取插件' : host ? error ? '暂时无法读取插件' : '这台主机还没有插件' : missingHost) }}</strong>
      <button v-if="!host && !loading" class="sm" @click="$router.push('/host')">{{ $t('前往主机管理') }}</button>
      <small v-if="host && !loading">{{ $t('选择签名的 .kplug 文件，安装后即可在这台主机的云机上运行。') }}</small>
    </section>
    <div v-else class="columns">
      <aside class="panel-card versions" :aria-label="$t('已安装版本')" :inert="busy || !!pending">
        <button v-for="item in plugins" :key="item.digest" class="ghost entry" :data-digest="item.digest" :aria-pressed="digest === item.digest"
          :title="item.manifest.id + ' · ' + item.digest" @click="digest = item.digest">
          <component :is="item.manifest.kind === 'workflow' ? Workflow : Box" :size="17" />
          <span>{{ item.manifest.name }}<small>v{{ item.manifest.version }} · {{ item.digest.slice(0, 8) }}</small></span>
          <ShieldAlert v-if="!item.trusted" :aria-label="$t('信任已撤销')" :size="15" />
          <Check v-else-if="digest === item.digest" :size="15" />
        </button>
      </aside>
      <section v-if="plugin" class="panel-card configuration">
        <div class="bar">
          <div class="resource-title">
            <span class="metal-icon"><Blocks :size="19" /></span>
            <div><strong>{{ plugin.manifest.name }}</strong><small>{{ plugin.manifest.kind === 'workflow' ? $t('工作流') : $t('节点') }} · v{{ plugin.manifest.version }} · {{ plugin.manifest.platforms.join(' / ') }}</small></div>
          </div>
          <button class="sm ghost danger" :aria-label="$t('移除此版本')" :title="$t('移除此版本')" :disabled="busy || !!pending || running" @click="dialog = 'remove'"><Trash2 :size="15" /></button>
        </div>
        <details class="identity">
          <summary><ShieldCheck v-if="plugin.trusted" :size="14" /><ShieldAlert v-else :size="14" />
            {{ plugin.trusted ? $t('已信任发布者') : $t('发布者信任已撤销') }} · {{ plugin.publisher.slice(0, 12) }}</summary>
          <p>{{ plugin.manifest.id }}</p><small>{{ $t('公钥指纹') }}</small><code>{{ plugin.publisher }}</code>
          <small>{{ $t('插件摘要') }}</small><code>{{ plugin.digest }}</code>
        </details>
        <fieldset :disabled="busy || !!pending || !plugin.trusted || loading">
          <template v-if="Object.keys(plugin.manifest.inputs).length">
            <div class="bar"><strong>{{ $t('运行参数') }}</strong><small id="plugin-storage">{{ $t('运行参数会保存在所选主机，请勿填写密码或验证码。') }}</small></div>
            <div class="inputs" role="group" :aria-label="$t('运行参数')" aria-describedby="plugin-storage">
              <label v-for="(spec, key) in plugin.manifest.inputs" :key="key">
                {{ spec.label }}
                <input v-if="spec.type === 'boolean'" v-model="values[key]" type="checkbox" role="switch" :aria-label="spec.label" />
                <input v-else-if="spec.type === 'integer'" v-model="values[key]" type="number" :min="spec.min" :max="spec.max" :aria-label="spec.label" />
                <textarea v-else v-model="values[key] as string" :aria-label="spec.label" rows="2" maxlength="2048" />
              </label>
            </div>
          </template>
          <div class="bar">
            <strong>{{ $t('运行云机') }} · {{ chosen.length }} / {{ online.length }}</strong>
            <button class="sm ghost" :disabled="!online.length" @click="selectOnline">
              {{ allSelected ? $t('清空') : online.length > 32 ? $t('选择前 32 台') : $t('全选在线') }}
            </button>
          </div>
          <div class="devices">
            <label v-for="d in online" :key="keyOf(d)" :title="d.db_id">
              <input v-model="selected" type="checkbox" :value="keyOf(d)" :disabled="chosen.length >= 32 && !selected.includes(keyOf(d))" />
              <span>{{ d.name || d.db_id }}</span>
            </label>
            <small v-if="!online.length">{{ $t('当前主机没有兼容的在线云机') }}</small>
          </div>
          <div v-if="plugin.manifest.permissions.length" class="permissions">
            <strong>{{ $t('本次授权') }}</strong>
            <label v-for="permission in plugin.manifest.permissions" :key="permission" :title="permission">
              <input v-model="grants" type="checkbox" :data-permission="permission" :value="permission" />
              {{ $t(permissionLabels[permission]) }}
            </label>
          </div>
          <div class="bar">
            <label>{{ $t('并发') }} <select v-model.number="limit" :aria-label="$t('插件并发')"><option v-for="n in 3" :key="n" :value="n">{{ n }}</option></select></label>
            <button class="primary" data-plugin-run :disabled="!canRun" @click="submit">
              <LoaderCircle v-if="busy || running" class="spin" :size="15" /><Play v-else :size="14" />
              {{ running ? $t('运行中') : $t('运行') }} · {{ chosen.length }}
            </button>
          </div>
        </fieldset>
      </section>
    </div>
    <div v-if="pending && !busy" class="bar">
      <small>{{ $t('未收到回执，使用原批次号重试。') }}</small><button @click="sendPending">{{ $t('核对原批次') }}</button>
    </div>
    <section v-if="batch" data-plugin-results class="panel-card results" aria-live="polite">
      <div class="bar"><strong>{{ batch.host.name }} · {{ batch.name }} · {{ batch.version.slice(0,8) }}</strong>
        <span>{{ $t('已完成') }} {{ completed }} / {{ batch.jobs.length }}</span>
        <button v-if="pollError" class="sm" @click="poll">{{ $t('重新查询') }}</button>
      </div>
      <progress :value="completed" :max="batch.jobs.length" :aria-label="$t('已完成任务')" />
      <div v-for="j in jobs" :key="j.device" class="job">
        <div class="job-meta">
          <strong>{{ j.name }}</strong>
          <small>{{ $t(states[j.status] || j.status) }}<template v-if="j.duration_ms != null"> · {{ j.duration_ms }} ms</template></small>
        </div>
        <span v-if="j.battery">{{ j.battery }}</span>
        <div v-else-if="j.card" class="report" :data-plugin-result="j.card.kind">
          <div class="bar">
            <strong>{{ j.card.title }}</strong>
            <button v-if="j.card.kind === 'draft'" type="button" class="sm" data-copy-draft
              :aria-label="$t('复制草稿') + ' · ' + j.name" :disabled="j.copy === 'pending' || !j.card.draft"
              @click="copyDraft(j.device, j.card.draft)">
              <LoaderCircle v-if="j.copy === 'pending'" class="spin" :size="14" />
              <Check v-else-if="j.copy === 'copied'" :size="14" /><Copy v-else :size="14" />
              {{ j.copy === 'copied' ? $t('已复制') : $t('复制草稿') }}
            </button>
            <span v-else class="badge">{{ j.card.kind === 'review' ? j.card.status : $t('未提交') }}</span>
          </div>
          <p v-if="j.card.kind === 'draft'" class="draft" dir="auto">{{ j.card.draft }}</p>
          <p v-if="j.copy === 'failed'" role="alert">{{ $t('复制失败，请选中草稿手动复制。') }}</p>
          <dl v-if="j.card.kind === 'review'">
            <div><dt>{{ $t('页面') }}</dt><dd>{{ j.card.page }}</dd></div>
            <div><dt>{{ $t('文案') }}</dt><dd>{{ j.card.caption }}</dd></div>
            <div><dt>{{ $t('可见范围') }}</dt><dd>{{ j.card.audience }}</dd></div>
          </dl>
          <ul v-if="j.card.notes.length">
            <li v-for="(note, i) in j.card.notes" :key="i" dir="auto">{{ note }}</li>
          </ul>
        </div>
        <code v-else>{{ typeof j.message === 'string' ? j.message : JSON.stringify(j.message) }}</code>
      </div>
    </section>
    <Teleport to="body">
      <div v-if="dialog" v-dialog="close" class="modal-backdrop" @click.self="close">
        <div class="modal" :aria-label="dialog === 'install' ? $t('安装插件') : $t('移除插件')">
          <div class="modal-head">{{ dialog === 'install' ? $t('安装插件') : $t('移除此版本') }}
            <button class="ghost sm" :disabled="busy" :aria-label="$t('关闭')" @click="close"><X :size="16" /></button>
          </div>
          <div class="modal-body" :inert="busy">
            <strong>{{ host ? hostLabel(host) : '' }}</strong>
            <template v-if="dialog === 'install'">
              <div class="field"><label for="plugin-file">{{ $t('签名插件') }}</label>
                <input id="plugin-file" type="file" accept=".kplug" @change="pickFile" /></div>
              <div class="field"><label for="plugin-key">{{ $t('发布者公钥指纹') }}</label>
                <input id="plugin-key" v-model.trim="publisher" maxlength="64" spellcheck="false" :placeholder="$t('从可信渠道核对 64 位 SHA-256')" /></div>
              <small>{{ $t('首次安装前，请主机管理员在目标主机上信任该发布者。只需公钥。') }}</small>
            </template>
            <p v-else>{{ $t('移除 {name} v{version} 后，该版本的任务将无法继续。其他版本保留。',{name:plugin?.manifest.name,version:plugin?.manifest.version}) }}</p>
            <p v-if="error" role="alert">{{ errorMessage }}</p>
          </div>
          <div class="modal-foot">
            <button :disabled="busy" @click="close">{{ $t('取消') }}</button>
            <button :class="dialog === 'install' ? 'primary' : 'danger'" @click="changePackage"
              :disabled="busy || !host || (dialog === 'install' ? !file || !/^[a-f0-9]{64}$/.test(publisher) : !plugin)">
              {{ dialog === 'install' ? $t('验签并安装') : $t('确认移除') }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onUnmounted, ref, shallowRef, watch } from 'vue'
import { Blocks, Box, Check, Copy, LoaderCircle, PackagePlus, Play, RefreshCw, Server, ShieldAlert, ShieldCheck, Trash2, Workflow, X } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { hostLabel } from '@/hostIdentity'
import { pairedId } from '@/api/client'
import PluginMarketLink from './PluginMarketLink.vue'
import type { DeviceItem, HostRecord } from '@/types'
import {
  installPlugin, listPlugins, removePlugin, runPlugin, selectPlugin, pluginStatus, permissionLabels,
  pluginDefaults, parsePluginParams, type PluginBatch, type InstalledPlugin, type PluginParams,
  type PluginPermission, type PluginRunOptions,
} from '@/api/plugins'

const props = defineProps<{ active: boolean }>()
const store = useAppStore()
const hostId = ref(''), digest = ref(''), grants = ref<PluginPermission[]>([]), selected = ref<string[]>([])
const hosts = computed(() => store.hosts.filter(h => pairedId(h.ip) && store.health[h.id]?.online && store.health[h.id]?.plugin_sdk_version === 1))
const host = computed(() => hosts.value.find(h => h.id === hostId.value))
const missingHost = computed(() => {
  const paired = store.hosts.filter(h => pairedId(h.ip))
  if (!paired.length) return '请先配对运行插件的主机'
  if (!paired.some(h => store.health[h.id]?.online)) return '已配对的主机当前离线'
  return '在线主机尚未提供插件服务，请检查服务端版本'
})
const plugins = shallowRef<InstalledPlugin[]>([])
const plugin = computed(() => selectPlugin(plugins.value, digest.value))
const busy = ref(false), loading = ref(false), error = ref(''), publisher = ref('')
// The signed manifest owns the parameter labels. Only translate the validation text.
const errorMessage = computed(() => {
  const match = /^请检查参数「(.+)」(?:，请输入 (-?\d+) 至 (-?\d+) 的整数|，最多 2048 字符)?$/.exec(error.value)
  if (!match) return t(error.value)
  const [, name, min, max] = match
  if (min != null) return t('请检查参数「{name}」，请输入 {min} 至 {max} 的整数', { name, min, max })
  return error.value.endsWith('，最多 2048 字符')
    ? t('请检查参数「{name}」，最多 2048 字符', { name })
    : t('请检查参数「{name}」', { name })
})
const values = ref<PluginParams>({}), limit = ref(2)
const file = shallowRef<File>()
const dialog = ref<'install' | 'remove'>()
const batch = shallowRef<PluginBatch>()
const pending = shallowRef<{ host: HostRecord, plugin: InstalledPlugin, options: PluginRunOptions }>()
const pollError = ref(false)
const states: Record<string, string> = {
  done: '已完成', failed: '失败', running: '运行中', queued: '排队中', waiting: '等待设备',
  paused: '已暂停', review: '需核对', stopped: '已停止', closed: '已终止', stopping: '正在停止', pausing: '正在暂停',
}
const running = computed(() => !!batch.value?.jobs.some(j => ['running','queued','waiting','stopping','pausing'].includes(j.status)))
const completed = computed(() => batch.value?.jobs.filter(j => j.status === 'done').length ?? 0)
function batteryResult(message: unknown) {
  if (batch.value?.plugin.id !== 'app.kiloray.battery-check' || !message || typeof message !== 'object') return ''
  const { level, ok } = message as Record<string, unknown>
  if (typeof level !== 'number' || typeof ok !== 'boolean' || Object.keys(message).length !== 2) return ''
  return level + '% · ' + t(ok ? '电量充足' : '低于设定值')
}
// Only recognize complete result shapes. Preserve unrecognized data in the plain-text fallback.
function resultCard(message: unknown) {
  if (!message || typeof message !== 'object' || Array.isArray(message)) return
  const { title, draft, status, page, caption, audience, notes, submitted } = message as Record<string, unknown>
  if (typeof title !== 'string' || !title.trim()) return
  const count = Object.keys(message).length
  if (count === 3 && typeof status === 'string' && submitted === false)
    return { kind: 'manual' as const, title, notes: [] }
  const lines = typeof notes === 'string' ? [notes] : notes
  if (!Array.isArray(lines) || !lines.every(line => typeof line === 'string')) return
  if (count === 3 && typeof draft === 'string') return { kind: 'draft' as const, title, draft, notes: lines }
  if (count === 6 && typeof status === 'string' && typeof page === 'string' &&
      typeof caption === 'string' && typeof audience === 'string')
    return { kind: 'review' as const, title, status, page, caption, audience, notes: lines }
}
const copy = shallowRef<{ batch: string; device: string; state: 'pending' | 'copied' | 'failed' }>()
const jobs = computed(() => batch.value?.jobs.map(job => ({
  ...job,
  battery: batteryResult(job.message),
  card: job.status === 'done' ? resultCard(job.message) : undefined,
  copy: copy.value && copy.value.batch === batch.value?.id && copy.value.device === job.device ? copy.value.state : undefined,
})))
let copyTimer: number | undefined
async function copyDraft(device: string, draft: string) {
  if (!batch.value || !draft) return
  window.clearTimeout(copyTimer)
  const request = { batch: batch.value.id, device, state: 'pending' as const }
  copy.value = request
  try {
    await navigator.clipboard.writeText(draft)
    if (copy.value !== request) return
    copy.value = { ...request, state: 'copied' }
    copyTimer = window.setTimeout(() => { copy.value = undefined }, 2000)
  } catch {
    if (copy.value === request) copy.value = { ...request, state: 'failed' }
  }
}
const keyOf = (d: DeviceItem) => d.db_id + '/' + d.created
const online = computed(() => store.devices.filter(d => host.value && d.host_ip === host.value.ip &&
  (d.host_port || 18182) === host.value.port && d.state === 'running' &&
  plugin.value?.manifest.platforms.includes(d.db_id.startsWith('IOS') ? 'ios' : 'android')))
const chosen = computed(() => online.value.filter(d => selected.value.includes(keyOf(d))))
const allSelected = computed(() => chosen.value.length > 0 && chosen.value.length === Math.min(32, online.value.length))
const canRun = computed(() => plugin.value?.trusted && host.value && !loading.value && !pending.value && !running.value &&
  chosen.value.length && grants.value.length === plugin.value.manifest.permissions.length)
function selectOnline() { selected.value = allSelected.value ? [] : online.value.slice(0, 32).map(keyOf) }
watch(online, ds => { selected.value = selected.value.filter(k => ds.some(d => keyOf(d) === k)) })
watch(() => plugin.value?.digest, () => {
  grants.value = []
  selected.value = []
  values.value = plugin.value ? pluginDefaults(plugin.value.manifest) : {}
})
watch(chosen, (a, b) => {
  if (a.map(keyOf).join() !== b.map(keyOf).join()) grants.value = []
})

let generation = 0
async function refresh(preferred = digest.value) {
  const h = host.value
  const request = ++generation
  if (!h) { loading.value = false; return }
  loading.value = true
  error.value = ''
  grants.value = []
  try {
    const items = await listPlugins(h)
    if (generation !== request) return
    plugins.value = items
    digest.value = selectPlugin(items, preferred)?.digest ?? items[0]?.digest ?? ''
  } catch (e) {
    if (generation === request) { plugins.value = []; error.value = (e as Error).message }
  } finally {
    if (generation === request) loading.value = false
  }
}
watch(hosts, items => {
  if (!host.value && !busy.value && !pending.value) hostId.value = items[0]?.id ?? ''
}, { immediate: true })
watch([() => host.value?.id, () => props.active], ([id, active], previous) => {
  if (id !== previous?.[0]) {
    generation++
    loading.value = false
    plugins.value = []
    digest.value = ''
    if (!busy.value && !pending.value) { close(); batch.value = undefined }
  }
  if (active && !busy.value && !pending.value) void refresh()
}, { immediate: true })
function close() {
  if (busy.value) return
  file.value = undefined
  publisher.value = error.value = ''
  dialog.value = undefined
}
function pickFile(event: Event) { file.value = (event.target as HTMLInputElement).files?.[0] }
async function changePackage() {
  const h = host.value
  if (!h || busy.value) return
  busy.value = true
  error.value = ''
  try {
    let next = ''
    if (dialog.value === 'install' && file.value) next = (await installPlugin(h, publisher.value, file.value)).digest
    else if (dialog.value === 'remove' && plugin.value) await removePlugin(h, plugin.value.digest)
    busy.value = false
    close()
    await refresh(next)
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
function submit() {
  if (!host.value || !plugin.value || !canRun.value || busy.value) return
  try {
    pending.value = { host: host.value, plugin: plugin.value, options: {
      id: crypto.randomUUID(), devices: chosen.value.map(d => d.db_id),
      params: parsePluginParams(plugin.value.manifest, values.value),
      grants: [...grants.value], limit: limit.value,
    } }
    void sendPending()
  } catch (e) { error.value = (e as Error).message }
}
async function sendPending() {
  const attempt = pending.value
  if (!attempt || busy.value) return
  error.value = ''
  busy.value = true
  try {
    batch.value = await runPlugin(attempt.host, attempt.plugin, attempt.options)
    pending.value = undefined
    pollError.value = false
    grants.value = []
  } catch (e) {
    if ((e as { rejected?: boolean }).rejected) pending.value = undefined
    error.value = (e as Error).message
  } finally { busy.value = false }
}
let timer: number | undefined
function schedule() {
  window.clearTimeout(timer)
  if (props.active && running.value && !pollError.value) timer = window.setTimeout(poll, 800)
}
async function poll() {
  const last = batch.value
  if (!last || !props.active) return
  try {
    const result = await pluginStatus(last.host, last.id)
    if (batch.value !== last) return
    pollError.value = false
    batch.value = result
  } catch {
    if (batch.value === last) pollError.value = true
  }
}
watch([batch, () => props.active], schedule)
onUnmounted(() => { generation++; window.clearTimeout(timer); window.clearTimeout(copyTimer); copy.value = undefined })
</script>
<style scoped>
.plugin-hub,.configuration,fieldset{display:flex;flex-direction:column;gap:16px;min-width:0}
.bar,.permissions,.devices label,.inputs label,label{display:flex;align-items:center;gap:9px;flex-wrap:wrap}
.bar{justify-content:space-between}
.columns{display:grid;grid-template-columns:minmax(190px,26%) minmax(0,1fr);gap:16px;align-items:start}
.versions{padding:8px;display:grid;grid-template-columns:minmax(0,1fr);gap:3px;max-height:65vh;overflow:auto}
.entry{width:100%;display:grid;grid-template-columns:18px minmax(0,1fr) 16px;gap:10px;text-align:left;padding:11px;border-radius:12px}
.entry[aria-pressed=true]{background:var(--selection);border-color:var(--border)}
.entry span,.devices span{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
small{color:var(--muted);display:block;font-weight:400}
.entry small,.resource-title small,.identity small{margin-top:4px}
.configuration{gap:12px}
fieldset{padding:16px 0 0;margin:0;border:0;border-top:1px solid var(--border)}
.identity,code{font-size:.93rem;overflow-wrap:anywhere}
summary{display:flex;align-items:center;gap:6px;cursor:pointer;color:var(--muted);width:fit-content}
summary::after{content:'⌄'}
details[open] summary::after{transform:rotate(180deg)}
.devices,.inputs{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(175px,100%),1fr));gap:8px;max-height:220px;overflow:auto;padding:4px}
.devices label{min-width:0;flex-wrap:nowrap;padding:9px;background:var(--well);border-radius:10px;cursor:pointer}
.devices label:has(:checked){background:var(--selection);box-shadow:inset 0 0 0 1px var(--border-strong)}
.inputs{grid-template-columns:repeat(auto-fit,minmax(min(245px,100%),1fr));max-height:min(42vh,360px);gap:12px;align-items:start}
.inputs label{justify-content:space-between;overflow-wrap:anywhere;min-width:0}
.inputs textarea{line-height:1.5;min-height:4.5em;max-height:13em;field-sizing:content}
.inputs input:not([type=checkbox]){width:clamp(92px,45%,260px)}
.permissions{padding:15px 0;border-block:1px solid var(--border);gap:18px}
.results progress{margin:14px 0 6px;width:100%;height:6px;accent-color:var(--accent)}
.results,.resource-title{overflow-wrap:anywhere}
.job{display:grid;grid-template-columns:minmax(120px,20%) minmax(0,1fr);gap:12px;padding:14px 0;overflow-wrap:anywhere}
.job-meta small{margin-top:4px}
.report{display:grid;grid-template-columns:minmax(0,1fr);gap:9px;line-height:1.55}
.report .badge{white-space:normal}
.report .draft,.report dl>div{margin:0;background:var(--well);border-radius:10px;padding:10px 12px;min-width:0}
.report .draft,.report li,.job code{white-space:pre-wrap;user-select:text}
.report .draft{max-height:18em;overflow:auto}
.report dl{margin:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(112px,100%),1fr));gap:6px}
.report dt,.report ul{font-size:.93rem;color:var(--muted)}
.report dd{margin:3px 0 0}
.report ul{margin:0;padding-left:1.3em}
.report li+li{margin-top:4px}
.job+.job{border-top:1px solid var(--border)}
.empty-state{display:grid;gap:12px;place-items:center;padding:56px 16px}
[role=alert]{color:var(--danger);overflow-wrap:anywhere;margin:0}
@container (max-width:640px){
  .columns{grid-template-columns:minmax(0,1fr)}
  .versions{max-height:165px}
  .job{grid-template-columns:minmax(0,1fr);gap:8px}
  .job-meta{display:flex;flex-wrap:wrap;gap:5px 12px;align-items:baseline}
  .job-meta small{margin-top:0}
}
</style>
