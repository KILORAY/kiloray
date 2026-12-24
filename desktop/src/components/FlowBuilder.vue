<template>
  <section class="panel-card builder" :aria-label="$t('可视化流程')">
    <header class="flow-bar">
      <select :aria-label="$t('我的流程')" v-model="active">
        <option v-for="f in plans" :key="f.id" :value="f.id">{{ f.title || $t('未命名') }} · {{ $t('步骤 {steps} · 云机 {phones}', {steps:flatten(f.steps).length,phones:f.targets.length}) }}</option>
      </select>
      <button class="sm ghost" :aria-label="$t('流程选项')" popovertarget="flow-options"><Ellipsis :size="18"/></button>
      <div popover id="flow-options" ref="menu" @click="dismiss">
        <div class="flow-title">
          <input v-model="plan.title" maxlength="80" :aria-label="$t('流程名称')" :placeholder="$t('流程名称')"/>
          <CircleAlert v-if="saved.startsWith('保存失败')" :size="15" class="issue" :aria-label="$t(saved)" :title="$t(saved)"/>
          <Check v-else-if="saved==='已保存到本机'" :size="15" :aria-label="$t(saved)" :title="$t(saved)"/>
        </div>
        <button class="sm ghost" @click="create(false)">{{ $t('新建') }}</button>
        <button class="sm ghost" @click="create(true)">{{ $t('复制') }}</button>
        <button class="sm ghost" @click="example">{{ $t('载入示例') }}</button>
        <button class="sm ghost" @click="branchExample">{{ $t('分支示例') }}</button>
        <button class="sm ghost" @click="$emit('history')">{{ $t('运行记录') }}</button>
        <button class="sm ghost danger" @click="remove">{{ $t('删除此流程') }}</button>
      </div>
      <FlowTemplateMenu :plan="plan" :plans="plans" @create="addPlan"/>
      <button class="sm ghost plugin-export" data-export-plugin :aria-label="$t('导出为插件')" :title="$t('导出为插件')" @click="publishing=true">
        <PackagePlus :size="15"/><span>{{ $t('导出为插件') }}</span>
      </button>
      <div class="spacer"></div>
      <button class="sm ghost live-preview" :aria-label="$t('实时画面')" :aria-pressed="preview" @click="$emit('preview')"><MonitorPlay :size="16"/><span>{{ $t('实时画面') }}</span></button>
      <button class="sm ghost chips" :aria-label="$t('选择云机')" :class="{missing:missing}" :title="plan.targets.length ? plan.targets.map(describe).join('、') : $t('选择云机')" @click="choose">
        <Smartphone :size="15"/><span v-if="plan.targets.length">{{ plan.targets.length===1?plan.targets[0].name:$t('{count} 台云机', { count: plan.targets.length }) }}</span><span v-else>{{ $t('选择云机') }}</span>
      </button>
      <footer>
        <FeedbackButton :busy="submitting" class="primary sm" :disabled="busy || !!error || !!missing || !plan.targets.length" @click="panel='confirm'"><Play :size="13"/>{{ $t('运行') }}</FeedbackButton>
      </footer>
    </header>
    <div class="workspace-graph" @dragend="drag=undefined">
      <div v-if="!tray" class="add-rail"><button class="sm" @click="tray=true;destination=undefined; filter=''" :aria-label="$t('节点库')"><Plus :size="15"/>{{ $t('节点') }}</button></div>
      <aside v-if="tray" class="catalog" :aria-label="$t('节点库')">
        <div class="tray-title"><b>{{ $t('节点库') }}</b><button :aria-label="$t('关闭节点库')" class="sm ghost" @click="tray=false;destination=undefined"><X :size="15"/></button></div>
        <input type="search" v-model="filter" :aria-label="$t('搜索节点')" :placeholder="$t('搜索节点')"/>
        <small>{{ destination?$t('选择节点插入此处'):$t('点击添加或拖到 ＋') }}</small>
        <template v-for="g in groups" :key="g.title">
          <b v-if="g.kinds.some(visible)">{{ $t(g.title) }}</b>
          <button v-for="kind in g.kinds.filter(visible)" :key="kind" :data-add="kind" draggable="true"
            class="sm ghost" @dragstart="startDrag($event,{kind})" @click="add(kind)">
            <GripVertical :size="13"/>{{ $t(actionNames[kind]) }}
          </button>
        </template>
      </aside>
      <small class="warning" role="status" v-if="problem">{{ problem }}</small>
      <div class="zoom-controls">
        <button v-if="before" class="sm ghost" @click="undo" :aria-label="$t('撤销')"><Undo2 :size="14"/></button>
        <button class="sm ghost" :aria-label="$t('竖向布局')" :aria-pressed="!plan.horizontal" @click="orient(false)"><ArrowDown :size="13"/>{{ $t('竖向') }}</button>
        <button class="sm ghost" :aria-label="$t('横向布局')" :aria-pressed="!!plan.horizontal" @click="orient(true)"><ArrowRight :size="13"/>{{ $t('横向') }}</button>
        <i></i>
        <button class="sm ghost" :aria-label="$t('缩小画布')" @click="adjustZoom(-10)" :disabled="zoom<=50"><Minus :size="14"/></button>
        <button class="sm ghost" :aria-label="$t('适应画布')" @click="fit">{{ zoom }}%</button>
        <button class="sm ghost" :aria-label="$t('放大画布')" @click="adjustZoom(10)" :disabled="zoom>=150"><Plus :size="14"/></button>
        <i></i>
        <button class="sm ghost" :aria-label="focused?$t('退出全屏编辑'):$t('全屏编辑')" @click="$emit('expand')"><component :is="focused?Minimize:Maximize" :size="15"/></button>
      </div>
      <div class="canvas" ref="canvas">
        <div class="graph-space" :style="footprint">
          <div ref="graph" class="graph" :class="{across:plan.horizontal && plan.steps.length}" :style="{transform:'scale('+zoom/100+')'}">
            <span class="terminal">{{ $t('开始') }}</span>
            <FlowLane :steps="plan.steps" :horizontal="!!plan.horizontal && !!plan.steps.length" :edit="edit" :insert="insertAt" :begin="begin" :drop-node="drop"/>
            <span class="terminal">{{ $t('结束') }}</span>
            <small class="empty-tip" v-if="!plan.steps.length">{{ $t('点 ＋ 添加第一个动作') }}<button class="sm ghost" @click="branchExample">{{ $t('试试条件分支示例') }}</button></small>
          </div>
        </div>
      </div>
    </div>
    <Teleport to="#app">
      <div v-if="current && editing" class="modal-backdrop" v-dialog="closeEdit" @click.self="closeEdit">
        <section class="modal node-options">
          <div class="modal-head">{{ $t(actionNames[current.kind]) }}<button class="sm ghost" :aria-label="$t('关闭节点编辑')" @click="closeEdit"><X :size="16"/></button></div>
          <div class="modal-body">
            <div v-if="current.kind==='branch'" class="field">
              <label>{{ $t('判断条件') }}</label>
              <select v-model="current.rule" :aria-label="$t('判断条件')" @change="current.value='';current.selector=undefined;current.label=undefined">
                <option v-for="(name,k) in conditions" :key="k" :value="k">{{ $t(name) }}</option>
              </select>
              <small>{{ $t('运行时只走符合条件的一侧，随后继续下方流程。留空的一侧会直接跳过。') }}</small>
            </div>
            <template v-if="isCreator(current.kind)">
              <label v-if="current.app" class="field">{{ $t('目标应用') }}
                <select :aria-label="$t('目标应用')" v-model="current.app" :disabled="current.kind==='composeTitle'">
                  <option v-for="(name,k) of creatorApps" :key="k" :value="k">{{ $t(name) }}</option>
                </select>
              </label>
              <FlowMedia v-if="current.kind==='composeEntry' && current.app" :device="mediaDevice" :app="current.app"/>
              <small v-else-if="current.kind==='composeWait'">{{ $t('请在倒计时内手动选好素材，进入填写文案的页面。') }}</small>
              <label v-else-if="current.kind==='composeTitle'" class="field">{{ $t('图集标题') }}
                <input v-model="current.value" :aria-label="$t('图集标题')" maxlength="80"/>
              </label>
              <label v-else-if="current.kind==='composeText'" class="field">{{ $t('文案') }}
                <textarea rows="5" v-model="current.value" :aria-label="$t('文案')" maxlength="255"/>
                <small>{{ current.value.length }} / 255 · {{ $t('已有其他文案时会停止') }}</small>
              </label>
              <label v-else-if="current.kind==='composeCheck'" class="field">{{ $t('预期可见范围') }}
                <select :aria-label="$t('预期可见范围')" v-model="current.value">
                  <option value="">{{ $t('手动核对') }}</option>
                  <option v-for="item in visibilityOptions(current.value)" :key="item" :value="item">{{ $t(item) }}</option>
                </select>
                <small>{{ $t('只核对，不会更改受众或发布。') }}</small>
              </label>
              <label v-else-if="current.kind==='storeFill'" class="field">{{ $t('应用名称') }}
                <input v-model="current.value" :aria-label="$t('应用名称')" maxlength="48" :placeholder="$t('例如 Google Maps')"/>
              </label>
              <small v-else-if="current.kind==='storeFocus'">{{ $t('在 Google Play 中寻找可用的搜索框。如需登录或确认条款，流程会停止。') }}</small>
            </template>
            <template v-else-if="['open','stop'].includes(current.kind)||current.rule==='app'">
              <button v-if="sample" @click="editApp(current)">{{ current.label||$t('选择试跑云机上的应用') }}</button>
              <input v-model="current.value" @input="current.label=undefined" :aria-label="$t('应用包名')" :placeholder="$t('输入包名，如 com.android.settings')"/>
            </template>
            <div v-else-if="['branch','wait','tap','hold','input','log','gone','assert'].includes(current.kind)" class="field">
              <label>{{ current.rule==='power'?$t('电量百分比（0–100）'):current.kind==='log'?$t('写入运行记录'):current.kind==='input'?$t('要输入的文字'):$t('屏幕上的文字或控件') }}</label>
              <input v-model="current.value" @input="current.selector=undefined;current.label=undefined" :aria-label="$t('节点内容')" :placeholder="current.rule==='power'?$t('例如 30'):$t('输入内容')"/>
              <small v-if="current.selector">{{ $t('已使用拾取的控件。修改文字后改为文本匹配。') }}</small>
              <small v-if="current.kind==='input'">{{ $t('内容会保存到电脑和执行主机，请勿填写密码或验证码。') }}</small>
            </div>
            <div v-if="current.kind==='point'" class="row">
              <label>{{ $t('横向 %') }} <input type="number" v-model.number="current.x" min="0" max="100"/></label>
              <label>{{ $t('纵向 %') }} <input type="number" v-model.number="current.y" min="0" max="100"/></label>
            </div>
            <label v-if="['sleep','wait','gone','composeWait'].includes(current.kind)">{{ current.kind==='sleep'?$t('等待秒数'):$t('超时秒数') }}
              <input type="number" min=".1" max="60" step=".1" v-model.number="current.seconds" :aria-label="$t('等待秒数')"/>
            </label>
            <label v-if="!['branch','end'].includes(current.kind) && !isCreator(current.kind)">{{ $t('重复次数') }}
              <input type="number" min="1" max="20" v-model.number="current.repeat" :aria-label="$t('重复次数')"/>
            </label>
            <template v-if="!['branch','loop','end'].includes(current.kind)">
              <select :aria-label="$t('执行条件')" v-model="current.when">
                <option value="always">{{ $t('总是执行') }}</option><option value="seen">{{ $t('如果出现') }}</option><option value="absent">{{ $t('如果没出现') }}</option>
              </select>
              <input v-if="current.when!=='always'" v-model="current.condition" @input="current.guard=undefined" :aria-label="$t('条件文字')"/>
            </template>
            <small v-if="current.kind==='end'">{{ $t('执行到此处时结束当前云机上的整个流程。') }}</small>
          </div>
          <div class="modal-foot">
            <button class="ghost danger" @click="removeNode">{{ $t('删除节点') }}</button>
            <button :disabled="editing.index===0" @click="shift(-1)">{{ $t('上移') }}</button>
            <button :disabled="editing.index===editing.steps.length-1" @click="shift(1)">{{ $t('下移') }}</button>
            <button class="primary" @click="closeEdit">{{ $t('完成') }}</button>
          </div>
        </section>
      </div>
    </Teleport>
    <FlowPluginExport :key="plan.id" :visible="publishing" :plan="plan" :sample="sample" :busy="busy"
      @close="publishing=false" @trial="trialPlugin"/>
    <Teleport to="#app">
      <div class="modal-backdrop" v-if="panel" v-dialog="close" @click.self="close">
        <div class="modal flow-targets">
          <div class="modal-head">{{ panel==='choose'?$t('选择执行云机'):$t('确认运行')+' · '+plan.title }}<button class="ghost sm" @click="close" :aria-label="$t('关闭')"><X :size="15"/></button></div>
          <div class="modal-body">
            <template v-if="panel==='choose'">
              <input v-model="query" type="search" :placeholder="$t('搜索主机、分组或云机')" :aria-label="$t('搜索执行云机')"/>
              <div class="bar"><button class="sm" @click="selectVisible">{{ $t('全选当前列表') }}</button><button class="sm" @click="draft=[]">{{ $t('清空') }}</button></div>
              <label class="target" v-for="d in filtered" :key="keyOf(d)">
                <input type="checkbox" v-model="draft" :value="keyOf(d)"/>{{ d.name || d.db_id }}
                <small>{{ host(d) }} · {{ group(d) }} · {{ d.db_id.slice(-6) }}</small>
              </label>
              <small v-if="!filtered.length">{{ $t('没有匹配的在线云机') }}</small>
            </template>
            <template v-else>
              <strong>{{ $t('步骤 {steps} · 云机 {phones}', {steps:flatten(plan.steps).length,phones:plan.targets.length}) }}</strong>
              <div v-for="t in plan.targets" :key="t.key">{{ describe(t) }}</div>
              <small>{{ $t('仅操作以上云机。各台按步骤顺序执行。') }}</small>
            </template>
          </div>
          <div class="modal-foot">
            <button @click="close">{{ $t('取消') }}</button>
            <button v-if="panel==='choose'" class="primary" :disabled="draft.some(k=>!lookup.has(k))" @click="assign">{{ $t('保存选择 · {count}', {count:draft.length}) }}</button>
            <button v-else class="primary" :disabled="busy||!!missing||!!error" @click="start(false)">{{ $t('确认运行') }}</button>
          </div>
        </div>
      </div>
    </Teleport>
  </section>
</template>
<script setup lang="ts">
import { t } from '@/i18n'
import FeedbackButton from '@/components/FeedbackButton.vue'
import { computed, ref, shallowRef, watch, nextTick, onMounted, onUnmounted } from 'vue'
import { PackagePlus, CircleAlert, Check, Plus, Minus, X, GripVertical, Undo2, Ellipsis, MonitorPlay, Smartphone, Play, Maximize, Minimize, ArrowRight, ArrowDown } from 'lucide-vue-next'
import FlowLane from './FlowLane.vue'
import FlowPluginExport from './FlowPluginExport.vue'
import FlowTemplateMenu from './FlowTemplateMenu.vue'
import FlowMedia from './FlowMedia.vue'
import {creatorApps,isCreator} from '@/flowPlan'
import {visibilityOptions} from '@/creatorFlows'
import { action, actionNames, groups, flatten, moveNode, conditions, newPlan, compile, type Plan, type Action, type Kind, type Selector, type Target } from '@/flowPlan'
import { devKey } from '@/deviceKey'
import type {DeviceItem} from '@/types'
import {useAppStore} from '@/stores/appStore'
import {displayName,type Launcher} from '@/automationApps'
const props=defineProps<{focused:boolean;preview:boolean;devices:DeviceItem[];sample?:DeviceItem;busy:boolean;submitting:boolean;host:(d:DeviceItem)=>string}>()
const emit=defineEmits<{expand:[];preview:[];apps:[];history:[];run:[value:{name:string;source:string;devices:DeviceItem[];trial:boolean;params?:Record<string,unknown>}]}>()
const store=useAppStore()
const storage='kiloray.guided.v1'
function restore():{plans:Plan[];active:string} {
  try {
    const data=JSON.parse(localStorage.getItem(storage)||'null')
    if(data?.plans?.length && data.plans.every((p:Plan)=>Array.isArray(p.steps)&&Array.isArray(p.targets))) return data
  }catch{}
  const first=newPlan('我的流程')
  return {plans:[first],active:first.id}
}
const initial=restore(),plans=ref(initial.plans),active=ref(initial.active),saved=ref('本机自动保存')
function onSelectFlowPlan(ev: Event) {
  const detail = (ev as CustomEvent<{ id?: string; name?: string }>).detail
  if (!detail?.id) return
  let existing = plans.value.find(p => p.id === detail.id)
  if (!existing) {
    existing = { ...newPlan(detail.name || '我的流程'), id: detail.id }
    plans.value = [existing, ...plans.value]
  }
  active.value = existing.id
}
window.addEventListener('kiloray:select-flow-plan', onSelectFlowPlan)
const plan=computed(()=>plans.value.find(p=>p.id===active.value)||plans.value[0])
const query=ref(''),draft=ref<string[]>([]),panel=ref<'choose'|'confirm'>()
function close(){panel.value=undefined}
watch([plans,active],()=>{
  try { localStorage.setItem(storage,JSON.stringify({plans:plans.value,active:active.value})); saved.value='已保存到本机' }
  catch { saved.value='保存失败，请检查磁盘空间' }
},{deep:true})
const keyOf=(d:DeviceItem)=>devKey(d)+'/'+(d.created||'')
const group=(d:DeviceItem)=>store.groups.find(g=>g.id===(store.deviceGroups[devKey(d)]||'default'))?.name || ''
const lookup=computed(()=>new Map(props.devices.map(d=>[keyOf(d),d])))
const mediaDevice=computed(()=>plan.value.targets.length===1 ? lookup.value.get(plan.value.targets[0].key)
  : !plan.value.targets.length || (props.sample && plan.value.targets.some(t=>t.key===keyOf(props.sample!))) ? props.sample : undefined)
const filtered=computed(()=>props.devices.filter(d=>[d.name,d.db_id,props.host(d),group(d)].join(' ').toLowerCase().includes(query.value.trim().toLowerCase())))
const missing=computed(()=>plan.value.targets.filter(t=>!lookup.value.has(t.key)).length)
const describe=(target:Target)=>{
  const d=lookup.value.get(target.key)
  return d ? (d.name||d.db_id)+' · '+props.host(d) : target.name+' · '+target.host+' · '+t('不可用')
}
function choose(){
  draft.value=plan.value.targets.map(t=>t.key).filter(k=>lookup.value.has(k))
  query.value=''
  panel.value='choose'
}
function selectVisible(){draft.value=Array.from(new Set([...draft.value,...filtered.value.map(keyOf)]))}
function assign(){
  plan.value.targets=draft.value.map(key=>{
    const d=lookup.value.get(key)!
    return {key,name:d.name||d.db_id,host:props.host(d)}
  })
  close()
}
function addPlan(f:Plan){
  plans.value.push(f)
  active.value=f.id
}
function create(copy:boolean){
  const f=newPlan(copy ? (plan.value.title.slice(0,75)+' 副本') : '流程 '+(plans.value.length+1))
  if(copy) {f.steps=JSON.parse(JSON.stringify(plan.value.steps)); f.horizontal=plan.value.horizontal}
  addPlan(f)
}
function remove(){
  if(!confirm(t('删除本机流程「{title}」和设备选择？不会删除云机。',{title:plan.value.title})))return
  plans.value=plans.value.filter(p=>p!==plan.value)
  if(!plans.value.length) plans.value.push(newPlan())
  active.value=plans.value[0].id
}
function example(){
  const f=newPlan('打开设置并返回')
  f.steps=[action('open','com.android.settings'),action('sleep'),action('home')]
  f.steps[0].label='设置'
  addPlan(f)
}
type Slot={steps:Action[];index:number}
type Drag={kind:Kind}|Slot
const tray=ref(false),filter=ref(''),canvas=ref<HTMLElement>()
const destination=shallowRef<Slot>(),editing=shallowRef<Slot>(),drag=shallowRef<Drag>()
const graph=ref<HTMLElement>(),menu=ref<HTMLElement>()
function dismiss(e:MouseEvent){if((e.target as HTMLElement).closest('button'))menu.value?.hidePopover()}
// Measure the viewport and the unscaled graph. Neither border box changes
// when scrollbars appear or a new scale is applied to the drawing.
const viewport=ref({width:0,height:0})
const natural=ref({width:0,height:0})
const manualZoom=ref<number>()
const zoom=computed(()=>{
  if(manualZoom.value!==undefined)return manualZoom.value
  const {width,height}=natural.value
  if(!width || !height || !viewport.value.width || !viewport.value.height)return 100
  const ratio=Math.min(viewport.value.width/width,viewport.value.height/height)
  return Math.min(100,Math.max(50,Math.floor(ratio*20)*5))
})
const footprint=computed(()=>({
  width:Math.ceil(natural.value.width*zoom.value/100)+'px',
  height:Math.ceil(natural.value.height*zoom.value/100)+'px'
}))
function adjustZoom(delta:number){manualZoom.value=Math.max(50,Math.min(150,zoom.value+delta))}
function fit(){manualZoom.value=undefined}
function orient(value:boolean){plan.value.horizontal=value;fit()}
let observer:ResizeObserver|undefined
onMounted(()=>{
  observer=new ResizeObserver(entries=>{
    for(const entry of entries){
      const box=entry.borderBoxSize[0]
      if(!box.inlineSize || !box.blockSize)continue
      const size=entry.target===canvas.value ? viewport : natural
      size.value={width:box.inlineSize,height:box.blockSize}
    }
  })
  if(canvas.value)observer.observe(canvas.value,{box:'border-box'})
  if(graph.value)observer.observe(graph.value,{box:'border-box'})
})
onUnmounted(()=>observer?.disconnect())
const before=ref(''),current=computed(()=>editing.value?.steps[editing.value.index])
function visible(k:Kind){
  const term=filter.value.trim().toLowerCase()
  return !term || t(actionNames[k]).toLowerCase().includes(term) || actionNames[k].includes(term)
}
function remember(){before.value=JSON.stringify(plan.value.steps)}
function undo(){if(before.value){plan.value.steps=JSON.parse(before.value);before.value='';reset()}}
function reset(){destination.value=editing.value=drag.value=undefined;appTarget=undefined}
watch(active,()=>{before.value='';reset();tray.value=false;fit()})
function edit(steps:Action[],index:number,save=true){
  if(save)remember()
  editing.value={steps,index}
}
function closeEdit(){editing.value=undefined}
function shift(d:number){
  const {steps,index}=editing.value!
  moveNode(steps,index,steps,index+(d===1?2:-1))
  closeEdit()
}
function removeNode(){
  const {steps,index}=editing.value!
  if(flatten([steps[index]]).length>1&&!confirm(t('同时删除这个节点里的所有操作？')))return
  steps.splice(index,1)
  closeEdit()
}
function insertAt(steps:Action[],index:number){destination.value={steps,index};tray.value=true;filter.value=''}
function startDrag(e:DragEvent,item:Drag){
  drag.value=item
  e.dataTransfer?.setData('text/plain','KILORAY')
  if(e.dataTransfer)e.dataTransfer.effectAllowed='copyMove'
}
function begin(e:DragEvent,steps:Action[],index:number){startDrag(e,{steps,index})}
function drop(steps:Action[],index:number){
  const item=drag.value
  drag.value=destination.value=undefined
  if(!item)return
  if('kind' in item) return add(item.kind,{steps,index})
  remember()
  if(!moveNode(item.steps,item.index,steps,index))store.notify(t('节点不能拖入自己的分支'),'info')
}
function append(s:Action,slot=destination.value,configure=false){
  const steps=slot?.steps||plan.value.steps,index=slot?.index??steps.length
  remember()
  steps.splice(index,0,s)
  destination.value=undefined
  nextTick(()=>canvas.value?.querySelector('[data-node="'+s.id+'"]')?.scrollIntoView({block:'nearest',inline:'nearest'}))
  if(configure) edit(steps,index,false)
}
let appTarget:Action|undefined
function editApp(s:Action){appTarget=s;closeEdit();emit('apps')}
function add(kind:Kind,slot=destination.value){
  const s=action(kind)
  append(s,slot,isCreator(kind) || (kind==='open' && !props.sample) || ['tap','point','hold','wait','gone','sleep','assert','input','log','branch','loop'].includes(kind))
  if(props.sample && kind==='open') editApp(flatten(plan.value.steps).find(n=>n.id===s.id)!)
}
function picked(app:Launcher){
  if(!appTarget)return
  appTarget.value=app.package_name
  appTarget.label=displayName(app)
  appTarget=undefined
}
function fromScreen(kind:string, selector:Selector,label:string){
  const s=action(kind==='if'?'branch':kind==='tap'?'tap':'wait',label)
  s.selector=selector
  append(s)
}
function branchExample(){
  const f=newPlan('按电量判断')
  const branch=action('branch','30')
  branch.rule='power'
  branch.yes=[{...action('open','com.android.settings'),label:'设置'},action('sleep'),action('down')]
  branch.no=[action('log','电量低，跳过操作')]
  f.steps=[branch,action('home')]
  addPlan(f)
}
const publishing=ref(false)
function trialPlugin(draft:{name:string;source:string;params:Record<string,unknown>}) {
  if(!props.sample || props.busy) return
  publishing.value=false
  emit('run',{...draft,devices:[props.sample],trial:true})
}
const generated=computed(()=>{try{return {source:compile(plan.value)}}catch(e){return {error:(e as Error).message}}})
const error=computed(()=>generated.value.error)
function start(one:boolean){
  const source=generated.value.source
  if(!source || (!one && missing.value))return
  const devices=one ? (props.sample?[props.sample]:[]) : plan.value.targets.map(t=>lookup.value.get(t.key)!)
  if(devices.length) emit('run',{devices,source,name:plan.value.title,trial:one})
  close()
}
const problem=computed(()=>{
  if(saved.value.startsWith('保存失败')) return t(saved.value)
  if(missing.value) return t('有 {count} 台不可用，请重新选择',{count:missing.value})
  if(!plan.value.steps.length || !error.value) return ''
  const match=/^(\d+ · )([^，]+)，(.+)$/.exec(error.value)
  return match ? match[1]+t(match[2])+' · '+t(match[3]) : t(error.value)
})
const canTrial=computed(()=>!props.busy && !error.value && !!props.sample)
function trial(){if(canTrial.value)start(true)}
defineExpose({picked,fromScreen,trial,canTrial})
</script>
<style scoped>
.builder{display:grid;grid-template-rows:auto minmax(0,1fr);grid-template-columns:minmax(0,1fr);min-width:0;min-height:0;overflow:hidden;padding:0;container:flow / inline-size}
.flow-bar,.bar,.target,.tray-title{display:flex;align-items:center;gap:5px;min-width:0}
.flow-bar{padding:9px 12px;min-height:54px}
.flow-bar select{width:auto;max-width:300px;min-width:90px;flex:0 1 auto;text-overflow:ellipsis;border:none;box-shadow:none;background:transparent;font-weight:600}
.flow-bar button,.flow-bar footer{flex-shrink:0}
.flow-bar .chips{max-width:155px}
.chips span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.spacer{flex:1}
.bar,.tray-title{justify-content:space-between}
small{font-size:12px;color:var(--muted);line-height:1.5}
.missing,.warning{color:var(--danger)}
[popovertarget]{anchor-name:--flow-menu}
#flow-options{position:fixed;position-anchor:--flow-menu;left:anchor(left);top:anchor(bottom);margin:5px 0;padding:8px;width:216px;border-radius:14px;border:1px solid var(--border);background:var(--sheet);box-shadow:var(--shadow);color:var(--fg)}
#flow-options button{width:100%;justify-content:flex-start}
.flow-title{position:relative;margin-bottom:6px}
.flow-title input{width:100%;padding-right:30px}
.flow-title svg{position:absolute;right:9px;top:50%;transform:translateY(-50%);color:var(--muted)}
.flow-title .issue{color:var(--danger)}
.add-rail,.zoom-controls,.warning{position:absolute;z-index:1}
.add-rail{top:14px;left:14px}
.add-rail button{background:var(--sheet);box-shadow:var(--lift)}
.warning{left:12px;bottom:14px;max-width:calc(100% - 334px);background:var(--card);border-radius:7px;padding:5px}
.zoom-controls{bottom:12px;right:14px;display:flex;align-items:center;background:var(--sheet);border:1px solid var(--border);border-radius:10px;box-shadow:var(--lift);padding:2px}
.zoom-controls button{font-size:11px;padding:4px 6px;gap:4px}
.zoom-controls i{height:14px;border-left:1px solid var(--border-strong);margin:0 2px}
.workspace-graph{position:relative;display:flex;min-height:0;overflow:hidden;border-top:1px solid var(--border)}
.catalog{width:155px;min-width:123px;max-width:34%;overflow:auto;padding:8px 9px;border-right:1px solid var(--border);background:var(--well)}
.tray-title{margin-bottom:5px}
.catalog input{font-size:12px;min-height:29px;padding:5px 8px;margin-bottom:6px}
.catalog>b,.catalog>small{display:block;font-size:11px;color:var(--muted);margin:3px 4px 2px}
.catalog>b{margin-top:14px}
.catalog>button{width:100%;justify-content:flex-start;gap:6px;cursor:grab;box-shadow:none;font-size:12px;white-space:normal;text-align:start;overflow-wrap:anywhere;height:auto;min-height:28px}
.catalog>button:active{cursor:grabbing}
.catalog svg{color:var(--muted)}
.canvas{min-width:0;flex:1;overflow:auto;display:flex;background-color:var(--bg);background-image:radial-gradient(var(--border) .8px, transparent .8px);background-size:16px 16px}
.graph-space{position:relative;flex:none;margin:auto;overflow:clip}
.graph{position:absolute;inset:0 auto auto 0;transform-origin:top left;display:flex;flex-direction:column;align-items:center;width:max-content;height:max-content;padding:54px 20px 62px}
.graph.across{flex-direction:row}
.terminal{background:var(--fg);color:var(--bg);font-size:11px;border-radius:10px;font-weight:600;padding:4px 18px;white-space:nowrap}
.empty-tip{margin-top:20px;text-align:center}
.empty-tip button{display:block;margin:5px auto}
@container flow (max-width:900px) {
  .plugin-export span{display:none}
}
@container flow (max-width:620px){
  .flow-bar{gap:2px;padding:8px 5px}
  .flow-bar button.live-preview span{display:none}
  .flow-bar .chips{max-width:90px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
  .flow-bar button.sm{padding-inline:5px}
  .warning{bottom:55px;max-width:90%}
}
.node-options{max-width:420px}
.node-options button.danger{margin-right:auto}
.node-options .modal-foot{padding:12px;flex-wrap:wrap}
footer small {flex:1;min-width:90px}
.target {padding:9px 0;border-bottom:1px solid var(--border);cursor:pointer}
.target small {margin-left:auto}
</style>
