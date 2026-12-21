<template>
  <section class="code" :aria-label="$t('JavaScript 编辑器')">
    <div ref="mount" class="source"></div>
    <div class="status">
      <span :title="hint">{{ hint || $t('JavaScript  ·  ⌃ Space 补全') }}</span>
      <span>{{ position }}</span>
    </div>
  </section>
</template>
<script setup lang="ts">
import { locale, t } from '@/i18n'
import { onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { EditorView, lineNumbers, highlightActiveLine, highlightActiveLineGutter, keymap, drawSelection, tooltips } from '@codemirror/view'
import { Compartment, EditorState, Prec } from '@codemirror/state'
import { defaultKeymap, history, historyKeymap } from '@codemirror/commands'
import { javascript, localCompletionSource, snippets } from '@codemirror/lang-javascript'
import { bracketMatching, indentOnInput, syntaxHighlighting, HighlightStyle, syntaxTree } from '@codemirror/language'
import { tags } from '@lezer/highlight'
import { type CompletionContext, type CompletionResult, closeCompletion, acceptCompletion, autocompletion, closeBrackets, closeBracketsKeymap, completeFromList, ifNotIn } from '@codemirror/autocomplete'
import { forceLinting, linter, type Diagnostic } from '@codemirror/lint'
import { searchKeymap } from '@codemirror/search'
import { completion, signature } from '@/automationLanguage'

import { completeApps, renderIcon, type Launcher } from '@/automationApps'
const props = defineProps<{modelValue:string; loadApps:()=>Promise<Launcher[]>; deviceKey:string}>()
watch(()=>props.deviceKey,()=>{ if(view) closeCompletion(view) })
const emit = defineEmits<{ 'update:modelValue':[text:string]; batch:[]; selection:[active:boolean] }>()
const mount = ref<HTMLElement>()
const hint = ref(''), position = ref(t('行 {line}，列 {column}', {line:1,column:1}))
let view:EditorView | undefined
const colors = HighlightStyle.define([
  {tag:tags.keyword, color:'var(--syntax-keyword)',fontWeight:'600'},
  {tag:[tags.string,tags.regexp,tags.special(tags.string)],color:'var(--syntax-string)'},
  {tag:[tags.function(tags.variableName),tags.function(tags.propertyName)],color:'var(--syntax-call)'},
  {tag:[tags.number,tags.bool,tags.null],color:'var(--syntax-number)'},
  {tag:[tags.comment],color:'var(--muted)',fontStyle:'italic'},
  {tag:[tags.propertyName,tags.definition(tags.variableName)],color:'var(--syntax-name)'},
])
const guard = ['String','LineComment','BlockComment','TemplateString','RegExp']
const syntaxErrors=linter(v=>{
  const issues:Diagnostic[]=[]
  syntaxTree(v.state).iterate({enter(n){
    if(n.type.isError && issues.length<12) issues.push({
      from:n.from, to:n.to, severity:'error', message:t('语法不完整，请检查括号、引号或表达式')
    })
  }})
  return issues
},{delay:450})
// Translate the descriptions and signature only. Snippets, package names,
// completion labels and apply handlers keep their original code and identity.
function localizedCompletion(ctx:CompletionContext):CompletionResult|null {
  const result:CompletionResult|null = completion(ctx)
  if (!result || locale.value==='zh-CN') return result
  return {...result, options:result.options.map(option=>{
    if (!option.detail && !option.info) return option
    const info=typeof option.info==='string'
      ? option.info.replace(/^[^\n]+/, heading=>t(heading))
      : option.info
    return {...option, detail:option.detail && t(option.detail), info}
  })}
}
const labels=new Compartment()
const attributes=()=>EditorView.contentAttributes.of({'aria-label':t('JavaScript 工作流'),spellcheck:'false'})
function updateStatus(state:EditorState) {
  const sel=state.selection.main
  const line=state.doc.lineAt(sel.head)
  position.value=sel.empty ? t('行 {line}，列 {column}', {line:line.number,column:sel.head-line.from+1}) : t('已选 {count} 字符', {count:sel.to-sel.from})
  const current=signature(state)
  hint.value=current && locale.value!=='zh-CN' ? current.split(' · ').map(part=>t(part)).join(' · ') : current
}
onMounted(()=>{
  view=new EditorView({
    parent:mount.value!,
    doc:props.modelValue,
    extensions:[
      labels.of(attributes()),
      lineNumbers(),history(),drawSelection(),highlightActiveLineGutter(),highlightActiveLine(),
      javascript(),syntaxHighlighting(colors),indentOnInput(),bracketMatching(),closeBrackets(),syntaxErrors,
      tooltips({parent:document.body}),
      autocompletion({override:[ctx=>props.deviceKey ? completeApps(ctx,props.loadApps) : null,ifNotIn(guard,localizedCompletion),localCompletionSource,ifNotIn(guard,completeFromList(snippets))],
        addToOptions:[{position:15,render:renderIcon}],activateOnTypingDelay:120, maxRenderedOptions:24}),
      Prec.highest(keymap.of([
        {key:'Mod-Enter',run:()=>{emit('batch'); return true}},
        {key:'Tab',run:acceptCompletion},
      ])),
      keymap.of([...closeBracketsKeymap,...defaultKeymap,...historyKeymap,...searchKeymap]),
      EditorView.updateListener.of(u=>{
        if (u.docChanged) emit('update:modelValue',u.state.doc.toString())
        if (u.docChanged || u.selectionSet) {
          updateStatus(u.state)
          emit('selection',!u.state.selection.main.empty)
        }
      }),
    ]
  })
})
watch(locale,()=>{
  if (!view) return
  closeCompletion(view)
  view.dispatch({effects:labels.reconfigure(attributes())})
  updateStatus(view.state)
  forceLinting(view)
})
watch(()=>props.modelValue,text=>{
  if (view && text!==view.state.doc.toString()) view.dispatch({
    changes:{from:0,to:view.state.doc.length,insert:text},selection:{anchor:0},scrollIntoView:true
  })
})
function insert(text:string) {
  if (!view) return
  const {doc,selection}=view.state
  const {from,to}=selection.main
  const line=doc.lineAt(from)
  const indent=line.text.match(/^\s*/)?.[0] || ''
  const before=doc.sliceString(line.from,from)
  const after=doc.sliceString(to,doc.lineAt(to).to)
  const code=(before.trim()?'\n'+indent:'')+text.replaceAll('\n','\n'+indent)+'\n'+(after && !after.startsWith(' ')?indent:'')
  view.dispatch({changes:{from,to,insert:code}, selection:{anchor:from+code.length},scrollIntoView:true,userEvent:'input'})
  view.focus()
}
function selectedText() {
  if(!view)return ''
  const {from,to}=view.state.selection.main
  return view.state.sliceDoc(from,to)
}
defineExpose({insert,selectedText})
onBeforeUnmount(()=>view?.destroy())
</script>
<style scoped>
.code {
  --syntax-keyword:#803696; --syntax-string:#a63227; --syntax-call:#6840a1; --syntax-number:#945300; --syntax-name:#5b4775;
  min-height:0; min-width:0; display:grid; grid-template-rows:minmax(0,1fr) auto;
  border-block:1px solid var(--border);
}
:global(:root[data-theme='dark'] .studio .code) {
  --syntax-keyword:#e2aafa; --syntax-string:#ffc299; --syntax-call:#c5b2ff; --syntax-number:#f9d073; --syntax-name:#e9d8ff;
}
.source { min-height:0; min-width:0; }
.source :deep(.cm-editor) { height:100%; color:var(--fg); }
.source :deep(.cm-focused) { outline:1px solid var(--border-strong);outline-offset:-1px; }
.source :deep(.cm-scroller) { font:13px/1.8 ui-monospace,Menlo,monospace; }
.source :deep(.cm-content) { padding:12px 0; caret-color:var(--fg); }
.source :deep(.cm-line) { padding:0 14px; }
.source :deep(.cm-gutters) { background:var(--card); color:var(--muted); border-color:var(--border); }
.source :deep(.cm-lineNumbers .cm-gutterElement) { min-width:42px; padding:0 10px; }
.source :deep(.cm-activeLineGutter),.source :deep(.cm-activeLine) { background:var(--well); }
.source :deep(.cm-cursor) { border-left-color:var(--fg); }
.source :deep(.cm-editor .cm-selectionBackground) { background:var(--selection) !important; }
.source :deep(.cm-panels) { background:var(--bg-elev); color:var(--fg); }
.status { display:flex; justify-content:space-between; gap:10px; font-size:12px; padding:7px 14px; background:var(--well); color:var(--muted); min-width:0; }
.status span:first-child { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.status span:last-child { flex:none; }
</style>
<style>
html body .cm-tooltip { background:var(--card); color:var(--fg); border:1px solid var(--border); box-shadow:var(--shadow); border-radius:9px; font-size:13px; }
html body .cm-tooltip-autocomplete > ul { font:13px/1.85 ui-monospace,Menlo,monospace; max-height:230px; }
html body .cm-tooltip-autocomplete > ul > li[aria-selected=true] { background:var(--accent);color:var(--accent-fg); }
html body .cm-tooltip-autocomplete img { vertical-align:middle; margin:2px 7px 2px 0; }
html body .cm-tooltip .cm-completionDetail { font:12px -apple-system,sans-serif; margin-left:12px; }
html body .cm-tooltip .cm-completionInfo { background:var(--card); color:var(--fg); border-radius:8px; padding:9px; white-space:pre-wrap; }
</style>
