<template>
  <div class="modal-backdrop" v-dialog="close" @click.self="close">
    <div class="modal" :aria-label="$t('客户端应用列表')">
      <header class="modal-head">
        <div class="resource-title">
          <span class="metal-icon"><AppWindow :size="18" /></span>
          <div>
            <h2>{{ $t('客户端应用列表') }}</h2>
            <small>{{ device.name || device.db_id }} · {{ deviceAddress(device) }}</small>
          </div>
        </div>
        <button class="ghost sm" :aria-label="$t('关闭对话框')" @click="close"><X :size="16" /></button>
      </header>
      <div class="modal-body">
        <div class="tools">
          <div class="segmented" role="group" :aria-label="$t('客户端列表筛选')">
            <button class="sm" :aria-pressed="!archived" :aria-label="$t('显示中')" @click="archived = false">
              {{ $t('显示中') }} <span>{{ packages.length - hiddenCount }}</span>
            </button>
            <button class="sm" :aria-pressed="archived" :aria-label="$t('已隐藏')" @click="archived = true">
              {{ $t('已隐藏') }} <span>{{ hiddenCount }}</span>
            </button>
          </div>
          <label class="resource-search">
            <Search :size="14" />
            <input ref="search" v-model="query" type="search" :aria-label="$t('搜索应用包名')" :placeholder="$t('搜索包名')" spellcheck="false" />
          </label>
          <button class="ghost sm" :aria-label="$t('刷新应用列表')" :disabled="loading" @click="load">
            <RefreshCw :size="15" />
          </button>
        </div>

        <div class="results" :aria-busy="loading" :style="{ '--rows': packages.length }">
          <div v-if="loading" class="status" role="status">{{ $t('正在读取应用…') }}</div>
          <div v-else-if="error" class="status" role="alert">
            {{ error }}
            <button class="sm" @click="load">{{ $t('重试') }}</button>
          </div>
          <div v-else-if="!filtered.length" class="status" role="status">
            {{ query.trim() ? $t('没有匹配的应用') : archived ? $t('暂无隐藏的应用') : $t('暂无显示的应用') }}
          </div>
          <ul v-else ref="rows" :aria-label="$t('应用包名')">
            <li v-for="(pkg, index) in filtered" :key="pkg">
              <span class="mono">{{ pkg }}</span>
              <button class="sm ghost" :aria-label="archived ? $t('恢复到客户端列表 {pkg}', { pkg }) : $t('从客户端列表隐藏 {pkg}', { pkg })"
                  @click="toggle(pkg, index)">
                <Eye v-if="archived" :size="14" /><EyeOff v-else :size="14" />
                {{ archived ? $t('恢复') : $t('隐藏') }}
              </button>
            </li>
          </ul>
        </div>
        <span class="sr-only" role="status">{{ announcement }}</span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { AppWindow, Eye, EyeOff, RefreshCw, Search, X } from 'lucide-vue-next'
import { apiRequest } from '@/api/client'
import { deviceAddress } from '@/hostIdentity'
import { useAppStore } from '@/stores/appStore'
import type { DeviceItem } from '@/types'

const { device } = defineProps<{ device: DeviceItem }>()
const emit = defineEmits<{ close: [] }>()
function close() { emit('close') }

// Only this sheet reads the local visibility preference. Nothing is sent to
// package management, the launcher, or the automation application's picker.
const port = device.host_port || 18182
const host = useAppStore().hosts.find(h => h.ip === device.host_ip && h.port === port)
const preference = 'kiloray.hiddenApps.' + JSON.stringify([host?.nodeId || device.host_ip, port, device.db_id])
const packages = ref<string[]>([])
const hidden = ref(new Set<string>())
const archived = ref(false)
const loading = ref(false)
const query = ref('')
const error = ref('')
const announcement = ref('')
const search = ref<HTMLInputElement>()
const rows = ref<HTMLUListElement>()
const hiddenCount = computed(() => packages.value.filter(pkg => hidden.value.has(pkg)).length)
const filtered = computed(() => {
  const term = query.value.trim().toLowerCase()
  return packages.value.filter(pkg => hidden.value.has(pkg) === archived.value && pkg.toLowerCase().includes(term))
})
watch([query, archived], () => rows.value?.scrollTo(0, 0))

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(preference) || '[]')
    if (!Array.isArray(saved) || !saved.every(item => typeof item === 'string')) throw Error()
    hidden.value = new Set(saved)
  } catch {
    error.value = t('无法读取本地列表设置')
    loading.value = false
    return
  }
  try {
    const path = '/android_api/v2/' + encodeURIComponent(device.db_id) + '/package/list'
    const result = await apiRequest<{ package_name: string }[]>(device.host_ip, path, undefined, { port, timeoutMs: 15000 })
    if (result.code !== 200 || !Array.isArray(result.data)) throw Error()
    const names = result.data.map(row => row?.package_name).filter(pkg => typeof pkg === 'string' && pkg)
    packages.value = [...new Set(names)].sort()
  } catch {
    error.value = t('无法读取云机应用列表')
  } finally {
    loading.value = false
  }
}

async function toggle(pkg: string, index: number) {
  const next = new Set(hidden.value)
  if (archived.value) next.delete(pkg)
  else next.add(pkg)
  try {
    if (next.size) localStorage.setItem(preference, JSON.stringify([...next]))
    else localStorage.removeItem(preference)
  } catch {
    error.value = t('无法保存本地列表设置')
    return
  }
  hidden.value = next
  announcement.value = archived.value ? t('已恢复到客户端列表 {pkg}', { pkg }) : t('已从客户端列表隐藏 {pkg}', { pkg })
  await nextTick()
  const buttons = rows.value?.querySelectorAll('button')
  const target = buttons?.[Math.min(index, buttons.length - 1)] ?? search.value
  target?.focus()
}

onMounted(load)
</script>

<style scoped>
.resource-title div { min-width:0; }
small { display:block; font-size:.92rem; font-weight:400; color:var(--muted); overflow-wrap:anywhere; }
.tools { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
.segmented span { font-variant-numeric:tabular-nums; color:var(--muted); }
.resource-search { min-width:120px; flex:1; }
.resource-search input { width:100%; }
.results {
  border-radius:14px; border:1px solid var(--border); background:var(--card); overflow:hidden;
  min-height:100px; height:clamp(140px, calc(var(--rows) * 3.5rem), min(48dvh,390px));
}
ul { list-style:none; margin:0; padding:0 14px; height:100%; overflow:auto; scroll-padding:8px; }
li { display:flex; align-items:center; justify-content:space-between; gap:12px; padding:8px 0; }
li + li { border-top:1px solid var(--border); }
li:is(:hover,:focus-within) { background:var(--card-hover); }
li button { flex:none; }
.mono { overflow-wrap:anywhere; user-select:text; font-size:.94rem; }
.status { display:flex; align-items:center; justify-content:center; height:100%; gap:10px; color:var(--muted); }
</style>
