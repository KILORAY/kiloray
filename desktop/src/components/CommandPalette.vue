<template>
  <div class="modal-backdrop cmd-backdrop" v-dialog="close" @click.self="close">
    <div class="modal cmd-palette" :aria-label="$t('搜索与快速跳转')">
      <div class="cmd-input-wrap">
        <Search :size="19" aria-hidden="true" />
        <input ref="inputEl" v-model="query" role="combobox" aria-autocomplete="list" aria-expanded="true"
          aria-controls="cmd-list" :aria-activedescendant="active?.id" :aria-label="$t('搜索云机或页面')"
          :placeholder="$t('搜索云机或页面')" autocomplete="off" spellcheck="false" @keydown="onKey" />
        <button v-if="query" class="ghost sm" :aria-label="$t('清除搜索')" @click="clear">
          <CircleX :size="17" aria-hidden="true" />
        </button>
        <button v-else class="ghost sm" :aria-label="$t('关闭')" @click="close">
          <X :size="17" aria-hidden="true" />
        </button>
      </div>
      <div id="cmd-list" ref="list" class="cmd-list" role="listbox" :aria-label="$t('快速查找')">
        <div v-for="group in groups" :key="group.label" role="group" :aria-label="$t(group.label)">
          <div class="cmd-heading" aria-hidden="true">{{ $t(group.label) }}</div>
          <div v-for="item in group.items" :key="item.id" :id="item.id" role="option"
            class="cmd-item" :class="{ first: item === active }" :aria-selected="item === active"
            @mousedown.prevent @click="execute(item)" @pointermove="point($event, item)">
            <component :is="item.icon" :size="17" aria-hidden="true" />
            <span class="cmd-label">{{ item.label }}</span>
            <span v-if="item.sub" class="cmd-sub mono">{{ item.sub }}</span>
            <CornerDownLeft class="enter-icon" :size="14" aria-hidden="true" />
          </div>
        </div>
      </div>
      <div v-if="!results.length" class="cmd-empty" role="status">
        <SearchX :size="25" aria-hidden="true" />{{ $t('无匹配项') }}
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { CircleX, CornerDownLeft, Search, SearchX, Smartphone, X } from 'lucide-vue-next'
import { t } from '@/i18n'
import { deviceAddress } from '@/hostIdentity'
import { devKey } from '@/deviceKey'
import { useAppStore } from '@/stores/appStore'
import type { DeviceItem } from '@/types'

type Page = { to: string; label: string; icon: typeof Smartphone }
type Result = { id: string; label: string; sub?: string; icon: typeof Smartphone; action: () => void }

const props = defineProps<{ pages: Page[] }>()
const emit = defineEmits<{ close: [] }>()
const router = useRouter()
const store = useAppStore()
const query = ref('')
const inputEl = ref<HTMLInputElement>()
const list = ref<HTMLElement>()
const selected = ref('')

const groups = computed(() => {
  const q = query.value.trim().toLowerCase()
  const pages: Result[] = props.pages
    .filter(page => [page.to, page.label, t(page.label)].some(s => s.toLowerCase().includes(q)))
    .map(page => ({
      id: 'cmd-page-' + page.to.slice(1), icon: page.icon, label: t(page.label),
      action: () => router.push(page.to)
    }))
  const phones: Result[] = []
  for (const d of store.devices) {
    if (d.state !== 'running') continue
    const label = d.name || d.db_id
    const sub = (d.os_type === 'ios' ? 'iOS' : 'Android') + ' · ' + deviceAddress(d)
    if (q && ![label, sub, d.db_id].some(s => s.toLowerCase().includes(q))) continue
    phones.push({
      id: 'cmd-phone-' + encodeURIComponent(devKey(d)), icon: Smartphone, label,
      sub: d.name ? sub + ' · ' + d.db_id : sub, action: () => openDevice(d)
    })
    // Keep navigation visible even with a large fleet. A search covers every running phone.
    if (!q && phones.length === 4) break
  }
  const sections = [{ label: '云机', items: phones }, { label: '功能页面', items: pages }]
  return (q ? sections.reverse() : sections).filter(group => group.items.length)
})
const results = computed(() => groups.value.flatMap(group => group.items))
const active = computed(() => results.value.find(item => item.id === selected.value) ?? results.value[0])

watch(query, () => {
  selected.value = ''
  if (list.value) list.value.scrollTop = 0
})

function close() { emit('close') }
function clear() {
  query.value = ''
  inputEl.value?.focus()
}
async function openDevice(d: DeviceItem) {
  try {
    if (!window.kilorayDesktop) throw Error()
    await window.kilorayDesktop.openPhoneWindow({
      osType: d.os_type, hostIp: d.host_ip, port: d.host_port || 18182, dbId: d.db_id, name: d.name || d.db_id,
      width: Number(d.width) || 480, height: Number(d.height) || 854
    })
  } catch { store.notify(t('独立窗口打开失败，请重试或重新打开客户端'), 'err') }
}
function execute(item: Result) {
  item.action()
  close()
}
function point(event: PointerEvent, item: Result) {
  if (event.movementX || event.movementY) selected.value = item.id
}
function onKey(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) {
    event.stopPropagation()
    return
  }
  const items = results.value
  if (!active.value || event.altKey || event.ctrlKey || event.metaKey) return
  if (event.key === 'Enter') {
    event.preventDefault()
    if (!event.repeat) execute(active.value)
    return
  }
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
  event.preventDefault()
  const step = event.key === 'ArrowDown' ? 1 : -1
  const index = (items.indexOf(active.value) + step + items.length) % items.length
  selected.value = items[index].id
  if (index === 0 && list.value) list.value.scrollTop = 0
  else document.getElementById(selected.value)?.scrollIntoView({ block: 'nearest' })
}
</script>

<style scoped>
.cmd-backdrop { align-items: flex-start; padding-top: min(14dvh, 120px); }
.cmd-palette { width: min(590px, 94vw); max-height: 80dvh; }
.cmd-input-wrap {
  display: flex; align-items: center; gap: 12px; padding: 12px 14px 12px 20px;
  color: var(--muted); border-bottom: 1px solid var(--border);
}
.cmd-input-wrap input { background: none; border: 0; padding: 0; font-size: 1.23rem; }
.cmd-input-wrap input:focus-visible { outline: none; }
.cmd-input-wrap:has(input:focus-visible) { border-color: var(--border-strong); }
.cmd-input-wrap:focus-within > svg { color: var(--fg); }
.cmd-input-wrap button { color: var(--muted); padding: 4px; border-radius: 50%; }
.cmd-list { min-height: 0; max-height: 413px; overflow-y: auto; overscroll-behavior: contain; padding: 0 9px 9px; }
.cmd-list:empty { padding: 0; }
.cmd-heading { padding: 13px 11px 5px; color: var(--muted); font-size: .87rem; font-weight: 550; }
.cmd-item {
  display: flex; align-items: center; gap: 11px; padding: 8px 12px;
  min-height: 37px; border-radius: 11px; cursor: pointer; user-select: none;
}
.cmd-item.first { background: var(--selection); box-shadow: inset 0 0 0 .5px var(--border); }
.cmd-heading + .cmd-item { scroll-margin-top: 32px; }
.cmd-label, .cmd-sub { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cmd-label { flex: 1; font-weight: 500; }
.cmd-sub { max-width: 56%; font-size: .855rem; }
.cmd-item > svg, .cmd-sub, .cmd-empty { color: var(--muted); }
.cmd-item.first > svg { color: var(--fg); }
.cmd-item:not(.first) .enter-icon { visibility: hidden; }
.cmd-empty { display: grid; justify-items: center; align-content: center; gap: 10px; min-height: min(140px, 44dvh); }
@media (max-width: 530px) {
  .cmd-item { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; row-gap: 2px; }
  .cmd-sub { grid-area: 2 / 2; max-width: 100%; }
  .enter-icon { grid-area: 1 / 3; }
}
@media (forced-colors: active) {
  .cmd-item.first { outline: 2px solid Highlight; outline-offset: -2px; }
}
</style>
