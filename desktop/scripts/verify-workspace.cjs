// Offline renderer QA. All hosts and cards are synthetic, no server is contacted.
const { app, BrowserWindow, ipcMain, protocol, nativeTheme, session } = require('electron')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-pages-'))
const dist = process.env.KILORAY_TEST_DIST || path.resolve(__dirname, '../dist')
const output = process.env.KILORAY_SHOTS || path.resolve(__dirname,'../artifacts/apple-design/workspace')
app.commandLine.appendSwitch('lang','zh-CN')
app.setPath('userData',temp)
app.setPath('sessionData',temp)
app.dock?.hide()
app.on('quit',()=>fs.rmSync(temp,{recursive:true,force:true}))
const hosts = ['工作室','设计室','旧版主机'].map((name,i)=>({id:'demo'+i,name,ip:'fixture.invalid',port:18182+i}))
const devices = ['开发测试 · 01','开发测试 · 02','应用预览 · 03','应用预览 · 04','备用设备 · 05'].map((name,i)=>({
  id:'KILO'+String(i).padStart(20,'0'),db_id:'KILO'+String(i).padStart(20,'0'),name,state:'stopped',image:'test',model:'Pixel 9',aosp_version:'16',width:480,height:854,adb_port:31000+i
}))
const ios = devices.map((d,i)=>({...d,id:'IOS'+d.id.slice(4), name:'iPhone · 0'+(i+1),width:0,height:0,state:'stopped', device:i%2?'iPhone15,2':'iPhone16,1', memory:4096,cpus:2,refresh:60}))
ipcMain.handle('store:get',()=>({ hosts,settings:{discoverLan:false} }))
ipcMain.handle('store:set',(_,data)=>data)
ipcMain.handle('services:local',()=>({available:false}))
ipcMain.handle('host:discover',()=>[])
ipcMain.on('remote:base',e=>{e.returnValue=null})
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms))
async function run(){
  fs.mkdirSync(output,{recursive:true})
  const errors=[]
  protocol.handle('http',async request=>{
    const url=new URL(request.url)
    if (url.hostname!=='fixture.invalid') return Response.error()
    const headers={'Access-Control-Allow-Origin':'*','Access-Control-Allow-Headers':'*'}
    if (request.method==='OPTIONS') return new Response(null,{headers})
    if (url.port==='18184' && url.pathname.startsWith('/ios_api/')) return Response.json({code:501},{headers})
    const data={
      '/v1/heartbeat': {version:'test',docker_status:true},
      '/container_api/v1/get_db': {list:url.port==='18182'?devices:[]},
      '/ios_api/v1/list':{list:url.port==='18183'?ios:[]},
      '/ios_api/v1/capabilities':{supported:true,architecture:'arm64',devices:['iPhone15,2','iPhone16,1']},
    }[url.pathname] || {list:[]}
    return Response.json({code:200,data},{headers:{'Access-Control-Allow-Origin':'*','Access-Control-Allow-Headers':'*'}})
  })
  session.defaultSession.webRequest.onBeforeRequest({urls:['https://*/*','ws://*/*','wss://*/*']},(_,cb)=>cb({cancel:true}))
  nativeTheme.themeSource='light'
  const createWindow=()=>new BrowserWindow({show:false,width:1200,height:780,
    ...(process.platform==='darwin'?{titleBarStyle:'hiddenInset',trafficLightPosition:{x:26,y:24}}:{}),
    webPreferences:{preload:path.resolve(__dirname,'../electron/preload.cjs'),backgroundThrottling:false}})
  let win=createWindow()
  win.webContents.on('console-message',e=>{if(e.level==='error') errors.push(e.message.slice(0,180))})
  const read=s=>win.webContents.executeJavaScript(s)
  async function wait(test){
    for(let i=0;i<80;i++){if(await read(test))return;await delay(40)}
    console.error(await read("({hash:location.hash,body:document.body.innerText.slice(0,240),hosts:document.querySelectorAll('.host-filter-label').length,cards:document.querySelectorAll('.phone-card').length})"))
    throw new Error(test+' '+errors.slice(-3))
  }
  async function go(route){
    await read('location.hash="/'+route+'"')
    await wait("location.hash==='#/"+route+"' && !!document.querySelector('#main-content > *')")
    await delay(280)
  }
  const click=sel=>read('document.querySelector('+JSON.stringify(sel)+').click()')
  async function shot(name){
    await delay(215)
    const im=await win.webContents.capturePage()
    fs.writeFileSync(path.join(output,name+'.png'),im.resize({width:Math.min(1200,win.getContentSize()[0])}).toPNG())
    const overflow=await read("Array.from(document.querySelectorAll('.page,.page-head,.resource-tools,.topbar,.modebar,.resource-list,.nav')).filter(n=>n.scrollWidth>n.clientWidth+1 && n.clientWidth).map(n=>n.className+' +'+(n.scrollWidth-n.clientWidth))")
    console.log(name, overflow)
    assert.deepEqual(overflow,[])
  }
  await win.loadFile(path.join(dist,'index.html'),{hash:'/cloud'})
  await wait("!!document.querySelector('.nav-item')")
  await delay(380)
  const key=k=>read('document.activeElement.dispatchEvent(new KeyboardEvent("keydown",{key:'+JSON.stringify(k)+',bubbles:true,cancelable:true}))')
  const input=(sel,value)=>read('(()=>{const el=document.querySelector('+JSON.stringify(sel)+');el.value='+JSON.stringify(value)+'; el.dispatchEvent(new Event("input",{bubbles:true}))})()')
  await wait("document.querySelectorAll('.phone-card').length===5 && document.querySelectorAll('.host-filter-label').length===3")
  const android = '#cloud-systems [data-mode=android]', apple = '#cloud-systems [data-mode=ios]'
  const size = '.zoom-box input'
  await wait("document.querySelector('#cloud-systems [data-mode=android]').ariaPressed==='true'")
  assert.equal(await read("document.querySelectorAll('#cloud-systems button').length"),2)
  assert.equal(await read("!!document.querySelector('.nav-item[href=\"#/ios\"]')"),false)
  await shot('cloud')
  await input(size,'170')
  await click('.phone-card input')
  await click(apple)
  await wait("document.querySelector('.card-top')?.innerText.includes('iPhone') && !document.querySelector('.checked')")
  await wait("document.querySelectorAll('.phone-card').length===5 && document.querySelector('.zoom-box input').value!=='170'")
  assert.equal(await read("!!document.querySelector('[aria-label=实时预览]')"),false)
  await shot('cloud-ios')
  await click('.phone-card input')
  await wait("!!document.querySelector('[aria-label=快照与恢复]')")
  await click('.clear-selection')
  await input(size,'140')
  await click('[aria-label=列表视图]')
  await wait("document.querySelector('.grid-scroll tbody')?.innerText.includes('iPhone') && !document.querySelector('thead').innerText.includes('ADB')")
  await click('[aria-label=新建云机]')
  await wait("document.querySelector('.os-switch [aria-selected=true]')?.innerText==='iOS'")
  await key('Escape')
  await wait("!document.querySelector('.modal-backdrop')")
  await click(android)
  await wait("document.querySelector('.zoom-box input')?.value==='170' && !document.querySelector('.checked')")
  await click('[aria-label=自动适配]')
  await click(apple)
  await wait("!!document.querySelector('.grid-scroll table')")
  await click('[aria-label=网格视图]')
  await wait("document.querySelector('.zoom-box input')?.value==='140'")
  await click('[aria-label=自动适配]')
  await click(android)
  await wait("!!document.querySelector('[aria-label=实时预览]')")
  await click('.task-btn')
  await shot('tasks')
  await key('Escape')
  await wait("!document.querySelector('#task-center')")
  await click('.cmd-btn')
  await wait("!!document.querySelector('.cmd-input-wrap input')")
  await input('.cmd-input-wrap input','代理管理')
  await key('Enter')
  await wait("!!document.querySelector('.guest-network')")
  nativeTheme.themeSource='dark'
  win.setContentSize(960,650)
  await read("location.hash='/ios'")
  await wait("location.hash==='#/cloud?os=ios' && document.querySelector('#cloud-systems [data-mode=ios]')?.ariaPressed==='true'")
  await wait("document.querySelectorAll('.phone-card').length===5")
  await shot('cloud-ios-dark')
  await go('backups');await shot('backup-dark')
  await click('.cmd-btn')
  await shot('palette')
  await key('Escape')
  assert.deepEqual(errors,[])
  console.log('PASS cloud platforms, task center, navigation and layouts')
}
app.whenReady().then(run).then(()=>app.exit(0),err=>{console.error(err);app.exit(1)})
