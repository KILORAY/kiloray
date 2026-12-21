const test = require('node:test')
const assert = require('node:assert/strict')
const load = require('./load-flow.cjs')
const flow = load('flowPlan')
const { action, newPlan, flatten, compile } = flow
const { exportFlow, importFlow, freeFlowTitle, flowFileLimit } = load('flowTransfer')
const documentFor = steps => ({format:'kiloray.flow/1',title:'设备检查',steps})
const read = data => importFlow(JSON.stringify(data))
const node = action('home')

test('every built-in template produces an independent editable plan without host bindings', () => {
  const {flowTemplates} = load('flowTemplates')
  assert.ok(flowTemplates.length)
  for (const item of flowTemplates) {
    const plan = importFlow(exportFlow(item))
    assert.equal(plan.title, item.title)
    assert.equal(compile(plan),compile({...newPlan(item.title),steps:item.steps}))
    assert.deepEqual(plan.targets,[])
    assert.notEqual(plan.steps[0].id,item.steps[0].id)
  }
})

test('export strips local identities from every lane and preserves the executable plan', () => {
  const original = newPlan('分支与循环')
  original.targets = [{key:'demo-machine',name:'private-device',host:'private-host'}]
  original.horizontal = false
  const branch = action('branch','设置')
  const loop = action('loop')
  loop.yes.push({...action('tap'), selector:{text:'确定',enabled:true}})
  branch.yes.push(loop)
  branch.no.push({...action('log','跳过'),when:'absent',guard:{resource_id:'button'}})
  original.steps = [branch, action('home')]
  const raw = exportFlow(original)
  assert.doesNotMatch(raw, /"id"|targets|private-device|private-host|demo-machine|"source"/)
  const parsed = JSON.parse(raw)
  assert.deepEqual(Object.keys(parsed).sort(), ['format','horizontal','steps','title'])
  const a = importFlow(raw)
  const b = read({...parsed, id: original.id, targets:original.targets, steps:original.steps})
  assert.equal(compile(a),compile(original))
  assert.equal(compile(b),compile(a))
  assert.equal(a.horizontal,false)
  for(const plan of [a,b]) assert.deepEqual(plan.targets,[])
  const ids = [a,b,original].flatMap(p=>[p.id,...flatten(p.steps).map(s=>s.id)])
  assert.equal(new Set(ids).size,ids.length)
  a.steps[0].yes[0].yes[0].selector.text='已修改'
  assert.equal(b.steps[0].yes[0].yes[0].selector.text,'确定')
})

test('reject unsupported formats, executable fields, hidden child lists and incomplete input', () => {
  const doc = documentFor([node])
  for (const text of ['', '{', '[]', 'null', ' '.repeat(flowFileLimit + 1)]) assert.throws(()=>importFlow(text))
  for (const extra of [{format:'kiloray.flow/2'},{title:''},{title:'a'.repeat(81)},{horizontal:0},
      {steps:[]},{steps:null},{steps:[null]},{steps:[{kind:'home'}]},{source:'home()'},{script:''},
      {steps:[{...node,yes:[action('input','隐藏')]}]}]) assert.throws(()=>read({...doc,...extra}))
  for (const extra of [{kind:'stop'},{kind:'script'},{kind:'toString'},{kind:'__proto__'},
    {script:'home()'},{source:'home()'},{targets:[]},{id:42},{label:[]},{value:{}},
    {seconds:'1'},{repeat:0},{when:'unknown'},{guard:{constructor:1}},{condition:null}]) {
    assert.throws(()=>read(documentFor([{...node,...extra}])))
  }
  const branch = {...action('branch','设置'),yes:[node]}
  for (const extra of [{no:undefined},{rule:'app'},{yes:null},{no:[{...node,kind:'script'}]}])
    assert.throws(()=>read(documentFor([{...branch,...extra}])))
  assert.throws(()=>read(documentFor([{...action('tap'),selector:{clickable:1}}])))
  assert.throws(()=>read(documentFor([{...action('point'),x:102}])))
  assert.throws(()=>exportFlow(newPlan()))
})

test('reject files exceeding depth, node count and runtime budget before preview', () => {
  let steps = [node]
  for (let i=0;i<7;i++) steps = [{...action('loop'), repeat:1, yes:steps}]
  assert.throws(()=>read(documentFor(steps)),/嵌套/)
  assert.throws(()=>read(documentFor(Array(65).fill(node))),/64/)
  assert.throws(()=>read(documentFor([{...action('loop'),repeat:20,yes:Array(4).fill(node)}])),/64/)
})

test('accepted input is literal data and conflicting titles never replace a flow', () => {
  const value = '"); throw Error("data") //'
  const draft = read(documentFor([action('input', value)]))
  assert.equal(draft.steps[0].value, value)
  assert.ok(compile(draft).includes(JSON.stringify(value)))
  assert.equal(freeFlowTitle(draft.title, [draft,newPlan('设备检查 (2)')]), '设备检查 (3)')
  const long = '图'.repeat(80)
  assert.equal([...freeFlowTitle(long,[newPlan(long)])].length,80)
  assert.equal(freeFlowTitle(long,[]),long)
})
