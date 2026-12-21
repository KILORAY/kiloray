// Invoked by the isolated UI harness. No real cloud hosts or application profiles.
const path = require('node:path')
const labels = require('../electron/languages.json')
const {phoneMenu} = require('../electron/phone-menu.cjs')

module.exports = async ({BrowserWindow, win, evaluate, wait, check, errors, shot}) => {
  const languages = ['zh-CN','zh-TW','en','ja','ko','es','pt-BR']
  const routes=['cloud','host','image','adi','proxy','backups','automation','plugins','frp','ios','general']
  const phone=new BrowserWindow({show:false,width:400,height:760,webPreferences:{
    preload:path.join(__dirname,'ui-fixture-preload.cjs'),sandbox:false,contextIsolation:true
  }})
  // Refuse outgoing media. This test checks the toolbar, not a live stream.
  win.webContents.session.webRequest.onBeforeRequest({urls:['ws://*/*','wss://*/*']},(_,cb)=>cb({cancel:true}))
  const entry=path.resolve(__dirname,'../dist/index.html')
  await phone.loadFile(entry,{hash:'/phone?hostIp=fixture.invalid&dbId=TEST&name=demo-device&width=480&height=854'})
  async function go(route){
    await evaluate('location.hash="#/'+route+'"')
    if (route === 'ios') await wait('!!document.querySelector(".ios-page")')
    else await wait('document.querySelector(".nav-item.active")?.getAttribute("href") === "#/'+route+'"')
    await wait('document.querySelector(".page-area")?.children.length > 0')
    await new Promise(resolve=>setTimeout(resolve,75))
  }
  try {
    const headings=new Map()
    const toolbars=new Set()
    const overflows=[]
    const untranslated=new Set()
    for (const [index,code] of languages.entries()) {
      await go('general')
      await wait('document.querySelector("#ui-language")')
      await evaluate('document.querySelector("#ui-language").value="'+code+'";document.querySelector("#ui-language").dispatchEvent(new Event("change",{bubbles:true}))')
      await wait('document.documentElement.lang === "'+code+'"')
      check(code+' settings',await evaluate('document.querySelector("h1").innerText')===(labels['设置'][index-1]||'设置'))
      const device=js=>phone.webContents.executeJavaScript(js)
      for(let i=0;i<60;i++){
        if(await device('document.documentElement.lang==="'+code+'" && !!document.querySelector(".bar-right")'))break
        await new Promise(resolve=>setTimeout(resolve,30))
      }
      check(code+' updates the existing phone window',await device('document.documentElement.lang')===code)
      toolbars.add(await device('document.querySelector(".bar-right").getAttribute("aria-label")'))
      headings.set(code, await evaluate('document.querySelector("h1").innerText'))
      const menu=phoneMenu(true,[{id:'test',name:'保存'}],2,key=>labels[key]?.[index-1]||key)
      check(code+' phone menu keeps proxy names',menu[3].submenu[0].label==='1. 保存'&&!menu[3].label.includes('{n}'))
      if (code==='en') {
        await win.loadFile(entry,{hash:'/general'})
        await wait('document.querySelector("#ui-language")?.value==="en"')
        check('Preference persists',await evaluate('document.documentElement.lang==="en"'))
        await shot('settings-en')
      }
      for(const route of routes) {
        await go(route)
        const state=await evaluate('({over:document.documentElement.scrollWidth-innerWidth,body:document.querySelector(".page-area").innerText})')
        if(state.over>1)overflows.push([code,route,state.over])
        if(code==='en'||code==='es') for(const line of state.body.split('\n')) {
          if(/\p{Script=Han}/u.test(line)&&!/示例|应用测试|备用云机|设计验证|默认分组/.test(line))untranslated.add(route+' '+line.slice(0,80))
        }
        if(code==='es'&&['cloud','image','automation','plugins'].includes(route)) await shot(route+'-es')
      }
    }
    // Simulate an OS locale change while a manual setting is active, then opt back into automatic selection.
    await evaluate("Object.defineProperty(navigator,'languages',{configurable:true,value:['zh-Hant-HK']}); window.dispatchEvent(new Event('languagechange'))")
    check('Manual selection overrides system locale', await evaluate('document.documentElement.lang === "pt-BR"'))
    await evaluate('document.querySelector("#ui-language").value="auto";document.querySelector("#ui-language").dispatchEvent(new Event("change",{bubbles:true}))')
    await wait('document.documentElement.lang === "zh-TW"')
    check('Restoring auto removes manual override', await evaluate('localStorage.getItem("kiloray.desktop.language")===null'))
    await evaluate("Object.defineProperty(navigator,'languages',{configurable:true,value:['fr','ko-KR']}); window.dispatchEvent(new Event('languagechange'))")
    await wait('document.documentElement.lang === "ko"')
    check('All locales checked, including matching Japanese and Traditional Chinese labels',headings.size===languages.length && headings.get('ja')===headings.get('zh-TW'))
    check('7 distinct phone control labels',toolbars.size===7)
    console.log('Overflow',JSON.stringify(overflows),'Original data and remaining CJK',JSON.stringify([...untranslated].slice(0,24)),'renderer',errors.slice(0,4))
    check('No horizontal overflow',!overflows.length)
    check('No renderer errors',!errors.length)
    console.log('PASS',routes.length*languages.length,'language/route combinations')
  } finally { phone.destroy() }
}
