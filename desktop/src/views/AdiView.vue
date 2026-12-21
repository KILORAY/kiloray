<template>
  <div class="page">
    <div class="page-head">
      <div class="resource-tools">
        <label class="resource-search"><Search :size="15"/><input type="search" v-model="keyword" :aria-label="$t('搜索机型或品牌')" :placeholder="$t('搜索品牌、型号或 ID')" /></label>
        <select v-model="aospFilter" :aria-label="$t('Android 版本')">
          <option value="">{{ $t('全部版本') }}</option>
          <option v-for="v in versions" :key="v" :value="v">Android {{ v }}</option>
        </select>
      </div>
      <button class="primary" @click="importAdi"><Upload :size="14" />{{ $t('导入模板') }}</button>
    </div>

    <div v-if="filtered.length" class="panel-card resource-list">
      <table class="table">
        <thead>
          <tr><th>{{ $t('机型') }}</th><th>{{ $t('品牌') }}</th><th>Android</th><th>{{ $t('模板 ID') }}</th><th><span class="sr-only">{{ $t('操作') }}</span></th></tr>
        </thead>
        <tbody>
          <tr v-for="a in filtered" :key="a.adiID">
            <td><div class="resource-title"><span class="metal-icon"><Smartphone :size="18" /></span><strong>{{ a.model }}</strong></div></td>
            <td>{{ a.brand }}</td>
            <td><span class="badge blue">{{ a.aosp_version || a.asopVersion || '—' }}</span></td>
            <td class="mono">{{ a.adiID }}</td>
            <td><div class="row-tools">
              <button class="sm" :aria-label="$t('模板详情')" @click="detailAdi = a"><Info :size="16" /></button>
              <button class="sm" :aria-label="$t('应用到云机')" @click="openApply(a)" :disabled="!compatible(a).length"><ArrowRightLeft :size="16" /></button>
            </div></td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-else class="resource-empty" role="status">
      <span class="metal-icon"><Smartphone :size="27" /></span><strong>{{ loading ? $t('读取中…') : $t(error) || (keyword ? $t('没有匹配的机型') : $t('暂无模板')) }}</strong>
      <button v-if="error" @click="load">{{ $t('重试') }}</button>
    </div>
    <div v-if="detailAdi" class="modal-backdrop" v-dialog="() => detailAdi = null" @click.self="detailAdi = null">
      <div class="modal">
        <div class="modal-head"><span>{{ detailAdi.brand }} {{ detailAdi.model }}</span></div>
        <div class="modal-body">
          <dl class="template-info">
            <dt>{{ $t('品牌') }}</dt><dd>{{ detailAdi.brand }}</dd>
            <dt>{{ $t('机型') }}</dt><dd>{{ detailAdi.model }}</dd>
            <dt>Android</dt><dd>{{ detailAdi.aosp_version || detailAdi.asopVersion }}</dd>
            <dt>{{ $t('模板 ID') }}</dt><dd class="mono">{{ detailAdi.adiID }}</dd>
          </dl>
        </div>
        <div class="modal-foot"><button @click="detailAdi = null">{{ $t('关闭') }}</button></div>
      </div>
    </div>

    <div v-if="applyAdi" class="modal-backdrop" v-dialog="() => applyAdi = null" @click.self="applyAdi = null">
      <div class="modal">
        <div class="modal-head"><span>{{ $t('切换机型 ·') }} {{ applyAdi.brand }} {{ applyAdi.model }}</span></div>
        <div class="modal-body">
          <div class="field">
            <label>{{ $t('选择目标云机') }}</label>
            <select v-model="applyDeviceId">
              <option v-for="d in compatible(applyAdi)" :key="devKey(d)" :value="devKey(d)">{{ d.name || d.db_id }} · {{ deviceAddress(d) }}</option>
            </select>
          </div>
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer">
            <input type="checkbox" v-model="applyWipe" style="width:auto" /> {{ $t('同时清空 /data 数据') }}
          </label>
        </div>
        <div class="modal-foot">
          <button @click="applyAdi = null">{{ $t('取消') }}</button>
          <button class="primary" :disabled="!applyDeviceId || applying" @click="confirmApply">
            {{ applying ? $t('切换中…') : $t('确认切换') }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { deviceAddress } from '@/hostIdentity'
import { devKey } from '@/deviceKey'
import { computed, ref, watch } from 'vue'
import { Upload, Info, Smartphone, Search, ArrowRightLeft } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { apiRequest, apiUploadFile, base64ToBlob } from '@/api/client'

const store = useAppStore()
const loading = ref(false)
const error = ref('')
const targets = computed(() => store.devices.filter(d => d.host_ip === store.activeHost.ip && (d.host_port || 18182) === store.activeHost.port))
const list = ref<any[]>([])
const keyword = ref('')
const aospFilter = ref('')
const versionOf = (a: any) => String(a.aosp_version ?? a.asopVersion ?? '')
const versions = computed(() => [...new Set(list.value.map(versionOf).filter(v => /^[1-9][0-9]?$/.test(v)))]
  .sort((a, b) => Number(b) - Number(a)))
const compatible = (a: any) => targets.value.filter(d => d.aosp_version && String(d.aosp_version) === versionOf(a))
const detailAdi = ref<any>(null)
const applyAdi = ref<any>(null)
const applyDeviceId = ref('')
const applyWipe = ref(false)
const applying = ref(false)

const filtered = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return list.value.filter(a => (!aospFilter.value || aospFilter.value === versionOf(a)) &&
    (!q || `${a.brand} ${a.model} ${a.adiID}`.toLowerCase().includes(q)))
})

let request = 0
async function load() {
  const token = ++request
  loading.value = true
  list.value = []
  error.value = ''
  const h = store.activeHost
  try {
    const res = await apiRequest(h.ip, '/v1/get_adi_list', undefined, { port: h.port })
    if (res.code !== 200 || !Array.isArray(res.data?.list)) throw new Error()
    if (token === request) list.value = res.data.list
  } catch {
    if (token === request) error.value = '无法读取模板'
  } finally { if (token === request) loading.value = false }
}
async function importAdi() {
  const picked = await window.kilorayDesktop?.pickFile({ filters: [{ name: 'ADI Zip', extensions: ['zip'] }] })
  if (!picked?.length) return
  const h = store.activeHost
  const b64 = await window.kilorayDesktop!.readFileBase64(picked[0].path)
  const form = new FormData()
  form.append('adiZip', base64ToBlob(b64), picked[0].name)
  const res = await apiUploadFile(h.ip, '/v1/import_adi', form, h.port)
  store.notify(res.code === 200 ? 'ADI 模板导入成功' : res.msg, res.code === 200 ? 'ok' : 'err')
  await load()
}
function openApply(a: any) {
  const choices = compatible(a)
  applyAdi.value = a
  applyDeviceId.value = choices.length ? devKey(choices[0]) : ''
  applyWipe.value = false
}
async function confirmApply() {
  if (!applyAdi.value) return
  const d = compatible(applyAdi.value).find((x) => devKey(x) === applyDeviceId.value)
  if (!d) return
  if (applyWipe.value && !confirm(t('切换机型并清空「{name}」的全部数据？此操作无法撤销。',{name:d.name || d.db_id}))) return
  applying.value = true
  try {
    const res = await apiRequest(d.host_ip, '/container_api/v1/replace_devinfo', {
      db_ids: [d.db_id], adiID: applyAdi.value.adiID, wipeData: applyWipe.value
    }, { port: d.host_port || 18182, timeoutMs: 180000 })
    if (res.code !== 200) { store.notify(t('切换失败') + ' · ' + res.msg, 'err'); return }
    store.notify(`已将 ${d.name || d.db_id} 切换为 ${applyAdi.value.brand} ${applyAdi.value.model}`, 'ok')
    applyAdi.value = null
    await store.refreshAllHosts()
  } finally {
    applying.value = false
  }
}
watch([() => store.activeHost.ip, () => store.activeHost.port], () => {
  aospFilter.value = ''
  detailAdi.value = applyAdi.value = null
  load()
}, { immediate: true })
</script>

<style scoped>
.template-info { display:grid; grid-template-columns:auto 1fr; gap:14px; }
.template-info dt { color:var(--muted); }
.template-info dd { overflow-wrap:anywhere; }

.table .mono { overflow-wrap:anywhere; }
.table th:last-child { width:112px; }
</style>
