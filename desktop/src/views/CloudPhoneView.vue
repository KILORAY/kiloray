<template>
  <div class="cloud-layout" :class="{ 'filters-hidden': !filtersOpen }">
    <Teleport defer to="#cloud-systems">
      <WorkspaceTabs class="system-tabs" :label="$t('操作系统')" :items="systems" :model-value="platform" @update:model-value="selectPlatform" />
    </Teleport>
    <div class="workspace-body">
    <!-- Hosts & groups -->
    <aside id="device-filters" class="tree-pane" :aria-label="$t('云机筛选')">
      <div class="tree-sec">
        <div class="tree-head">
          <span>{{ $t('主机列表') }}</span><button class="ghost sm filters-close" :aria-label="$t('收起筛选')" @click="filtersOpen = false"><X :size="14" /></button>
          <div style="display:flex;gap:4px">
            <button class="ghost sm" :aria-label="$t('局域网自动扫描')" :title="$t('局域网自动扫描')" :disabled="store.scanningHosts" @click="store.scanLan()"><Radar :size="13" /></button>
            <button class="ghost sm" :aria-label="$t('手动添加主机')" :title="$t('手动添加主机')" @click="workspaceDialog = { host: true }"><Plus :size="13" /></button>
          </div>
        </div>
        <button class="tree-item" :aria-pressed="store.selectedHostId === 'all'" :class="{ active: store.selectedHostId === 'all' }" @click="store.selectedHostId = 'all'">
          <span>{{ $t('全部主机') }}</span>
          <span class="tree-count">{{ platformCount }}</span>
        </button>
        <div v-for="h in store.hosts" :key="h.id" class="group-row">
          <button class="tree-item host-filter" :aria-pressed="store.selectedHostId === h.id" :class="{ active: store.selectedHostId === h.id }" @click="store.selectedHostId = h.id">
          <span class="dot" :class="store.health[h.id]?.online ? 'on' : 'off'"></span>
          <span class="host-filter-label"><span class="ellipsis">{{ h.name }}</span><span class="host-address mono">{{ hostConnection(h) }} · {{ store.health[h.id]?.online ? $t('在线') : store.health[h.id] ? $t('离线') : $t('待检查') }}</span></span>
          </button>
          <button class="ghost sm danger" :aria-label="$t('移除主机 {name}', { name: h.name })" :title="$t('移除主机')" @click="removing = h"><Trash2 :size="13" /></button>
        </div>
        <button v-for="item in store.pendingHosts" :key="item.ip + ':' + item.port" class="tree-item host-filter lan-result"
          :aria-label="$t('配对局域网主机 {ip}', { ip: item.ip })" @click="workspaceDialog = { host: true, discovered: item }">
          <Radar :size="14" />
          <span class="host-filter-label"><span>{{ item.ip }}</span><span class="host-address mono">{{ $t('待配对 ·') }} {{ item.port }}</span></span>
        </button>
      </div>

      <div class="tree-sec" style="margin-top:12px">
        <div class="tree-head">
          <span>{{ $t('自定义分组') }}</span>
          <button class="ghost sm" :aria-label="$t('新建分组')" :title="$t('新建分组')" @click="workspaceDialog = {}"><FolderPlus :size="13" /></button>
        </div>
        <button class="tree-item" :aria-pressed="store.selectedGroupId === 'all'" :class="{ active: store.selectedGroupId === 'all' }" @click="store.selectedGroupId = 'all'">
          <Folder :size="14" /><span>{{ $t('全部分组') }}</span>
        </button>
        <div v-for="g in store.groups" :key="g.id" class="group-row">
          <button class="tree-item" :aria-pressed="store.selectedGroupId === g.id" :class="{ active: store.selectedGroupId === g.id }" @click="store.selectedGroupId = g.id"><Folder :size="14" /><span class="ellipsis">{{ groupName(g) }}</span></button>
          <button v-if="g.id !== 'default'" class="ghost sm" :aria-label="$t('重命名分组 {name}', { name: g.name })" :title="$t('重命名分组')" @click="workspaceDialog = { group: g }"><Pencil :size="12" /></button>
          <button v-if="g.id !== 'default'" class="ghost sm" :aria-label="$t('删除分组 {name}', { name: g.name })" :title="$t('删除分组')" @click="store.removeGroup(g.id)"><Trash2 :size="12" /></button>
        </div>
      </div>
    </aside>
    <button v-if="filtersOpen" class="filter-scrim" :aria-label="$t('收起主机与分组筛选')" @click="filtersOpen = false"></button>

    <!-- Main Wall -->
    <section class="wall-pane" :aria-label="$t('云机列表')" :aria-busy="store.loadingDevices">
      <div class="toolbar" :class="{ selecting: selectedDevices.length }" @keydown.esc="selectedKeys.clear()">
        <input type="checkbox" :aria-label="$t('全选云机')" :disabled="!visibleDevices.length" :checked="allSelected" :indeterminate="!!selectedDevices.length && !allSelected" @change="toggleSelectAll" />
        <span class="selection-count" aria-live="polite">{{ selectedDevices.length ? $t('{n} 已选', { n: selectedDevices.length }) : $t('{n} 台', { n: visibleDevices.length }) }}</span>
        <template v-if="!selectedDevices.length">
        <div class="filter-scope" :class="{ scoped: hasScope }">
          <button class="ghost sm filter-toggle" :aria-label="$t('切换主机与分组筛选')" :aria-expanded="filtersOpen" aria-controls="device-filters" @click="filtersOpen = !filtersOpen">
            <ListFilter :size="16" /><span class="ellipsis">{{ scopeLabel }}</span>
          </button>
          <button v-if="hasScope" class="ghost sm" :aria-label="$t('显示全部主机和分组')" @click="clearScope"><X :size="14" /></button>
        </div>
        <div class="search-box">
          <Search :size="15" />
          <input v-model="keyword" :aria-label="$t('搜索云机')" :placeholder="$t('搜索')" />
          <button v-if="keyword" class="ghost sm" :aria-label="$t('清除搜索')" @click="keyword = ''"><X :size="14" /></button>
        </div>
        <select class="state-choice" :aria-label="$t('按运行状态筛选')" v-model="stateFilter">
          <option value="all">{{ $t('全部状态') }}</option>
          <option value="running">{{ $t('运行中') }}</option>
          <option value="stopped">{{ $t('已关机') }}</option>
        </select>
        <div class="tools">
          <div v-if="viewMode === 'grid'" class="zoom-box">
            <input type="range" :min="minCard" max="360" :title="cardWidth + ' px'" step="1" v-model.number="cardWidth" :aria-label="$t('云机卡片缩放')" />
            <button v-if="manualWidth" class="ghost sm" :aria-label="$t('自动适配')" @click="resetWidth"><Scan :size="15" /></button>
          </div>
          <div v-if="viewMode === 'grid'" class="view-switch cadence" role="group" :aria-label="$t('预览频率')">
            <select v-if="isIos || !live" v-model.number="interval" :aria-label="$t('快照间隔')">
              <option v-for="s in intervals" :key="s" :value="s">{{ $t('{n} 秒', { n: s }) }}</option>
            </select>
            <button v-else class="sm wall-limit" :aria-label="$t('自动分配实时预览')" :aria-pressed="!allLive"
              :title="allLive ? $t('全部可见安卓云机实时预览，点击恢复自动分配') : $t('自动预览最多 4 台，悬停或键盘聚焦优先。打开投屏时优先保障操作流畅。点击改为全部')"
              @click="toggleLimit">{{ allLive ? $t('全部') : $t('自动') }}</button>
            <button v-if="!isIos" class="sm" :class="{ selected: live }" :aria-label="$t('实时预览')" :aria-pressed="live" @click="live = !live; paused = false">
              <MonitorPlay :size="15" />
            </button>
            <button class="sm" :class="{ selected: paused }" :aria-label="paused ? $t('恢复预览') : $t('暂停预览')" @click="paused = !paused">
              <Play v-if="paused" :size="14" /><Pause v-else :size="14" />
            </button>
          </div>
          <div class="view-switch" role="group" :aria-label="$t('显示方式')">
            <button v-for="v in views" :key="v.id" class="sm" :aria-label="$t(v.label)" :aria-pressed="viewMode === v.id" :class="{ selected: viewMode === v.id }" @click="viewMode = v.id"><component :is="v.icon" :size="15" /></button>
          </div>
        </div>
        </template>
        <template v-else>
          <div class="view-switch" role="group" :aria-label="$t('操作类型')">
            <button v-for="tab in actionTabs" :key="tab" class="sm" :aria-pressed="actionTab === tab" :class="{ selected: actionTab === tab }" @click="actionTab = tab">{{ $t(tab) }}</button>
          </div>
          <div class="batch-bar" role="group" :aria-label="$t(actionTab)">
            <template v-if="actionTab === '设备'">
              <button class="ghost sm" v-if="selectedRunning.length < selectedDevices.length" :aria-label="$t('开机')" @click="batchLifecycle('run')"><Play :size="15" />{{ $t('开机') }}</button>
              <button class="ghost sm" v-if="selectedRunning.length" :aria-label="$t('关机')" @click="batchLifecycle('stop')"><Square :size="14" />{{ $t('关机') }}</button>
              <button class="ghost sm" v-if="selectedRunning.length" :aria-label="$t('重启')" @click="batchLifecycle('reboot')"><RotateCw :size="15" />{{ $t('重启') }}</button>
              <button class="ghost sm" v-if="single && single.os_type !== 'ios'" :aria-label="$t('改名')" @click="openAction('rename', selectedDevices)"><Pencil :size="15" />{{ $t('改名') }}</button>
              <button class="ghost sm" v-if="single" :aria-label="$t('克隆')" @click="handleClone(single)"><Copy :size="15" />{{ $t('克隆') }}</button>
              <button class="ghost sm" v-if="single && single.os_type === 'ios'" :aria-label="$t('快照与恢复')" @click="openIosSnapshots(single)">{{ $t('快照') }}</button>
              <button class="ghost sm" v-if="single && !isIos" :aria-label="$t('真机认证与体检')" @click="authDevice = single"><ShieldCheck :size="15" />{{ $t('真机认证') }}</button>
              <button class="ghost sm" v-if="single" :aria-label="$t('查看详情')" @click="openAction('detail', selectedDevices)"><Info :size="15" /></button>
              <template v-if="selectedRunning.length >= 2">
                <select v-model="primaryKey" :aria-label="$t('群控主机')">
                  <option value="">{{ $t('主控云机') }}</option>
                  <option v-for="d in selectedRunning" :key="devKey(d)" :value="devKey(d)">{{ d.name || d.db_id }} · {{ deviceAddress(d) }}</option>
                </select>
                <button class="ghost sm" :aria-label="$t('群控同步')" :disabled="!selectedRunning.some(d => devKey(d) === primaryKey)" @click="launchGroupSync"><Radio :size="17" /></button>
              </template>
              <button class="ghost sm danger" :aria-label="$t('删除')" @click="batchDelete"><Trash2 :size="15" />{{ $t('删除') }}</button>
            </template>
            <template v-else-if="actionTab === '配置'">
              <select :aria-label="$t('移动分组')" @change="batchMoveGroup">
                <option value="">{{ $t('移动分组') }}</option>
                <option v-for="g in store.groups" :key="g.id" :value="g.id">{{ groupName(g) }}</option>
              </select>
              <button v-for="item in (isIos ? [] : configActions)" :key="item.mode" class="ghost sm" @click="openAction(item.mode, selectedDevices)">{{ $t(item.label) }}</button>
            </template>
            <template v-else>
              <button v-if="single" class="ghost sm" :aria-label="$t('应用管理')" :disabled="single.state !== 'running'" @click="applications = single"><AppWindow :size="15" />{{ $t('应用') }}</button>
              <button class="ghost sm" @click="openAction('apk', selectedDevices)"><Upload :size="15" />{{ $t('分发') }}</button>
              <button class="ghost sm" @click="openAction('shell', selectedDevices)"><Terminal :size="15" />Shell</button>
              <button class="ghost sm" v-if="single" @click="exportBackup(single)">{{ $t('备份') }}</button>
              <button class="ghost sm" @click="openAction('renew', selectedDevices)">{{ $t('新机') }}</button>
              <button class="ghost sm" :aria-label="$t('更换镜像')" @click="openAction('upgrade', selectedDevices)">{{ $t('更换镜像') }}</button>
              <button class="ghost sm danger" @click="batchLifecycle('reset')">{{ $t('重置') }}</button>
            </template>
          </div>
          <button class="ghost sm clear-selection" :aria-label="$t('清空选择')" @click="selectedKeys.clear()"><X :size="16" /></button>
        </template>
      </div>

      <div v-if="viewMode === 'grid'" :key="platform" class="grid-scroll">
        <div ref="wallGrid" class="phone-grid" :class="{ selecting: selectedDevices.length, dense: cardWidth <= 120 }" :style="{ gridTemplateColumns: `repeat(auto-fill, minmax(min(${cardWidth}px, 100%), ${cardWidth}px))` }">
          <div v-for="d in visibleDevices" :key="devKey(d)" class="phone-card" @contextmenu.prevent.stop="showDeviceMenu(d)" :class="{ checked: selectedKeys.has(devKey(d)) }">
            <label class="card-top" :title="d.name || d.db_id">
              <input type="checkbox" :checked="selectedKeys.has(devKey(d))" @change="toggleKey(devKey(d))" :aria-label="$t('选择 {name}', { name: d.name || d.db_id })" />
              <span class="device-name"><span class="ellipsis">{{ labels[devKey(d)].start }}</span><span class="name-tail">{{ labels[devKey(d)].end }}</span></span>
              <span class="dot" :class="{ off: d.state !== 'running' }" role="img" :aria-label="stateLabel(d.state)"></span>
            </label>
            <button class="preview" @pointerenter="prioritize(devKey(d))" @pointerleave="prioritize('')" @focus="prioritize(devKey(d), true)" :class="{ asleep: d.state !== 'running' }" :style="{ aspectRatio: `${Number(d.width) || 480} / ${Number(d.height) || 854}` }"
              :disabled="busyKeys.has(devKey(d))" :aria-label="$t(d.state === 'running' ? '打开投屏 {name}' : d.state === 'paused' ? '唤醒并打开投屏 {name}' : '启动 {name}', { name: d.name || d.db_id })"
              @click="(d.state === 'running' || d.state === 'paused') ? openPhone(d) : singleLifecycle('run', d)">
              <DevicePreview v-if="d.state === 'running'" :device="d" :live="live" :allowed="streams.has(devKey(d))" :paused="paused"
                :interval="focusedPhone && !allLive ? Math.max(interval, 15) : interval" @visibility="report" />
              <span v-else-if="!busyKeys.has(devKey(d))" class="preview-off"><Play :size="20" /></span>
              <span v-if="busyKeys.has(devKey(d))" class="preview-working"><LoaderCircle class="working" :size="20" /></span>
              <span v-else-if="d.state === 'running'" class="preview-overlay"><Maximize2 :size="20" /></span>
            </button>
          </div>
        </div>
        <div v-if="!visibleDevices.length" class="empty" role="status">
          <div class="empty-icon"><Smartphone :size="30" /></div>
          <h2>{{ emptyTitle }}</h2>
          <button v-if="!store.loadingDevices && platformCount" @click="clearFilters">{{ $t('清除筛选') }}</button>
          <button v-else-if="!store.loadingDevices && onlineHosts" class="primary" @click="createOpen = true"><Plus :size="14" />{{ $t('新建云机') }}</button>
          <button v-else-if="!store.hosts.length" @click="workspaceDialog = { host: true }">{{ $t('添加主机') }}</button>
          <button v-else-if="!store.loadingDevices" @click="store.refreshAllHosts()"><RefreshCw :size="14" />{{ $t('重连') }}</button>
        </div>
      </div>

      <!-- List View -->
      <div v-else :key="platform + '-list'" class="grid-scroll">
        <table class="table">
          <thead>
            <tr>
              <th style="width:32px"></th>
              <th>{{ $t('名称 / ID') }}</th>
              <th>{{ $t('状态') }}</th>
              <th>{{ $t('机型 / 系统') }}</th>
              <th>{{ $t(isIos ? '主机地址' : '主机 / ADB') }}</th>
              <th>{{ $t('操作') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="d in visibleDevices" :key="devKey(d)" @contextmenu.prevent.stop="showDeviceMenu(d)">
              <td><input type="checkbox" :checked="selectedKeys.has(devKey(d))" @change="toggleKey(devKey(d))" :aria-label="$t('选择 {name}', { name: d.name || d.db_id })" style="width:auto" /></td>
              <td>
                <div style="font-weight:600">{{ d.name || d.db_id }}</div>
                <div class="mono" style="font-size:11px;color:var(--muted)">{{ d.db_id }}</div>
              </td>
              <td><span class="badge" :class="d.state === 'running' ? 'ok' : ''">{{ stateLabel(d.state) }}</span></td>
              <td>{{ d.model || $t('虚拟机型') }} · {{ d.os_type === 'ios' ? 'iOS' : 'Android ' + (d.aosp_version || '—') }}</td>
              <td class="mono">{{ isIos || isRemoteHost(d.host_ip) ? deviceAddress(d) : d.host_ip + ':' + d.adb_port }}</td>
              <td>
                <div style="display:flex;gap:6px;align-items:center">
                  <button class="sm ghost" :disabled="busyKeys.has(devKey(d))" :aria-label="$t(d.state === 'running' ? '打开投屏 {name}' : d.state === 'paused' ? '唤醒并打开投屏 {name}' : '开机 {name}', { name: d.name || d.db_id })" @click="(d.state === 'running' || d.state === 'paused') ? openPhone(d) : singleLifecycle('run', d)">
                    <LoaderCircle v-if="busyKeys.has(devKey(d))" class="working" :size="15" />
                    <template v-else-if="d.state === 'running'"><MonitorPlay :size="15" />{{ $t('投屏') }}</template>
                    <template v-else-if="d.state === 'paused'"><MonitorPlay :size="15" />{{ $t('唤醒投屏') }}</template>
                    <template v-else><Play :size="15" />{{ $t('开机') }}</template>
                  </button>
                  <button v-if="d.state === 'running'" class="sm ghost" :disabled="busyKeys.has(devKey(d))" @click="singleLifecycle('stop', d)"><Square :size="13" />{{ $t('关机') }}</button>
                </div>
              </td>
            </tr>
            <tr v-if="!visibleDevices.length"><td colspan="6" class="list-empty" role="status">{{ emptyTitle }}</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    </div>
    <RemoveHostDialog v-if="removing" :host="removing" @close="removing = null" />
    <WorkspaceDialog v-if="workspaceDialog" v-bind="workspaceDialog" @close="workspaceDialog = null" />
    <ClientAppsDialog v-if="applications" :key="devKey(applications)" :device="applications" @close="applications = undefined" />
    <CreateCloudModal v-if="createOpen" :initial-os="platform" :initial-host-id="store.selectedHostId === 'all' ? undefined : store.selectedHostId"
      @close="createOpen = false" @created="onCreated" />
    <DeviceActionModal v-if="actionModal" :mode="actionModal.mode" :targets="actionModal.targets" @close="actionModal = null" @done="store.refreshAllHosts()" />
    <AuthenticityModal v-if="authDevice" :device="authDevice" :host-ip="authDevice.host_ip" :host-port="authDevice.host_port" @close="authDevice = null" />
    <IosViewerModal v-if="iosViewer" :device="iosViewer" @close="iosViewer = null" />
    <div v-if="iosSnapDevice" class="modal-backdrop" @click.self="iosSnapDevice = null">
      <div class="modal" style="width:min(540px,92vw)">
        <div class="modal-head">
          <div class="resource-title">{{ $t('iOS 关机快照与恢复') }} · {{ iosSnapDevice.name || iosSnapDevice.db_id }}</div>
          <button class="ghost sm" :aria-label="$t('关闭')" :disabled="iosSnapBusy" @click="iosSnapDevice = null"><X :size="16" /></button>
        </div>
        <div class="modal-body">
          <p v-if="iosSnapDevice.state === 'running'" style="margin:0;color:var(--muted);font-size:12px">
            {{ $t('创建或恢复快照需先关机，以保证磁盘数据一致性。') }}
          </p>
          <div class="row">
            <input v-model="iosSnapName" :placeholder="$t('快照名称（留空自动生成）')" :disabled="iosSnapBusy" />
            <button class="primary sm" style="flex:none" :disabled="iosSnapBusy || iosSnapDevice.state === 'running'" @click="createIosSnapshot">
              {{ iosSnapBusy ? $t('处理中…') : $t('创建快照') }}
            </button>
          </div>
          <div v-if="!iosSnapshots.length" style="padding:18px 0;text-align:center;color:var(--muted);font-size:12px">{{ $t('暂无快照') }}</div>
          <div v-else style="display:flex;flex-direction:column;gap:8px;max-height:280px;overflow:auto">
            <div v-for="s in iosSnapshots" :key="s.id" style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 10px;border-radius:8px;background:var(--well)">
              <div style="min-width:0">
                <div style="font-weight:500;font-size:13px">{{ s.name }}</div>
                <div class="mono" style="font-size:11px;color:var(--muted)">{{ s.id }} · {{ Math.max(1, Math.round((s.size_bytes || 0) / 1048576)) }} MB</div>
              </div>
              <div style="display:flex;gap:6px;flex:none">
                <button class="sm" :disabled="iosSnapBusy || iosSnapDevice.state === 'running'" @click="restoreIosSnapshot(s.id)">{{ $t('恢复') }}</button>
                <button class="sm ghost danger" :disabled="iosSnapBusy" @click="deleteIosSnapshot(s.id)">{{ $t('删除') }}</button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { useRoute, useRouter } from 'vue-router'
import WorkspaceTabs from '@/components/WorkspaceTabs.vue'
import { deviceAddress, hostConnection, isRemoteHost } from '@/hostIdentity'
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import {
  X, ListFilter, RefreshCw, Radar, Plus, FolderPlus, Folder, Trash2, Search, LayoutGrid, List,
  Play, Pause, Square, RotateCw, Upload, Terminal, Smartphone, MonitorPlay,
  Pencil, Copy, Info, Maximize2, LoaderCircle, Radio, Scan, AppWindow, ShieldCheck
} from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { apiRequest, downloadBackup } from '@/api/client'
import { setProxy } from '@/api/proxy'
import type { DeviceItem, HostRecord } from '@/types'
import { useWallPreview } from '@/composables/wallPreview'
import DevicePreview from '@/components/DevicePreview.vue'
import RemoveHostDialog from '@/components/RemoveHostDialog.vue'
import WorkspaceDialog from '@/components/WorkspaceDialog.vue'
import ClientAppsDialog from '@/components/ClientAppsDialog.vue'
import { devKey } from '@/deviceKey'
import CreateCloudModal from '@/components/CreateCloudModal.vue'
import DeviceActionModal, { type ActionMode } from '@/components/DeviceActionModal.vue'
import AuthenticityModal from '@/components/AuthenticityModal.vue'
import IosViewerModal from '@/components/IosViewerModal.vue'

const store = useAppStore()
const authDevice = ref<DeviceItem | null>(null)
const removing = ref<HostRecord | null>(null)
type Platform = 'android' | 'ios'
const route = useRoute()
const router = useRouter()
const platform = computed<Platform>(() => route.query.os === 'ios' || route.query.os === 'android'
  ? route.query.os : localStorage.getItem('wall.platform') === 'ios' ? 'ios' : 'android')
const isIos = computed(() => platform.value === 'ios')
const platformCount = computed(() => store.devices.filter(d => (d.os_type === 'ios') === isIos.value).length)
const iosCount = computed(() => store.filteredDevices.filter(d => d.os_type === 'ios').length)
const androidCount = computed(() => store.filteredDevices.length - iosCount.value)
const systems = computed(() => [
  { value: 'android', label: 'Android', count: androidCount.value },
  { value: 'ios', label: 'iOS', count: iosCount.value }
] as const)
function selectPlatform(os: Platform) {
  if (os !== platform.value) router.replace({ path: '/cloud', query: { ...route.query, os } })
}
function onCreated(os: Platform) {
  selectPlatform(os)
  store.refreshAllHosts()
}
const keyword = ref('')
const stateFilter = ref('all')
// Keep existing Android layout preferences and remember a separate layout for taller iOS screens.
const wallKey = (key: string) => (isIos.value ? 'wall.ios.' : 'wall.') + key
const minCard = 80
function savedWidth() {
  const width = Number(localStorage.getItem(wallKey('cardWidth')))
  return width >= minCard && width <= 360 ? width : 0
}
const manualWidth = ref(savedWidth())
const viewMode = ref<'grid' | 'list'>('grid')
watch(viewMode, value => localStorage.setItem(wallKey('view'), value))
const wallGrid = ref<HTMLDivElement>()
const wallWidth = ref(0)
watch(wallGrid, (el, _, cleanup) => {
  if (!el) return
  let frame = 0
  wallWidth.value = el.clientWidth
  const observer = new ResizeObserver(([entry]) => {
    const width = Math.floor(entry.contentRect.width)
    cancelAnimationFrame(frame)
    if (width !== wallWidth.value) frame = requestAnimationFrame(() => { wallWidth.value = width })
  })
  observer.observe(el)
  cleanup(() => { observer.disconnect(); cancelAnimationFrame(frame) })
})
function resetWidth() {
  manualWidth.value = 0
  localStorage.removeItem(wallKey('cardWidth'))
}
const { report, prioritize, streams, allLive, toggleLimit, focusedPhone } = useWallPreview()
const live = ref(localStorage.getItem('wall.preview') === 'live')
const paused = ref(false)
const intervals = [2, 5, 8, 15, 30, 60]
const interval = ref(intervals.find(s => s === Number(localStorage.getItem('wall.interval'))) || 8)
watch(live, value => localStorage.setItem('wall.preview', value ? 'live' : 'snapshot'))
watch(interval, value => localStorage.setItem('wall.interval', String(value)))
const workspaceDialog = ref<{ host?: boolean; discovered?: import('@/types').LanHost; group?: { id: string; name: string } } | null>(null)
const primaryKey = ref('')
const createOpen = ref(false)
const filtersOpen = ref(false)
const hasScope = computed(() => store.selectedHostId !== 'all' || store.selectedGroupId !== 'all')
const groupName = (g: { id: string; name: string }) => g.id === 'default' && g.name === '默认分组' ? t('默认分组') : g.name
const scopeLabel = computed(() => {
  const host = store.hosts.find(h => h.id === store.selectedHostId)?.name
  const group = store.groups.find(g => g.id === store.selectedGroupId)
  return [host, group && groupName(group)].filter(Boolean).join(' · ') || t('全部主机')
})
const views = [{ id: 'grid', icon: LayoutGrid, label: '网格视图' }, { id: 'list', icon: List, label: '列表视图' }] as const
const actionTabs = computed(() => isIos.value ? ['设备', '配置'] : ['设备', '配置', '工具'])
const actionTab = ref('设备')
const configActions = [
  { mode: 'resources', label: '资源与策略' }, { mode: 'proxy', label: '代理' }, { mode: 'gps', label: '定位' },
  { mode: 'locale', label: '语言与时区' }, { mode: 'prop', label: '属性' }
] as const
const actionModal = ref<{ mode: ActionMode; targets: DeviceItem[] } | null>(null)
const applications = ref<DeviceItem>()
const selectedKeys = reactive(new Set<string>())
watch(platform, os => {
  localStorage.setItem('wall.platform', os)
  selectedKeys.clear()
  primaryKey.value = ''
  actionTab.value = '设备'
  keyword.value = ''
  stateFilter.value = 'all'
  manualWidth.value = savedWidth()
  viewMode.value = localStorage.getItem(wallKey('view')) === 'list' ? 'list' : 'grid'
}, { immediate: true })
const visibleDevices = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return store.filteredDevices.filter((d) => {
    if ((d.os_type === 'ios') !== isIos.value) return false
    if (stateFilter.value === 'running' && d.state !== 'running') return false
    if (stateFilter.value === 'stopped' && d.state === 'running') return false
    if (!q) return true
    return (d.name || '').toLowerCase().includes(q) || d.db_id.toLowerCase().includes(q) || (d.model || '').toLowerCase().includes(q)
  }).sort((a, b) => Number(b.state === 'running') - Number(a.state === 'running'))
})

const cardWidth = computed({
  get() {
    if (manualWidth.value) return manualWidth.value
    const gap = 12
    const capacity = Math.floor((wallWidth.value + gap) / (124 + gap))
    const columns = Math.max(1, Math.min(capacity, visibleDevices.value.length))
    return Math.min(148, Math.max(124, Math.floor((wallWidth.value + gap) / columns) - gap))
  },
  set(value: number) {
    manualWidth.value = value
    localStorage.setItem(wallKey('cardWidth'), String(value))
  }
})

const labels = computed(() => {
  const counts = new Map<string, number>()
  for (const d of visibleDevices.value) {
    const name = d.name || d.db_id
    counts.set(name, (counts.get(name) || 0) + 1)
  }
  return Object.fromEntries(visibleDevices.value.map(d => {
    const name = d.name || d.db_id
    const chars = Array.from(name)
    const duplicate = counts.get(name)! > 1
    const end = duplicate ? ' · ' + d.db_id.slice(-5) : chars.length > 16 ? chars.splice(-6).join('') : ''
    return [devKey(d), { start: chars.join(''), end }]
  }))
})

const selectedDevices = computed(() => visibleDevices.value.filter((d) => selectedKeys.has(devKey(d))))
const single = computed(() => selectedDevices.value.length === 1 ? selectedDevices.value[0] : undefined)
watch(selectedDevices, list => {
  if (!list.length) actionTab.value = '设备'
  if (!list.some(d => devKey(d) === primaryKey.value && d.state === 'running')) primaryKey.value = ''
})
const selectedRunning = computed(() => selectedDevices.value.filter((d) => d.state === 'running'))

const onlineHosts = computed(() => store.hosts.filter(h => store.health[h.id]?.online).length)
const emptyTitle = computed(() => t(store.loadingDevices ? '正在连接工作空间…' : !store.hosts.length ? '暂无主机' : platformCount.value ? '没有匹配的云机' : onlineHosts.value ? '暂无云机' : '主机离线'))
const states: Record<string, string> = { running: '运行中', stopped: '已关机', exited: '已关机', created: '待启动', paused: '已冻结' }
function stateLabel(state: string) { return states[state] ? t(states[state]) : state }
function clearScope() { store.selectedHostId = 'all'; store.selectedGroupId = 'all' }
function clearFilters() { keyword.value = ''; stateFilter.value = 'all'; clearScope() }
function createFromMenu() { if (document.querySelector('.modal-backdrop')) return; if (!store.hosts.length) workspaceDialog.value = { host: true }; else createOpen.value = true }

const allSelected = computed(() => visibleDevices.value.length > 0 && visibleDevices.value.every((d) => selectedKeys.has(devKey(d))))

function toggleKey(k: string) {
  if (selectedKeys.has(k)) selectedKeys.delete(k)
  else selectedKeys.add(k)
}
function toggleSelectAll() {
  if (allSelected.value) selectedKeys.clear()
  else visibleDevices.value.forEach((d) => selectedKeys.add(devKey(d)))
}
async function showDeviceMenu(device: DeviceItem) {
  if (busyKeys.has(devKey(device))) return
  try {
    const proxyTargets = device.os_type === 'ios' ? [] :
      (selectedKeys.has(devKey(device)) ? selectedRunning.value : [device])
        .filter(item => item.os_type !== 'ios' && item.state === 'running')
    const action = await window.kilorayDesktop?.phoneMenu(device.state === 'running', proxyTargets.length, device.os_type)
    if (!action || (device.os_type === 'ios') !== isIos.value) return
    const d = store.devices.find(item => devKey(item) === devKey(device) && item.created === device.created)
    if (!d || d.state !== device.state || busyKeys.has(devKey(d))) {
      store.notify(t('云机状态已变化，请重新选择'), 'err')
      return
    }
    if (action.startsWith('proxy:') && proxyTargets.length) {
      const key = action.slice(6)
      const node = key === 'off' ? null : store.proxies.find(item => item.id === key)
      if (node === undefined || proxyTargets.some(target => busyKeys.has(devKey(target)) ||
        !store.devices.some(item => devKey(item) === devKey(target) && item.created === target.created && item.state === 'running'))) {
        store.notify(t('代理或云机状态已变化，请重新选择'), 'err')
        return
      }
      for (const target of proxyTargets) busyKeys.add(devKey(target))
      let failures = 0
      try {
        for (let i = 0; i < proxyTargets.length; i += 4) {
          const results = await Promise.allSettled(proxyTargets.slice(i, i + 4).map(target => setProxy(target, node)))
          failures += results.filter(result => result.status === 'rejected').length
        }
      } finally {
        for (const target of proxyTargets) busyKeys.delete(devKey(target))
      }
      if (failures) store.notify(t('{n} 台云机代理设置未确认', { n: failures }), 'err')
      return
    }
    switch (action) {
      case 'open': return openPhone(d)
      case 'compact': case 'regular': case 'fit': return openPhone(d, action)
      case 'apps': applications.value = d; break
      case 'detail': case 'rename': openAction(action, [d]); break
      case 'automation': await router.push({path:'/automation', query:{device:devKey(d)}}); break
      case 'run': await singleLifecycle('run', d); break
      case 'stop': case 'reboot':
        if (confirm(t(action === 'stop' ? '确定关闭云机「{name}」？' : '确定重启云机「{name}」？', { name: d.name || d.db_id })))
          await singleLifecycle(action, d)
    }
  } catch { store.notify(t('未能打开云机操作，请重试'), 'err') }
}
const iosViewer = ref<DeviceItem | null>(null)
async function openPhone(d: DeviceItem, preset?: 'compact' | 'regular' | 'fit') {
  let target = d
  if (target.state === 'paused') {
    const key = devKey(target)
    if (busyKeys.has(key)) return
    busyKeys.add(key)
    try {
      const port = target.host_port || 18182
      const wakeRes = await apiRequest(target.host_ip, '/container_api/v1/wake', { db_id: target.db_id }, { port, timeoutMs: 15000 })
      if (wakeRes.code !== 200) {
        store.notify(wakeRes.msg || t('云机解冻失败，请稍后重试'), 'err')
        return
      }
      // Wait briefly until inventory reports running + stream/relay ready so WebSocket upgrades cleanly (101).
      const deadline = Date.now() + 6000
      while (Date.now() < deadline) {
        const inv = await apiRequest(target.host_ip, '/container_api/v1/get_db', {}, { port, timeoutMs: 5000 })
        const fresh = (inv.data?.list || []).find((item: any) => item.db_id === target.db_id)
        if (fresh && fresh.state === 'running' && (fresh.stream_ready === true || fresh.relay_ready === true)) {
          target = {
            ...target,
            ...fresh,
            host_ip: d.host_ip,
            host_port: d.host_port,
            host_address: d.host_address
          }
          break
        }
        await new Promise((resolve) => setTimeout(resolve, 250))
      }
      await store.refreshAllHosts()
    } catch (e: any) {
      store.notify(e?.message || t('云机唤醒失败，请稍后重试'), 'err')
      return
    } finally {
      busyKeys.delete(key)
    }
  } else if (target.state !== 'running') {
    store.notify(t('请先启动云机再打开投屏'), 'info')
    return
  }
  try {
    if (!window.kilorayDesktop) {
      if (target.os_type === 'ios') { iosViewer.value = target; return }
      throw Error()
    }
    await window.kilorayDesktop.openPhoneWindow({
      osType: target.os_type, hostIp: target.host_ip, port: target.host_port || 18182, dbId: target.db_id, name: target.name || target.db_id,
      width: Number(target.width) || 480, height: Number(target.height) || 854, preset
    })
  } catch { store.notify(t('独立窗口打开失败，请重试或重新打开客户端'), 'err') }
}

function openAction(mode: ActionMode, targets: DeviceItem[]) {
  actionModal.value = { mode, targets }
}

const iosSnapDevice = ref<DeviceItem | null>(null)
const iosSnapshots = ref<any[]>([])
const iosSnapName = ref('')
const iosSnapBusy = ref(false)

async function handleClone(d: DeviceItem) {
  if (d.os_type !== 'ios') { openAction('clone', [d]); return }
  if (d.state === 'running') { store.notify(t('请先关闭 iOS 云机后再克隆'), 'info'); return }
  const name = prompt(t('请输入克隆后的 iOS 云机名称：'), (d.name || 'iOS') + '-clone')
  if (!name?.trim()) return
  busyKeys.add(devKey(d))
  try {
    const res = await apiRequest(d.host_ip, '/ios_api/v1/clone', { id: d.db_id, name: name.trim(), bool_start: false }, { port: d.host_port || 18182, timeoutMs: 300000 })
    if (res.code !== 200) throw new Error(res.msg || t('克隆失败'))
    store.notify(t('已克隆 iOS 云机「{name}」', { name: name.trim() }), 'ok')
    await store.refreshAllHosts()
  } catch (e: any) {
    store.notify(e?.message || t('克隆失败'), 'err')
  } finally {
    busyKeys.delete(devKey(d))
  }
}

async function openIosSnapshots(d: DeviceItem) {
  iosSnapDevice.value = d
  iosSnapName.value = ''
  iosSnapshots.value = []
  try {
    const res = await apiRequest(d.host_ip, '/ios_api/v1/snapshots', undefined, { port: d.host_port || 18182, timeoutMs: 10000 })
    if (res.code === 200 && Array.isArray(res.data?.list)) iosSnapshots.value = res.data.list
  } catch { /* ignore */ }
}

async function createIosSnapshot() {
  const d = iosSnapDevice.value
  if (!d) return
  iosSnapBusy.value = true
  try {
    const res = await apiRequest(d.host_ip, '/ios_api/v1/snapshots/create', { id: d.db_id, name: iosSnapName.value.trim() }, { port: d.host_port || 18182, timeoutMs: 300000 })
    if (res.code !== 200) throw new Error(res.msg || t('创建快照失败'))
    iosSnapName.value = ''
    store.notify(t('iOS 快照创建完成'), 'ok')
    await openIosSnapshots(d)
  } catch (e: any) {
    store.notify(e?.message || t('创建快照失败'), 'err')
  } finally { iosSnapBusy.value = false }
}

async function restoreIosSnapshot(snapshotId: string) {
  const d = iosSnapDevice.value
  if (!d || !confirm(t('确定将快照 {id} 恢复到「{name}」？当前数据将被覆盖。', { id: snapshotId, name: d.name || d.db_id }))) return
  iosSnapBusy.value = true
  try {
    const res = await apiRequest(d.host_ip, '/ios_api/v1/snapshots/restore', { id: d.db_id, snapshot_id: snapshotId }, { port: d.host_port || 18182, timeoutMs: 300000 })
    if (res.code !== 200) throw new Error(res.msg || t('恢复快照失败'))
    store.notify(t('iOS 快照已恢复，可直接开机'), 'ok')
  } catch (e: any) {
    store.notify(e?.message || t('恢复快照失败'), 'err')
  } finally { iosSnapBusy.value = false }
}

async function deleteIosSnapshot(snapshotId: string) {
  const d = iosSnapDevice.value
  if (!d || !confirm(t('删除快照 {id}？', { id: snapshotId }))) return
  iosSnapBusy.value = true
  try {
    const res = await apiRequest(d.host_ip, '/ios_api/v1/snapshots/delete', { snapshot_id: snapshotId }, { port: d.host_port || 18182, timeoutMs: 30000 })
    if (res.code !== 200) throw new Error(res.msg || t('删除快照失败'))
    await openIosSnapshots(d)
  } catch (e: any) {
    store.notify(e?.message || t('删除快照失败'), 'err')
  } finally { iosSnapBusy.value = false }
}

const busyKeys = reactive(new Set<string>())
type Lifecycle = 'run' | 'stop' | 'reboot' | 'reset' | 'delete'
function singleLifecycle(action: Lifecycle, d: DeviceItem) { return perform(action, [d]) }
function batchLifecycle(action: Lifecycle) {
  return perform(action, selectedDevices.value.filter(d => {
    if (action === 'run') return d.state !== 'running'
    if (action === 'stop' || action === 'reboot') return d.state === 'running'
    return true
  }))
}
function batchDelete() { return batchLifecycle('delete') }

async function perform(action: Lifecycle, targets: DeviceItem[]) {
  if (!targets.length || targets.some(d => busyKeys.has(devKey(d)))) return
  const subject = targets.length === 1 ? targets[0].name || targets[0].db_id : t('{n} 台云机', { n: targets.length })
  if (action === 'reset' && !confirm(t('清除 {subject} 的数据并重置？', { subject }))) return
  if (action === 'delete' && !confirm(t('删除 {subject}？', { subject }))) return
  const byHost = new Map<string, DeviceItem[]>()
  for (const d of targets) {
    const key = d.host_ip + ':' + (d.host_port || 18182)
    byHost.set(key, [...(byHost.get(key) || []), d])
    busyKeys.add(devKey(d))
  }
  try {
    await Promise.all([...byHost.values()].map(async list => {
      const { host_ip: host, host_port: port } = list[0]
      const iosList = list.filter(d => d.os_type === 'ios')
      const androidList = list.filter(d => d.os_type !== 'ios')
      if (iosList.length && action !== 'reset') {
        try {
          const res = await apiRequest(host, '/ios_api/v1/' + action, { ids: iosList.map(d => d.db_id) }, { port, timeoutMs: 60000 })
          if (res.code !== 200) throw new Error(res.msg)
          if (action === 'delete') iosList.forEach(d => selectedKeys.delete(devKey(d)))
        } catch (e: any) {
          store.notify(deviceAddress(iosList[0]) + ' · ' + (e.message || t('操作未确认')), 'err')
        }
      }
      for (let i = 0; i < androidList.length; i += 32) {
        const part = androidList.slice(i, i + 32)
        try {
          const timeoutMs = action === 'run' || action === 'reboot' ? 45000 * part.length + 40000 : 120000
          const res = await apiRequest(host, '/container_api/v1/' + action, { db_ids: part.map(d => d.db_id) }, { port, timeoutMs })
          if (res.code !== 200) throw new Error(res.msg)
          if (action === 'delete') part.forEach(d => selectedKeys.delete(devKey(d)))
        } catch (e: any) {
          store.notify(deviceAddress(androidList[0]) + ' · ' + (e.message || t('操作未确认')), 'err')
        }
      }
    }))
    await store.refreshAllHosts()
  } finally { targets.forEach(d => busyKeys.delete(devKey(d))) }
}

async function batchMoveGroup(ev: Event) {
  const el = ev.target as HTMLSelectElement
  const groupId = el.value
  el.value = ''
  if (!groupId || !selectedDevices.value.length) return
  await store.moveDevicesToGroup(selectedDevices.value.map((d) => devKey(d)), groupId)
}

async function launchGroupSync() {
  const list = selectedRunning.value
  if (list.length < 2) {
    store.notify(t('至少选择 2 台运行中的云机才能开启群控同步'), 'info')
    return
  }
  const master = list.find(d => devKey(d) === primaryKey.value)
  if (!master || !window.kilorayDesktop) return
  const slaves = list.filter(d => d !== master)
  // Lightweight group control: Android followers use direct control-only touch channels
  // without spawning N-1 heavy video windows; iOS followers still use window IPC sync.
  const iosSlaves = slaves.filter(d => d.os_type === 'ios')
  const androidSlaves = slaves.filter(d => d.os_type !== 'ios')
  for (const s of iosSlaves) {
    await window.kilorayDesktop?.openPhoneWindow({
      osType: s.os_type, hostIp: s.host_ip, port: s.host_port || 18182, dbId: s.db_id, name: s.name || s.db_id,
      width: Number(s.width) || 480, height: Number(s.height) || 854, syncTargets: []
    })
  }
  await window.kilorayDesktop?.openPhoneWindow({
    osType: master.os_type, hostIp: master.host_ip, port: master.host_port || 18182, dbId: master.db_id, name: master.name || master.db_id,
    width: Number(master.width) || 480, height: Number(master.height) || 854,
    syncTargets: iosSlaves.map(devKey),
    syncFollowers: androidSlaves.map(s => ({
      key: devKey(s),
      hostIp: s.host_ip,
      port: s.host_port || 18182,
      dbId: s.db_id,
      name: s.name || s.db_id,
      width: Number(s.width) || 480,
      height: Number(s.height) || 854,
      osType: s.os_type
    }))
  })
  store.notify(t('正在连接群控窗口，主控 {name} → 同步 {n} 台从机', { name: master.name || master.db_id, n: slaves.length }), 'ok')
}

async function exportBackup(d: DeviceItem) {
  try { await downloadBackup(d) }
  catch { store.notify(t('未能打开备份下载'), 'err') }
}

let syncTimer: number | undefined
function autoSyncInventory() {
  if (!document.hidden && !store.loadingDevices && store.hosts.length) {
    store.refreshAllHosts()
  }
}
function onVisibilityChange() {
  if (!document.hidden) autoSyncInventory()
}
onMounted(() => {
  window.addEventListener('kiloray:create-cloud', createFromMenu)
  document.addEventListener('visibilitychange', onVisibilityChange)
  syncTimer = window.setInterval(autoSyncInventory, 8000)
})
onBeforeUnmount(() => {
  window.removeEventListener('kiloray:create-cloud', createFromMenu)
  document.removeEventListener('visibilitychange', onVisibilityChange)
  if (syncTimer !== undefined) window.clearInterval(syncTimer)
})
</script>

<style scoped>
.system-tabs :deep(button) { min-width:88px; }
.cloud-layout { display: flex; flex-direction: column; flex: 1; min-height: 0; }
.workspace-body { display: flex; flex: 1; min-height: 0; }
.tree-pane { width: 204px; flex-shrink: 0; padding: 18px 12px; overflow-y: auto; }
.filters-hidden .tree-pane { display: none; }
.filters-hidden .wall-pane { border-left: none; }
.filters-close, .filter-scrim { display: none; }
.tree-head { display: flex; align-items: center; justify-content: space-between; padding: 0 7px 10px; font-size: .846rem; font-weight: 500; color: var(--muted); }
.tree-item { display: flex; width: 100%; align-items: center; justify-content: flex-start; gap: 8px; padding: 8px; border-radius: 7px; border: 0; background: transparent; color: var(--muted); font-size: .923rem; font-weight: 400; text-align: left; }
.tree-item:hover { background: var(--muted-bg); }
.tree-item.active { background: var(--selection); color: var(--fg); font-weight: 500; }
.tree-count { margin-left: auto; font-size: .846rem; }
.host-filter { margin-top: 6px; }
.host-filter-label { display: flex; flex-direction: column; min-width: 0; gap: 2px; }
.host-address { font-size: .769rem; color: var(--muted); }
.group-row { display: flex; align-items: center; }
.dot { width: 5px; height: 5px; border-radius: 50%; flex-shrink: 0; background: var(--muted); }
.dot.off { background: transparent; border: 1px solid var(--muted); }
.ellipsis { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wall-pane { flex: 1; display: flex; flex-direction: column; min-width: 0; border-left: 1px solid var(--border); }
.toolbar { min-height:58px; padding:4px 30px 14px; display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
.toolbar .ghost { border-radius: 50%; min-width:32px; min-height:32px; }
.toolbar .batch-bar button { border-radius: 10px; }
.toolbar .ghost:hover:not(:disabled) { background:var(--well); }
.toolbar input[type=checkbox], .card-top input {
  appearance:none; width:17px; height:17px; min-height:17px; padding:0; margin:0;
  background:transparent; box-shadow:inset 0 0 0 1.3px color-mix(in srgb, var(--muted) 58%, transparent);
  border:none; border-radius:50%; display:grid; place-items:center;
}
.toolbar input[type=checkbox]:is(:checked,:indeterminate), .card-top input:checked { background:var(--accent); box-shadow:none; }
input[type=checkbox]:checked::after { content:""; width:7px; height:4px; transform:translateY(-1px) rotate(-45deg); border:solid var(--accent-fg); border-width:0 0 1.8px 1.8px; }
.toolbar input:indeterminate::after { content:""; height:1.5px; width:8px; background:var(--accent-fg); border:none; transform:none; }
.search-box { display:flex; align-items:center; gap:7px; color:var(--muted); background:var(--well); border-radius:18px; padding:0 12px; width: min(214px, 100%); box-shadow: inset 0 1px 1px #251f2d08, 0 1px var(--rim); }
.search-box:focus-within { outline: 2px solid var(--fg); outline-offset: 2px; }
.search-box input { border: none; background: transparent; padding: 7px 0; outline: none; }
.view-switch { display:flex; padding:3px; gap:1px; border-radius:20px; background:var(--well); box-shadow: inset 0 .5px .5px #231b240e; }
.view-switch button { background: transparent; border: 0; color: var(--muted); border-radius:16px; min-width:37px; }
.view-switch button.selected { background:var(--raised); color:var(--fg); box-shadow:var(--lift); }
.cadence select { width:auto; min-height:0; padding:0 6px; color:var(--muted); font-size:.88rem; border:0; box-shadow:none; background:transparent; }
.cadence button { min-width:30px; padding:4px 7px; font-variant-numeric:tabular-nums; }
.tools { display: flex; gap: 10px; align-items: center; margin-left: auto; }
.filter-scope { display:flex; align-items:center; border-radius:16px; }
.filter-scope.scoped { background:var(--well); }
.filter-scope .ellipsis { max-width:128px; }
.tools > button[aria-pressed="true"], .filter-toggle[aria-expanded="true"] { background:var(--raised); box-shadow:var(--lift); }
.selection-count { white-space: nowrap; }
.state-choice { width: auto; border: none; background: transparent; }
.batch-bar { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.batch-bar select { width: auto; max-width: 135px; font-size: 12px; padding: 4px; }
.selection-count { color: var(--muted); font-size: .92rem; margin-right: 6px; }
.clear-selection { margin-left: auto; }
.zoom-box input { width: 84px; padding: 0; background: transparent; border: none; }
@keyframes working { to { transform: rotate(360deg) } }
.working { animation: working 1s linear infinite; }
.preview-working { position: absolute; inset: 0; display: grid; place-items: center; background: #0005; color: white; }
.grid-scroll { flex: 1; min-height: 0; overflow: auto; padding: 18px 30px 34px; }
.phone-grid { display: grid; column-gap: 12px; row-gap:18px; align-items:start; }
.phone-card { display:flex; flex-direction:column; align-items:center; min-width:0; position:relative; container-type:inline-size; }
.card-top { order:2; display:flex; align-items:center; justify-content:center; max-width:100%; padding:6px 12px; margin-top:13px; gap:8px; border-radius:18px; cursor:pointer; font-weight:540; font-size:1rem; }
.card-top:hover { background:var(--well); }
.device-name { display:flex; min-width:0; }
.name-tail { flex:none; white-space:pre; }
.card-top .dot { flex:none; width:6px; height:6px; }
.card-top input { position:absolute; z-index:1; top:10px; left:20px; width:21px; height:21px; background:#ffffffd9; box-shadow:0 1px 5px #0003,inset 0 0 0 1px #0001; }
.card-top input:checked { box-shadow:0 0 0 2px #fff,0 2px 8px #0003; background:#211f24; }
.card-top input:checked::after { border-color:white; }
.checked .card-top { color:var(--accent-fg); background:var(--accent); }
.checked .card-top .dot { background:currentColor; }
.checked .card-top .off { background:none; border-color:currentColor; }
@media (hover:hover) {
  .phone-grid:not(.selecting) .phone-card:not(:hover,:focus-within) .card-top input { opacity:0; }
}
.preview, .preview:hover:not(:disabled) {
  width:calc(100% - 20px); min-height:0; height:auto; padding:0; border:none; border-radius:9.3cqw;
  position:relative; display:grid; place-items:center; background:#111113; isolation:isolate;
  box-shadow:0 0 0 3px #121214, 0 0 0 4px #89868a, 0 0 0 4.7px #454449, 0 2px 2px 5px #15121a1f,
    0 10px 15px -4px #2318262c, 0 20px 28px -16px #2a1e2a31;
}
.preview::before {
  content:""; position:absolute; z-index:-1; inset:-5px; border-radius:calc(9.3cqw + 5px);
  background:linear-gradient(116deg,#4b494b 1%,#dcdade 7%,#888488 11%,#615f62 29%,#bebdc0 37%,#575557 43%,#3a383b 70%,#aeabb1 91%,#595659);
  padding:1.6px; mask:linear-gradient(#fff 0 0) content-box,linear-gradient(#fff 0 0); mask-composite:exclude;
}
.preview :deep(.screen) { overflow:hidden; border-radius:inherit; }
.preview.asleep, .preview.asleep:hover:not(:disabled) {
  background:linear-gradient(134deg, #3e3c42 -10%, #242328 24%, #161619 42%, #101013 42.4%, #111114 76%, #1c1a1e);
}
.preview-off, .preview-overlay { display:grid; place-items:center; color:white; padding:13px; border-radius:50%; background:linear-gradient(145deg,#ffffff30,#ffffff10); box-shadow:inset 0 1px 1px #ffffff3d, inset 0 0 0 .7px #ffffff2e,0 4px 12px #0002; }
.preview-off svg { transform:translateX(1px); fill:#ffffffcc; }
.preview-overlay { opacity:0; position:absolute; background-color:#14111855; backdrop-filter:blur(18px); }
.preview:hover .preview-overlay,.preview:focus-visible .preview-overlay { opacity:1; }
.phone-card .preview:focus-visible { outline:3px solid var(--fg); outline-offset:9px; }
.preview:hover .preview-off { background-color:#ffffff20; }
.preview:focus-visible { outline-offset:9px; }
.preview-working { border-radius:inherit; }
.phone-card.checked .preview { outline:2px solid var(--accent); outline-offset:8px; }
.zoom-box { display:flex; align-items:center; }
.phone-grid.dense { column-gap:4px; row-gap:12px; }
@container (max-width:155px) {
  .card-top { font-size:12px; margin-top:8px; padding:3px 5px; gap:4px; }
  .card-top input { top:5px; left:15px; width:17px; height:17px; }
  .preview-overlay,.preview-off { padding:6px; }
  .preview :deep(.mode) { padding:2px; bottom:4px; left:4px; }
}
@container (max-width:118px) {
  .card-top { font-size:11px; padding:3px; }
  .name-tail { max-width:65%; overflow:hidden; }
  .preview :deep(.mode) { display:none; }
}
.table td { padding:6px 10px; font-size:12px; }
.table th { padding:8px 10px; }
@media (prefers-reduced-motion:no-preference) {
  .preview-overlay,.card-top input { transition:opacity .15s ease; }
  .preview { transition:transform .2s cubic-bezier(.2,.7,.2,1); }
  .preview:hover:not(:active,:disabled) { transform:translateY(-2px); }
}
@media (prefers-reduced-transparency:reduce) { .preview-overlay { background:#252427; backdrop-filter:none; } }
.empty { min-height: 330px; height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 36px 20px; text-align: center; }
.empty-icon { width: 66px; height: 66px; border-radius: 18px; background: var(--muted-bg); display: grid; place-items: center; color: var(--muted); margin-bottom: 18px; }
.empty h2 { margin: 0 0 18px; font-size: 1.231rem; font-weight: 600; }
.list-empty { text-align: center !important; color: var(--muted); padding: 40px !important; }
@media (max-width: 1100px) {
 .tree-pane { width: 180px; }
 .toolbar, .grid-scroll { padding-left: 20px; padding-right: 20px; }
}
@media (max-width: 760px) {

 .workspace-body { position: relative; }
 .filters-close { display: inline-flex; }
 .filter-scrim { display: block; position: absolute; inset: 0; z-index: 9; background: #00000025; border: 0; border-radius: 0; }
 .tree-pane { position: absolute; inset: 0 auto 0 0; z-index: 10; width: 204px; background: var(--bg-elev); box-shadow: var(--shadow); }
 .zoom-box input { width:68px; }
 .wall-pane { border-left: 0; }
 .search-box { flex: 1; min-width: 150px; }
}
</style>
