import { closeCompletion, startCompletion, type Completion, type CompletionContext } from '@codemirror/autocomplete'
import { syntaxTree } from '@codemirror/language'
import type { EditorView } from '@codemirror/view'

export type Launcher = { label:string; zh_label?:string; package_name:string; icon?:string }
export const displayName = (app:Launcher) => app.zh_label || app.label || app.package_name
export const iconURL = (app:Launcher) => app.icon ? 'data:image/png;base64,'+app.icon : ''
export const launchCode = (app:Launcher) => 'openApp('+JSON.stringify(app.package_name)+')'
export function matchingApps(apps:Launcher[], query:string) {
  const q = query.trim().toLowerCase()
  return apps.filter(a=>[a.label,a.zh_label,a.package_name].some(x=>x?.toLowerCase().includes(q)))
}

export function appInput(ctx:CompletionContext) {
  const line = ctx.state.doc.lineAt(ctx.pos)
  const before = ctx.state.sliceDoc(line.from,ctx.pos)
  const match = /\bopenApp(?:\s*\(\s*(?:(["'])([^"']*))?)?$/.exec(before)
  if (!match) return null
  const prefix = before.slice(0,match.index)
  if (/[.$]\s*$/.test(prefix) || /\b(?:function|new)\s+$/.test(prefix)) return null
  const from = line.from + match.index
  const node = syntaxTree(ctx.state).resolveInner(from+1,-1)
  if (node.name !== 'VariableName') return null
  const suffix = ctx.state.sliceDoc(ctx.pos,line.to)
  let end = 0
  if (match[1]) {
    const close = suffix.indexOf(match[1])
    if(close>=0) end = close+1
  }
  if (match[0].includes('(')) end += /^\s*\)/.exec(suffix.slice(end))?.[0].length || 0
  return {from, to:ctx.pos+end, query:match[2] || '', awaitCall:!prefix.trim() || /[;{}]\s*$/.test(prefix)}
}

type AppOption = Completion & {app?:Launcher}
export function renderIcon(option:AppOption) {
  if(!option.app?.icon) return null
  const img=document.createElement('img')
  img.src=iconURL(option.app)
  img.width=img.height=20
  img.alt=''
  return img
}

export function chooseApp(view:EditorView, _option:Completion, from:number, to:number) {
  closeCompletion(view)
  const line=view.state.doc.lineAt(from)
  const insert=(!view.state.sliceDoc(line.from,from).trim()?'await ':'')+'openApp("")'
  view.dispatch({changes:{from,to,insert},selection:{anchor:from+insert.length-2}})
  startCompletion(view)
}
export async function completeApps(ctx:CompletionContext, load:()=>Promise<Launcher[]>) {
  const input=appInput(ctx)
  if(!input) return null
  const apps=await load()
  if(ctx.aborted) return null
  const options:AppOption[]=matchingApps(apps,input.query).map(app=>({
    label:displayName(app),detail:app.package_name,app,
    apply:(input.awaitCall?'await ':'')+launchCode(app),
  }))
  if(!options.length) return null
  return {from:input.from,to:input.to,options,filter:false as const}
}
