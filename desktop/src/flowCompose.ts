// Inline only the selected platform and action in a named QuickJS step. Never
// serialize browser functions (bundler renaming would break captured names).
type ComposeKind = 'composeEntry' | 'composeWait' | 'composeTitle' | 'composeText' | 'composeCheck'
export const profiles = {
  tiktok: {
    dual: true,
    packages: ['com.zhiliaoapp.musically', 'com.ss.android.ugc.trill'],
    headings: ['发布', '发布设置', '发布作品', '新帖子', 'post', 'new post', 'post settings'],
    publish: ['发布', '发帖', 'post']
  },
  instagram: {
    packages: ['com.instagram.android'],
    headings: ['新帖子', '新贴文', '创建帖子', 'new post', 'create post'],
    publish: ['分享', '发布', 'share', 'post']
  },
  facebook: {
    packages: ['com.facebook.katana'],
    headings: ['创建帖子', '创建贴文', '发帖', 'create post', 'new post'],
    publish: ['发布', '发帖', 'post']
  }
}
const audiences = [
  ['公开', '所有人', '所有人可见', '公开可见', 'public', 'everyone'],
  ['好友', '朋友', '好友可见', 'friends'],
  ['仅自己', '仅自己可见', '仅限本人', 'only you', 'only me'],
  ['挚友', '密友', 'close friends'],
  ['关注者', '粉丝', 'followers']
]

// Treat the page as untrusted. A generic EditText or a post button alone
// does not identify a caption. Never match a heading against the draft itself.
const inspect = String.raw`
const norm=s=>(s||'').trim().toLowerCase(),id=n=>norm(n.resource_id).split('/').pop()
const names=n=>[norm(n.text),norm(n.content_desc)].filter(Boolean)
const has=(n,list)=>names(n).some(v=>list.includes(v))
const edit=n=>/EditText$/.test(n.class_name)||n.editable===true
const button=n=>n.clickable===true||/Button$/.test(n.class_name)
async function inspect(){
  let nodes
  try{nodes=(await readPage()).nodes}catch{throw Error('读取页面失败，请检查云机连接')}
  check(nodes.length&&nodes.length<900&&profile.packages.includes(nodes[0].package)&&nodes.every(n=>n.package===nodes[0].package),'请打开目标应用并处理权限弹窗或其他遮挡')
  check(!nodes.some(n=>n.password||/Dialog|WebView|Password/.test(n.class_name)),'请手动处理弹窗或网页提示后重试')
  const controls=nodes.filter(n=>!edit(n)),fields=nodes.filter(edit)
  check(!controls.some(n=>names(n).some(v=>/^(请先登录|请登录|请先授权|允许访问|log in to |sign in to |please log in|please sign in|allow access)/.test(v))||has(n,['登录','登入','请登录','请先登录','注册','login','log in','sign in','sign up','允许','拒绝','allow','deny','未完成','上传失败','upload failed','未保存的更改','unsaved changes'])),'请先手动处理登录、权限或未完成的提示')
  check(!nodes.some(n=>edit(n)&&(/comment|reply|chat|direct_message|password|search|inbox/.test(id(n))
    ||/^(评论|写评论|添加评论|回复|私信|消息|发送|分享|发布|comment|write a comment|add a comment|reply|message|send|publish|share)/.test(norm(n.content_desc)))
    ||(!edit(n)||n.content_desc)&&has(n,['发送','私聊','私信','send','chat','direct messages','写评论','添加评论','write a comment','add a comment','回复','reply'])
    ||!button(n)&&!edit(n)&&has(n,['评论','comments'])),'检测到评论、私聊或其他输入界面，请返回图文创作页')
  const heading=controls.some(n=>!button(n)&&has(n,profile.headings))
  const publish=controls.filter(n=>button(n)&&has(n,profile.publish))
  const titles=fields.filter(n=>/(^|_)title(_|$|edit|input)/.test(id(n))||/^(标题|添加标题|添加吸引人的标题|title|add a (catchy )?title)[. …]*$/.test(norm(n.content_desc)))
  const captions=fields.filter(n=>/caption|description|post_text|post_content|status_text/.test(id(n))||(!titles.includes(n)&&/composer/.test(id(n)))
    ||/^(写下说明|添加说明|添加描述|配文|文案|write a caption|add a caption|add a description|what.s on your mind)[. …?？]*$/.test(norm(n.content_desc)))
  const field=captions[0],title=titles[0]
  const composer=heading&&publish.length===1&&captions.length===1&&field!==title&&titles.length<2
    &&(title?profile.dual&&fields.length===2:fields.length===1)
    &&fields.every(n=>n.enabled===true&&n.password!==true&&/EditText$/.test(n.class_name)
      &&!/location|message|send|share|publish|submit/.test(id(n))&&typeof n.text==='string')
  return {controls,fields,field,title,composer,heading,publish}
}
`

// The Android adapter finds the same unique control again at tap time.
const selectNode = String.raw`
async function selectNode(n){
  const sel={package:n.package,class_name:n.class_name,resource_id:n.resource_id,text:n.text,content_desc:n.content_desc,clickable:true,enabled:true}
  check(n.clickable===true&&n.enabled===true,'目标控件不可用，请手动打开后重试')
  try{await tap(sel)}catch{throw Error('控件已变化或无法唯一定位，请检查当前页面')}
}
`

const entry = String.raw`
function ready(s){
  const album=s.controls.some(n=>has(n,['相册','最近项目','最近','选择照片','选择素材','图库','gallery','recents','albums','select photos','select media']))
  const next=s.controls.some(n=>button(n)&&has(n,['下一步','next','继续','continue']))
  return s.composer||(album&&next&&!s.fields.length&&!s.publish.length)
}
const s=await inspect()
if(!ready(s)){
  const conflict=s.controls.some(n=>button(n)&&has(n,['发布','发帖','分享','分享帖子','立即发布','publish','post','share','share now','send now']))
  check(!s.fields.length&&!s.publish.length&&!s.heading&&!conflict,'当前页面可能正在编辑，请手动进入图文创作页')
  const candidates=s.controls.filter(n=>{
    const labels=names(n)
    return button(n)&&labels.length&&labels.every(v=>
      ['创建帖子','创建贴文','创作','新帖子','新贴文','create post','create a post','create new post','new post'].includes(v)
      ||(['创建','create'].includes(v)&&/create_post|new_post|create_button/.test(id(n))))
      &&!/publish|send|share|submit|comment|reply|message|story|reel|^post_button/.test(id(n))
  })
  check(candidates.length===1,'未找到唯一的图文创作入口，请手动打开创作页')
  await selectNode(candidates[0])
  let arrived=false
  for(let i=0;i<3&&!arrived;i++){await sleep(450);arrived=ready(await inspect())}
  check(arrived,'未确认进入图文创作或相册选择页，请手动检查')
}
log('已识别创作或选图界面，请手动确认素材')
`

const draft = String.raw`
async function draft(){
  const s=await inspect()
  check(s.composer,'无法确认图文创作页和唯一文案框，请手动核对')
  return s
}
`

const wait = String.raw`
const end=Date.now()+ms,rounds=Math.ceil(ms/700)
let ready=false
for(let i=0;i<=rounds;i++){
  const s=await inspect()
  if(s.composer){ready=true;break}
  const left=end-Date.now()
  if(left<=0||i===rounds)break
  await sleep(Math.min(700,left))
}
check(ready,'等待创作页超时，请手动选择素材并进入图文编辑页')
log('已识别图文创作页')
`

const write = String.raw`
async function target(focusing=false){
  const s=await draft(),f=s[key]
  check(f,'请确认当前发布页同时有标题框和文案框')
  if(focusing)check(!s.fields.some(n=>n!==f&&n.focused===true),'其他输入框已获得焦点，请手动核对')
  return f
}
const first=await target()
if(first.text===wanted){
  log(name+'已存在，未重复填写')
}else{
  check(first.text==='',name+'框已有其他内容，请手动核对，未覆盖原稿')
  await selectNode(first)
  await sleep(300)
  const n=await target(true)
  check(n.package===first.package&&n.class_name===first.class_name&&n.resource_id===first.resource_id&&n.focused!==false&&n.clickable===true,name+'框已变化或未获得焦点，请手动核对')
  if(n.text!==wanted){
    check(n.text==='','草稿内容已变化，未写入'+name)
    try{await input(wanted)}catch{throw Error('填写状态未确认，请手动核对'+name)}
    await sleep(400)
    const after=await target()
    check(after.resource_id===first.resource_id&&after.package===first.package&&after.text===wanted,name+'读回不一致，请手动核对，不会自动重填')
  }
  log('已核对'+name+'，请手动确认最终内容')
}
`

const verify = String.raw`
const {controls,publish}=await draft()
check(publish[0].enabled===true,'发布按钮不可用，请手动检查必填项和素材状态')
if(expected<0){
  log('请手动核对文案、素材和可见范围，再决定是否发布')
}else{
  const found=new Set()
  for(const n of controls){
    for(const label of names(n)){
      const m=/^(?:可见范围|受众|谁可以查看此帖子|audience|visibility|who can view this post)\s*[:：,，]\s*(.+)$/.exec(label)
      if(n.enabled&&(/audience|visibility|privacy|who_can_see/.test(id(n))||(m&&button(n)))){
        found.add(groups.findIndex(g=>g.includes(m?m[1]:label)))
      }
    }
  }
  check(found.size===1&&!found.has(-1),'无法唯一确认可见范围，请手动核对受众')
  check(found.has(expected),'可见范围与预期不一致，请手动核对')
  log('可见范围与预期一致，请手动核对素材和文案，再决定是否发布')
}
`

export function composeCommand(kind: ComposeKind, app: string, value: string, seconds = 60, parameter?: string): string {
  if (typeof app !== 'string' || !Object.hasOwn(profiles, app)) throw Error('请选择支持的图文平台')
  if (typeof value !== 'string') throw Error('请填写文字')
  const base = 'const profile=' + JSON.stringify(profiles[app as keyof typeof profiles]) + inspect
  switch (kind) {
    case 'composeEntry':
      return base + selectNode + entry
    case 'composeWait':
      if (!Number.isFinite(seconds) || seconds < 0.1 || seconds > 60) throw Error('等待时间为 0.1–60 秒')
      return base + 'const ms=' + Math.round(seconds * 1000) + wait
    case 'composeTitle':
    case 'composeText': {
      const title = kind === 'composeTitle'
      if (title && app !== 'tiktok') throw Error('仅 TikTok 支持单独填写标题')
      if (title && (!value.trim() || value.length > 80 || /[\r\n\u2028\u2029]/.test(value)))
        throw Error('请输入单行标题，最多 80 个字符，部分表情占两个字符')
      // PageReader truncates at 256 UTF-16 units. Never rely on a partial match.
      if (!value.trim() || value.length >= 256 || /[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]/u.test(value))
        throw Error('请输入文案，最多 255 个字符，部分表情占两个字符')
      const literal = JSON.stringify(value).replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029')
      const field = title ? 'const key="title",name="标题",' : 'const key="field",name="文案",'
      return base + selectNode + draft + field + 'wanted=' + (parameter ? 'params[' + JSON.stringify(parameter) + ']' : literal) + write
    }
    case 'composeCheck': {
      const label = value.trim().toLowerCase()
      const expected = audiences.findIndex(group => group.includes(label))
      if (label && expected < 0) throw Error('可见范围请填公开、好友、仅自己、挚友或关注者，留空则手动核对')
      return base + draft + 'const groups=' + JSON.stringify(audiences) + ',expected=' + expected + verify
    }
    default:
      throw Error('不支持的图文操作')
  }
}
