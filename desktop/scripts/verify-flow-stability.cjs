// Run the bundled renderer with a private profile, a paired host fixture and no live device input.
const {app,BrowserWindow,ipcMain,nativeTheme,protocol,session}=require('electron')
const fs=require('node:fs'),os=require('node:os'),path=require('node:path')
const assert=require('node:assert/strict')
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'kr-still-'))
if (!app.commandLine.hasSwitch('lang')) app.commandLine.appendSwitch('lang', 'zh-CN')
app.setPath('userData',tmp)
app.setPath('sessionData',tmp)
app.dock?.hide()
app.on('quit',()=>fs.rmSync(tmp,{recursive:true,force:true}))
const ip = '0123456789abcdef0123456789abcdef.kiloray.invalid'
const ids = ['A','B'].map(n => 'KILO'+n.repeat(20))
const runs = []
ipcMain.handle('ui-test:store',()=>({hosts:[{id:'fixture',name:'测试主机',ip,port:17443}]}))
ipcMain.handle('ui-test:persist',(_,data)=>data)
async function main(){
  nativeTheme.themeSource='dark'
  session.defaultSession.webRequest.onBeforeRequest({urls:['ws://*/*','wss://*/*','https://*/*']},
    (_, done) => done({cancel:true}))
  protocol.handle('http',async request=>{
    const url = new URL(request.url)
    if(url.origin!=='http://127.0.0.1:58208' || !url.pathname.startsWith('/fixture-only/')) return Response.error()
    const route = url.pathname.slice('/fixture-only'.length)
    let data = {}
    if(route==='/v1/heartbeat') data={version:'fixture',automation_version:1}
    if(route==='/container_api/v1/get_db') data={list:ids.map((id,i)=>({
      id,db_id:id,name:'测试云机 '+(i+1),created:'fixture',width:'1080',height:'1920',state:'running'
    }))}
    if(route==='/ios_api/v1/list') data={list:[{id:'IOS'+'F'.repeat(20),name:'iOS',state:'running'}]}
    if(route==='/v1/automation'){
      const body=await request.json()
      if(body.op==='list') data={scripts:[],batches:[]}
      if(body.op==='run'){
        runs.push(body)
        data={id:body.id,name:body.name,version:'fixture',jobs:body.devices.map(device=>({device,status:'done',logs:[]}))}
      }
    }
    return Response.json({code:200,data})
  })
  const win=new BrowserWindow({width:1420,height:858,titleBarStyle:'hiddenInset',trafficLightPosition:{x:26,y:24},
    show:false,webPreferences:{backgroundThrottling:false,preload:path.join(__dirname,'ui-fixture-preload.cjs')}})
  const errors=[]
  win.webContents.on('console-message',e=>{if(e.level==='error')errors.push(e.message)})
  const evaluate=s=>win.webContents.executeJavaScript(s).catch(e=>{console.error(s.slice(0,90),errors);throw e})
  const click=label=>evaluate('document.querySelector("button[aria-label='+label+']").click()')
  await win.loadFile(path.join(__dirname,'../dist/index.html'),{hash:'/automation'})
  async function waitFor(selector){
    for(let i=0;i<100;i++){
      if(await evaluate('!!document.querySelector('+JSON.stringify(selector)+')'))return
      await new Promise(resolve=>setTimeout(resolve,50))
    }
    throw Error('Missing '+selector)
  }
  await waitFor('.modebar button')
  await evaluate('document.querySelector(".modebar [data-mode=flow]").click()')
  await waitFor('#flow-options')
  await evaluate('document.fonts.ready.then(()=>true)')
  await click('流程选项')
  await evaluate('Array.from(document.querySelectorAll("#flow-options button")).find(b=>b.textContent==="分支示例").click()')
  async function sample(frames,expectFit=true){
    const states=await evaluate(`(async()=>{
      const view=document.querySelector('.canvas'),node=view.querySelector('[data-kind=branch]')
      const values=[]
      for(let i=-10;i<${frames};i++){
        await new Promise(resolve=>requestAnimationFrame(resolve))
        if(i<0)continue
        const r=node.getBoundingClientRect()
        const pct=document.querySelector('[aria-label=适应画布]').textContent
        values.push([pct,r.x,r.y,r.width,r.height,view.scrollWidth-view.clientWidth,view.scrollHeight-view.clientHeight].join(','))
      }
      return Array.from(new Set(values))
    })()`)
    console.log(win.getContentSize().join('x'),frames,states.slice(0,5))
    assert.equal(states.length,1,'idle graph changed scale or position')
    const [zoom,,,,,dx,dy]=states[0].split(',')
    if(expectFit && zoom!=='50%')assert.deepEqual([+dx,+dy],[0,0],'unexpected canvas scrollbar')
    return zoom
  }
  await sample(90)
  const shots=path.join(__dirname,'../artifacts/apple-design')
  fs.mkdirSync(shots,{recursive:true})
  const shot=async name=>fs.writeFileSync(path.join(shots,name+'.png'),(await win.webContents.capturePage()).resize({width:1080}).toPNG())
  await shot('workflow-vertical')
  for(const h of [856,857,859,860,900,720,858]){
    win.setContentSize(1420,h)
    await sample(15)
  }
  await evaluate(`document.querySelector('[data-kind="sleep"] .edit').click()`)
  await waitFor('[aria-label=执行条件]')
  await evaluate(`(()=>{
    const guard = document.querySelector('[aria-label=执行条件]')
    guard.value='seen'
    guard.dispatchEvent(new Event('change',{bubbles:true}))
  })()`)
  await waitFor('[aria-label=条件文字]')
  await evaluate(`(()=>{
    const field=document.querySelector('[aria-label=条件文字]')
    field.value='设置'
    field.dispatchEvent(new Event('input',{bubbles:true}))
    document.querySelector('.node-options .primary').click()
  })()`)
  await sample(10)
  await click('放大画布')
  const manual=await sample(25,false)
  await click('节点库')
  assert.equal(await sample(20,false),manual,'manual zoom reset')
  await click('关闭节点库')
  await click('适应画布')
  await sample(25)
  await click('横向布局')
  await sample(40)
  await shot('workflow-horizontal')
  await click('实时画面')
  await sample(30)
  await click('全屏编辑')
  await sample(35)
  await click('退出全屏编辑')
  await click('选择云机')
  await waitFor('.flow-targets .target input')
  // Both platforms now appear in this picker. Limit select-all to the two matching fixtures.
  assert.equal(await evaluate('document.querySelectorAll(".flow-targets .target input").length'),3)
  await evaluate(`(()=>{
    const search=document.querySelector('.flow-targets input[type=search]')
    search.value='测试云机'
    search.dispatchEvent(new Event('input',{bubbles:true}))
  })()`)
  assert.equal(await evaluate('document.querySelectorAll(".flow-targets .target input").length'),2)
  await evaluate('document.querySelector(".flow-targets .bar button").click()')
  await evaluate('document.querySelector(".flow-targets .primary").click()')
  await evaluate('document.querySelector(".flow-bar footer button").click()')
  await waitFor('.flow-targets .primary')
  assert.equal(runs.length,0,'device selection must not execute a flow')
  await evaluate('document.querySelector(".flow-targets .primary").click()')
  await waitFor('.studio .results')
  assert.equal(runs.length,1)
  assert.deepEqual(runs[0].devices,ids)
  assert.match(runs[0].source,/await battery/)
  assert.match(runs[0].source,/has\("设置"\)/)
  assert.deepEqual(runs[0].params,{})
  await evaluate('document.querySelector(".modebar [data-mode=script]").click()')
  await waitFor('.studio .cm-content')
  await evaluate('document.querySelector(".modebar [data-mode=flow]").click()')
  await waitFor('[data-kind=branch]')
  assert.ok(await evaluate('document.querySelector(".flow-bar .chips").textContent.includes("2 台")'))
  assert.deepEqual(errors,[])
  console.log('Verified Android-only two-device selection, explicit confirmation, branch, guard and persistence')

  // Round-trip an actual download through Chromium's file input. Only the
  // disposable profile and fixtures above are available to this renderer.
  const stored=()=>evaluate('JSON.parse(localStorage.getItem("kiloray.guided.v1"))')
  const original=await stored()
  const active=original.plans.find(plan=>plan.id===original.active)
  assert.equal(active.targets.length,2)
  const openMenu=async()=>{
    await click('模板')
    await waitFor('#flow-templates:popover-open')
  }
  const confirm=()=>evaluate('document.querySelector("[data-flow-create]").click()')
  await openMenu()
  const filename=path.join(tmp,'branch.flow.json')
  const downloaded=new Promise((resolve,reject)=>{
    const timeout=setTimeout(()=>reject(Error('Flow export timed out')),6000)
    session.defaultSession.once('will-download',(_,item)=>{
      item.setSavePath(filename)
      item.once('done',(_,state)=>{
        clearTimeout(timeout)
        if(state==='completed')resolve()
        else reject(Error('Flow export '+state))
      })
    })
  })
  await evaluate('document.querySelector("[data-flow-export]").click()')
  await downloaded
  const bytes=fs.readFileSync(filename,'utf8')
  const portable=JSON.parse(bytes)
  assert.equal(portable.format,'kiloray.flow/1')
  assert.equal(portable.title,active.title)
  assert.equal(portable.horizontal,true)
  assert.doesNotMatch(bytes,/"id"|"targets"|"source"|测试云机|kiloray\.invalid/)
  for(const id of ids)assert.ok(!bytes.includes(id))
  assert.deepEqual(await stored(),original)
  await openMenu()
  const templates=await evaluate('Array.from(document.querySelectorAll("[data-flow-template]"),b=>b.textContent.trim())')
  assert.ok(templates.length>=6)
  await evaluate('document.querySelector("[data-flow-template]").click()')
  await waitFor('.flow-template-preview [data-flow-create]')
  assert.equal(await evaluate('document.querySelector(".flow-template-preview .modal-head span").textContent'),templates[0])
  await click('关闭模板预览')
  assert.deepEqual(await stored(),original,'cancel changed local plans')
  await openMenu()
  await evaluate('document.querySelector("[data-flow-template]").click()')
  await waitFor('[data-flow-create]')
  await confirm()
  const selected=await stored()
  assert.deepEqual(selected.plans.slice(0,-1),original.plans)
  assert.equal(selected.plans.at(-1).title,templates[0])
  assert.deepEqual(selected.plans.at(-1).targets,[])
  const dev=win.webContents.debugger
  dev.attach('1.3')
  async function chooseFile(data){
    fs.writeFileSync(filename,JSON.stringify(data))
    const {root}=await dev.sendCommand('DOM.getDocument')
    const {nodeId}=await dev.sendCommand('DOM.querySelector',{nodeId:root.nodeId,selector:'input[data-flow-import]'})
    await dev.sendCommand('DOM.setFileInputFiles',{nodeId,files:[filename]})
    await waitFor('.flow-template-preview')
  }
  try{
    // Simulate an old file carrying local identifiers and device bindings.
    await chooseFile({...portable,id:active.id,targets:active.targets,steps:active.steps})
    await waitFor('[data-flow-create]')
    assert.deepEqual(await stored(),selected,'file preview changed local plans')
    const text=await evaluate('document.querySelector(".flow-template-preview ol").textContent')
    assert.match(text,/电量至少 30%/)
    assert.match(text,/不成立/)
    assert.match(text,/控件出现 · 设置/)
    await evaluate('Promise.all(document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).map(a=>a.finished.catch(()=>{}))).then(()=>true)')
    await shot('workflow-template-preview')
    await confirm()
    const imported=await stored()
    assert.deepEqual(imported.plans.slice(0,-1),selected.plans)
    const last=imported.plans.at(-1)
    assert.equal(last.id,imported.active)
    assert.notEqual(last.id,active.id)
    assert.notEqual(last.title,active.title)
    assert.deepEqual(last.targets,[])
    assert.deepEqual(JSON.parse(JSON.stringify(last.steps,(key,value)=>key==='id'?undefined:value)),portable.steps)
    assert.equal(await evaluate('document.querySelector(".flow-bar footer button").disabled'),true)
    for(const bad of [{...portable,source:'home()'},{...portable,steps:[{...portable.steps[0],kind:'script'}]},{...portable,steps:[]}]){
      await chooseFile(bad)
      await waitFor('.flow-template-preview [role=alert]')
      assert.equal(await evaluate('document.querySelector("[data-flow-create]")===null'),true)
      await click('关闭模板预览')
      assert.deepEqual(await stored(),imported)
    }
  }finally{dev.detach()}
  await openMenu()
  await evaluate('document.querySelector("[data-creator-template=tiktok-album]").click()')
  await waitFor('[data-creator-preview]:disabled')
  await evaluate(`(()=>{
    const area=document.querySelector('.flow-template-preview textarea')
    area.value='春天的第一张照片'
    area.dispatchEvent(new Event('input',{bubbles:true}))
    document.querySelector('[data-creator-preview]').focus()
  })()`)
  await waitFor('[data-creator-preview]:enabled')
  await evaluate('Promise.all(document.querySelector(".flow-template-preview").parentElement.getAnimations({subtree:true}).map(a=>a.finished.catch(()=>{}))).then(()=>true)')
  await evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))')
  await shot('workflow-creator')
  await evaluate('document.querySelector("[data-creator-preview]").click()')
  await waitFor('[data-flow-create]')
  assert.equal(await evaluate("document.querySelector('.flow-template-preview ol').textContent.includes('春天的第一张照片')"),true)
  await confirm()
  await waitFor('[data-kind=composeText]')
  const creator=(await stored()).plans.at(-1)
  assert.deepEqual(creator.targets,[])
  assert.equal(creator.steps.find(s=>s.kind==='composeText').value,'春天的第一张照片')
  await evaluate('document.querySelector("[data-kind=composeEntry] button.edit").click()')
  await waitFor('.media[aria-label="准备素材"]')
  await click('关闭节点编辑')
  await evaluate('document.querySelector("[data-kind=composeText] button.edit").click()')
  await waitFor('.node-options textarea')
  assert.equal(await evaluate('document.querySelector(".node-options textarea").value'), '春天的第一张照片')
  await click('关闭节点编辑')
  assert.equal(runs.length,1,'template actions must never submit a run')
  assert.deepEqual(errors,[])
  console.log('Verified template selection, local file export and import, preview, target isolation and invalid files')
}
app.whenReady().then(main).then(()=>app.exit(0),e=>{console.error(e);app.exit(1)})
