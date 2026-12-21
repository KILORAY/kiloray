<template>
  <details ref="details" class="gms">
    <summary>{{ checking ? $t('GMS 核验中…') : gmsLabel(image) }}</summary>
    <div class="panel">
      <div class="controls">
        <button class="sm" :aria-label="$t('核验镜像 GMS')" :disabled="locked || !image.reference" @click="emit('check')">
          <ScanSearch :size="14" />{{ checking ? $t('核验中…') : report ? $t('重新核验镜像') : $t('核验镜像') }}
        </button>
        <div class="resource-tools">
          <select v-model="selected" :aria-label="$t('GMS 运行检查云机')" :disabled="!running.length">
            <option v-if="!running.length" value="">{{ $t('此镜像暂无运行中的云机') }}</option>
            <option v-for="d in running" :key="d.db_id" :value="d.db_id">{{ d.name || d.db_id }}</option>
          </select>
          <button class="sm" :aria-label="$t('检查云机 GMS')" :disabled="!device || loading" @click="refresh">
            <RefreshCw :size="14" />{{ loading ? $t('检查中…') : $t('检查云机') }}
          </button>
        </div>
      </div>
      <p v-if="checkError" role="alert">{{ $t(checkError) }}</p>
      <p v-if="error" role="alert">{{ $t(error) }}</p>
      <table :aria-label="$t('GMS 组件')" aria-live="polite">
        <thead><tr><th>{{ $t('组件') }}</th><th>{{ $t('镜像系统 APK') }}</th><th>{{ $t('云机运行状态') }}</th></tr></thead>
        <tbody>
          <tr v-for="({ name, id }, index) in gmsComponents" :key="id">
            <th scope="row">{{ name }}</th>
            <td>
              <span v-if="report?.packages[id]" class="present" :title="report.packages[id]"><Check :size="14" />{{ $t('已预装') }}</span>
              <span v-else>{{ report ? $t('未预装') : $t('未核验') }}</span>
            </td>
            <td>{{ packageState(id, index) }}</td>
          </tr>
        </tbody>
      </table>
      <div v-if="status" role="status" class="result">
        <template v-if="status.data">
          <span>{{ status.data.booted ? $t('系统已启动') : $t('系统启动中') }}</span>
          <span v-if="status.data.booted">{{ status.data.store_launchable ? $t('Play 商店可启动') : $t('Play 商店不可启动') }}</span>
          <span v-if="status.data.crashes" :class="{ error: status.data.crashes.total }">{{ crashSummary(status.data) }}</span>
        </template>
        <span v-else>{{ $t('旧版主机 · 仅显示组件版本和启用状态') }}</span>
      </div>
    </div>
  </details>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { crashSummary } from '@/api/imageProfiles'
import { computed, ref, watch } from 'vue'
import { Check, RefreshCw, ScanSearch } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import type { HostRecord } from '@/types'
import { gmsCheck, gmsComponents, gmsLabel, readGmsStatus, type ImageProfile } from '@/api/imageProfiles'

const props = defineProps<{
  image: ImageProfile; host: HostRecord; locked: boolean; checking: boolean; checkError: string
}>()
const emit = defineEmits<{ check: [] }>()
const details = ref<HTMLDetailsElement>()
const report = computed(() => gmsCheck(props.image))
const store = useAppStore()
const running = computed(() => store.devices.filter(d =>
  d.state === 'running' && d.host_ip === props.host.ip && (d.host_port || 18182) === props.host.port &&
  !!props.image.reference && d.image === props.image.reference))
const selected = ref('')
const device = computed(() => running.value.find(d => d.db_id === selected.value))
const status = ref<Awaited<ReturnType<typeof readGmsStatus>>>()
const loading = ref(false)
const error = ref('')
let generation = 0

watch([() => props.checking, () => props.checkError, details], ([checking, message]) => {
  if (details.value && (checking || message)) details.value.open = true
}, { immediate: true, flush: 'post' })
watch(running, devices => {
  if (!device.value) selected.value = devices[0]?.db_id || ''
}, { immediate: true })
watch([selected, () => device.value?.created, () => props.image.image_id], () => {
  generation++
  error.value = ''
  status.value = undefined
  loading.value = false
})

function packageState(id: string, index: number) {
  if (status.value?.legacy) return status.value.legacy[index]
  if (!status.value?.data?.booted) return '—'
  const pkg = status.value.data.packages[id]
  if (!pkg.installed) return t('未安装')
  return [pkg.enabled ? t('已启用') : t('已停用'), pkg.system ? t('系统应用') : t('用户应用'), pkg.version || t('版本未知')].join(' · ')
}

async function refresh() {
  if (!device.value || loading.value) return
  const token = ++generation
  loading.value = true
  status.value = undefined
  error.value = ''
  try {
    const data = await readGmsStatus(props.host, device.value.db_id)
    if (token === generation) status.value = data
  } catch (e) {
    if (token === generation) error.value = e instanceof Error ? e.message : '组件状态读取失败'
  } finally {
    if (token === generation) loading.value = false
  }
}
</script>

<style scoped>
.gms { grid-column: 1 / -1; margin: -12px 0 0 48px; min-width: 0; font-size: .923rem; }
summary { cursor: pointer; color: var(--muted); width: fit-content; }
summary:hover { color: var(--fg); }
.panel { margin-top: 12px; background: var(--well); border-radius: 14px; padding: 14px 16px; }
.controls, .result { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.resource-tools { flex: 1 1 220px; min-width: 0; justify-content: end; }
.resource-tools select { flex: 1 1 140px; max-width: 230px; text-overflow: ellipsis; }
table { width: 100%; table-layout: fixed; border-collapse: collapse; margin-top: 10px; }
th, td { text-align: left; overflow-wrap: anywhere; font-weight: 450; padding: 8px 4px; }
thead th { color: var(--muted); }
th:nth-child(1) { width: 30%; }
th:nth-child(2) { width: 24%; }
tbody tr { border-top: 1px solid var(--border); }
.present { display: inline-flex; gap: 4px; align-items: center; }
.result { justify-content: flex-start; color: var(--muted); gap: 18px; padding: 8px 4px 0; }
[role=alert] { margin: 10px 0 0; color: var(--danger); overflow-wrap: anywhere; }
.result .error { color: var(--danger); }
@container (max-width: 775px) {
  .gms { margin-top: 2px; }
}
@container (max-width: 540px) {
  .gms { margin-left: 0; }
  .panel { padding: 10px; }
}
</style>
