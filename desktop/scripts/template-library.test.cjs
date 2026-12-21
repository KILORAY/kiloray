const test=require('node:test')
const assert=require('node:assert/strict')
const {createHash}=require('node:crypto')
const {sync,parse,publicRows}=require('../electron/template-library.cjs')
const bytes=Buffer.from('test fixture')
const row={name:'fixture.zip',brand:'Sample',model:'Model',label:'Example',version:'16',
  original:'a'.repeat(64),sha256:createHash('sha256').update(bytes).digest('hex'),data:bytes.toString('base64')}
const encode=templates=>Buffer.from(JSON.stringify({format:1,templates}))
test('catalog protects against invalid digest, unsafe file name, duplicate and renderer data exposure',()=>{
  const items=parse(encode([row]))
  assert.ok(!('data' in publicRows(items)[0]))
  assert.throws(()=>parse(encode([row,row])))
  assert.throws(()=>parse(encode([{...row,data:''}])))
  assert.throws(()=>parse(encode([{...row,name:'../file.zip'}])))
})
test('synchronization verifies readback even after lost receipt and does not overwrite conflicts',async()=>{
  const entries=[]
  let writes=0
  async function send(target,path,request){
    if(path==='/v1/get_adi_list')return {list:entries}
    writes++
    assert.ok(request.body[0].includes(bytes))
    entries.push({adiName:row.name,adiID:'import-'+row.sha256.slice(0,24),model:row.model,brand:row.brand,aosp_version:'16'})
    throw Error('lost acknowledgement')
  }
  const push=()=>sync({},[row],()=>{},send)
  assert.deepEqual(await push(),{verified:1,skipped:0,failed:[]})
  assert.equal((await push()).skipped,1)
  entries[0].adiID='import-'+row.original.slice(0,24)
  assert.equal((await push()).skipped,1)
  entries[0].adiID='other'
  assert.equal((await push()).verified,0)
  assert.equal(writes,1)
})
