<template>
  <div class="modal-backdrop" v-dialog="() => $emit('close')" @click.self="$emit('close')">
    <div class="modal" :aria-label="$t('搜索与快速跳转')" style="width:min(580px,92vw)">
      <div class="cmd-input-wrap">
        <Search :size="16" style="color:var(--muted)" />
        <input :aria-label="$t('搜索云机或页面')" ref="inputEl" v-model="query" :placeholder="$t('搜索云机或页面')" @keydown.esc="$emit('close')" @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)" @keydown.enter="runSelected" />
      </div>
      <div class="cmd-list">
        <button v-for="(item, idx) in results" :key="item.id" class="cmd-item" :class="{ first: idx === selectedIndex }" @click="execute(item)" @pointermove="selectedIndex = idx">
          <component :is="item.kind === 'device' ? Smartphone : PanelsTopLeft" :size="16" />
          <span class="cmd-label">{{ item.label }}</span>
          <span v-if="item.kind === 'device'" class="cmd-sub mono">{{ item.sub }}</span>
          <CornerDownLeft v-if="idx === selectedIndex" :size="14" class="enter-icon" />
        </button>
        <div v-if="!results.length" style="padding:18px;text-align:center;color:var(--muted)">{{ $t('无匹配项') }}</div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { deviceAddress } from '@/hostIdentity'
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Search, Smartphone, PanelsTopLeft, CornerDownLeft } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'

const emit = defineEmits<{ (e: 'close'): void }>()
const router = useRouter()
const store = useAppStore()
const query = ref('')
const selectedIndex = ref(0)
watch(query, () => { selectedIndex.value = 0 })
const inputEl = ref<HTMLInputElement | null>(null)

const pages = [
  { id: 'p-cloud', kind: 'page', label: '云机管理', sub: '/cloud', action: () => router.push('/cloud') },
  { id: 'p-host', kind: 'page', label: '主机管理', sub: '/host', action: () => router.push('/host') },
  { id: 'p-image', kind: 'page', label: '系统镜像', sub: '/image', action: () => router.push('/image') },
  { id: 'p-adi', kind: 'page', label: '机型模板', sub: '/adi', action: () => router.push('/adi') },
  { id: 'p-proxy', kind: 'page', label: '代理管理', sub: '/proxy', action: () => router.push('/proxy') },
  { id: 'p-backups', kind: 'page', label: '备份与恢复', sub: '/backups', action: () => router.push('/backups') },
  { id: 'p-auto', kind: 'page', label: '自动化', sub: '/automation', action: () => router.push('/automation') },
  { id: 'p-plugins', kind: 'page', label: '插件', sub: '/plugins', action: () => router.push('/plugins') },
  { id: 'p-frp', kind: 'page', label: '远程连接', sub: '/frp', action: () => router.push('/frp') },
  { id: 'p-gen', kind: 'page', label: '设置', sub: '/general', action: () => router.push('/general') }
]

const results = computed(() => {
  const q = query.value.trim().toLowerCase()
  const devItems = store.devices.filter(d => d.state === 'running').map((d) => ({
    id: 'd-' + d.host_ip + ':' + d.host_port + ':' + d.db_id,
    kind: 'device',
    label: d.name || d.db_id,
    sub: `${deviceAddress(d)} · ${d.db_id}`,
    action: () => window.kilorayDesktop?.openPhoneWindow({
      hostIp: d.host_ip, port: d.host_port || 18182, dbId: d.db_id, name: d.name,
      width: Number(d.width) || 480, height: Number(d.height) || 854
    })
  }))
  const all = [...devItems, ...pages.map(page => ({...page, label:t(page.label)}))]
  if (!q) return all.slice(0, 10)
  return all.filter((i) => i.label.toLowerCase().includes(q) || i.sub.toLowerCase().includes(q)).slice(0, 12)
})

function execute(item: { action: () => void }) {
  item.action()
  emit('close')
}
function move(delta: number) {
  if (!results.value.length) return
  selectedIndex.value = (selectedIndex.value + delta + results.value.length) % results.value.length
  document.querySelectorAll('.cmd-item')[selectedIndex.value]?.scrollIntoView({ block: 'nearest' })
}
function runSelected() {
  const item = results.value[selectedIndex.value]
  if (item) execute(item)
}

onMounted(() => inputEl.value?.focus())
</script>

<style scoped>
.cmd-input-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
}
.cmd-input-wrap input { border: none; background: transparent; padding: 0; font-size: 14px; }
.cmd-list { max-height: 360px; overflow-y: auto; padding: 6px; }
.cmd-item {
  display: flex;
  width: 100%;
  border: 0; background: transparent; justify-content: flex-start; text-align: left;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  cursor: pointer;
}
.cmd-item:hover, .cmd-item.first { background: var(--card-hover); }
.cmd-label { font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.enter-icon { margin-left: auto; color: var(--muted); }
.cmd-sub { white-space: nowrap; }
.cmd-sub { margin-left: auto; font-size: 11px; color: var(--muted); }
@media (max-width: 600px) { .cmd-sub { display: none; } }
</style>
