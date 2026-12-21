import { composeCommand, profiles } from './flowCompose'
import { storeCommand } from './flowStore'

export const creatorApps = { tiktok:'TikTok', instagram:'Instagram', facebook:'Facebook' } as const
export type CreatorApp = keyof typeof profiles
export const creatorKinds = ['composeEntry','composeWait','composeTitle','composeText','composeCheck','storeFocus','storeFill'] as const
export function isCreator(kind:Kind):kind is typeof creatorKinds[number] {
  return creatorKinds.some(k=>k===kind)
}
export const actionNames = {
  composeEntry:'进入创作页', composeWait:'等待编辑页', composeTitle:'填写图集标题', composeText:'填写并核对文案', composeCheck:'发布前核对',
  storeFocus:'定位商店搜索框', storeFill:'填写应用名称',
  open:'打开应用', stop:'停止应用', home:'回到桌面', recent:'最近任务', back:'返回', notifications:'通知栏',
  tap:'点击控件', hold:'长按控件', point:'坐标点击', swipe:'上滑', down:'下滑', left:'左滑', right:'右滑',
  input:'输入文字', enter:'回车', delete:'退格', tab:'切换焦点',
  wait:'等待出现', gone:'等待消失', sleep:'等待', assert:'检查控件',
  branch:'条件分支', loop:'循环', log:'记录消息', battery:'读取电量', end:'结束流程'
}
export type Kind = keyof typeof actionNames
// Keep old node names so existing documents can still be viewed and edited.
// Only operations available to the Android QuickJS runner belong in the palette.
const unsupported = new Set<Kind>(['stop','notifications','hold','enter','delete','tab'])
export const groups: {title:string;kinds:Kind[]}[]=[
  {title:'流程控制',kinds:['branch','loop','sleep','log','end']},
  {title:'应用与系统',kinds:['open','home','back','recent','battery']},
  {title:'控件与验证',kinds:['tap','wait','gone','assert','point']},
  {title:'输入与滑动',kinds:['input','swipe','down','left','right']},
  {title:'创作与应用',kinds:[...creatorKinds]}
]
export const conditions = {seen:'控件出现',absent:'控件未出现',contains:'屏幕包含文字',power:'电量至少'}
export type Selector = Record<string,string|boolean>
function validSelector(selector:Selector) {
  if (!selector || typeof selector!=='object' || Array.isArray(selector)) return false
  const entries=Object.entries(selector)
  return entries.length>0 && entries.every(([key,value])=>
    ['enabled','clickable'].includes(key) ? typeof value==='boolean' :
    ['text','resource_id','class_name','package','content_desc'].includes(key) && typeof value==='string')
}
export interface Action {
  app?:CreatorApp
  id:string; kind:Kind; value:string; label?:string; selector?:Selector
  seconds:number; repeat:number; when:'always'|'seen'|'absent'; condition:string; guard?:Selector
  rule?:keyof typeof conditions|'app'; yes?:Action[]; no?:Action[]; x?:number; y?:number
}
export interface Target { key:string; name:string; host:string }
export interface Plan { horizontal?:boolean; id:string; title:string; steps:Action[]; targets:Target[] }
// The same editor is available on plain HTTP hosts. Its temporary node
// identities never authorize a request and are stripped during export.
function localId() {
  if(typeof crypto.randomUUID==='function')return crypto.randomUUID()
  const b=crypto.getRandomValues(new Uint8Array(16))
  b[6]=(b[6]&15)|64
  b[8]=(b[8]&63)|128
  const hex=Array.from(b,x=>x.toString(16).padStart(2,'0')).join('')
  return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-')
}
export function action(kind:Kind,value=''):Action {
  const s:Action={id:localId(),kind,value,seconds:['wait','gone'].includes(kind)?5:1,repeat:1,when:'always',condition:''}
  if(kind==='branch') Object.assign(s,{rule:'seen',yes:[],no:[]})
  if(kind==='loop') Object.assign(s,{repeat:2,yes:[]})
  if(kind==='point') Object.assign(s,{x:50,y:50})
  if(kind.startsWith('compose')) s.app='tiktok'
  if(kind==='composeWait') s.seconds=60
  return s
}
export function newPlan(title='新流程'):Plan {
  return {id:localId(),title,steps:[],targets:[]}
}
export function flatten(steps:Action[]):Action[]{
  return steps.flatMap(s=>[s,...flatten(s.yes||[]),...flatten(s.no||[])])
}
export function moveNode(from:Action[], index:number, to:Action[], position:number) {
  const s=from[index]
  if (!s || position<0 || position>to.length || flatten([s]).some(n=>n.yes===to||n.no===to)) return false
  from.splice(index,1)
  to.splice(position-(from===to&&index<position?1:0),0,s)
  return true
}
export function summary(s:Action){
  if(s.app && isCreator(s.kind)) return [creatorApps[s.app],s.kind==='composeWait'?s.seconds+' 秒':s.value].filter(Boolean).join(' · ')
  if(s.kind==='storeFocus') return 'Google Play'
  if(s.kind==='branch')return (s.rule==='app'?'前台应用是':conditions[s.rule||'seen'])+' · '+(s.label||s.value||'待设置')+(s.rule==='power'?'%':'')
  if(s.kind==='point') return s.x+'% , '+s.y+'%'
  if(s.kind==='loop')return s.repeat+' 次'
  if(s.kind==='sleep')return s.seconds+' 秒'
  return (s.label||s.value)+(s.when==='always'?'':' · 有条件')+(s.repeat>1?' ×'+s.repeat:'')
}
// Bind only generated parameter keys. Literal values and selectors stay JSON-encoded.
export function compile(plan:Plan, bindings?: ReadonlyMap<Action, string>) {
  if(!plan.title.trim()) throw Error('请给流程起个名字')
  if([...plan.title.trim()].length>80) throw Error('流程名称最多 80 个字符')
  if(!plan.steps.length) throw Error('先添加一个节点')
  if(plan.targets.some(t=>/(?:^|:)IOS[A-F0-9]{20}(?:\/|$)/.test(t.key))) throw Error('可视化流程仅支持 Android，请重新选择云机')
  let index=0
  function sequence(steps:Action[],depth=0,suffix=''):{source:string;cost:number}{
    if(depth>6)throw Error('最多嵌套 6 层')
    let cost=0
    const lines=steps.map(s=>{
      const n=++index
      if(n>64) throw Error('每个流程最多 64 个节点')
      if(!Object.hasOwn(actionNames,s.kind))throw Error('请重新选择动作')
      const label=n+' · '+actionNames[s.kind]
      const name=JSON.stringify(label)+suffix
      const fail=(reason:string):never=>{throw Error(label+'，'+reason)}
      if(unsupported.has(s.kind)) fail('当前 Android 自动化不支持此旧动作，请删除该节点或改用其他动作')
      if(!['always','seen','absent'].includes(s.when)) fail('请选择执行条件')
      if(s.when!=='always' && ['loop','branch'].includes(s.kind)) fail('请使用外层条件分支')
      if(!Number.isInteger(s.repeat)||s.repeat<1||s.repeat>20) fail('重复次数为 1–20')
      if(['wait','gone','sleep'].includes(s.kind) && (!Number.isFinite(s.seconds)||s.seconds<0.1||s.seconds>60)) fail('秒数为 0.1–60')
      if(['open','input','log'].includes(s.kind) && !s.value.trim()) fail('请填写内容')
      if(['wait','gone','tap','assert'].includes(s.kind) || (s.kind==='branch' && (s.rule==='seen'||s.rule==='absent'))) {
        if(s.selector!==undefined ? !validSelector(s.selector) : !s.value.trim()) fail('请填写目标文字或重新拾取控件')
      }
      if(s.kind==='input'&&[...s.value].length>2000)fail('最多输入 2000 个字符')
      const target=JSON.stringify(s.selector || s.value)
      const parameter=bindings?.get(s)
      const text=parameter ? 'params['+JSON.stringify(parameter)+']' : JSON.stringify(s.value)
      const ms=Math.round(s.seconds*1000)
      if(s.kind==='loop') {
        if(!s.yes?.length) return fail('请添加循环动作')
        const iter='round'+n
        const inside=sequence(s.yes,depth+1,suffix+'+"."+'+iter)
        cost+=inside.cost*s.repeat
        return 'for(let '+iter+'=1;'+iter+'<='+s.repeat+';'+iter+'++){\n'+inside.source+'\n}'
      }
      if(s.kind==='branch'){
        if(s.rule==='app') return fail('当前 Android 自动化不支持判断前台应用，请改用控件或文字条件')
        if(!s.yes?.length&&!s.no?.length)fail('请至少添加一条分支动作')
        if(!s.rule||!Object.hasOwn(conditions,s.rule))return fail('请选择条件')
        if(s.rule==='contains'&&!s.value.trim()) fail('请填写要查找的屏幕文字')
        if(s.rule==='power'&&(!/^\d{1,3}$/.test(s.value)||Number(s.value)>100))fail('电量范围 0–100')
        const expr={
          seen:'(await readPage()).has('+target+')',
          absent:'!(await readPage()).has('+target+')',
          contains:'(await readPage()).nodes.some(n => [n.text,n.content_desc].some(v=>v&&v.includes('+text+')))',
          power:'(await battery()).level>='+(parameter ? text : Number(s.value))
        }[s.rule]
        const yes=sequence(s.yes||[],depth+1,suffix),no=sequence(s.no||[],depth+1,suffix)
        cost+=1+Math.max(yes.cost,no.cost)
        // Persist the predicate before any child can change the screen.
        return 'if(await step('+name+', async()=>{const ok='+expr+';log(ok?"条件成立":"条件不成立");return ok})){\n'+yes.source+'\n}else{\n'+no.source+'\n}'
      }
      if(s.kind==='point'&&![s.x,s.y].every(v=>typeof v==='number'&&v>=0&&v<=100))fail('坐标范围为 0–100%')
      cost++
      const commands:Partial<Record<Kind,string>>={
        open:'await openApp('+text+')',tap:'await tap('+target+')',
        point:'await tapPoint('+Number(s.x)/100+','+Number(s.y)/100+')',
        wait:'check(await waitFor('+target+', '+ms+'), "等待超时")',
        gone:'const until=Date.now()+'+ms+';while((await readPage()).has('+target+')){const left=until-Date.now();check(left>0,"控件未消失");await sleep(Math.min(250,left))}',
        assert:'check((await readPage()).has('+target+'),"未找到控件")',
        sleep:'await sleep('+ms+')',input:'await input('+text+')',
        swipe:'await swipeUp()',down:'await swipe(0.5,0.25,0.5,0.75,250)',
        left:'await swipe(0.75,0.5,0.25,0.5,250)',right:'await swipe(0.25,0.5,0.75,0.5,250)',
        home:'await home()',back:'await back()',recent:'await pressKey("recents")',
        log:'log('+text+')',battery:'log("电量 "+(await battery()).level+"%")',end:'return true'
      }
      let body=commands[s.kind]
      if(isCreator(s.kind)){
        if(s.repeat!==1||suffix) fail('需要人工核对，请移出循环并设为单次执行')
        if(!['composeTitle','composeText','composeCheck','storeFill'].includes(s.kind)&&s.value!=='')fail('该节点不接受文字参数')
        try {
          if(s.kind==='storeFocus'||s.kind==='storeFill') body=storeCommand(s.kind,s.value,parameter)
          else body=composeCommand(s.kind,s.app||'',s.value,s.seconds,parameter)
        } catch(e) { return fail((e as Error).message) }
      }
      if(!body) return fail('当前 Android 自动化不支持此动作')
      if(s.repeat>1) body='for (let i=0; i<'+s.repeat+'; i++) { '+body+' }'
      if(s.when!=='always'){
        if(s.guard!==undefined ? !validSelector(s.guard) : !s.condition.trim()) fail('请填写判断条件或重新拾取控件')
        const predicate='(await readPage()).has('+JSON.stringify(s.guard || s.condition)+')'
        body='if ('+(s.when==='absent'?'!':'')+predicate+') { '+body+' } else { log("跳过第 '+n+' 步"); return false }'
      }
      const call='await step('+name+', async () => { '+body+'; return true })'
      return s.kind==='end'?'if('+call+')return true':call
    })
    return {source:lines.join('\n'),cost}
  }
  const result=sequence(plan.steps)
  if(result.cost>64)throw Error('循环展开后单条路径不能超过 64 步')
  const source='if(typeof device!=="undefined" && device.os==="ios") throw Error("可视化流程仅支持 Android")\n'+result.source+'\nreturn true'
  if(new TextEncoder().encode(source).length>32768) throw Error('流程太长，请拆成两个流程')
  return source
}
