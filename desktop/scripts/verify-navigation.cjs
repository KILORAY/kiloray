// Exercise a running window after a rebuild replaces the files on disk.
// Use a disposable bundle copy and intercept all requests to the sample host.
const { app, BrowserWindow, ipcMain, protocol, session } = require('electron')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-nav-'))
const dist = path.join(temp, 'dist')
app.commandLine.appendSwitch('lang', 'zh-CN')
app.setPath('userData', temp)
app.setPath('sessionData', temp)
app.dock?.hide()
app.on('quit', () => fs.rmSync(temp, {recursive:true, force:true}))
ipcMain.handle('store:get', () => ({
  hosts:[{ id:'example', ip:'fixture.invalid', port:18182, name:'测试主机' }],
  settings:{discoverLan:false}
}))
ipcMain.handle('store:set', (_,data) => data)
ipcMain.handle('services:local', () => ({ available:false }))
ipcMain.handle('host:discover', () => [])
ipcMain.on('remote:base', event => { event.returnValue = null })
const sleep = ms => new Promise(resolve => setTimeout(resolve,ms))
async function run() {
  fs.cpSync(process.env.KILORAY_TEST_DIST || path.resolve(__dirname,'../dist'), dist, {recursive:true})
  protocol.handle('http', request => {
    assert.equal(new URL(request.url).hostname,'fixture.invalid')
    return Response.json({code:200, data:{list:[]}})
  })
  session.defaultSession.webRequest.onBeforeRequest({urls:['https://*/*','ws://*/*','wss://*/*']}, (_,done)=>done({cancel:true}))
  const win = new BrowserWindow({show:false,width:1420,height:862,
    ...(process.platform === 'darwin' ? { titleBarStyle:'hiddenInset', trafficLightPosition:{ x:26, y:24 } } : {}),
    webPreferences:{preload:path.join(__dirname,'../electron/preload.cjs'),backgroundThrottling:false}})
  const errors = []
  win.webContents.on('console-message',e=>{if(e.level==='error') errors.push(e.message)})
  const evaluate = s => win.webContents.executeJavaScript(s)
  const current = () => evaluate('document.querySelector(".nav-item.active")?.hash')
  async function waitForPage(route, selector) {
    for (let i=0; i<100; i++) {
      if (await current()==='#/'+route && await evaluate('!!document.querySelector("#main-content '+selector+'")')) return
      await sleep(20)
    }
    throw Error('Expected '+route+', still on '+await current()+' '+errors.slice(-4).join(' ').slice(0,480))
  }
  async function click(route,selector) {
    const point = await evaluate(`(() => {
      const el=document.querySelector('.nav-item[href="#/${route}"]')
      el.scrollIntoView({block:"nearest"})
      const r=el.getBoundingClientRect(), x=Math.floor(r.left+r.width/2), y=Math.floor(r.top+r.height/2)
      return { x,y, reachable:el.contains(document.elementFromPoint(x,y)) && !el.closest('[inert]') }
    })()`)
    assert.ok(point.reachable,'Blocked navigation: '+route)
    const {x,y} = point
    win.webContents.sendInputEvent({type:'mouseMove',x,y})
    for(const type of ['mouseDown','mouseUp']) win.webContents.sendInputEvent({type,x,y,button:'left',clickCount:1})
    await waitForPage(route,selector)
  }
  await win.loadFile(path.join(dist,'index.html'),{hash:'/image'})
  await waitForPage('image','.resource-list')
  if (process.platform === 'darwin') {
    const { x, y } = win.getWindowButtonPosition()
    const toggle = () => evaluate('document.querySelector(".topbar-left button").click()')
    const rect = selector => evaluate(`document.querySelector('${selector}').getBoundingClientRect().toJSON()`)
    for (const zoom of [0.8, 1]) {
      win.webContents.setZoomFactor(zoom)
      await evaluate(`new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))`)
      assert.ok(Math.abs(await evaluate('innerWidth') * zoom - win.getContentBounds().width) < 1)
      const sidebar = await rect('.sidebar')
      assert.ok(x - sidebar.left * zoom >= 14 && y - sidebar.top * zoom >= 14)
      assert.ok((await rect('.brand-logo')).top * zoom >= y + 24)
      await toggle()
      const button = await rect('.topbar-left button')
      assert.ok(button.left * zoom >= x + 60 + 14)
      assert.ok(Math.abs((button.top + button.height / 2) * zoom - (y + 7)) < 1)
      await toggle()
    }
  }
  // A new release only contains its own hashed files.
  fs.renameSync(path.join(dist,'assets'), path.join(temp,'previous-assets'))
  const routes = [
    ['host','.host-card'], ['cloud','.cloud-layout'], ['adi','[aria-label=搜索机型或品牌]'], ['proxy','.guest-network'],
    ['backups','[aria-label=备份主机]'], ['automation','.automation .modebar'], ['general','.settings-form'], ['image','.resource-list']
  ]
  for (let i=0; i<5; i++) for (const route of routes) await click(...route)
  await click(...routes[0])
  assert.deepEqual(errors,[])
  console.log('PASS: 41 sidebar clicks after asset replacement, including Image → Host')
}
app.whenReady().then(run).then(()=>app.exit(0), err=>{console.error(err);app.exit(1)})
