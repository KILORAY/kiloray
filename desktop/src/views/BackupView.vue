<template>
  <div class="page">
    <div class="page-head">
      <label class="resource-search"><Search :size="15"/><input type="search" :aria-label="$t('搜索备份云机')" v-model.trim="query" :placeholder="$t('搜索云机或 ID')" /></label>
      <div class="resource-tools">
        <select v-model="hostId" :disabled="busy" :aria-label="$t('备份主机')">
          <option v-for="h in store.hosts" :key="h.id" :value="h.id">{{ hostLabel(h) }}</option>
        </select>
        <input hidden type="file" accept=".tar,.gz" ref="picker" @change="importBackup" />
        <button class="primary" :disabled="busy || !host" @click="picker?.click()"><Upload :size="15" />{{ busy ? $t('恢复中…') : $t('恢复备份') }}</button>
      </div>
    </div>
    <div v-if="devices.length" class="panel-card resource-list">
      <table class="table">
        <thead>
          <tr><th>{{ $t('云机') }}</th><th>{{ $t('状态') }}</th><th>{{ $t('主机') }}</th><th class="action">{{ $t('导出') }}</th></tr>
        </thead>
        <tbody>
          <tr v-for="d in devices" :key="devKey(d)">
            <td>
              <div class="resource-title">
                <span class="metal-icon"><Smartphone :size="18" /></span>
                <div class="device"><strong>{{ d.name || d.db_id }}</strong><span class="mono">{{ d.db_id }}</span></div>
              </div>
            </td>
            <td><span class="badge">{{ $t(label(d.state)) }}</span></td>
            <td class="mono">{{ deviceAddress(d) }}</td>
            <td class="action">
              <button class="sm ghost" :aria-label="$t('导出备份')" :disabled="!canExport(d.state)" @click="exportBackup(d)"><Download :size="16" /></button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="resource-empty" role="status">
      <span class="metal-icon"><Archive :size="28" /></span><strong>{{ query ? $t('没有匹配的云机') : $t('暂无云机') }}</strong>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { deviceAddress, hostLabel } from '@/hostIdentity'
import { computed, ref } from 'vue'
import { Archive, Search, Smartphone, Upload, Download } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { apiUploadFile, downloadBackup } from '@/api/client'
import { devKey } from '@/deviceKey'
import type { DeviceItem } from '@/types'

const store = useAppStore()
const query = ref('')
const picker = ref<HTMLInputElement>()
const busy = ref(false)
const hostId = ref(store.activeHost.id)
const host = computed(() => store.hosts.find(h => h.id === hostId.value))
const devices = computed(() => store.devices.filter(d => d.host_ip === host.value?.ip &&
  (d.host_port || 18182) === host.value?.port && [d.name, d.db_id].join(' ').toLowerCase().includes(query.value.toLowerCase())))
const canExport = (state: string) => ['stopped','exited','created'].includes(state)
const label = (state: string) => state === 'running' ? '运行中' : canExport(state) ? '已关机' : state
async function exportBackup(d: DeviceItem) {
  if (!canExport(d.state)) return
  try {
    await downloadBackup(d)
  } catch { store.notify('未能打开备份下载', 'err') }
}
async function importBackup(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  const h = host.value
  if (!h || !file || busy.value || !confirm(t('将「{file}」恢复至「{host}」？', {file:file.name, host:h.name}))) return
  busy.value = true
  try {
    const form = new FormData()
    form.append('file',file)
    const res = await apiUploadFile(h.ip, '/backup/import', form, h.port, 900000)
    if (res.code !== 200) throw new Error(res.msg)
    await store.refreshAllHosts()
  } catch (err) {
    store.notify(err instanceof Error ? err.message : '恢复失败', 'err')
  } finally { busy.value = false }
}
</script>

<style scoped>
.device { display:grid; min-width:0; gap:3px; overflow-wrap:anywhere; }
.device .mono { font-size:.87rem; color:var(--muted); }
.table .action { text-align:center; width:78px; }
</style>
