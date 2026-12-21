<template>
  <section class="market-progress panel-card" :aria-label="t(active ? '运行进度' : '运行结果')">
    <header>
      <strong dir="auto" :title="batch.name">{{ batch.name }}</strong>
      <span role="status" class="count">
        {{ t(active ? '运行进度' : '运行结果') }} · {{ settled }} / {{ rows.length }}
        <span v-if="attention" class="warn"> · {{ t('需留意') }} {{ attention }}</span>
      </span>
      <button v-if="!active" type="button" class="sm ghost" data-market-clear
        :aria-label="t('关闭')" :title="t('关闭')" @click="$emit('clear')">
        <X :size="16" aria-hidden="true" />
      </button>
      <button v-else-if="canStop" type="button" class="sm danger" data-market-stop @click="$emit('cancel')">
        <CircleStop :size="15" aria-hidden="true" />{{ t(rows.length > 1 ? '停止全部' : '停止运行') }}
      </button>
    </header>
    <progress :max="rows.length || 1" :value="settled" :aria-label="t('已处理')" />
    <ul>
      <li v-for="row in rows" :key="row.job.id" :data-device="row.job.device" :data-job-status="row.job.status">
        <div class="task">
          <div class="identity">
            <component :is="row.icon" :class="row.tone" :size="16" :aria-label="row.status" role="img" />
            <bdi :title="row.title">{{ row.job.name }}</bdi>
          </div>
          <div class="info" :class="row.tone">
            <span v-if="row.reading" class="reading">
              <span v-for="metric in row.reading" :key="metric.label" :title="metric.label">
                <component :is="metric.icon" :size="14" :aria-label="metric.label" role="img" />{{ metric.value }}
              </span>
            </span>
            <span v-if="row.note" class="note" :class="{ preview: row.hasResult }" dir="auto" :title="row.note">{{ row.note }}</span>
          </div>
          <span class="elapsed" :title="t('耗时')">{{ row.duration }}</span>
          <button v-if="row.hasResult" type="button" class="sm ghost toggle" :aria-expanded="expanded === row.job.id"
            :aria-label="t(expanded === row.job.id ? '隐藏结果' : '查看结果') + ' · ' + row.job.name"
            :title="t('查看原始结果')" @click="expanded = expanded === row.job.id ? '' : row.job.id">
            <ChevronDown :size="15" aria-hidden="true" />
          </button>
        </div>
        <pre v-if="row.hasResult && expanded === row.job.id" class="mono" data-market-result tabindex="0"
          :aria-label="t('查看原始结果')">{{ rawResult(row.job.result) }}</pre>
      </li>
    </ul>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { BatteryMedium, ChevronDown, CircleCheck, CircleStop, CircleX, Clock3, LoaderCircle, Thermometer, TriangleAlert, WifiOff, X, Zap } from 'lucide-vue-next'
import { marketError, type MarketBatch, type MarketJob } from '../api/market'
import { locale, t } from '../i18n'

const props = defineProps<{ batch: MarketBatch }>()
defineEmits<{ cancel: [], clear: [] }>()
const expanded = ref('')
const terminal = new Set(['success', 'failed', 'cancelled', 'unknown'])
const statuses: Record<MarketJob['status'], string> = {
  queued: '排队中', issuing: '正在申请授权', connecting: '正在连接', running: '运行中',
  reconnecting: '正在重连', stopping: '正在停止', success: '已完成',
  cancelled: '已取消', failed: '失败', unknown: '任务状态未确认',
}
const duration = computed(() => new Intl.NumberFormat(locale.value, {
  style: 'unit', unit: 'second', unitDisplay: 'short', minimumFractionDigits: 1, maximumFractionDigits: 1,
}))

function message(job: MarketJob) {
  if (job.status === 'unknown') return t('主机连接中断，执行状态待确认')
  if (job.status === 'failed') return t(marketError(job.error || 'HOST_REJECTED'))
  if (job.status !== 'running' || !job.calls) return t(statuses[job.status])
  const action = job.step === 'battery' ? '读取电池' :
    ['page', 'screenshot_hash', 'wait_change'].includes(job.step) ? '读取画面' : '设备操作'
  return t(action) + ' · ' + t('操作 {n} 次', { n: job.calls })
}

// Keep arbitrary plugin output as text. Only promote typed fields into the native UI.
function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}
function rawResult(value: unknown) {
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}
function preview(value: unknown) {
  if (value === null || value === undefined || value === '') return t('未返回结果')
  if (record(value)) {
    if (typeof value.summary === 'string' && value.summary) return value.summary
    if (typeof value.title === 'string' && value.title) return value.title
    return t('查看结果')
  }
  return Array.isArray(value) ? t('查看结果') : String(value)
}
function readings(value: unknown) {
  if (!record(value) || !record(value.first) || !record(value.last) ||
      typeof value.ok !== 'boolean' || typeof value.summary !== 'string') return
  const { percent, celsius, millivolts } = value.last
  if (![percent, celsius, millivolts].every(n => n === null || Number.isFinite(n))) return
  return [
    { icon: BatteryMedium, label: t('电量'), value: percent === null ? '—' : percent + '%' },
    { icon: Thermometer, label: t('温度'), value: celsius === null ? '—' : celsius + ' °C' },
    { icon: Zap, label: t('电压'), value: millivolts === null ? '—' : millivolts + ' mV' },
  ]
}

const rows = computed(() => {
  const now = Date.now()
  return props.batch.jobs.map(job => {
    const hasResult = job.status === 'success'
    const reading = hasResult && readings(job.result)
    const warning = hasResult && record(job.result) && job.result.ok === false
    const status = t(warning ? '需留意' : statuses[job.status])
    const icon = warning ? TriangleAlert : hasResult ? CircleCheck : job.status === 'failed' ? CircleX :
      job.status === 'unknown' ? WifiOff : job.status === 'cancelled' ? CircleStop : job.status === 'queued' ? Clock3 : LoaderCircle
    const tone = job.status === 'failed' ? 'fail' : warning || job.status === 'unknown' ? 'warn' :
      job.status === 'queued' || job.status === 'cancelled' ? 'muted' : ''
    let note = hasResult ? preview(job.result) : message(job)
    if (reading) note = warning ? note.split('，').map(s => t(s)).join(' · ') : ''
    const elapsed = job.started ? Math.max(0, (job.finished ?? now) - job.started) : null
    return {
      job, status, icon, tone, reading, note, hasResult,
      title: [job.name, job.device].filter(Boolean).join(' · '),
      duration: elapsed === null ? '' : duration.value.format(elapsed / 1000),
    }
  })
})
const settled = computed(() => rows.value.filter(r => terminal.has(r.job.status)).length)
const active = computed(() => settled.value < rows.value.length)
const attention = computed(() => rows.value.filter(r => r.tone === 'warn' || r.tone === 'fail').length)
const canStop = computed(() => rows.value.some(r => r.job.device && !terminal.has(r.job.status) && r.job.status !== 'stopping'))
</script>

<style scoped>
.market-progress { container-type:inline-size; font-variant-numeric:tabular-nums; padding:14px 18px 6px; }
header,.identity,.info,.reading,.reading span { display:flex; align-items:center; gap:8px; min-width:0; }
header { flex-wrap:wrap; min-height:30px; }
strong { margin-inline-end:auto; font-size:1.07rem; }
strong,bdi { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.count,.elapsed,.muted { font-size:.94rem; color:var(--muted); }
progress { display:block; margin:10px 0 6px; width:100%; height:5px; appearance:none; }
progress::-webkit-progress-bar { border-radius:6px; background:var(--muted-bg); }
progress::-webkit-progress-value { border-radius:6px; background:var(--accent); }
ul { list-style:none; padding:0; margin:0; max-height:min(45vh,520px); overflow:auto; }
li+li { border-top:1px solid var(--border); }
.task { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,2fr) 6em 30px; gap:10px; align-items:center; min-height:49px; padding:8px 3px; }
bdi { font-weight:550; }
.info { flex-wrap:wrap; gap:4px 10px; overflow-wrap:anywhere; }
.note { white-space:pre-line; max-width:100%; }
.preview { display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
.reading { color:var(--fg); flex-wrap:wrap; gap:6px 16px; }
.reading span { gap:4px; white-space:nowrap; }
.reading svg { color:var(--muted); }
.elapsed { text-align:right; grid-column:3; }
.toggle { grid-column:4; padding:3px; justify-self:center; }
.toggle[aria-expanded=true] svg { transform:rotate(180deg); }
pre { margin:0 0 12px; background:var(--well); padding:12px; max-height:14rem; border-radius:10px; line-height:1.55; overflow:auto; white-space:pre-wrap; overflow-wrap:anywhere; user-select:text; }
pre:focus-visible,.toggle:focus-visible { outline-offset:-2px; }
.warn { color:var(--warn); }
.fail { color:var(--danger); }
@container (width < 540px) {
  .task { grid-template-columns:minmax(0,1fr) auto 30px; gap:4px 8px; min-height:60px; }
  .info { grid-column:1/-1; grid-row:2; padding-left:24px; }
  .elapsed { grid-column:2; grid-row:1; }
  .toggle { grid-column:3; grid-row:1; }
}
@media (prefers-reduced-motion:no-preference) {
  .lucide-loader-circle { animation:market-spin 1s linear infinite; }
  @keyframes market-spin { to { transform:rotate(360deg); } }
  .toggle svg { transition:transform .14s; }
}
</style>
