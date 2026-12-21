<template>
  <ol class="lane" :class="{horizontal}">
    <li v-for="(node,i) in steps" :key="node.id">
      <button type="button" class="slot" :class="{over:over===i}" :aria-label="$t('在此插入节点')"
        @click="insert(steps,i)" @dragover.prevent.stop="over=i" @dragleave="over=-1" @drop.prevent.stop="place(i)"><Plus/></button>
      <div class="tile" :data-node="node.id" :data-kind="node.kind" draggable="true"
        @dragstart.stop="begin($event,steps,i)" @dragend="over=-1"
        @dragover.prevent.stop="over=i+1" @dragleave="over=-1" @drop.prevent.stop="place(i+1)">
        <GripVertical class="grip" :size="15"/>
        <button class="ghost edit" @click="edit(steps,i)" :title="summary(node)||$t(actionNames[node.kind])">
          <component :is="icons[node.kind] || Play" :size="16"/>
          <span><b>{{ $t(actionNames[node.kind]) }}</b><small v-if="summary(node)">{{ summary(node) }}</small></span>
        </button>
      </div>
      <div v-if="node.yes" class="paths" :class="{pair:node.no}">
        <div class="path">
          <strong>{{ node.no?$t('成立'):$t('重复 {count} 次',{count:node.repeat}) }}</strong>
          <FlowLane :steps="node.yes" v-bind="handlers"/>
        </div>
        <div v-if="node.no" class="path">
          <strong>{{ $t('不成立') }}</strong>
          <FlowLane :steps="node.no" v-bind="handlers"/>
        </div>
      </div>
    </li>
    <button type="button" class="slot last" :class="{over:over===steps.length,empty:!steps.length}"
      :aria-label="$t('在末尾添加节点')" @click="insert(steps,steps.length)"
      @dragover.prevent.stop="over=steps.length" @dragleave="over=-1" @drop.prevent.stop="place(steps.length)">
      <Plus/><span v-if="!steps.length">{{ $t('添加节点') }}</span>
    </button>
  </ol>
</template>
<script setup lang="ts">
import { t } from '@/i18n'
import {computed,ref} from 'vue'
import { Plus, GripVertical, Play, GitFork, Repeat, House, MousePointer2, Clock, TextCursor, AppWindow, Battery, ArrowLeft, Square, ScanSearch } from 'lucide-vue-next'
import {actionNames,conditions,creatorApps,isCreator,type Action,type Kind} from '@/flowPlan'
function summary(s:Action){
  if(s.app && isCreator(s.kind)) return [creatorApps[s.app],s.kind==='composeWait'?s.seconds+' '+t('秒'):s.kind==='composeCheck'?t(s.value):s.value].filter(Boolean).join(' · ')
  if(s.kind==='storeFocus') return 'Google Play'
  if(s.kind==='branch')return t(s.rule==='app'?'前台应用是':conditions[s.rule||'seen'])+' · '+(s.label||s.value||t('待设置'))+(s.rule==='power'?'%':'')
  if(s.kind==='point')return s.x+'% , '+s.y+'%'
  if(s.kind==='loop')return t('重复 {count} 次',{count:s.repeat})
  if(s.kind==='sleep')return s.seconds+' '+t('秒')
  return (s.label||s.value)+(s.when==='always'?'':' · '+t('有条件'))+(s.repeat>1?' ×'+s.repeat:'')
}
const icons:Partial<Record<Kind,typeof Play>>={
  branch:GitFork,loop:Repeat,home:House,tap:MousePointer2,hold:MousePointer2,wait:Clock,sleep:Clock,input:TextCursor,open:AppWindow,battery:Battery,back:ArrowLeft,end:Square,assert:ScanSearch,
  composeEntry:AppWindow,composeWait:Clock,composeTitle:TextCursor,composeText:TextCursor,composeCheck:ScanSearch,storeFill:TextCursor,storeFocus:ScanSearch
}
type Handler=(steps:Action[],i:number)=>void
const props=defineProps<{horizontal:boolean;steps:Action[];edit:Handler;insert:Handler;dropNode:Handler;begin:(e:DragEvent,steps:Action[],index:number)=>void}>()
const handlers=computed(()=>({horizontal:props.horizontal,edit:props.edit,insert:props.insert,dropNode:props.dropNode,begin:props.begin}))
const over=ref(-1)
function place(i:number){over.value=-1;props.dropNode(props.steps,i)}
</script>
<style scoped>
.lane,li,.path{display:flex;flex-direction:column;align-items:center;position:relative;padding:0;margin:0;list-style:none}
.lane{min-width:182px;width:max-content}
.tile{display:flex;align-items:center;padding:0 7px;width:186px;border:1px solid var(--border);border-radius:12px;background:var(--sheet);box-shadow:var(--lift);cursor:grab;position:relative}
.tile:hover,.tile:focus-within{border-color:var(--border-strong)}
.tile[data-kind=branch],.tile[data-kind=loop]{border-color:var(--border-strong)}
.grip{color:var(--muted);flex-shrink:0}
button.edit{justify-content:flex-start;min-height:44px;flex:1;min-width:0;text-align:left;gap:9px;box-shadow:none;padding:7px}
.edit svg{flex:none}
.edit span{min-width:0}
.edit b,.edit small{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.edit b{font-size:12px;font-weight:600}
.edit small{color:var(--muted);font-size:11px;margin-top:2px}
button.slot{display:flex;align-items:center;justify-content:center;position:relative;width:100%;padding:0;height:32px;min-height:32px;background:transparent;border:none;box-shadow:none;gap:4px;color:var(--muted);font-size:12px}
.slot::before,.paths::before,.paths::after,.path::before,.path::after{content:'';position:absolute;width:1px;left:50%;background:var(--border-strong);top:0;bottom:0;pointer-events:none}
.slot svg{position:relative;background:var(--card);border:1px solid var(--border);border-radius:50%;width:19px;height:19px;padding:2px;pointer-events:none}
.slot:hover svg,.slot.over svg,.slot:focus-visible svg{background:var(--fg);color:var(--bg)}
button.slot.over{outline:2px dashed var(--border-strong);background:var(--selection)}
.slot.empty::before{display:none}
button.slot.empty{margin:10px 0;width:152px;min-height:42px;border:1px dashed var(--border-strong);background:var(--card)}
.slot.empty>*{pointer-events:none}
.paths{display:flex;align-items:stretch;gap:16px;position:relative;padding:15px 0}
.paths::before{height:16px}
.paths::after{top:auto;height:16px}
.path{padding:14px 0 10px}
.path::before{height:14px}
.path::after{top:auto;height:10px}
.path strong{font-size:11px;font-weight:600;color:var(--muted);line-height:18px}
.path>.lane{flex:1}
.path>.lane::after{content:'';width:1px;flex:1;background:var(--border-strong)}
.pair>.path{position:relative}
.pair>.path:first-child::before,.pair>.path:last-child::before{width:calc(50% + 8px);height:100%;background:none;border:solid var(--border-strong);border-width:1px 0 1px 1px;border-radius:10px 0 0 10px;mask:linear-gradient(black 14px,transparent 14px,transparent calc(100% - 10px),black calc(100% - 10px))}
.pair>.path:last-child::before{left:auto;right:50%;transform:scaleX(-1)}
.horizontal,.horizontal>li{flex-direction:row;min-width:0}
.horizontal button.slot{width:36px;height:48px;flex:none}
.horizontal .slot::before{width:100%;height:1px;left:0;top:50%}
.horizontal button.slot.empty{width:112px;margin:0 10px}
.horizontal .paths{flex-direction:column;padding:0 18px;min-height:84px;gap:22px}
.horizontal .path{flex-direction:row;padding:0 14px;min-height:54px}
.horizontal .path strong{white-space:nowrap;text-align:center;min-width:48px;padding:0 6px}
.horizontal .paths::before,.horizontal .paths::after,.horizontal .path::before,.horizontal .path::after{width:14px;height:1px;top:50%;bottom:auto;left:0}
.horizontal .paths::before,.horizontal .paths::after{width:19px}
.horizontal .paths::after,.horizontal .path::after{left:auto;right:0}
.horizontal .path>.lane::after{height:1px;width:auto}
.horizontal .pair>.path::before{left:0;right:auto;top:50%;width:100%;height:calc(50% + 11px);border-width:1px 1px 0;border-radius:10px 10px 0 0;transform:none;mask:linear-gradient(to right,black 14px,transparent 14px,transparent calc(100% - 14px),black calc(100% - 14px))}
.horizontal .pair>.path:last-child::before{top:auto;bottom:50%;transform:scaleY(-1)}
</style>
