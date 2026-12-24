<template>
  <div class="shell" :class="{ 'sidebar-hidden': !sidebarOpen }">
    <a class="skip-link" href="#main-content" @click.prevent="focusMain">{{ $t('跳到主内容') }}</a>
    <aside id="app-sidebar" class="sidebar" :aria-label="$t('主导航')" :inert="!sidebarOpen">
      <div class="window-space drag-region" aria-hidden="true"></div>
      <div class="brand">
        <img class="brand-logo" :src="brandIcon" width="36" height="36" alt="" draggable="false" />
        <div class="brand-name" :aria-label="$t('KILORAY 千曜')">KILORAY</div>
      </div>
      <button class="cmd-btn" @click="paletteOpen = true" aria-keyshortcuts="Meta+K Control+K">
        <Search :size="15" /><span>{{ $t('快速查找') }}</span><kbd>{{ isMac ? '⌘ K' : 'Ctrl K' }}</kbd>
      </button>
      <nav class="nav" :aria-label="$t('功能页面')">
        <section v-for="group in navGroups" :key="group.label" class="nav-group" :aria-label="$t(group.label)">
          <div class="nav-heading">{{ $t(group.label) }}</div>
          <router-link v-for="item in group.items" :key="item.to" :to="item.to" class="nav-item" active-class="active" @click="closeCompactSidebar">
            <component :is="item.icon" :size="17" aria-hidden="true" />
            <span>{{ $t(item.label) }}</span><span v-if="item.badge !== undefined" class="nav-badge">{{ item.badge }}</span>
          </router-link>
        </section>
      </nav>
      <div class="sidebar-foot"><Server :size="15" /><span>{{ $t('主机在线') }}</span><span class="version">{{ onlineCount }} / {{ store.hosts.length }}</span></div>
    </aside>
    <button v-if="sidebarOpen" class="sidebar-scrim" :aria-label="$t('收起导航')" @click="sidebarOpen = false"></button>
    <div class="content-wrap">
      <header class="topbar drag-region">
        <div class="topbar-left no-drag">
          <button class="ghost sm" :aria-label="$t('切换侧栏')" :title="$t('切换侧栏')" aria-controls="app-sidebar" :aria-expanded="sidebarOpen" @click="sidebarOpen = !sidebarOpen"><PanelLeft :size="18" /></button>
          <h1>{{ $t(currentPage.label) }}</h1>
        </div>
        <div v-if="route.path === '/cloud'" id="cloud-systems" class="no-drag"></div>
        <div class="topbar-right no-drag">
          <button class="ghost sm task-btn" aria-haspopup="dialog" aria-controls="task-center" :aria-expanded="tasksOpen" @click="tasksOpen = !tasksOpen" :aria-label="$t('任务中心')" :title="$t('任务中心')">
            <ListChecks :size="15" />
            <span v-if="taskCenter.attentionCount" class="task-badge">{{ taskCenter.attentionCount }}</span>
          </button>
          <button class="ghost sm" @click="refresh" :disabled="refreshing" :aria-label="$t(refreshLabel)" :title="$t(refreshLabel)">
            <RefreshCw :size="15" :class="{ spin: refreshing }" />
          </button>
          <div v-if="route.path === '/cloud'" class="workspace-heading">
            <button class="primary" :aria-label="$t('新建云机')" @click="createCloud"><Plus :size="16" />{{ $t('新建') }}</button>
          </div>
        </div>
      </header>
      <main id="main-content" class="page-area" tabindex="-1">
        <div v-if="!store.hosts.length && ['/image', '/adi', '/backups'].includes(route.path)" class="page">
          <div class="resource-empty" role="status"><span class="metal-icon"><Server :size="26" /></span>
            <strong>{{ $t('暂无主机') }}</strong><button class="primary" @click="router.push('/host')">{{ $t('前往主机管理') }}</button></div>
        </div>
        <router-view v-else />
      </main>
    </div>
    <CommandPalette v-if="paletteOpen" :pages="navGroups.flatMap(group => group.items)" @close="paletteOpen = false" />
    <TaskCenterDrawer v-if="tasksOpen" @close="tasksOpen = false" />
  </div>
</template>

<script setup lang="ts">
const brandIcon = './brand/kiloray-icon.png'
function createCloud() { window.dispatchEvent(new Event('kiloray:create-cloud')) }
function focusMain() { document.getElementById('main-content')?.focus() }
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Smartphone, Server, Disc, Cpu, Globe, Archive, Workflow, Blocks, Network, Settings, Search, RefreshCw, Plus, PanelLeft, ListChecks, Database } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { useTaskCenterStore } from '@/stores/taskCenter'
import CommandPalette from './CommandPalette.vue'
import TaskCenterDrawer from './TaskCenterDrawer.vue'
const store = useAppStore()
const taskCenter = useTaskCenterStore()
const route = useRoute()
const router = useRouter()
const isPool = computed(() => route.path === '/resources')
const refreshing = computed(() => !isPool.value && store.loadingDevices)
const refreshLabel = computed(() => isPool.value ? '刷新资源池' : '刷新主机和云机')
function refresh() {
  if (isPool.value) window.dispatchEvent(new Event('kiloray:refresh-inventory'))
  else void store.refreshAllHosts()
}
const isMac = document.documentElement.classList.contains('macos') || navigator.platform.startsWith('Mac')
const paletteOpen = ref(false)
const tasksOpen = ref(false)
const sidebarOpen = ref(window.innerWidth > 760)
const onlineCount = computed(() => store.hosts.filter((h) => store.health[h.id]?.online).length)
type NavItem = { to: string; label: string; icon: typeof Smartphone; badge?: number }
const navGroups = computed<Array<{ label: string; items: NavItem[] }>>(() => [
  { label: '工作空间', items: [
    { to: '/cloud', label: '云机管理', icon: Smartphone, badge: store.devices.length },
    { to: '/host', label: '主机管理', icon: Server, badge: store.hosts.length }
  ] },
  { label: '资源', items: [
    { to: '/image', label: '系统镜像', icon: Disc },
    { to: '/adi', label: '机型模板', icon: Cpu },
    { to: '/proxy', label: '代理管理', icon: Globe },
    { to: '/resources', label: '资源池', icon: Database },
    { to: '/backups', label: '备份与恢复', icon: Archive }
  ] },
  { label: '工具', items: [
    { to: '/automation', label: '自动化', icon: Workflow },
    { to: '/plugins', label: '插件', icon: Blocks },
    { to: '/frp', label: '远程连接', icon: Network },
    { to: '/general', label: '设置', icon: Settings }
  ] }
])
const currentPage = computed(() => navGroups.value.flatMap(g => g.items).find(i => i.to === route.path) || navGroups.value[0].items[0])
function closeCompactSidebar() { if (window.innerWidth <= 760) sidebarOpen.value = false }
function sheetOpen() { return !!document.querySelector('.modal-backdrop,dialog[open],[aria-modal="true"]') }
function onKeyDown(e: KeyboardEvent) {
  if (e.isComposing || e.defaultPrevented || tasksOpen.value) return
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); if (paletteOpen.value || !sheetOpen()) paletteOpen.value = !paletteOpen.value }
  if (e.key === 'Escape') { paletteOpen.value = false; closeCompactSidebar() }
}
const editorWindow = window.matchMedia('(max-width: 950px)')
function collapseForEditor() {
  if (route.path === '/automation' && editorWindow.matches) sidebarOpen.value = false
}
watch(() => route.path, collapseForEditor, { immediate: true })
const compactWindow = window.matchMedia('(max-width: 760px)')
function onCompactWindow(event: MediaQueryListEvent) { if (event.matches) sidebarOpen.value = false }
let disposeMenu: (() => void) | undefined
onMounted(() => {
  window.addEventListener('keydown', onKeyDown)
  compactWindow.addEventListener('change', onCompactWindow)
  editorWindow.addEventListener('change', collapseForEditor)
  disposeMenu = window.kilorayDesktop?.onAppCommand((command) => {
    if (sheetOpen()) return
    if (command.startsWith('navigate:')) {
      closeCompactSidebar()
      router.push(command.slice(9))
    }
    else if (command === 'search') paletteOpen.value = true
    else if (command === 'sidebar') sidebarOpen.value = !sidebarOpen.value
    else if (command === 'refresh') refresh()
    else if (command === 'create') {
      if (route.path === '/cloud') createCloud()
      else router.push('/cloud').then(createCloud)
    }
  })
})
onBeforeUnmount(() => { window.removeEventListener('keydown', onKeyDown); compactWindow.removeEventListener('change', onCompactWindow); editorWindow.removeEventListener('change', collapseForEditor); disposeMenu?.() })
</script>

<style scoped>
.shell {
  /* The native controls end at x=86 pt. Leave 18 pt before the first toolbar action. */
  --window-clearance: calc(104 * var(--mac-point, 0px));
  --sidebar-inset: min(9px, calc(9 * var(--mac-point, 1px)));
  display: flex; height: 100dvh; width: 100%; overflow: hidden; isolation:isolate;
}
.sidebar {
  width: 214px; flex: 0 0 auto; display: flex; flex-direction: column;
  margin: var(--sidebar-inset) 0 var(--sidebar-inset) var(--sidebar-inset);
  border-radius: min(22px, calc(22 * var(--mac-point, 1px)));
  background: var(--sidebar-material);
  box-shadow: inset 0 0 0 1px var(--rim), 0 0 0 .5px var(--border), 0 6px 16px #28182c06;
}
.nav-item > span:first-of-type, .cmd-btn span { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.nav-item { min-width:0; }
:lang(es) .sidebar, :lang(pt) .sidebar { width:240px; flex-basis:240px; }
.sidebar-hidden .sidebar { display: none; }
.sidebar-hidden .topbar { padding-left: max(88px, var(--window-clearance)); }
.window-space { height: max(40px, calc(49 * var(--mac-point, 0px) - var(--sidebar-inset))); flex-shrink: 0; }
.brand { padding: 8px 17px 18px; display: flex; align-items: center; gap: 11px; }
.brand-logo { flex:none; filter:drop-shadow(0 1px 2px #18151c26); }
.brand-name { font-size:1.19rem; font-weight:680; letter-spacing:.085em; }
.cmd-btn { margin:0 13px 16px; min-height:33px; padding:6px 11px; justify-content:flex-start; gap:7px; color:var(--muted); background:var(--well); border:none; box-shadow:inset 0 .65px 1px #130e1d12, 0 .6px 0 var(--rim); border-radius:12px; font-weight:400; font-size:.93rem; }
.cmd-btn kbd { margin-left:auto; font:inherit; font-size:.82rem; white-space:nowrap; }
.nav { flex:1; padding:0 11px 16px; overflow-y:auto; }
.nav-group + .nav-group { margin-top:16px; }
.nav-heading { color:var(--muted); font-size:.83rem; font-weight:550; padding:0 12px 6px; }
.nav-item { display:flex; align-items:center; gap:11px; min-height:34px; padding:6px 12px; margin-bottom:2px; border-radius:12px; color:var(--fg); text-decoration:none; transition:background-color .12s; }
.nav-item > svg { color:var(--muted); stroke-width:1.8; }
.nav-item:hover { background:var(--well); }
.nav-item.active { background:var(--raised); font-weight:590; box-shadow:var(--lift); }
.nav-item.active > svg { color:var(--fg); stroke-width:2; }
.nav-badge, .version { margin-left:auto; font-size:.88rem; color:var(--muted); font-variant-numeric:tabular-nums; }
.sidebar-foot { margin:10px 17px 0; padding:15px 6px 17px; border-top:.5px solid var(--border); display:flex; align-items:center; gap:9px; color:var(--muted); font-size:.88rem; }
.content-wrap { flex: 1; display: flex; flex-direction: column; min-width: 0; }
.topbar { min-height: 72px; padding: 18px 30px 14px 26px; display: flex; align-items: center; justify-content: space-between; flex-shrink: 0; gap: 12px; }
/* The native control centers sit 31 pt below the top edge. */
.macos .topbar { min-height: max(52px, calc(62 * var(--mac-point))); padding-block: 8px; }
.topbar:has(#cloud-systems) { flex-wrap:wrap; }
#cloud-systems { display:flex; justify-content:center; flex:none; }
@media (max-width: 870px) {
  #cloud-systems { order:3; flex-basis:100%; }
}
.topbar-left, .topbar-right { display:flex; align-items:center; gap:10px; }
.topbar h1 { margin:0; letter-spacing:-.035em; font-size:1.62rem; font-weight:650; line-height:1.25; }
.topbar .ghost { border-radius:50%; background:var(--raised); box-shadow:var(--lift); border:none; width:34px; height:34px; }
.topbar .ghost:hover { background:var(--card-hover); }
.task-btn { position: relative; }
.task-badge {
  position: absolute; top: -3px; right: -3px; min-width: 16px; height: 16px;
  padding: 0 4px; border-radius: 999px; background: var(--accent); box-shadow:0 0 0 1.5px var(--bg);
  color: var(--accent-fg); font-size: 10px; font-weight: 700; display: grid; place-items: center;
}
.topbar .primary { border-radius:20px; padding:7px 16px 7px 13px; min-height:34px; }
.page-area { flex: 1; overflow: hidden; display: flex; flex-direction: column; min-height: 0; }
.page-area:focus { outline: none; }
.skip-link { position: fixed; top: -80px; left: 240px; z-index: 9999; background: var(--card); color: var(--fg); padding: 12px; border-radius: 8px; }
.skip-link:focus { top: 10px; }
.spin { animation: spin 1s linear infinite; }
.sidebar-scrim { display: none; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (max-height: 750px) {
  .brand { padding-block:5px 12px; }
  .cmd-btn { margin-bottom:12px; }
  .nav-heading { padding-bottom:3px; }
  .nav-group + .nav-group { margin-top:10px; }
  .nav-item { min-height:31px; padding-block:5px; margin-bottom:1px; }
  .sidebar-foot { margin-top:4px; padding-block:10px; }
}
@media (max-width: 1000px) { .sidebar { width: 200px; } .brand { padding-left: 14px; } }
@media (max-width: 760px) {
  .sidebar { position: absolute; inset: 0 auto 0 0; width: 222px; z-index: 101; backdrop-filter: blur(30px); background-color: var(--bg-elev); box-shadow: var(--shadow); }
  .sidebar-scrim { display: block; position: absolute; inset: 0; width: 100%; height: 100%; z-index: 100; background: #00000040; border: 0; border-radius: 0; }
  .topbar { padding-left: max(80px, var(--window-clearance)); padding-right: 14px; }
  .topbar h1 { font-size: 1.4rem; }
  .skip-link { left: max(80px, var(--window-clearance)); }
}
</style>
