import { action, creatorApps, newPlan, type Action, type CreatorApp, type Plan } from './flowPlan'
import { profiles } from './flowCompose'

type Field = {
  key:string; label:string; placeholder:string; max:number
  options?:string[]; multiline?:boolean; optional?:boolean
}
type Template = { id:string; title:string; description:string; fields:Field[]; app?:CreatorApp }
const audience:Field = {key:'audience', label:'预期可见范围', placeholder:'手动核对', max:10, optional:true, options:['公开','好友','仅自己','挚友','关注者']}
const caption:Field = {key:'caption', label:'文案', placeholder:'输入自己的草稿，保留换行', max:255, multiline:true}
export function visibilityOptions(current:string) {
  const values=audience.options!
  return current && !values.includes(current) ? [...values,current] : values
}
const prepare = '先登录。可在「进入创作页」节点上传素材，运行时请在云机选好素材并进入编辑页。流程只填写空稿，发布由你确认。'

export const creatorTemplates:Template[] = [
  {id:'tiktok-album',title:'TikTok 图集草稿',app:'tiktok',description:prepare,fields:[
    {key:'title',label:'图集标题',placeholder:'有独立标题框时填写',max:80,optional:true},caption,audience
  ]},
  {id:'instagram-post',title:'Instagram 图文草稿',app:'instagram',description:prepare,fields:[caption,audience]},
  {id:'facebook-post',title:'Facebook 帖子草稿',app:'facebook',
    description:'先登录，按需在「进入创作页」节点上传素材。只填写空稿、核对可见范围，由你检查配图并发布。',fields:[caption,audience]},
  {id:'post-check',title:'发布前核对',description:'在云机上打开已编辑的帖子。仅读取当前页面，检查文案框、发布按钮与预期受众。',fields:[
    {key:'app',label:'目标应用',placeholder:'选择应用',max:24,options:Object.values(creatorApps)},audience
  ]},
  {id:'play-search',title:'Google Play 应用搜索',description:'在商店定位搜索框，填入并核对应用名。请手动提交搜索、核对开发者和安装。',fields:[
    {key:'name',label:'应用名称',placeholder:'例如 Google Maps',max:48}
  ]}
]
function blocked(value:string, reason:string, pkg?:string):Action {
  const branch = action('branch',value)
  if (pkg) branch.selector = {package:pkg}
  branch.yes = [action('log',reason),action('end')]
  return branch
}
function launch(pkg:string, label:string):Action[] {
  return [
    {...action('open',pkg),label},
    blocked('系统权限请求','请手动处理系统权限后再运行','com.android.permissioncontroller'),
    {...action('wait',label),seconds:12,selector:{package:pkg}},
    blocked('登录','请先手动登录，再继续操作')
  ]
}

// Only parameters survive into a normal editable node tree. No user-supplied
// source, target selection or local files are included in a template.
export function buildCreatorFlow(id:string, values:Record<string,string>):Plan {
  const template=creatorTemplates.find(t=>t.id===id)
  if(!template) throw Error('请选择创作流程')
  const input:Record<string,string>={}
  for(const field of template.fields){
    const value=values[field.key]??''
    if(typeof value!=='string'||(!field.optional&&!value.trim())) throw Error('请填写'+field.label)
    if(value.length>field.max)throw Error(field.label+'最多 '+field.max+' 个字符')
    if(value&&field.options&&!field.options.includes(value))throw Error('请重新选择'+field.label)
    input[field.key]=value
  }
  const plan=newPlan(template.title)
  if(id==='play-search'){
    plan.steps=[...launch('com.android.vending','Google Play'),
      blocked('服务条款','请先在云机上查看商店条款'),
      action('storeFocus'),action('storeFill',input.name.trim()),action('log','请手动提交搜索，核对开发者后再决定是否安装')]
    return plan
  }
  const app=template.app ?? (Object.keys(creatorApps) as CreatorApp[]).find(k=>creatorApps[k]===input.app)
  if(!app)throw Error('请选择目标应用')
  const pkg=profiles[app].packages[0]
  const check = {...action('composeCheck',input.audience),app}
  if(id==='post-check'){
    plan.steps=[{...action('assert',creatorApps[app]),selector:{package:pkg}},check]
    return plan
  }
  plan.steps=[...launch(pkg,creatorApps[app]),{...action('composeEntry'),app},{...action('composeWait'),app}]
  if(input.title?.trim())plan.steps.push({...action('composeTitle',input.title),app})
  plan.steps.push({...action('composeText',input.caption),app},check)
  if(app==='tiktok')plan.steps.push(action('log','请手动检查图集顺序与 AI 内容标注，再决定是否发布'))
  return plan
}
