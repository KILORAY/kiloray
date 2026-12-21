const test = require('node:test')
const assert = require('node:assert/strict')
const {readFileSync} = require('node:fs')
const ts = require('typescript')

const ip = 'a'.repeat(32) + '.kiloray.invalid'
const bridge = 'http://127.0.0.1:17499/test-media'
const device = {host_ip: ip, host_port: 17443, db_id: 'KILO' + 'A'.repeat(20), state:'running', created:'first'}
const root = bridge + '/android_api/v2/' + device.db_id + '/file/'
const png = () => new File([Buffer.from('89504e470d0a1a0a0000000d49484452','hex')], '杭州.png', {type:'image/png'})
const mp4 = () => new File([Buffer.from('000000186674797069736f6d00000000','hex')], 'clip.mp4', {type:'video/mp4'})
const ok = body => ({code:200,data:{path:body.get('dir_path') + '/' + body.get('file').name, size:body.get('file').size}})
function load(name, env) {
  const src = readFileSync(require.resolve('../src/' + name + '.ts'), 'utf8')
  const {outputText} = ts.transpileModule(src,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}})
  const exports = {}
  new Function('exports', ...Object.keys(env), outputText)(exports,...Object.values(env))
  return exports
}
function fixture(reply) {
  const calls = []
  const client = load('api/client', {
    window: {kilorayDesktop:{remoteBase:host=>host===ip && bridge}},
    fetch:async(url, init)=>{
      const body = typeof init.body === 'string' ? JSON.parse(init.body) : init.body
      calls.push({url,body,method:init.method})
      const result = await reply(url, body)
      return {json:async()=>result}
    }
  })
  const api = load('flowMedia',{require:name=>{assert.equal(name,'./api/client');return client}})
  return {...api, calls, target:api.mediaTarget(device,'editor')}
}

test('only a running paired Android target is eligible, including its generation and editor',()=>{
  const {mediaTarget,target} = fixture()
  for(const modified of [{state:'exited'},{os_type:'ios'},{db_id:'bad/name'},{host_ip:'127.0.0.1'},{host_port:-1}]){
    assert.equal(mediaTarget({...device,...modified},'editor'),undefined)
  }
  assert.equal(mediaTarget(undefined,'editor'),undefined)
  assert.notEqual(mediaTarget({...device,created:'second'},'editor').key,target.key)
  assert.notEqual(mediaTarget(device,'different').key,target.key)
})

test('selection is local, rejects empty, oversized, unsafe and mislabeled files',async()=>{
  const api = fixture()
  for(const file of [new File([],'empty.png'),{name:'large.mp4',size:512*1024**2},
      new File([png()],'../a.png'),new File([png()],'run.js'),new File([png()],'a.gif'),
      new File([png()],'a.png',{type:'video/mp4'}),new File(['broken'],'a.png')]){
    await assert.rejects(api.prepareMedia(file))
  }
  assert.equal((await api.prepareMedia(png())).state,'ready')
  assert.equal((await api.prepareMedia(mp4())).state,'ready')
  assert.equal(api.calls.length,0)
})

test('real client forms use only the selected paired route, two uploads at most and one explicit gallery scan',async()=>{
  let active=0, peak=0
  const api = fixture(async (url,body)=>{
    if (url.endsWith('media_scan')) return {code:200,data:true}
    peak = Math.max(peak,++active)
    await new Promise(resolve=>setImmediate(resolve))
    active--
    return ok(body)
  })
  const items = await Promise.all([png(),mp4(),png(),mp4()].map(api.prepareMedia))
  await api.uploadMedia(api.target,items,()=>true)
  assert.equal(peak,2)
  assert.equal(api.calls.length,5)
  for(const call of api.calls.slice(0,4)){
    assert.equal(call.url,root+'import')
    assert.equal(call.method,'POST')
    assert.equal(call.body.get('dir_path'),'/sdcard/DCIM/KILORAY')
    assert.match(call.body.get('file').name,/^kiloray-[0-9a-f-]{36}\.(png|mp4)$/)
    assert.equal(call.body.get('file').size,16)
  }
  assert.equal(new Set(items.map(item=>item.name)).size,items.length)
  assert.deepEqual(api.calls.at(-1),{url:root+'media_scan',method:'POST',body:{
    paths:items.map(item=>'/sdcard/DCIM/KILORAY/'+item.name),mime_types:['image/png','video/mp4','image/png','video/mp4']
  }})
  assert.ok(items.every(item=>item.state==='done'))
  await api.uploadMedia(api.target,items,()=>true)
  assert.equal(api.calls.length,5)
})

test('a bad upload receipt never reaches the scanner and retry reuses just that destination',async()=>{
  for(const failure of [{code:409},{code:200,data:{path:'/sdcard/elsewhere',size:16}},'size','lost']){
    let fail=true
    const api=fixture((url,body)=>{
      if(url.endsWith('media_scan'))return {code:200,data:true}
      if(!fail)return ok(body)
      if(failure==='lost')throw Error('offline')
      if(failure==='size')return {code:200,data:{...ok(body).data,size:20}}
      return failure
    })
    const item = await api.prepareMedia(png())
    await api.uploadMedia(api.target,[item],()=>true)
    assert.equal(item.state,'failed')
    assert.equal(api.calls.length,1)
    fail=false
    await api.uploadMedia(api.target,[item],()=>true)
    assert.equal(item.state,'done')
    assert.equal(api.calls[0].body.get('file').name,api.calls[1].body.get('file').name)
    assert.equal(api.calls[2].url,root+'media_scan')
  }
})

test('a failed scan retries indexing only, with no second file upload',async()=>{
  let scanned=false
  const api = fixture((url,body)=>url.endsWith('media_scan') ? {code:200,data:scanned} : ok(body))
  const item = await api.prepareMedia(mp4())
  await api.uploadMedia(api.target,[item],()=>true)
  assert.equal(item.state,'failed')
  assert.match(item.error,/扫描/)
  scanned=true
  await api.uploadMedia(api.target,[item],()=>true)
  assert.equal(item.state,'done')
  assert.deepEqual(api.calls.map(c=>c.url),['import','media_scan','media_scan'].map(path=>root+path))
})

test('target changes drop late responses, remaining uploads and the scan',async()=>{
  const api = fixture((url,body)=>ok(body))
  const items = await Promise.all([png(),mp4(),png(),mp4()].map(api.prepareMedia))
  let current=true
  const pending = api.uploadMedia(api.target,items,()=>current)
  current=false
  await pending
  assert.equal(api.calls.length,2)
  assert.ok(api.calls.every(c=>c.url===root+'import'))
  assert.ok(items.every(item=>!item.uploaded))
})
