<template>
  <div class="modal-backdrop" v-dialog="close" @click.self="close">
    <form class="modal inventory-import" :aria-busy="busy" :aria-label="$t('批量导入号码')" @submit.prevent="save"
      @dragover.prevent @drop.prevent="readFile($event.dataTransfer?.files[0])">
      <div class="modal-head">
        <div class="resource-title"><span class="metal-icon"><Phone :size="18" /></span>{{ $t('批量导入号码') }}</div>
        <button type="button" class="ghost sm" :aria-label="$t('关闭')" :disabled="busy" @click="close"><X :size="17" /></button>
      </div>
      <div class="modal-body">
        <div class="source-box">
          <div class="source-bar">
            <label for="number-source">{{ $t('手机号') }} <ArrowRight :size="13" /> API</label>
            <button type="button" class="ghost sm" :disabled="busy" @click="picker?.click()">
              <FileUp :size="15"/>{{ $t('选择文件') }}
            </button>
          </div>
          <textarea id="number-source" ref="editor" class="mono" v-model="source" rows="7" spellcheck="false"
            :disabled="busy" autocomplete="off" autocorrect="off" :aria-invalid="!!error"
            :placeholder="sample" @input="failure = ''" @keydown.meta.enter.prevent="save" @keydown.ctrl.enter.prevent="save" />
          <input ref="picker" type="file" hidden accept=".csv,.txt,.json,.tsv" @change="pick" />
          <div class="summary" aria-live="polite">
            <span v-if="!source.trim()">TXT · CSV · TSV · JSON</span>
            <template v-else>
              <span>{{ $t('{n} 条', { n: result.entries.length }) }}</span>
              <span v-if="result.duplicates">{{ $t('重复 {n} 条', { n: result.duplicates }) }}</span>
              <button v-if="result.issues.length" class="ghost sm danger" type="button" @click="locate(result.issues[0].line)">
                <CircleAlert :size="14" />{{ $t('{n} 处错误', { n: result.issues.length }) }}
              </button>
              <button type="button" class="ghost sm clear" :disabled="busy" @click="clear">{{ $t('清空') }}</button>
            </template>
          </div>
        </div>
        <div v-if="error" class="import-error" role="alert">{{ error }}</div>
        <label class="group">{{ $t('分组') }}<input v-model.trim="group" list="inventory-groups" maxlength="80" :disabled="busy" :placeholder="$t('未分组')" /></label>
        <datalist id="inventory-groups"><option v-for="g in groups" :key="g" :value="g" /></datalist>
      </div>
      <div class="modal-foot">
        <button type="button" :disabled="busy" @click="close">{{ $t('取消') }}</button>
        <button class="primary" :disabled="busy || !result.entries.length || !!result.issues.length || tooLarge">
          <LoaderCircle v-if="busy" class="spin" :size="15"/>{{ $t(busy ? '保存中…' : '导入') }}
        </button>
      </div>
    </form>
  </div>
</template>
<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { ArrowRight, CircleAlert, FileUp, LoaderCircle, Phone, X } from 'lucide-vue-next'
import { t } from '@/i18n'
import { workspaceInventory, type NumberRecord } from '@/api/workspaceInventory'
import { parseNumberInventory } from '@/utils/numberInventory'

const props = defineProps<{ groups: string[]; initialGroup?: string }>()
const emit = defineEmits<{ close: []; saved: [rows: NumberRecord[]] }>()
const source = ref('')
const sample = '+12025550101----https://api.example.com/a\n+12025550102----https://api.example.com/b'
const failure = ref('')
const editor = ref<HTMLTextAreaElement>()
const picker = ref<HTMLInputElement>()
const group = ref(props.initialGroup || '')
const busy = ref(false)
const limit = 1024 * 1024
const result = computed(() => {
  const lines: number[] = []
  return { ...parseNumberInventory(source.value, lines), lines }
})
const payload = computed(() => ({
  numberImports: result.value.entries.map(entry => entry.group || !group.value ? entry : { ...entry, group: group.value })
}))
const tooLarge = computed(() => new Blob([JSON.stringify(payload.value)]).size > limit)
const reasons = { phone: '号码格式无效', url: 'API 地址无效', conflict: '号码或 API 已关联', format: '需要号码和 API 地址' }
const error = computed(() => {
  if (failure.value) return failure.value
  if (tooLarge.value) return t('数据超过 1 MB')
  const issues = result.value.issues
  return issues.slice(0,3).map(issue => t('第 {n} 行', { n: issue.line }) + ' · ' + t(reasons[issue.code])).join('\n')
})
function locate(n: number) {
  const el = editor.value
  if (!el) return
  const lines = el.value.split('\n')
  const start = lines.slice(0, n-1).reduce((s,line)=>s+line.length+1,0)
  el.focus()
  el.setSelectionRange(start, start + (lines[n-1]?.length || 0))
  el.scrollTop = (n-2) * parseFloat(getComputedStyle(el).lineHeight)
}
function clear() { source.value = ''; failure.value = ''; editor.value?.focus() }
function close() { if (!busy.value) emit('close') }
function pick(e: Event) {
  const input = e.target as HTMLInputElement
  void readFile(input.files?.[0])
  input.value = ''
}
async function readFile(file?: File) {
  if (!file || busy.value) return
  if (file.size > limit) { failure.value = t('数据超过 1 MB'); return }
  busy.value = true
  try {
    const text = await file.text()
    if (!text.trim()) { failure.value = t('需要号码和 API 地址'); return }
    if (source.value.trim() && !window.confirm(t('替换当前内容？'))) return
    source.value = text
    failure.value = ''
  } catch { failure.value = t('文件解析失败') }
  finally { busy.value = false; await nextTick(); editor.value?.focus() }
}
async function save() {
  if (busy.value || !result.value.entries.length || result.value.issues.length || tooLarge.value) return
  failure.value = ''
  busy.value = true
  try {
    const res = await workspaceInventory(payload.value)
    if (res.code !== 200) {
      const match = /^第 (\d+) 行/.exec(res.msg || '')
      const line = match && result.value.lines[Number(match[1]) - 1]
      const reason = res.code === 409 ? t('号码或 API 已关联') : res.code === 503 && res.msg ? t(res.msg) : t('保存失败')
      failure.value = line ? t('第 {n} 行', {n:line}) + ' · ' + reason : reason
      return
    }
    if (!Array.isArray(res.data?.numbers)) {
      failure.value = t('保存失败')
      return
    }
    emit('saved', res.data.numbers)
  } catch { failure.value = t('保存失败') }
  finally { busy.value = false; await nextTick(); editor.value?.focus() }
}
</script>
<style scoped>
.inventory-import { width:min(580px,94vw); }
.source-box { background:var(--control); border:1px solid var(--border); border-radius:14px; }
.source-box:focus-within { box-shadow:0 0 0 2px var(--muted-bg); border-color:var(--border-strong); }
.source-bar, .source-bar label, .summary, .group { display:flex; align-items:center; gap:9px; }
.source-bar { padding:7px 10px 7px 15px; justify-content:space-between; border-bottom:1px solid var(--border); }
.source-bar label { font-weight:580; }
textarea { padding:12px 15px; line-height:1.75; font-size:.96rem; border:0; background:transparent; display:block; min-height:96px; border-radius:0; }
textarea:focus-visible { outline-offset:-2px; }
.summary { min-height:37px; padding:4px 10px 4px 15px; font-size:.91rem; font-variant-numeric:tabular-nums; color:var(--muted); }
.clear { margin-left:auto; }
.group { gap:18px; white-space:nowrap; }
.group input { background:var(--well); border-color:transparent; }
.import-error { white-space:pre-line; color:var(--danger); }
.spin { animation:spin 1s linear infinite; }
@keyframes spin { to {transform:rotate(360deg)} }
</style>
