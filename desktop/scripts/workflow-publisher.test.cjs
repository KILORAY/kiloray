'use strict'
const assert = require('node:assert/strict')
const { test } = require('node:test')
const { createHash } = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')
const os = require('node:os')
const { spawnSync } = require('node:child_process')
const { buildSync } = require('esbuild')
const { publish } = require('../electron/workflow-publisher.cjs')
const { verifyBundle } = require('../../plugin-sdk/signature.cjs')
const load = require('./load-flow.cjs')
const { action, compile, newPlan } = load('flowPlan')
const { exportFlow, importFlow } = load('flowTransfer')
const { flowPlugin } = load('flowPlugin')

const sdk = path.resolve(__dirname, '../../plugin-sdk')
const sample = fs.readFileSync(path.join(sdk, 'examples/battery-flow.flow.json'), 'utf8')
const request = { id:'org.example.power', version:'1.0.0', name:'Power check', flow:sample }
const flow = (...steps) => exportFlow({ title:'Sample', steps })
const hash = v => createHash('sha256').update(v).digest('hex')
const check = (ok, error) => { if (!ok) throw Error(error) }
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
const execute = (draft, params, context) =>
  new AsyncFunction('params','step','check',...Object.keys(context),draft.source)(
    params, (_,fn) => fn(), check, ...Object.values(context))

test('battery example preserves branch semantics, local labels and editable source', async () => {
  const plan = importFlow(sample)
  const original = compile(plan)
  const draft = flowPlugin({ ...request, labels:{ power1:'Minimum' } })
  assert.deepEqual(draft.manifest.inputs.power1, {type:'integer', min:0, max:100, default:30, label:'Minimum'})
  assert.deepEqual(draft.manifest.permissions,['battery.read'])
  assert.equal(compile(plan),original)
  assert.notEqual(draft.source,original)
  const reports = []
  const context = {battery:()=>({level:82}),log:item=>reports.push(item)}
  await execute(draft,draft.trial,context)
  assert.equal(reports.at(-1),'电量充足')
  await execute(draft,{power1:90},context)
  assert.equal(reports.at(-1),'电量不足')
  await assert.rejects(execute(draft,{power1:101},context),/power1/)
  assert.equal(flowPlugin(request, ()=>'Level').manifest.inputs.power1.label, '1 · Level')
})

test('nested actions include every grant but no targets or local text in the package', async () => {
  const plan = newPlan('Test')
  const branch = action('branch','30')
  const input = action('input','PRIVATE_DRAFT')
  const loop = action('loop')
  input.when = 'seen'
  input.condition = 'Confirm'
  loop.yes = [input]
  Object.assign(branch,{rule:'power',yes:[loop],no:[action('point'),action('back')]})
  plan.steps = [action('open','org.example.demo'),branch]
  plan.targets = [{key:'SECRET_TARGET',name:'SECRET_TARGET',host:'SECRET_TARGET'}]
  const { source, manifest, trial } = flowPlugin({...request,flow:exportFlow(plan)})
  assert.deepEqual(manifest.permissions,['app.open','battery.read','input.key','input.text','input.touch','screen.read'])
  assert.equal(manifest.inputs.input4.default,'')
  assert.equal(trial.input4,'PRIVATE_DRAFT')
  assert.doesNotMatch(JSON.stringify({manifest,source}), /PRIVATE_DRAFT|SECRET_TARGET/)
  const events = []
  const context = {
    openApp:v=>events.push(v), readPage:()=>({has:()=>true}), input:v=>events.push(v), battery:()=>({level:82}),log:()=>{}
  }
  await assert.rejects(execute({source},{power2:30,input4:' '},context),/input4/)
  assert.deepEqual(events,[])
  const text = 'Hello ");throw Error("data only")'
  await execute({source},{power2:30,input4:text},context)
  assert.deepEqual(events,['org.example.demo',text,text])
})

test('creator and store fields contain only parameters, never the draft or search text', async () => {
  for (const kind of ['composeTitle','composeText','storeFill']) {
    const field = kind + '1'
    const draft = flowPlugin({...request,flow:flow(action(kind,'Confidential'))})
    assert.deepEqual(draft.manifest.permissions,['input.text','input.touch','screen.read'])
    assert.doesNotMatch(JSON.stringify({manifest:draft.manifest,source:draft.source}), /Confidential/)
    assert.equal(draft.manifest.inputs[field].default,'')
    assert.equal(draft.trial[field],'Confidential')
    await assert.rejects(execute(draft,{[field]:''},{}),new RegExp(field))
  }
})

test('reject unknown code, malformed metadata, leaked private keys and excessive budgets', () => {
  const invalid = JSON.parse(sample)
  invalid.steps[0].source = 'return false'
  const sampleKey = require('node:crypto').generateKeyPairSync('ed25519').privateKey
    .export({format:'pem',type:'pkcs8'}).toString().split('\n')[0]
  for (const change of [
    { flow:JSON.stringify(invalid) }, { flow:flow(action('input',sampleKey)) }, { name:'\0' }, { id:'../demo' }, { id:'a.b' }, { version:'1.0' },
    { labels:{power1:' '} }, { labels:{extra:'Unknown'} }, { labels:{power1:sampleKey} },
    { flow:flow({...action('sleep'),seconds:60,repeat:2}) },
    { flow:flow({...action('gone','waiting'),seconds:60}) },
    { flow:flow(...Array.from({length:33},()=>action('input','Text'))) }
  ]) assert.throws(()=>flowPlugin({...request,...change}))
})

function fixture(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),'kiloray-publisher-'))
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}))
  const key = path.join(dir,'private.pem')
  const runtimeFile = path.join(dir,'runtime.cjs')
  buildSync({
    entryPoints:[path.resolve(__dirname,'workflow-runtime.cjs')],bundle:true,platform:'node',format:'cjs',
    target:'node22',outfile:runtimeFile
  })
  const runtime = require(runtimeFile)
  const dialog = {
    showOpenDialog:async (_,opts)=>({filePaths:[opts.properties.includes('openFile')?key:dir]}),
    showSaveDialog:async ()=>({filePath:key})
  }
  const ctx = { win:{}, trusted:()=>true, t:s=>s, runtime, dialog, shell:{showItemInFolder(){}} }
  return { dir,key,ctx }
}

test('native export signs, verifies, runs offline and reuses an existing private key', async (t) => {
  const { dir,key,ctx } = fixture(t)
  const receipt = await publish(ctx,request,'new')
  assert.equal(receipt.state,'saved')
  assert.equal(receipt.filename,'org.example.power-1.0.0.kplug')
  assert.doesNotMatch(JSON.stringify(receipt),/PRIVATE KEY|private.pem|kiloray-publisher-/)
  const release = path.join(dir,'org.example.power-1.0.0')
  assert.deepEqual(fs.readdirSync(release).sort(),[receipt.filename,'public.pem'])
  const pkg = path.join(release,receipt.filename)
  const pem = path.join(release,'public.pem')
  const bundle = fs.readFileSync(pkg)
  const pub = fs.readFileSync(pem,'utf8')
  const before = fs.readFileSync(key)
  assert.equal(hash(pub),receipt.publisher)
  assert.equal(hash(bundle),receipt.digest)
  assert.equal(JSON.parse(verifyBundle(bundle,pub)).manifest.id,request.id)
  if(process.platform!=='win32')assert.equal(fs.statSync(key).mode & 0o777,0o600)
  for (const command of ['check','test']) {
    const res = spawnSync(process.execPath,[path.join(sdk,'cli.cjs'),command,pkg,pem],{encoding:'utf8'})
    assert.equal(res.status,0,res.stderr)
    if(command==='test')assert.equal(JSON.parse(res.stdout).result,true)
  }
  assert.equal((await publish(ctx,request,'new')).state,'error')
  assert.equal((await publish(ctx,{...request,version:'1.0.1'},'new')).state,'error')
  const next = await publish(ctx,{...request,version:'1.0.1'},'existing')
  assert.equal(next.state,'saved')
  assert.equal(next.publisher,receipt.publisher)
  assert.notEqual(next.digest,receipt.digest)
  const long = await publish(ctx,{...request,id:'org.example.'+'p'.repeat(112),version:'1.0.'+'2'.repeat(60)},'existing')
  assert.equal(long.state,'saved')
  assert.ok(long.filename.length<=160)
  assert.deepEqual(fs.readFileSync(key),before)
  assert.deepEqual(fs.readFileSync(pkg),bundle)
})

test('cancel, trust changes and invalid keys never publish files or reveal paths', async (t) => {
  const { dir,key,ctx } = fixture(t)
  const before = fs.readdirSync(dir)
  assert.equal((await publish(ctx,{ ...request,source:'return true' },'new')).state,'error')
  assert.equal((await publish({...ctx,trusted:()=>false},request,'new')).state,'cancelled')
  let trusted = true
  const interrupted = { ...ctx, trusted:()=>trusted,dialog:{...ctx.dialog,showSaveDialog:async()=>{
    trusted=false
    return {filePath:key}
  }} }
  assert.equal((await publish(interrupted,request,'new')).state,'cancelled')
  const cancelled = { ...ctx,dialog:{...ctx.dialog,showSaveDialog:async()=>({canceled:true})} }
  assert.equal((await publish(cancelled,request,'new')).state,'cancelled')
  assert.deepEqual(fs.readdirSync(dir),before)
  fs.writeFileSync(key,'PRIVATE_LOCAL_VALUE')
  const bad = await publish(ctx,request,'existing')
  assert.equal(bad.state,'error')
  assert.doesNotMatch(JSON.stringify(bad),/PRIVATE_LOCAL_VALUE|private.pem|kiloray-publisher-/)
  assert.deepEqual(fs.readdirSync(dir).sort(),[...before,'private.pem'].sort())
})
