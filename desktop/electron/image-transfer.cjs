// The renderer selects an existing catalog entry. Only this local release's
// pinned platform digests are eligible for workstation download.
const path=require('node:path')
const os=require('node:os')
const fs=require('node:fs')
const {mkdtemp,writeFile,stat,rm}=fs.promises
const {createHash,randomUUID}=require('node:crypto')
const {pipeline}=require('node:stream/promises')
const {createGunzip}=require('node:zlib')
const {promisify}=require('node:util')
const run=promisify(require('node:child_process').execFile)
const {request,resolveTarget}=require('./image-build.cjs')
const lockFile=path.join(__dirname,'redroid-images.json')
const catalog=JSON.parse(fs.readFileSync(fs.existsSync(lockFile)?lockFile:path.join(__dirname,'../../resources/redroid-images.json')))
const MB=1024**2
const sum=bytes=>'sha256:'+createHash('sha256').update(bytes).digest('hex')
const valid=id=>/^sha256:[0-9a-f]{64}$/.test(id)
const registry='https://registry-1.docker.io/v2/redroid/redroid/'
const bad=()=>Error('镜像内容校验失败，已停止导入')

function resolveSource(source) {
  const arch={x86_64:'amd64',arm64:'arm64'}[source?.architecture]
  const tag=source?.reference?.split(':')[1]
  const pinned=catalog[tag]
  if (!arch || !valid(pinned?.[arch]) || source.reference!=='redroid/redroid:'+tag ||
    source.android!==tag.split('.')[0] || source.arm_translation) throw Error('请选择兼容的 ReDroid 基础镜像')
  return {tag,arch,digest:pinned[arch],size:pinned.compressed_bytes[arch]}
}
async function registryGet(url,token) {
  const headers=token?{Authorization:'Bearer '+token,Accept:'application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json, application/octet-stream'}:{}
  const response=await fetch(url,{headers,signal:AbortSignal.timeout(1200000)})
  if(!response.ok) throw Error('Docker Hub 下载失败 · HTTP '+response.status)
  return response
}
async function metadata(response,digest) {
  const chunks=[]
  let length=0
  for await(const chunk of response.body){
    if((length+=chunk.length)>4*MB) throw bad()
    chunks.push(chunk)
  }
  const bytes=Buffer.concat(chunks)
  if(digest && sum(bytes)!==digest) throw bad()
  return bytes
}
async function downloadImage(dir,source,progress,get=registryGet) {
  const {arch,digest,size}=resolveSource(source)
  const auth=await get('https://auth.docker.io/token?service=registry.docker.io&scope=repository:redroid/redroid:pull')
  const token=JSON.parse((await metadata(auth)).toString()).token
  if(!token) throw Error('无法连接 Docker Hub')
  const manifest=JSON.parse(await metadata(await get(registry+'manifests/'+digest,token),digest))
  if(!valid(manifest.config?.digest)||!manifest.layers?.length||manifest.layers.length>128)throw bad()
  const id=manifest.config.digest
  const config=await metadata(await get(registry+'blobs/'+id,token),id)
  const image=JSON.parse(config)
  if(image.architecture!==arch || image.os!=='linux' || image.rootfs?.diff_ids?.length!==manifest.layers.length)throw bad()
  const Config=id.slice(7)+'.json', Layers=[]
  await writeFile(path.join(dir,Config),config)
  let compressed=0,raw=0,last=-1
  for(const [i,layer] of manifest.layers.entries()){
    if(!valid(layer.digest)) throw bad()
    const file='layer-'+i+'.tar'
    const response=await get(registry+'blobs/'+layer.digest,token)
    const digest=createHash('sha256'),diff=createHash('sha256')
    async function* checkCompressed(input){
      for await (const bytes of input){
        if((compressed+=bytes.length)>size+4*MB)throw bad()
        digest.update(bytes)
        const percent=Math.floor(compressed*100/size)
        if(percent!==last) progress('下载中 · '+(last=percent)+'%')
        yield bytes
      }
    }
    async function* checkRaw(input){
      for await(const bytes of input){
        if((raw+=bytes.length)>8*1024*MB)throw Error('解压后镜像超过 8 GiB')
        diff.update(bytes)
        yield bytes
      }
    }
    const transforms=layer.mediaType.endsWith('gzip')?[createGunzip()]:[]
    await pipeline(response.body,checkCompressed,...transforms,checkRaw,fs.createWriteStream(path.join(dir,file),{flags:'wx'}))
    if('sha256:'+digest.digest('hex')!==layer.digest || 'sha256:'+diff.digest('hex')!==image.rootfs.diff_ids[i])throw bad()
    Layers.push(file)
  }
  progress('正在打包…')
  const reference='kiloray/redroid-client:'+id.slice(7,23)
  await writeFile(path.join(dir,'manifest.json'),JSON.stringify([{Config,RepoTags:[reference],Layers}]))
  const file=path.join(dir,'android.tar.gz')
  await run('/usr/bin/tar',['-czf',file,'manifest.json',Config,...Layers],{
    cwd:dir,env:{PATH:'/usr/bin:/bin',COPYFILE_DISABLE:'1'},timeout:900000
  })
  return {file,id,reference}
}
async function uploadImage(target,archive,android,name,limit,progress){
  const size=(await stat(archive.file)).size
  const boundary='kiloray-'+randomUUID()
  const part=(key,value)=>'--'+boundary+'\r\nContent-Disposition: form-data; name="'+key+'"\r\n\r\n'+value+'\r\n'
  const start=Buffer.from(part('android',android)+part('name',name)+'--'+boundary+
    '\r\nContent-Disposition: form-data; name="file"; filename="android.tar.gz"\r\nContent-Type: application/octet-stream\r\n\r\n')
  const end=Buffer.from('\r\n--'+boundary+'--\r\n')
  const total=start.length+size+end.length
  if(total>limit*MB)throw Error('超过主机上传上限，请改用主机直接下载')
  async function* body(){
    yield start
    let sent=0,last=-1
    for await(const chunk of fs.createReadStream(archive.file)){
      const percent=Math.floor((sent+=chunk.length)*100/size)
      if(percent!==last)progress('上传中 · '+(last=percent)+'%')
      yield chunk
    }
    yield end
  }
  const receipt=await request(target,'/v1/import_image',{body:body(),headers:{
    'Content-Type':'multipart/form-data; boundary='+boundary,'Content-Length':total
  },finished:()=>progress('主机导入中…')})
  if(receipt?.imported!==true || receipt.image_id!==archive.id || receipt.name!==name ||
     receipt.reference!==archive.reference || String(receipt.android)!==android)
    throw Error('导入回执不匹配，请刷新核对镜像列表')
  return receipt
}
async function transferImage({host,source,name},hosts,remoteBase,progress){
  const target=resolveTarget(host,hosts,remoteBase)
  const {tag,size}=resolveSource(source)
  if(!name)name='redroid-'+tag.replace(/-latest$/,'')+'-client'
  if(!/^[A-Za-z0-9_.][A-Za-z0-9_.-]{0,63}$/.test(name)||name.endsWith('-'))throw Error('请检查配置名')
  const sources=await request(target,'/v1/image_sources')
  if(!sources.some(s=>s.reference===source.reference&&s.architecture===source.architecture&&!s.arm_translation))throw Error('目标主机不支持此镜像')
  const images=await request(target,'/v1/get_img_list')
  if(images.some(img=>img.name===name)) throw Error('同名镜像已存在，请更换配置名')
  const health=await request(target,'/v1/heartbeat')
  const limit=health.image_upload_limit_mib===4096?4096:512
  if(size>limit*MB)throw Error('超过主机上传上限，请使用主机直接下载')
  const dir=await mkdtemp(path.join(os.tmpdir(),'kiloray-image-'))
  try {
    const archive=await downloadImage(dir,source,progress)
    return await uploadImage(target,archive,source.android,name,limit,progress)
  } finally { await rm(dir,{recursive:true,force:true}) }
}
module.exports={transferImage,downloadImage,uploadImage,resolveSource}
