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
        <Search :size="15" /><span>{{ $t('快速查找') }}</span><kbd>⌘ K</kbd>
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
          <h1>{{ route.path === '/ios' ? $t('iOS 云机') : $t(currentPage.label) }}</h1>
        </div>
        <div class="topbar-right no-drag">
          <button class="ghost sm" @click="store.refreshAllHosts()" :disabled="store.loadingDevices" :aria-label="$t('刷新主机和云机')" :title="$t('刷新主机和云机')">
            <RefreshCw :size="15" :class="{ spin: store.loadingDevices }" />
          </button>
          <div v-if="route.path === '/cloud'" class="workspace-heading">
            <button class="primary" :aria-label="$t('新建云机')" @click="createCloud"><Plus :size="16" />{{ $t('新建') }}</button>
          </div>
        </div>
      </header>
      <main id="main-content" class="page-area" tabindex="-1">
        <div v-if="!store.hosts.length && ['/image', '/adi', '/backups'].includes(route.path)" class="page">
          <div class="panel-card resource-tools">{{ $t('暂无主机') }}<button @click="router.push('/host')">{{ $t('前往主机管理') }}</button></div>
        </div>
        <router-view v-else />
      </main>
    </div>
    <CommandPalette v-if="paletteOpen" @close="paletteOpen = false" />
  </div>
</template>

<script setup lang="ts">
const brandIcon = './brand/kiloray-icon.png'
function createCloud() { window.dispatchEvent(new Event('kiloray:create-cloud')) }
function focusMain() { document.getElementById('main-content')?.focus() }
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Smartphone, Server, Disc, Cpu, Globe, Archive, Workflow, Blocks, Network, Settings, Search, RefreshCw, Plus, PanelLeft } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import CommandPalette from './CommandPalette.vue'
const store = useAppStore()
const route = useRoute()
const router = useRouter()
const paletteOpen = ref(false)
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
function onKeyDown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); if (paletteOpen.value || !document.querySelector('.modal-backdrop')) paletteOpen.value = !paletteOpen.value }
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
    if (command.startsWith('navigate:')) router.push(command.slice(9))
    else if (command === 'search' && !document.querySelector('.modal-backdrop')) paletteOpen.value = true
    else if (command === 'sidebar') sidebarOpen.value = !sidebarOpen.value
    else if (command === 'refresh') store.refreshAllHosts()
    else if (command === 'create') router.push('/cloud').then(() => window.dispatchEvent(new Event('kiloray:create-cloud')))
  })
})
onBeforeUnmount(() => { window.removeEventListener('keydown', onKeyDown); compactWindow.removeEventListener('change', onCompactWindow); editorWindow.removeEventListener('change', collapseForEditor); disposeMenu?.() })
</script>

<style scoped>
.shell { display: flex; height: 100dvh; width: 100%; overflow: hidden; isolation:isolate; }
.sidebar {
  width: 226px; flex: 0 0 auto; display: flex; flex-direction: column;
  margin: 9px 0 9px 9px; border-radius: 22px;
  background: var(--sidebar-material);
  box-shadow: inset 0 0 0 1px var(--rim), 0 0 0 .5px var(--border), 0 6px 16px #28182c06;
}
.nav-item > span:first-of-type, .cmd-btn span { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.nav-item { min-width:0; }
:lang(es) .sidebar, :lang(pt) .sidebar { width:240px; flex-basis:240px; }
.sidebar-hidden .sidebar { display: none; }
.sidebar-hidden .topbar { padding-left: 88px; }
.window-space { height: 40px; flex-shrink: 0; }
.brand { padding: 9px 17px 21px; display: flex; align-items: center; gap: 11px; }
.brand-logo { flex:none; filter:drop-shadow(0 1px 2px #18151c26); }
.brand-name { font-size:1.19rem; font-weight:680; letter-spacing:.085em; }
.cmd-btn { margin:0 13px 20px; min-height:33px; padding:6px 11px; justify-content:flex-start; gap:7px; color:var(--muted); background:var(--well); border:none; box-shadow:inset 0 .65px 1px #130e1d12, 0 .6px 0 var(--rim); border-radius:12px; font-weight:400; font-size:.93rem; }
.cmd-btn kbd { margin-left:auto; font:inherit; font-size:.82rem; white-space:nowrap; }
.nav { flex:1; padding:0 11px 16px; overflow-y:auto; }
.nav-group + .nav-group { margin-top:22px; }
.nav-heading { color:var(--muted); font-size:.83rem; font-weight:550; padding:0 12px 6px; }
.nav-item { display:flex; align-items:center; gap:11px; min-height:36px; padding:8px 12px; margin-bottom:2px; border-radius:12px; color:var(--fg); text-decoration:none; transition:background-color .12s; }
.nav-item > svg { color:var(--muted); stroke-width:1.8; }
.nav-item:hover { background:var(--well); }
.nav-item.active { background:var(--raised); font-weight:590; box-shadow:var(--lift); }
.nav-item.active > svg { color:var(--fg); }
.nav-badge, .version { margin-left:auto; font-size:.88rem; color:var(--muted); font-variant-numeric:tabular-nums; }
.sidebar-foot { margin:10px 17px 0; padding:15px 6px 17px; border-top:.5px solid var(--border); display:flex; align-items:center; gap:9px; color:var(--muted); font-size:.88rem; }
.content-wrap { flex: 1; display: flex; flex-direction: column; min-width: 0; }
.topbar { min-height: 72px; padding: 18px 30px 14px 26px; display: flex; align-items: center; justify-content: space-between; flex-shrink: 0; gap: 12px; }
.topbar-left, .topbar-right { display:flex; align-items:center; gap:12px; }
.topbar h1 { margin:0; letter-spacing:-.035em; font-size:1.62rem; font-weight:650; line-height:1.25; }
.topbar .ghost { border-radius:50%; background:var(--raised); box-shadow:var(--lift); border:none; width:34px; height:34px; }
.topbar .ghost:hover { background:var(--card-hover); }
.topbar .primary { border-radius:20px; padding:7px 16px 7px 13px; min-height:34px; }
.page-area { flex: 1; overflow: hidden; display: flex; flex-direction: column; min-height: 0; }
.page-area:focus { outline: none; }
.skip-link { position: fixed; top: -80px; left: 240px; z-index: 9999; background: var(--card); color: var(--fg); padding: 12px; border-radius: 8px; }
.skip-link:focus { top: 10px; }
.spin { animation: spin 1s linear infinite; }
.sidebar-scrim { display: none; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (max-width: 1000px) { .sidebar { width: 200px; } .brand { padding-left: 14px; } }
@media (max-width: 760px) {
  .sidebar { position: absolute; inset: 0 auto 0 0; width: 222px; z-index: 101; backdrop-filter: blur(30px); background-color: var(--bg-elev); box-shadow: var(--shadow); }
  .sidebar-scrim { display: block; position: absolute; inset: 0; width: 100%; height: 100%; z-index: 100; background: #00000040; border: 0; border-radius: 0; }
  .topbar { padding-left: 80px; padding-right: 14px; }
  .topbar h1 { font-size: 1.4rem; }
  .skip-link { left: 80px; }
}
</style>
