const test = require('node:test')
const assert = require('node:assert/strict')
const {mkdtemp,rm,writeFile}=require('node:fs/promises')
const path=require('node:path'), os=require('node:os'), http=require('node:http')
const {resolveSource,uploadImage,downloadImage}=require('../electron/image-transfer.cjs')
const stock={reference:'redroid/redroid:16.0.0_64only-latest',android:'16',architecture:'x86_64'}
test('only pinned ReDroid variants are downloaded through the workstation',()=>{
  assert.equal(resolveSource(stock).arch,'amd64')
  assert.equal(resolveSource({...stock,architecture:'arm64'}).arch,'arm64')
  for(const bad of [{android:'15'},{reference:'other/other:16.0.0_64only-latest'},{arm_translation:'digitalis'},{architecture:'x86'}])
    assert.throws(()=>resolveSource({...stock,...bad}))
})
test('a mismatched remote manifest stops before files are created',async()=>{
  const get=async url=>Response.json(url.includes('auth.docker')?{token:'mock'}:{layers:[]})
  await assert.rejects(downloadImage(null,stock,()=>{},get),/校验失败/)
})
test('multipart transfer respects bridge prefix, cap and committed image receipt',async t=>{
  const tmp=await mkdtemp(path.join(os.tmpdir(),'kr-transfer-'))
  t.after(()=>rm(tmp,{recursive:true,force:true}))
  const file=path.join(tmp,'image.tar.gz'),id='sha256:'+'1'.repeat(64),reference='kiloray/redroid-client:sample'
  const bytes=Buffer.alloc(65000,3)
  await writeFile(file,bytes)
  let mismatch=false, requests=0
  const server=http.createServer(async(req,res)=>{
    requests++
    assert.equal(req.url,'/bridge/v1/import_image')
    const chunks=[]
    for await(const chunk of req)chunks.push(chunk)
    const body=Buffer.concat(chunks)
    assert.equal(Number(req.headers['content-length']),body.length)
    assert.ok(body.includes(bytes))
    assert.ok(body.includes(Buffer.from('name="name"\r\n\r\nfixture')))
    res.end(JSON.stringify({code:200,data:{image_id:mismatch?'other':id,name:'fixture',android:'16',imported:true,reference}}))
  })
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  t.after(()=>server.close())
  const send=limit=>uploadImage({ip:'127.0.0.1',port:server.address().port,prefix:'/bridge'},{file,id,reference},'16','fixture',limit,()=>{})
  await assert.rejects(send(0),/上限/)
  assert.equal((await send(1)).image_id,id)
  mismatch=true
  await assert.rejects(send(1),/回执/)
  assert.equal(requests,2)
})
