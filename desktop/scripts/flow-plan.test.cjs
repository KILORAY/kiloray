const test=require('node:test')
const assert=require('node:assert/strict')
const load = require('./load-flow.cjs')
const {phoneMenu}=require('../electron/phone-menu.cjs')
const {action,newPlan,compile}=load('flowPlan')
const {parseProxy}=load('proxyPaste')
test('conditional visual actions, repeats and text execute literally',async()=>{
  const text='a"); throw Error("oops") //'
  const plan=newPlan()
  plan.steps.push({...action('input',text),repeat:2,when:'seen',condition:'允许'},
    {...action('input','unwanted'),when:'absent',condition:'允许'},action('home'))
  const fn=Object.getPrototypeOf(async()=>{}).constructor
  const events=[]
  await new fn('step','input','readPage','home','log',compile(plan))(
    (name,body)=>body(),value=>events.push(value),()=>({has:s=>s==='允许'}),()=>events.push('home'),()=>{})
  assert.deepEqual(events,[text,text,'home'])
})
test('invalid flow fields never generate executable instructions',()=>{
  for(const invalid of [{kind:'open'},{repeat:21},{when:'seen'},{repeat:'1'},{seconds:61},{seconds:0}]){
    assert.throws(()=>compile({...newPlan(),steps:[{...action('sleep'),...invalid}]}))
  }
})
test('proxy formats retain credentials and TLS',()=>{
  for(const text of ['socks5://u:p%3Ax@node.test:1080','node.test:1080:u:p:x','u:p:x@node.test:1080','node.test,1080,u,p:x']){
    assert.deepEqual(parseProxy(text),{protocol:'socks5',name:'node.test:1080',host:'node.test',port:1080,username:'u',password:'p:x'})
  }
  for (const raw of ['node.test:1080:u:p#x@%/', 'u:p#x@%/@node.test:1080']) {
    const parsed = parseProxy(raw)
    assert.equal(parsed.name, 'node.test:1080')
    assert.equal(parsed.password, 'p#x@%/')
  }
  assert.equal(parseProxy('https://node.test:443').protocol,'https')
  assert.equal(parseProxy('http://[::1]:8080#%E6%B5%8B%E8%AF%95').name,'测试')
  assert.equal(parseProxy('node.test:8080','http').protocol,'http')
  for(const line of ['node.test:0','bad','ftp://foo:1','node:65536','node:1\nnode:2'])assert.throws(()=>parseProxy(line))
})
test('proxy menu is scoped to online devices and contains no credentials',()=>{
  const nodes=Array.from({length:13},(_,i)=>({id:String(i),name:'Test',password:'private-sample',protocol:'https'}))
  assert.ok(!phoneMenu(false,nodes).some(item=>item.label?.startsWith('设置代理')))
  const menu=phoneMenu(true,nodes,2).find(m=>m.label==='设置代理 · 2 台')
  assert.notEqual(menu.submenu[0].submenu[0].label, menu.submenu[0].submenu[1].label)
  assert.equal(menu.submenu[1].submenu[0].id,'proxy:12')
  assert.ok(!JSON.stringify(menu).includes('private-sample'))
})

test('branches use committed decisions on resume and each loop iteration has a unique recovery key',async()=>{
  const p=newPlan(), branch=action('branch','30'), loop=action('loop')
  branch.rule='power'
  loop.yes.push(action('input','yes'))
  branch.yes.push(loop)
  branch.no.push(action('input','no'))
  p.steps.push(branch,action('home'))
  const fn=Object.getPrototypeOf(async()=>{}).constructor
  const run=new fn('step','input','battery','home','log',compile(p))
  const values=new Map(), events=[]
  const step=async (name,body)=>{
    if(values.has(name))return values.get(name)
    const result=await body()
    values.set(name,result)
    return result
  }
  const play=level=>run(step,v=>events.push(v),()=>({level}),()=>events.push('home'),()=>{})
  await play(50)
  assert.deepEqual(events,['yes','yes','home'])
  assert.equal(values.size,4)
  await play(0)
  assert.equal(events.length,3)
  values.clear()
  await play(0)
  assert.deepEqual(events.slice(3),['no','home'])
})
test('node moves preserve siblings, reject cycles and cap loop expansion',()=>{
  const {moveNode}=load('flowPlan')
  const p=newPlan(), b=action('branch','Welcome'),s=action('sleep')
  p.steps.push(b,s)
  assert.equal(moveNode(p.steps,0,b.yes,0),false)
  assert.equal(moveNode(p.steps,1,b.yes,0),true)
  assert.equal(moveNode(b.yes,0,b.no,0),true)
  assert.deepEqual(b.no,[s])
  const loop=action('loop')
  loop.repeat=20
  loop.yes.push(...Array.from({length:4},()=>action('home')))
  p.steps=[loop]
  assert.throws(()=>compile(p),/64/)
  p.steps=[{...action('point'),x:Infinity}]
  assert.throws(()=>compile(p),/坐标/)
})

test('older nodes stay readable without advertising unavailable Android SDK actions',()=>{
  const {groups,conditions,summary,actionNames}=load('flowPlan')
  const available=new Set(groups.flatMap(group=>group.kinds))
  for(const kind of ['stop','hold','notifications','enter','delete','tab']){
    const saved=action(kind,'目标')
    assert.ok(actionNames[kind])
    assert.equal(available.has(kind),false)
    assert.throws(()=>compile({...newPlan(),steps:[saved]}),new RegExp('1 · '+actionNames[kind]+'.*不支持'))
  }
  assert.equal(Object.hasOwn(conditions,'app'),false)
  const branch={...action('branch','org.demo.clock'),rule:'app',yes:[action('home')]}
  assert.match(summary(branch),/前台应用是/)
  assert.throws(()=>compile({...newPlan(),steps:[branch]}),/判断前台应用/)
})

test('invalid selectors cannot match every node or produce a misleading branch',()=>{
  for(const selector of [{},{text:123},{clickable:'false'},{bounds:[0,0,9,9]},{resourceId:'button'}]){
    const step={...action('tap','忽略'),selector}
    assert.throws(()=>compile({...newPlan(),steps:[step]}),/重新拾取/)
    const guarded={...action('home'),when:'seen',guard:selector}
    assert.throws(()=>compile({...newPlan(),steps:[guarded]}),/重新拾取/)
  }
  const branch={...action('branch'),rule:'contains',selector:{text:'以前'},yes:[action('home')]}
  assert.throws(()=>compile({...newPlan(),steps:[branch]}),/屏幕文字/)
})

test('visual flows reject saved iOS targets and a job routed to iOS before any step',async()=>{
  const p=newPlan()
  p.steps.push(action('home'))
  const run=new (Object.getPrototypeOf(async()=>{}).constructor)('device','step',compile(p))
  await assert.rejects(run({os:'ios'},()=>assert.fail('Executed an Android step on iOS')),/仅支持 Android/)
  p.targets.push({key:'host:17443:IOS'+'A'.repeat(20)+'/first',name:'iOS',host:'host'})
  assert.throws(()=>compile(p),/仅支持 Android/)
})

// Exercise the checked-in QuickJS runner, durable queue and Python Android
// argument conversion together. Only the device and UI tree are fixtures.
function runAndroid(plan) {
  const {execFileSync}=require('node:child_process')
  const fixture=`
import json, sys, tempfile
from pathlib import Path
from unittest.mock import patch
from tests.test_automation import A, Devices
from automation import Automation
from automation_device import Device

class Android(Devices):
    def target(self, identity):
        return dict(super().target(identity), width=480, height=848)

    def v2(self, identity, op, body, query):
        self.changes.append([op, body])
        return {"level": 82} if op == "battery/get" else True

nodes = [dict(text="设置", resource_id="app:id/settings", content_desc="打开设置页面",
              enabled=True, clickable=True, bounds=[12, 40, 108, 80])]
with tempfile.TemporaryDirectory() as tmp, patch.object(Device, "page", return_value=nodes):
    api = Android(Path(tmp))
    queue = Automation(api, launch=False)
    try:
        key = "flow-script-test"
        queue.request(dict(op="run", id=key, name="桌面工作流", devices=[A], source=sys.stdin.read()))
        batch = queue.batches[key]
        job = batch["jobs"][0]
        queue.active[A] = key
        job["status"] = "running"
        queue.execute(batch, job)
        print(json.dumps(dict(status=job["status"], message=job["message"], changes=api.changes)))
    finally:
        queue.db.close()
`
  return JSON.parse(execFileSync('python3',['-B','-c',fixture],{
    cwd:require('node:path').resolve(__dirname,'../..'), input:compile(plan), encoding:'utf8', timeout:12000
  }))
}

test('QuickJS and the Android adapter execute every general-purpose palette action with the expected parameters',()=>{
  const p=newPlan()
  const found={resource_id:'app:id/settings',enabled:true}
  const branch=(rule,value,yes,extra={})=>({...action('branch',value),rule,yes:[yes],no:[action('input','走错分支')],...extra})
  p.steps=[
    action('open','时钟'),{...action('wait'),selector:found},action('assert','打开设置页面'),
    {...action('tap'),selector:found},{...action('point'),x:25,y:75},{...action('point'),x:100,y:0},
    action('swipe'),action('down'),action('left'),action('right'),action('recent'),
    branch('seen','',action('back'),{selector:found}),
    branch('absent','不存在',action('home')),
    branch('contains','设置页',action('input','包含文字')),
    branch('power','70',action('battery')),
    {...action('loop'),yes:[{...action('input','命中'),when:'seen',guard:found}]},
    {...action('gone','不存在'),seconds:0.1},{...action('sleep'),seconds:0.1},
    action('log','完成'),action('end'),action('input','不应执行')
  ]
  const {groups,flatten,creatorKinds}=load('flowPlan')
  assert.deepEqual(new Set(flatten(p.steps).map(n=>n.kind)),new Set(groups.flatMap(g=>g.kinds).filter(k=>!creatorKinds.includes(k))))
  const result=runAndroid(p)
  assert.equal(result.status,'done',JSON.stringify(result))
  assert.deepEqual(result.changes,[
    ['activity/start',{package_name:'org.demo.clock'}],
    ['input/click',{x:60,y:60}],['input/click',{x:120,y:636}],['input/click',{x:479,y:0}],
    ['input/swipe',{start_x:240,start_y:636,end_x:240,end_y:212}],
    ['input/swipe',{start_x:240,start_y:212,end_x:240,end_y:636,duration:250}],
    ['input/swipe',{start_x:360,start_y:424,end_x:120,end_y:424,duration:250}],
    ['input/swipe',{start_x:120,start_y:424,end_x:360,end_y:424,duration:250}],
    ['input/keyevent',{key_code:187}],['input/keyevent',{key_code:4}],['input/keyevent',{key_code:3}],
    ['input/text',{text:'包含文字'}],['battery/get',{}],['battery/get',{}],
    ['input/text',{text:'命中'}],['input/text',{text:'命中'}]
  ])
})

test('a control still present at the deadline stops the flow before the next action',()=>{
  const result=runAndroid({...newPlan(),steps:[{...action('gone','设置'),seconds:0.1},action('home')]})
  assert.equal(result.status,'failed')
  assert.match(result.message,/控件未消失/)
  assert.deepEqual(result.changes,[])
})
