// Explicit opt-in. Submits the built-in read-only battery script on two named QA devices.
// The server retains its version and batch history. Pairing code only via stdin.
const { app, BrowserWindow, ipcMain, Menu } = require('electron')
const fs = require('node:fs'),
  os = require('node:os'),
  path = require('node:path')
if(!process.argv.includes('--lan-scan'))require('electron').ipcMain.handle('host:discover',()=>[])
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kr-auto-'))
app.setPath('userData', tmp)
app.setPath('sessionData', tmp)
app.on('quit', () => fs.rmSync(tmp, { recursive: true, force: true }))
app.on('window-all-closed', () => {})
const root = path.resolve(__dirname, '../artifacts/KILORAY.app/Contents/Resources/app')
const electronDir = path.join(root, 'electron')
const html = path.join(root, 'dist/index.html')
const report = { errors: [] }
let wall,
  phone,
  connection,
  phase = 'init'
const evaluate = (win, src) => win.webContents.executeJavaScript(src)
const waitFor = async (win, src, timeout = 18000) => {
  const end = Date.now() + timeout
  while (Date.now() < end) {
    if (await evaluate(win, '!!(' + src + ')')) return true
    await new Promise((r) => setTimeout(r, 220))
  }
  return false
}
async function test() {
  const ids = process.argv.filter((i) => /^KILO[A-F0-9]{20}$/.test(i))
  const smoke = process.argv.includes('--app-smoke')
  const previewOnly = smoke || process.argv.includes('--inspect-only')
  if ((previewOnly ? ids.length !== 1 : ids.length !== 2 || ids[0] === ids[1]) || !process.argv.includes('--paired-live'))
    throw Error('2 QA IDs required')
  connection = await require('./verify-paired-live.cjs').pair({
    html,
    electronDir,
    report,
    waitFor,
    evaluate,
    stage: (s) => (phase = s),
    getWall: () => wall,
    getPhone: () => phone,
  })
  phase = 'inventory'
  const inv = await fetch(connection.root + '/container_api/v1/get_db', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{}',
  }).then((r) => r.json())
  const rows = inv.data.list
  const names = ids.map((id) => rows.find((r) => r.db_id === id && r.state === 'running')?.name)
  if (!previewOnly && !names.every((n) => /^KILORAY-QA-[0-9-]+$/.test(n) && rows.filter((r) => r.name === n).length === 1))
    throw Error('target')
  wall = new BrowserWindow({
    width: 1300,
    height: 940,
    show: false,
    webPreferences: {
      preload: path.join(electronDir, 'preload.cjs'),
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      backgroundThrottling: false,
      webSecurity: false,
    },
  })
  wall.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  const ui = (s) => evaluate(wall, s)
  const need = async (s, t) => {
    if (!(await waitFor(wall, s, t))) {
      if(smoke && phase.includes('completion')) {
        report.diagnostic=await ui('[document.querySelector(".cm-content").innerText.slice(0,75),document.querySelectorAll(".cm-tooltip-autocomplete li").length,document.querySelector(".code .status span:last-child").innerText]')
      }
      throw Error(phase)
    }
  }
  if (previewOnly) {
    if (!names[0] || !rows.find(r => r.db_id === ids[0])?.tcp_port) throw Error('missing preview device')
    if (smoke) return appSmoke(ui, need, ids[0])
    return inspectOnly(ui, need, ids[0])
  }
  phase = 'studio'
  await wall.loadFile(html, { hash: '/automation' })
  await need('document.querySelector(".modebar button")')
  await ui('document.querySelector(".modebar button").click()')
  phase = 'devices'
  await need('document.querySelector(".studio .runbar button:nth-of-type(2):enabled")')
  await ui('document.querySelector(".studio .runbar button:nth-of-type(2)").click()')
  await need('document.querySelectorAll(".sheet .device").length>=2')
  for (const name of names) {
    await ui('Array.from(document.querySelectorAll(".sheet .device label")).find(l=>l.textContent.trim()===' +
      JSON.stringify(name) + ').querySelector("input").click()')
  }
  phase = 'checked'
  await need(
    'document.querySelectorAll(".sheet .device input:checked").length===2 && document.querySelector(".studio .cm-content").innerText.includes("await battery()")',
  )
  phase = 'override'
  await ui(
    '(()=>{const i=document.querySelector(".device .mono");i.value=JSON.stringify({min:101});i.dispatchEvent(new Event("input",{bubbles:true}))})()',
  )
  phase = 'submit'
  await ui('document.querySelector(".sheet button.primary").click()')
  await need('document.querySelectorAll(".results details").length===2')
  phase = 'results'
  await need(
    'Array.from(document.querySelectorAll(".results summary")).every(e=>e.textContent.includes("完成"))',
    45000,
  )
  report.split = await ui(
    'document.querySelector(".results").textContent.includes("电量偏低") && document.querySelector(".results").textContent.includes("正常")',
  )
  phase = 'inspect'
  await ui('(()=>{const s=document.querySelector("[aria-label=试跑云机]");s.value=Array.from(s.options).find(o=>o.value.endsWith(' + JSON.stringify(ids[0]) + ')).value;s.dispatchEvent(new Event("change"))})()')
  await ui(
    'Array.from(document.querySelectorAll(".studio button")).find(b=>b.textContent.includes("拾取控件")).click()',
  )
  await need(
    'document.querySelector(".preview img")?.naturalWidth>0 && document.querySelector(".screen-tools .node")',
  )
  report.nodes = await ui('document.querySelectorAll(".screen-tools .node").length')
  report.success = report.paired && report.split && report.nodes > 0 && !report.errors.length
}
// Only the preview, picker, and independent window are exercised in this mode.
// No run, save, touch, navigation key or account calls. Screenshots require opt-in.
async function inspectOnly(ui, need, id) {
  const windows = new Map()
  const { openPhoneWindow } = require(path.join(electronDir,'open-phone.cjs'))
  const { phoneMenu } = require(path.join(electronDir,'phone-menu.cjs'))
  ipcMain.handle('phone:open', async (_,opts) => {
    if (opts.dbId !== id || opts.hostIp !== connection.ip) throw Error('wrong device')
    const pending = openPhoneWindow(opts, {
      mainWindow:wall, phoneWindows:windows, assignGroup(){}, detachWindow(){},
      appUrl:hash => require('url').pathToFileURL(html).href + '#' + hash,
      protectLocalWindow:w => w.webContents.setWindowOpenHandler(() => ({ action:'deny' })),
    })
    phone = [...windows.values()][0]
    return pending
  })
  ipcMain.handle('phone:menu', (_,running) => {
    const m = Menu.buildFromTemplate(phoneMenu(running))
    report.menu = !!m.getMenuItemById('automation') && !!m.getMenuItemById('fit')
    return 'automation'
  })
  const shot = async name => {
    if (!process.argv.includes('--save-preview')) return
    await new Promise(r => setTimeout(r,400))
    const image = await wall.webContents.capturePage()
    fs.writeFileSync(path.join(__dirname,'../artifacts/apple-design/'+name+'.png'), image.toPNG(),{mode:0o600})
  }
  phase = 'open from wall'
  await wall.loadFile(html,{ hash:'/cloud' })
  const card = 'document.querySelectorAll(".phone-card .preview")'
  await need(card+'.length>0')
  const target = await ui('Array.from('+card+').findIndex(b=>b.getAttribute("aria-label")==="打开投屏 "+'+JSON.stringify((await fetch(connection.root+'/container_api/v1/get_db',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(r=>r.json())).data.list.find(r=>r.db_id===id).name)+')')
  if (target < 0) throw Error('not found')
  const preview = card+'['+target+']'
  await ui(preview+'.click()')
  await need('true')
  for (let n=0;n<40&&!phone;n++) await new Promise(r=>setTimeout(r,100))
  phase='independent window'
  if (!phone || !await waitFor(phone,'document.querySelector(".video-canvas")?.width>300 && !document.querySelector(".stage-overlay")')) throw Error('offline')
  report.independent = phone.isVisible()
  report.window = phone.getContentSize()
  if (process.argv.includes('--save-preview')) {
    const picture = await phone.webContents.capturePage()
    fs.writeFileSync(path.join(__dirname,'../artifacts/apple-design/studio-phone.png'), picture.toPNG(),{mode:0o600})
  }
  const original = phone
  phone.hide()
  await ui(preview+'.click()')
  await new Promise(r=>setTimeout(r,600))
  report.restored = phone === original && phone.isVisible() && windows.size === 1
  phone.destroy()
  phase='menu'
  await ui(preview+'.dispatchEvent(new MouseEvent("contextmenu",{bubbles:true,cancelable:true,button:2}))')
  await need('document.querySelector("[aria-label=试跑云机]")?.value.endsWith('+JSON.stringify(id)+')')
  phase='live'
  const live = 'document.querySelector(".screen-tools canvas")'
  await need(live+'?.width>300 && '+live+'.clientWidth>0')
  report.frame = await ui('['+live+'.width,'+live+'.height,'+live+'.clientWidth,'+live+'.clientHeight]')
  await shot('studio-live')
  phase='inspect'
  await ui('document.querySelector(".screen-tools .segmented button:last-child").click()')
  await need('document.querySelector(".screen-tools .preview img")?.naturalWidth>0 && document.querySelector(".screen-tools .node")')
  report.nodes = await ui('document.querySelectorAll(".screen-tools .node").length')
  await ui('(()=>{const s=document.querySelector("[aria-label=当前画面控件]");s.selectedIndex=Array.from(s.options).findIndex(o=>o.textContent.trim()==="应用"); if(s.selectedIndex<=0)s.selectedIndex=1;s.dispatchEvent(new Event("change"))})()')
  await shot('studio-picker')
  phase='insert'
  await need('document.querySelector(".screen-tools .actions button:nth-child(2)")')
  await ui('document.querySelector(".screen-tools .actions button:nth-child(2)").click()')
  await need('document.querySelector(".studio .cm-content").innerText.includes("await waitFor(") && '+live+'.clientWidth>0')
  report.inserted = true
  wall.setContentSize(800,620)
  await shot('studio-compact')
  report.success = report.paired && report.independent && report.restored && report.menu && report.nodes>0 && report.inserted && !report.errors.length
}
// Explicit --app-smoke opens Settings and a second system app on a single selected QA device.
async function appSmoke(ui,need,id) {
  phase='catalog'
  const post=body=>fetch(connection.root+'/v1/automation',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(r=>r.json())
  const top=async()=> (await (await fetch(connection.root+'/android_api/v2/'+id+'/activity/top_activity')).json()).data?.package_name
  const start=Date.now()
  const response=await post({op:'apps',device:id})
  report.catalogMs=Date.now()-start
  report.catalogCode=response.code
  const apps=response.data.apps
  report.launchers=apps.length
  report.icons=apps.filter(a=>a.icon?.startsWith('iVBOR')).length
  const safe=['com.android.deskclock','com.android.documentsui','com.android.calendar','com.android.calculator2','com.android.gallery3d','com.android.contacts']
  const other=safe.map(p=>apps.find(a=>a.package_name===p && /^[\u4e00-\u9fff]+$/.test(a.zh_label||a.label))).find(Boolean)
  if(!other || !report.icons) throw Error(phase)
  const name=other.zh_label||other.label
  report.chinese=name
  phase='select device'
  await wall.loadFile(html,{hash:'/automation'})
  await need('document.querySelector(".modebar button")')
  await ui('document.querySelector(".modebar button").click()')
  const selector='document.querySelector("[aria-label=试跑云机]")'
  await need('Array.from('+selector+'?.options||[]).some(o=>o.value.endsWith("'+id+'"))')
  await ui('(()=>{const s='+selector+';s.value=Array.from(s.options).find(o=>o.value.endsWith("'+id+'")).value;s.dispatchEvent(new Event("change"))})()')
  const selected=selector+'.value.endsWith("'+id+'")'
  await need(selected)
  const content='document.querySelector(".studio .cm-content")'
  const replace=async text=>{
    await ui(content+'.focus();'+content+'.dispatchEvent(new KeyboardEvent("keydown",{key:"a",code:"KeyA",metaKey:true,bubbles:true,cancelable:true}))')
    await wall.webContents.insertText(text)
    await need(content+'.innerText.trim()==='+JSON.stringify(text),2000)
  }
  const toolbar=text=>'Array.from(document.querySelectorAll(".helpers button")).find(b=>b.innerText.trim()==='+JSON.stringify(text)+').click()'
  phase='picker'
  await ui(toolbar('打开应用'))
  await need('document.querySelector(".app-list img")?.naturalWidth>0')
  await ui('(()=>{const s=document.querySelector("[aria-label=搜索应用]");s.value="'+name+'";s.dispatchEvent(new Event("input"))})()')
  await need('document.querySelector(".app-list button")?.innerText.includes("'+other.package_name+'")')
  await ui('document.querySelector(".app-list button").click()')
  await need(content+'.innerText.includes('+JSON.stringify('await openApp("'+other.package_name+'")')+')')
  report.picker=true
  for(const label of ['等 1 秒','上滑','返回','主页']) await ui(toolbar(label))
  await need('["sleep(1000)","swipeUp()","back()","home()"].every(s=>'+content+'.innerText.includes(s))')
  report.shortcuts=true
  const option=p=>'Array.from(document.querySelectorAll(".cm-tooltip-autocomplete li")).find(b=>b.textContent.includes("'+p+'"))'
  const choose=async p=>{
    await need(option(p),3500)
    await ui(option(p)+'.dispatchEvent(new MouseEvent("mousedown",{bubbles:true,cancelable:true}))')
    await need(content+'.innerText.trim()==='+JSON.stringify('await openApp("'+p+'")'))
  }
  phase='quoted completion'
  await replace('await openApp("'+name)
  await choose(other.package_name)
  report.quoted=true
  phase='bare completion'
  await replace('openApp')
  await choose('com.android.settings')
  report.bare=true
  const run=async(expected)=>{
    if(!await ui(selected+' && document.querySelector(".studio .runbar .primary").innerText.includes("单机试跑")')) throw Error(phase)
    await ui('document.querySelector(".studio .runbar .primary").click()')
    await need('document.querySelector(".results summary")?.textContent.includes("完成")')
    for(let n=0;n<15;n++){
      if(await top()===expected) return expected
      await new Promise(r=>setTimeout(r,250))
    }
    throw Error(phase)
  }
  phase='package launch'
  await wall.webContents.insertText('\nreturn true')
  report.byPackage=await run('com.android.settings')
  phase='chinese launch'
  await replace('await openApp("'+name+'")\nreturn true')
  report.byName=await run(other.package_name)
  phase='home'
  await replace('await home()\nreturn true')
  report.home=await run('com.android.launcher3')
  report.success=true
}
function done() {
  if (!report.success) report.phase = phase
  console.log(JSON.stringify(report))
  connection?.close()
  app.exit(report.success ? 0 : 1)
}
app.whenReady().then(test).then(done, done)
