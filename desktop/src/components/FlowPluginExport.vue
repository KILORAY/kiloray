<template>
  <Teleport v-if="visible" to="#app">
    <div class="modal-backdrop" v-dialog="close" @click.self="close">
      <section class="modal publisher" :aria-label="$t('导出为插件')" :aria-busy="saving">
        <div class="modal-head">
          <span><PackageCheck v-if="saved" :size="19"/><PackagePlus v-else :size="19"/>
            {{ saved ? $t('已签名并验证') : $t('导出为插件') }}
          </span>
          <button class="sm ghost" :aria-label="$t('关闭')" :disabled="saving" @click="close"><X :size="16"/></button>
        </div>
        <div class="modal-body" :inert="saving">
          <template v-if="saved">
            <div class="files"><strong>{{ saved.filename }}</strong><strong>public.pem</strong></div>
            <small>{{ $t('投稿只需这两个文件。请单独备份私钥，后续版本继续用它签名。') }}</small>
            <div v-for="[label,value] in [['发布者公钥指纹',saved.publisher],['插件摘要',saved.digest]]" :key="label">
              <div class="line">
                <strong>{{ $t(label) }}</strong>
                <button class="sm ghost" :aria-label="$t('复制') + ' · ' + $t(label)" @click="copy(value)">
                  <Check v-if="copied===value" :size="14"/><Copy v-else :size="14"/>
                </button>
              </div>
              <code>{{ value }}</code>
            </div>
          </template>
          <template v-else>
            <div class="metadata">
              <label class="field">{{ $t('插件名称') }}<input v-model="name" maxlength="80" data-plugin-name/></label>
              <label class="field">{{ $t('版本号') }}<input v-model="version" maxlength="64" placeholder="1.0.0" spellcheck="false" data-plugin-version/></label>
            </div>
            <label class="field">{{ $t('插件标识') }}<input v-model="id" maxlength="128" spellcheck="false" data-plugin-id/></label>
            <template v-if="preview.draft">
              <div class="section">
                <div class="line">
                  <strong>{{ $t('运行参数') }} · {{ fields.length }}</strong>
                  <small>Android · {{ preview.draft.manifest.limits.timeoutMs / 1000 }} s</small>
                </div>
                <div v-for="[key,spec] in fields" :key="key" class="line parameter">
                  <label :for="'param-'+key">{{ key }}</label>
                  <input :id="'param-'+key" :value="labels[key] ?? spec.label" maxlength="80" :placeholder="$t('参数名称')"
                    @input="labels[key]=($event.target as HTMLInputElement).value"/>
                  <small>{{ spec.type==='integer' ? spec.default + '%' : $t('运行时填写') }}</small>
                </div>
                <small v-if="hasText">{{ $t('输入文字、标题、文案和商店搜索词留给使用者填写，不写入插件。') }}</small>
              </div>
              <div class="section">
                <strong>{{ $t('所需权限') }}</strong>
                <div class="grants">
                  <span v-for="key in preview.draft.manifest.permissions" :key="key" class="badge">{{ $t(permissionLabels[key]) }}</span>
                  <small v-if="!preview.draft.manifest.permissions.length">{{ $t('无需设备权限') }}</small>
                </div>
                <small>{{ $t('插件代码可读。请检查日志和控件条件，移除敏感信息。') }}</small>
              </div>
            </template>
            <div class="section">
              <div class="segmented" role="group" :aria-label="$t('签名私钥')">
                <button v-for="opt in modes" :key="opt.mode" class="sm" :aria-pressed="mode===opt.mode" @click="mode=opt.mode">{{ $t(opt.label) }}</button>
              </div>
              <small>{{ mode==='new' ? $t('先选导出目录，再单独保存私钥。私钥只保存在本机，切勿上传。') :
                $t('先选导出目录，再选择之前保存的 Ed25519 私钥。') }}</small>
            </div>
          </template>
          <small v-if="!saved && sample" class="test-device">{{ $t('用流程原值试跑 · {name}', {name:sample.name || sample.db_id}) }}</small>
          <div v-if="message" role="alert">{{ message }}</div>
        </div>
        <div class="modal-foot">
          <button class="ghost" :disabled="saving" @click="visit('developers')">{{ $t('开发者指南') }}<ArrowUpRight :size="14"/></button>
          <template v-if="saved">
            <button class="primary" @click="visit('submit')">{{ $t('前往投稿') }}<ArrowUpRight :size="14"/></button>
          </template>
          <template v-else>
            <button :disabled="saving || busy || !sample || !ready || !fitsTrial" data-plugin-trial @click="trial"
              :title="!sample ? $t('选择试跑云机') : !fitsTrial ? $t('运行参数合计过大') : $t('用流程原值试跑 · {name}', {name:sample.name || sample.db_id})">
              <Play :size="14"/>{{ $t('试跑') }}
            </button>
            <button class="primary" :disabled="!ready || saving" data-sign-plugin @click="save">
              <LoaderCircle v-if="saving" class="spin" :size="15"/><KeyRound v-else :size="15"/>{{ $t('签名并导出') }}
            </button>
          </template>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowUpRight, Check, Copy, KeyRound, LoaderCircle, PackageCheck, PackagePlus, Play, X } from 'lucide-vue-next'
import { t } from '@/i18n'
import { flowPlugin, type PublishResult, type SigningMode } from '@/flowPlugin'
import { exportFlow } from '@/flowTransfer'
import { permissionLabels } from '@/api/plugins'
import { type Plan, flatten, newPlan } from '@/flowPlan'
import type { DeviceItem } from '@/types'

const props = defineProps<{visible:boolean;plan:Plan; sample?:DeviceItem; busy:boolean}>()
const emit = defineEmits<{close:[]; trial:[draft:{name:string;source:string;params:Record<string,unknown>}]}>()
const name = ref(props.plan.title)
const id = ref('local.workflow.f' + (props.plan.id || newPlan().id).replace(/[^a-z0-9]/gi,'').slice(0,16).toLowerCase())
const version = ref('1.0.0')
const labels = ref<Record<string,string>>({})
const modes = [{mode:'new',label:'创建签名私钥'},{mode:'existing',label:'使用已有私钥'}] as const
const mode = ref<SigningMode>('new')
const saving = ref(false)
const saved = ref<Extract<PublishResult,{state:'saved'}>>()
const issue = ref(''), copied = ref('')
// Keep metadata through a test run but never persist a key, path or trial input.
watch(() => props.visible, () => {
  issue.value = copied.value = ''
  saved.value = undefined
})
watch(() => props.plan.title, (title, previous) => {
  if (name.value === previous) name.value = title
})
watch(() => flatten(props.plan.steps).map(s=>s.id + '/' + s.kind + '/' + s.rule).join(':'), () => {
  labels.value = {}
})
const preview = computed(() => {
  try {
    const request = { flow:exportFlow(props.plan), name:name.value.trim(), id:id.value.trim(), version:version.value.trim() }
    return { request, draft:flowPlugin(request,t) }
  } catch (error) {
    const raw = (error as Error).message
    const match = /^(\d+ · )([^，]+)，(.+)$/.exec(raw)
    return { error:match ? match[1] + t(match[2]) + ' · ' + t(match[3]) : t(raw) }
  }
})
const fields = computed(() => Object.entries(preview.value.draft?.manifest.inputs ?? {}))
const hasText = computed(() => fields.value.some(([,spec])=>spec.type==='string'))
const fitsTrial = computed(() => JSON.stringify(preview.value.draft?.trial ?? {}).replace(/[^\x00-\x7e]/g,'000000').length<=8192)
const valid = computed(() => fields.value.every(([key,spec])=>{
  const text = (labels.value[key] ?? spec.label).trim()
  return text && !/[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff]/u.test(text)
}))
const ready = computed(() => !!preview.value.draft && valid.value)
const message = computed(() => saved.value ? t(issue.value) :
  preview.value.error || (!valid.value ? t('参数名称应为 1–80 个字符') : t(issue.value)))
function close(){ if(!saving.value) emit('close') }
function trial(){
  const draft = preview.value.draft
  if(draft && props.sample && !props.busy && fitsTrial.value)
    emit('trial',{name:draft.manifest.name,source:draft.source,params:draft.trial})
}
async function save(){
  const api = window.kilorayDesktop?.exportWorkflowPlugin
  if(!api){ issue.value='请在桌面客户端导出插件'; return }
  if(!ready.value || saving.value || !preview.value.request) return
  issue.value=''
  saving.value=true
  try {
    const labelsForPackage=Object.fromEntries(fields.value.map(([key,spec])=>[key,(labels.value[key] ?? spec.label).trim()]))
    const receipt=await api({...preview.value.request,labels:labelsForPackage},mode.value)
    if(receipt.state==='saved') {
      saved.value=receipt
      mode.value='existing'
    }
    else if(receipt.state==='error') issue.value=receipt.error
  } catch { issue.value='导出失败，请重试' }
  finally { saving.value=false }
}
async function copy(value:string) {
  issue.value=''
  try { await navigator.clipboard.writeText(value); copied.value=value }
  catch { issue.value='复制失败，请手动复制' }
}
async function visit(page:'developers'|'submit') {
  const link='https://o0o0o0o0o0o0.xyz/'+page
  try {
    if(window.kilorayDesktop?.openExternal) await window.kilorayDesktop.openExternal(link)
    else window.open(link,'_blank','noopener,noreferrer')
  } catch { issue.value='无法打开浏览器，请检查市场地址' }
}
</script>

<style scoped>
.publisher{width:min(550px,94vw)}
.modal-head span,.line,.grants,.files{display:flex;align-items:center;gap:8px}
.modal-body{gap:15px}
.modal-body>*{flex:none}
.metadata{display:grid;gap:12px;grid-template-columns:minmax(0,1fr) 128px}
.field,.section,.files{display:flex;flex-direction:column;align-items:stretch;gap:7px;min-width:0}
.line{justify-content:space-between}
.parameter label{min-width:0;overflow-wrap:anywhere;flex:0 1 130px;font:12px ui-monospace,monospace}
.parameter input{min-width:70px;flex:1}
.grants{flex-wrap:wrap}
.files{background:var(--well);border-radius:12px;padding:14px;overflow-wrap:anywhere}
.segmented button{flex:1;white-space:normal;line-height:1.3}
small{color:var(--muted);font-size:12px;line-height:1.4}
code{display:block;overflow-wrap:anywhere;user-select:text;font-size:12px}
.test-device{overflow-wrap:anywhere}
[role=alert]{color:var(--danger);overflow-wrap:anywhere}
.modal-foot{flex-wrap:wrap}
.modal-foot button:first-child{margin-right:auto}
</style>
