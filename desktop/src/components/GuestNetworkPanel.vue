<template>
  <section class="panel-card guest-network" aria-labelledby="guest-network-title">
    <div class="page-head">
      <div class="resource-title">
        <span class="metal-icon"><GlobeLock :size="19" /></span>
        <div>
          <h2 id="guest-network-title">{{ $t('云机出口') }}</h2>
          <p id="guest-network-privacy">{{ $t('检测时，ipwho.is 会看到这台云机的出口 IP。') }}</p>
        </div>
      </div>
      <div class="resource-tools">
        <select v-model="selection" :aria-label="$t('检测云机')" :disabled="!devices.length || binding">
          <option v-if="!selected" disabled value="">{{ devices.length ? $t('选择云机') : $t('暂无运行中的云机') }}</option>
          <option v-for="device in devices" :key="devKey(device)" :value="devKey(device)">
            {{ device.name || device.db_id }} · {{ deviceAddress(device) }}
          </option>
        </select>
        <button :aria-label="$t('检测云机出口')" aria-describedby="guest-network-privacy"
          :disabled="!selected || busy || binding" @click="probe">
          <Activity :size="15" />{{ busy ? $t('检测中…') : result || error ? $t('重新检测') : $t('检测') }}
        </button>
      </div>
    </div>
    <div role="status" aria-live="polite" :aria-busy="busy">
      <dl v-if="result">
        <div><dt>{{ $t('出口 IP') }}</dt><dd class="mono">{{ result.ip }}</dd></div>
        <div><dt>{{ $t('IP 归属地') }}</dt><dd>{{ result.place || $t('未知') }}</dd></div>
        <div><dt>{{ $t('HTTPS 耗时') }}</dt><dd class="mono">{{ result.duration || $t('未知') }}</dd></div>
      </dl>
      <p v-else-if="error" class="error">{{ $t(error) }}</p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Activity, GlobeLock } from 'lucide-vue-next'
import { apiRequest } from '@/api/client'
import { devKey } from '@/deviceKey'
import { deviceAddress } from '@/hostIdentity'
import type { DeviceItem } from '@/types'

interface GeoResponse {
  ip: string
  country?: string
  country_code?: string
  region?: string
  city?: string
  latency_ms: number
}

const props = defineProps<{ devices: DeviceItem[]; binding: boolean }>()
const selection = ref(props.devices.length ? devKey(props.devices[0]) : '')
const selected = computed(() => props.devices.find(device => devKey(device) === selection.value))
const result = ref<{ ip: string; place: string; duration: string }>()
const busy = ref(false)
const error = ref('')
let revision = 0

// A new generation, an offline guest or an in-flight proxy change invalidates the sample.
watch([selection, () => !!selected.value, () => selected.value?.created, () => props.binding], () => {
  revision++
  if (!selected.value) selection.value = ''
  busy.value = false
  result.value = undefined
  error.value = ''
})

const failures: Record<number, string> = {
  404: '主机不支持出口检测',
  409: '云机当前不可用',
  429: '检测请求过于频繁，请稍后重试',
  501: '云机缺少出口检测组件',
  502: '云机无法完成 HTTPS 检测',
  504: '云机检测超时'
}

async function probe() {
  const device = selected.value
  if (!device || busy.value || props.binding) return
  const request = ++revision
  busy.value = true
  error.value = ''
  result.value = undefined
  try {
    const { code, data } = await apiRequest<GeoResponse>(device.host_ip,
      '/android_api/v1/ip_geo/' + encodeURIComponent(device.db_id), undefined,
      { port: device.host_port, timeoutMs: 30000 })
    if (request !== revision) return
    if (code !== 200 || !data?.ip) {
      error.value = failures[code] || '未获取到云机出口'
      return
    }
    const place = [data.country || data.country_code, data.region, data.city].filter(Boolean)
    result.value = {
      ip: data.ip,
      place: [...new Set(place)].join(' · '),
      duration: Number.isFinite(data.latency_ms) && data.latency_ms >= 0 ? data.latency_ms + ' ms' : ''
    }
  } catch (err) {
    if (request === revision) error.value = err instanceof Error && err.name === 'TimeoutError' ? '出口检测超时' : '无法连接云机主机'
  } finally {
    if (request === revision) busy.value = false
  }
}
</script>

<style scoped>
.guest-network { flex: none; }
.resource-tools { flex: 1 1 300px; justify-content: end; min-width: 0; }
.resource-tools select { flex: 1 1 160px; max-width: 320px; text-overflow: ellipsis; }
p, dt { color: var(--muted); font-size: .923rem; margin: 3px 0 0; }
dl, .error { border-top: 1px solid var(--border); margin: 16px 0 0; padding-top: 14px; }
dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 185px), 1fr)); gap: 14px; }
dd { margin: 5px 0 0; font-weight: 550; overflow-wrap: anywhere; user-select: text; }
.error { color: var(--danger); }
</style>
