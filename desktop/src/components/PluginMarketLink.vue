<template>
  <div class="market-link">
    <button class="ghost" :title="$t('在浏览器中打开插件市场')" @click="visit"><Store :size="15"/>{{ $t('插件市场') }}<ArrowUpRight :size="13"/></button>
    <button v-if="saved" class="ghost sm" :aria-label="$t('更改插件市场地址')" :title="$t('更改插件市场地址')" @click="edit"><Settings2 :size="14"/></button>
  </div>
  <Teleport to="body">
    <div v-if="shown" class="modal-backdrop" v-dialog="close" @click.self="close">
      <form class="modal" @submit.prevent="save">
        <div class="modal-head">{{ $t('插件市场') }}<button type="button" class="sm ghost" :aria-label="$t('关闭市场设置')" @click="close"><X :size="16"/></button></div>
        <div class="modal-body">
          <label class="field">{{ $t('市场地址') }}<input v-model.trim="address" :aria-label="$t('市场地址')" placeholder="https://…" type="url" required/></label>
          <button type="button" class="sm ghost" @click="address=local">{{ $t('使用本机市场 · 8787') }}</button>
          <small>{{ $t('在浏览器中下载 .kplug，复制发布者公钥指纹，再回到这里安装。请核对市场地址。') }}</small>
          <small v-if="error" role="alert">{{ $t(error) }}</small>
        </div>
        <div class="modal-foot">
          <button v-if="saved" type="button" class="ghost" @click="forget">{{ $t('忘记地址') }}</button>
          <button type="button" @click="close">{{ $t('取消') }}</button><button class="primary">{{ $t('保存并打开') }}</button>
        </div>
      </form>
    </div>
  </Teleport>
</template>
<script setup lang="ts">
import { ref } from 'vue'
import { Store, ArrowUpRight, Settings2, X } from 'lucide-vue-next'

const local='http://127.0.0.1:8787/plugins'
const key='kiloray.pluginMarket'
function marketUrl(address:string){
  try {
    const u=new URL(address)
    const loopback=u.protocol==='http:' && ['localhost','127.0.0.1','[::1]'].includes(u.hostname)
    if((u.protocol!=='https:'&&!loopback)||u.username||u.password||u.search||u.hash)return ''
    if(u.pathname==='/') u.pathname='/plugins'
    return u.href
  } catch { return '' }
}
const official='https://o0o0o0o0o0o0.xyz/plugins'
const saved=ref(marketUrl(localStorage.getItem(key)??official))
const address=ref(''), error=ref(''), shown=ref(false)
function edit(){ address.value=saved.value; error.value=''; shown.value=true }
function close(){ shown.value=false }
function forget(){ localStorage.removeItem(key); saved.value=official; close() }
async function visit(){
  if(!saved.value)return edit()
  if(!window.kilorayDesktop?.openExternal){ edit(); error.value='请在桌面客户端打开市场'; return }
  try { await window.kilorayDesktop.openExternal(saved.value); close() }
  catch { edit(); error.value='无法打开浏览器，请检查市场地址' }
}
function save(){
  const url=marketUrl(address.value)
  if(!url){error.value='请填写 HTTPS 或本机地址，去掉账号、参数和锚点'; return}
  saved.value=url
  localStorage.setItem(key,url)
  void visit()
}
</script>
<style scoped>
.market-link{display:flex;align-items:center}
[role=alert]{color:var(--danger)}
</style>
