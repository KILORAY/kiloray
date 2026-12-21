<template>
  <button ref="trigger" type="button" class="sm ghost template-trigger" :aria-label="$t('模板')"
    :title="$t('流程模板')" popovertarget="flow-templates"><LayoutTemplate :size="15"/><span>{{ $t('模板') }}</span></button>
  <div id="flow-templates" popover ref="menu">
    <small>{{ $t('创作与应用') }}</small>
    <button v-for="item in creatorTemplates" :key="item.id" class="sm ghost" :data-creator-template="item.id" @click="customize(item)">
      <span>{{ $t(item.title) }}</span><ChevronRight :size="14"/>
    </button>
    <hr/>
    <small>{{ $t('设备与系统') }}</small>
    <button v-for="item in flowTemplates" :key="item.title" class="sm ghost" data-flow-template @click="select(item)">
      <span>{{ $t(item.title) }}</span><ChevronRight :size="14"/>
    </button>
    <hr/>
    <button class="sm ghost" @click="pick"><FileInput :size="15"/>{{ $t('导入 JSON 模板') }}</button>
    <button class="sm ghost" data-flow-export :disabled="!plan.steps.length" @click="download"
      :title="$t('保留节点内容和输入文字，不含执行云机')"><FileOutput :size="15"/>{{ $t('导出当前流程') }}</button>
  </div>
  <input hidden type="file" accept=".json,application/json" data-flow-import ref="file" @change="readFile"/>
  <Teleport to="#app">
    <div v-if="preview || issue || creator" class="modal-backdrop" v-dialog="close" @click.self="close">
      <section class="modal flow-template-preview" :aria-label="$t('流程模板预览')">
        <div class="modal-head">
          <span>{{ preview && !description ? preview.title : $t(preview?.title || creator?.title || '流程模板') }}</span>
          <button class="sm ghost" :aria-label="$t('关闭模板预览')" @click="close"><X :size="16"/></button>
        </div>
        <div class="modal-body">
          <template v-if="creator && !preview">
            <p>{{ $t(creator.description) }}</p>
            <label class="field" v-for="field in creator.fields" :key="field.key">
              <span>{{ $t(field.label) }} <small v-if="field.optional">{{ $t('选填') }}</small></span>
              <select v-if="field.options" v-model="params[field.key]" :aria-label="$t(field.label)">
                <option value="">{{ $t(field.placeholder) }}</option>
                <option v-for="v in field.options" :key="v" :value="v">{{ $t(v) }}</option>
              </select>
              <textarea v-else-if="field.multiline" rows="4" v-model="params[field.key]" :maxlength="field.max" :placeholder="$t(field.placeholder)" :aria-label="$t(field.label)"/>
              <input v-else v-model="params[field.key]" :maxlength="field.max" :placeholder="$t(field.placeholder)" :aria-label="$t(field.label)"/>
            </label>
            <small>{{ $t('创建后，内容将保存在本机。导出的流程文件也包含你填写的文字。') }}</small>
            <p v-if="issue" role="alert">{{ issueMessage }}</p>
          </template>
          <p v-else-if="issue" role="alert">{{ issueMessage }}</p>
          <template v-else-if="preview">
            <p v-if="description">{{ $t(description) }}</p>
            <ol>
              <li v-for="{node, depth, path, detail} in rows" :key="node.id" :style="{paddingInlineStart: 12 + depth * 15 + 'px'}">
                <small v-if="path">{{ $t(path) }}</small>
                <b>{{ $t(actionNames[node.kind]) }}</b>
                <span>{{ detail }}</span>
              </li>
            </ol>
            <small>{{ $t('节点数 {count}',{count:rows.length}) }} · {{ $t('创建后请自行选择云机，流程不会自动运行。') }}</small>
          </template>
        </div>
        <div class="modal-foot">
          <button v-if="preview && creator" @click="preview=undefined">{{ $t('返回修改') }}</button>
          <button v-else @click="close">{{ preview || creator ? $t('取消') : $t('关闭') }}</button>
          <button v-if="creator && !preview" class="primary" data-creator-preview :disabled="incomplete" @click="generate">{{ $t('预览步骤') }}</button>
          <button v-if="preview" class="primary" data-flow-create @click="create">{{ $t('新建流程') }}</button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onUnmounted, ref, shallowRef } from 'vue'
import { ChevronRight, FileInput, FileOutput, LayoutTemplate, X } from 'lucide-vue-next'
import { actionNames, conditions, type Action, type Plan, type Selector } from '@/flowPlan'
import { flowTemplates } from '@/flowTemplates'
import { buildCreatorFlow, creatorTemplates } from '@/creatorFlows'
import { creatorApps } from '@/flowPlan'
import { exportFlow, flowFileLimit, freeFlowTitle, importFlow } from '@/flowTransfer'

const props = defineProps<{ plan:Plan; plans: Plan[] }>()
const emit = defineEmits<{ create:[plan:Plan] }>()
const trigger = ref<HTMLButtonElement>()
const menu = ref<HTMLElement>()
const file = ref<HTMLInputElement>()
const preview = shallowRef<Plan>()
const creator = shallowRef<typeof creatorTemplates[number]>()
const params = ref<Record<string,string>>({})
const incomplete = computed(() => creator.value?.fields.some(f => !f.optional && !params.value[f.key]?.trim()))
const issue = ref('')
const issueMessage = computed(() => {
  const step = /^第 (\d+) 步/.exec(issue.value)
  if (step) return t(issue.value.replace(step[0], '第 {step} 步'), { step: step[1] })
  const node = /^(\d+ · )([^，]+)，(.+)$/.exec(issue.value)
  if (node) return node[1] + t(node[2]) + ' · ' + t(node[3])
  return t(issue.value)
})
const description = ref('')
let request = 0
onUnmounted(() => { request++ })

function dismiss() {
  request++
  menu.value?.hidePopover()
  trigger.value?.focus()
}
function close() {
  creator.value = undefined
  params.value = {}
  preview.value = undefined
  issue.value = description.value = ''
}
function customize(item: typeof creatorTemplates[number]) {
  dismiss()
  params.value = Object.fromEntries(item.fields.map(f=>[f.key,'']))
  creator.value = item
}
function generate() {
  if (!creator.value || incomplete.value) return
  issue.value = ''
  try {
    const draft = buildCreatorFlow(creator.value.id,params.value)
    show(importFlow(exportFlow(draft)), creator.value.description)
  } catch (e) { issue.value = (e as Error).message }
}
function create() {
  if (!preview.value) return
  emit('create', preview.value)
  close()
}
function show(plan: Plan, hint = '') {
  plan.title = freeFlowTitle(plan.title, props.plans)
  description.value = hint
  preview.value = plan
}
function select(item: typeof flowTemplates[number]) {
  dismiss()
  try { show(importFlow(exportFlow(item)), item.description) }
  catch (e) { issue.value = (e as Error).message }
}
function pick() {
  dismiss()
  file.value?.click()
}
async function readFile() {
  const input = file.value!
  const chosen = input.files?.[0]
  input.value = ''
  if (!chosen) return
  dismiss()
  const ticket = request
  if (!/\.json$/i.test(chosen.name) || !chosen.size || chosen.size > flowFileLimit) {
    issue.value = '请选择非空 JSON 模板，文件不能超过 128 KiB'
    return
  }
  let text: string
  try { text = new TextDecoder('utf-8', {fatal:true}).decode(await chosen.arrayBuffer()) }
  catch {
    if (ticket === request) issue.value = '文件无法读取，请检查文件权限和 UTF-8 编码'
    return
  }
  if (ticket !== request) return
  try { show(importFlow(text)) }
  catch (e) { issue.value = (e as Error).message }
}
function download() {
  dismiss()
  try {
    const json = exportFlow(props.plan)
    const link = document.createElement('a')
    link.download = props.plan.title.trim().replace(/[\\/:*?"<>|]/g, '-') + '.flow.json'
    link.href = URL.createObjectURL(new Blob([json], {type:'application/json'}))
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 60000)
  } catch (e) { issue.value = (e as Error).message }
}

// Show the actual action parameters, even when a template supplies a friendly label.
const captions: Record<string, string> = {
  text:'文字', resource_id:'控件', class_name:'类型', package:'应用', content_desc:'说明',
  enabled:'可用', clickable:'可点击'
}
function describe(selector: Selector) {
  return Object.entries(selector).map(([key,value]) => {
    const text = typeof value === 'boolean' ? t(value ? '是' : '否') : value
    return t(captions[key]) + '「' + text + '」'
  }).join('、')
}
const rows = computed(() => {
  const result: { node:Action; depth:number; path:string; detail:string }[] = []
  function visit(nodes: Action[], depth=0, path='') {
    for (const node of nodes) {
      const details = []
      if (node.rule && node.rule !== 'app' && node.rule !== 'power') details.push(t(conditions[node.rule]))
      if (node.kind === 'point') details.push(node.x + '%，' + node.y + '%')
      if (node.rule === 'power') details.push(t(conditions.power) + ' ' + node.value + '%')
      else if (node.selector) details.push(describe(node.selector))
      else if (node.kind === 'composeCheck' && node.value) details.push(t(node.value))
      else if (node.value) details.push(node.kind === 'open' && node.label ? node.label + '（' + node.value + '）' : node.value)
      if (node.app) details.unshift(creatorApps[node.app])
      if (['wait','gone','sleep','composeWait'].includes(node.kind)) details.push(node.seconds + ' ' + t('秒'))
      if (node.repeat > 1) details.push(t('重复 {count} 次',{count:node.repeat}))
      if (node.when !== 'always') details.push(t(conditions[node.when]) + ' · ' + (node.guard ? describe(node.guard) : node.condition))
      result.push({ node, depth, path, detail: details.join(' · ') })
      if (node.yes) visit(node.yes, depth+1, node.kind === 'loop' ? '循环内' : '成立')
      if (node.no) visit(node.no, depth+1, '不成立')
    }
  }
  if (preview.value) visit(preview.value.steps)
  return result
})
</script>

<style scoped>
.template-trigger{anchor-name:--flow-template-menu;flex:none}
#flow-templates{position:fixed;position-anchor:--flow-template-menu;inset:anchor(bottom) auto auto anchor(left);margin:5px 0;padding:7px;width:224px;max-height:min(calc(100dvh - 203px),525px);overflow:auto;border-radius:14px;border:1px solid var(--border);background:var(--sheet);box-shadow:var(--shadow);color:var(--fg)}
#flow-templates button{width:100%;justify-content:flex-start;gap:8px;white-space:normal;text-align:start;height:auto;min-height:28px}
#flow-templates button[data-flow-template],#flow-templates button[data-creator-template]{justify-content:space-between}
#flow-templates small{display:block;padding:5px 10px}
.field{display:grid;gap:6px}
.field textarea{resize:vertical;line-height:1.5;min-height:90px}
.field input,.field textarea,.field select{min-width:0;width:100%}
#flow-templates hr{border:0;border-top:1px solid var(--border);margin:6px}
.modal-body{gap:12px}
.modal-body p,.modal-body ol{margin:0;line-height:1.6}
.modal-body p[role=alert]{color:var(--danger)}
ol{list-style:none;background:var(--well);padding:0;border-radius:12px;counter-reset:step}
li{padding:9px 12px;overflow-wrap:anywhere;white-space:pre-wrap}
li+li{border-top:1px solid var(--border)}
li:before{counter-increment:step;content:counter(step);color:var(--muted);font-variant-numeric:tabular-nums;margin-right:10px}
li b,li small{margin-right:7px}
li span,small{color:var(--muted)}
@container flow (max-width:620px){.template-trigger span{display:none}}
</style>
