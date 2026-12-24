<template>
  <div class="page ios-page">
    <div v-if="!host" class="resource-empty" role="status">
      <span class="metal-icon"><Server :size="26" /></span>
      <strong>{{ $t('暂无主机') }}</strong>
      <button class="primary" @click="$router.push('/host')">{{ $t('前往主机管理') }}</button>
    </div>
    <template v-else>
      <div class="page-head ios-toolbar">
        <div class="segmented" role="group" :aria-label="$t('iOS 云机')">
          <button :aria-pressed="!workbench" @click="workbench = false"><Smartphone :size="15" />{{ $t('设备') }}</button>
          <button :aria-pressed="workbench" :disabled="!caps?.supported" @click="openWorkbench"><Workflow :size="15" />{{ $t('工作流') }}</button>
        </div>
        <div class="resource-tools ios-actions">
          <label class="ios-host" :title="hostLabel(host)">
            <Server :size="15" />
            <select v-model="hostId" :aria-label="$t('目标主机')" :disabled="creating || wbBusy || !!pending.size">
              <option v-for="h in store.hosts" :key="h.id" :value="h.id">{{ hostLabel(h) }}</option>
            </select>
          </label>
          <button v-if="!workbench" class="primary" :aria-label="$t('新建云机')" :disabled="!caps?.supported || creating || loading || !!loadError" @click="beginCreate">
            <Plus :size="15" />{{ $t('新建') }}
          </button>
        </div>
      </div>

      <div v-if="loadError" class="resource-empty" role="alert">
        <span class="metal-icon"><CircleAlert :size="26" /></span>
        <strong>{{ loadError }}</strong>
        <button @click="refresh" :disabled="loading"><RefreshCw :size="15" :class="{ spinning: loading }" />{{ $t('刷新') }}</button>
      </div>
      <div v-else-if="!caps && loading" class="resource-empty" role="status">
        <LoaderCircle :size="24" class="spinning" />{{ $t('正在检查主机…') }}
      </div>
      <div v-else-if="!caps?.supported && !vms.length" class="resource-empty" role="status">
        <span class="metal-icon"><MonitorX :size="26" /></span>
        <strong>{{ $t('不支持 iOS 容器') }}</strong>
        <span v-if="caps?.reason">{{ $t(caps.reason) }}</span>
      </div>
      <div v-else-if="!workbench && !vms.length" class="resource-empty" role="status">
        <span class="metal-icon"><Smartphone :size="27" /></span>
        <strong>{{ $t('暂无 iOS 云机') }}</strong>
      </div>
      <div v-else-if="!workbench" class="ios-layout" :class="{ mirroring: activeVm }">
        <section class="panel-card ios-list" :aria-label="$t('云机列表')" :aria-busy="loading">
          <div class="list-head">
            <label class="resource-search">
              <Search :size="15" />
              <input type="search" v-model="query" :aria-label="$t('搜索云机')" :placeholder="$t('搜索云机')" />
            </label>
            <div class="list-meta">
              <LoaderCircle class="spinning" v-if="loading" :size="14" :aria-label="$t('加载中')" />
              <span v-else-if="!query && stateFilter === 'all'" class="counts">{{ $t('运行中') }} {{ runningCount }} / {{ vms.length }}</span>
              <span v-else class="counts">{{ $t('{n} 台云机', { n: filteredVms.length }) }}</span>
              <select v-model="stateFilter" :aria-label="$t('状态')">
                <option value="all">{{ $t('全部状态') }}</option>
                <option v-for="state in stateOptions" :key="state" :value="state">{{ $t(state) }}</option>
              </select>
            </div>
          </div>
          <div v-if="!filteredVms.length" class="resource-empty" role="status">
            <Search :size="23" />
            <strong>{{ $t('无匹配项') }}</strong>
            <button @click="resetFilters">{{ $t('清除筛选') }}</button>
          </div>
          <ul v-else class="devices">
            <li v-for="vm in filteredVms" :key="vm.id" class="ios-card" :class="{ active: activeId === vm.id }"
              :aria-busy="pending.has(vm.id)">
              <span class="handset" :class="{ powered: vm.state === 'running' }" aria-hidden="true" />
              <div class="device-info">
                <strong :title="vm.name">{{ vm.name }}</strong>
                <span class="sub" :title="vm.id">{{ modelLabel(vm.device) }}<span class="brief"> · {{ vm.memory }} MiB · {{ vm.refresh }} Hz</span></span>
              </div>
              <span class="spec">{{ vm.memory }} MiB <span>·</span> {{ vm.refresh }} Hz</span>
              <span class="state" :class="{ online: vm.state === 'running' }">
                <LoaderCircle v-if="pending.has(vm.id)" class="spinning" :size="13" />
                <span v-else class="dot" />
                {{ pending.has(vm.id) ? $t('处理中') : $t(stateLabel(vm)) }}
              </span>
              <div class="device-actions">
                <button v-if="vm.state === 'running'" class="sm mirror" :disabled="pending.has(vm.id)"
                  :title="activeId === vm.id ? $t('关闭投屏') : $t('投屏')" :aria-label="$t('投屏') + ' ' + vm.name" :aria-pressed="activeId === vm.id"
                  @click="activeId === vm.id ? closeScreen() : openScreen(vm)">
                  <MonitorPlay :size="15" /><span>{{ $t('投屏') }}</span>
                </button>
                <button v-else class="sm launch" :disabled="pending.has(vm.id)" :aria-label="$t('启动 {name}', { name: vm.name })"
                  :title="$t('启动')" @click="runAction('run', vm.id)">
                  <Play :size="14" /><span>{{ $t('启动') }}</span>
                </button>
                <button v-if="vm.state === 'running'" class="ghost sm" :disabled="pending.has(vm.id)"
                  :title="$t('停止')" :aria-label="$t('停止') + ' ' + vm.name" @click="confirmAction = { vm, action: 'stop' }">
                  <Square :size="14" />
                </button>
                <button class="ghost sm" :title="$t('日志')" :aria-label="$t('实例日志 ({name})', { name: vm.name })" @click="showLogs(vm)">
                  <ScrollText :size="15" />
                </button>
                <button class="ghost sm remove" :disabled="pending.has(vm.id)" :title="$t('删除')"
                  :aria-label="$t('删除') + ' ' + vm.name" @click="confirmAction = { vm, action: 'delete' }">
                  <Trash2 :size="15" />
                </button>
              </div>
            </li>
          </ul>
        </section>

        <section v-if="activeVm" class="panel-card ios-viewer" :aria-label="$t('投屏控制')" @keydown.esc="closeScreen">
          <div class="viewer-head">
            <div class="device-info">
              <strong :title="activeVm.name">{{ activeVm.name }}</strong>
              <span class="sub">{{ modelLabel(activeVm.device) }} · {{ $t(panelMeta) }}</span>
            </div>
            <button class="ghost sm" :aria-label="$t('关闭投屏')" :title="$t('关闭投屏')" @click="closeScreen"><X :size="17" /></button>
          </div>
          <div class="stage">
            <img ref="screenRef" :src="streamSrc" :alt="$t('iOS 实时画面')" draggable="false"
              @error="reconnectStream" @pointerdown="onPointerDown" @pointermove="onPointerMove"
              @pointerup="onPointerUp" @pointercancel="onPointerUp" />
            <div v-if="!panelReady" class="overlay" role="status">
              <LoaderCircle :size="22" class="spinning" />{{ $t(panelStatusText) }}
            </div>
          </div>
          <div class="viewer-controls">
            <button class="ghost" :title="$t('Home 上滑')" @click="homeSwipe"><House :size="16" /></button>
            <button class="ghost" :title="$t('控制中心')" @click="controlCenter"><SlidersHorizontal :size="16" /></button>
            <button class="ghost" :title="$t('音量 -')" @click="sendKey('voldown')"><Volume1 :size="17" /></button>
            <button class="ghost" :title="$t('音量 +')" @click="sendKey('volup')"><Volume2 :size="17" /></button>
            <button class="ghost" :title="$t('电源 / 唤醒')" @click="sendKey('power')"><Power :size="16" /></button>
          </div>
          <div class="hid-bar">
            <input v-model="hidText" :placeholder="$t('输入内容…')" :aria-label="$t('输入文字')" :disabled="hidBusy"
              @keydown.enter.prevent="sendHidText(false)" />
            <button class="sm" :title="$t('输入')" :disabled="hidBusy || !hidText" @click="sendHidText(false)"><Send :size="15" /></button>
            <button class="sm" :title="$t('输入并回车')" :disabled="hidBusy || !hidText" @click="sendHidText(true)"><CornerDownLeft :size="16" /></button>
          </div>
        </section>
      </div>
    </template>

    <div v-if="workbench && caps?.supported && !loadError" class="panel-card ios-workbench">
      <div class="viewer-head">
        <strong>{{ $t('iOS 工作流与轻量账号备份（Instagram / Facebook / WhatsApp / TikTok）') }}</strong>
        <div class="ios-actions">
          <select v-model="selectedVmId">
            <option value="">{{ $t('选择目标 iOS 云机') }}</option>
            <option v-for="v in vms" :key="v.id" :value="v.id">{{ v.name }} ({{ v.state }})</option>
          </select>
          <select v-model="selectedAppId" @change="refreshBackups">
            <option value="instagram">Instagram (.iosigp)</option>
            <option value="facebook">Facebook (.iosfbp)</option>
            <option value="whatsapp">WhatsApp (.ioswap)</option>
            <option value="tiktok">TikTok (.iosttp)</option>
          </select>
          <button class="ghost sm" @click="refreshWorkbench">{{ $t('刷新状态') }}</button>
        </div>
      </div>

      <div class="wb-grid">
        <div class="wb-box">
          <h4>{{ $t('1. 单容器透明代理 & 环境隔离') }}</h4>
          <div class="wb-row">
            <input v-model="proxyUrl" :placeholder="$t('trojan:// 或 socks5:// 或 http:// 代理地址')" />
            <button class="primary sm" :disabled="wbBusy || !selectedVmId || !proxyUrl" @click="applyProxy">{{ $t('挂载代理') }}</button>
            <button class="ghost sm" :disabled="wbBusy || !selectedVmId" @click="clearProxy">{{ $t('清除') }}</button>
          </div>
          <div v-if="proxyInfo" class="sub">
            {{ proxyInfo.running ? `已挂载 (${proxyInfo.type}://${proxyInfo.server}:${proxyInfo.port}) · 出口 IP: ${proxyInfo.egressIp || '检测中'}` : '未挂载代理' }}
          </div>
          <div class="wb-row">
            <input v-model="envForm.timezone" :placeholder="$t('时区，如 America/Los_Angeles')" />
            <input v-model="envForm.locale" :placeholder="$t('语言，如 en_US')" style="max-width: 110px" />
            <button class="sm" :disabled="wbBusy || !selectedVmId" @click="applyEnv(false)">{{ $t('应用时区/语言') }}</button>
            <button class="sm" :disabled="wbBusy || !selectedVmId" @click="applyEnv(true)">{{ $t('随机设备身份') }}</button>
          </div>
        </div>

        <div class="wb-box">
          <h4>{{ $t('2. 养号 / 自定义工作流编排') }}</h4>
          <div class="wb-row">
            <select v-model="selectedTemplateId" @change="loadSelectedTemplate">
              <option value="">{{ $t('选择内置/已保存工作流模板') }}</option>
              <optgroup :label="$t('内置模板（对齐注册/养号）')">
                <option v-for="tpl in wfTemplates" :key="tpl.id" :value="'tpl:' + tpl.id">{{ tpl.name }}</option>
              </optgroup>
              <optgroup v-if="savedRecipes.length" :label="$t('自定义编排')">
                <option v-for="r in savedRecipes" :key="r.id" :value="'rcp:' + r.id">{{ r.name }}</option>
              </optgroup>
            </select>
          </div>
          <div class="wb-row">
            <input v-model="recipeForm.name" :placeholder="$t('工作流名称')" style="max-width: 190px" />
            <input v-model="recipeVars.username" :placeholder="$t('变量 {{username}}')" style="max-width: 130px" />
            <input v-model="recipeVars.email" :placeholder="$t('变量 {{email}}')" style="max-width: 160px" />
          </div>
          <textarea
            v-model="recipeForm.stepsJson"
            class="recipe-editor mono"
            rows="6"
            :placeholder="$t('步骤 JSON，支持 apply_proxy / set_env / tap / input_text / swipe / press_key / sleep / warmup_stage / export_backup / restore_backup')"
          />
          <div class="wb-row">
            <button class="sm" :disabled="wbBusy" @click="saveCustomRecipe">{{ $t('保存编排') }}</button>
            <button class="primary sm" :disabled="wbBusy || !selectedVmId" @click="runCustomRecipe">{{ $t('运行编排工作流') }}</button>
            <button class="ghost sm" :disabled="wbBusy || !selectedVmId" @click="startWarmup">{{ $t('快速 30m 养号') }}</button>
          </div>
          <div v-if="wfJobs.length" class="wf-list">
            <div v-for="j in wfJobs" :key="j.jobId" class="wf-item">
              <span>{{ j.appId }} · {{ j.id.slice(-6) }} · {{ j.state }} ({{ j.phase }}) · 滑 {{ j.swipes }} / 赞 {{ j.likes }}</span>
              <button v-if="j.state === 'running'" class="ghost sm danger" @click="stopWorkflow(j.jobId)">{{ $t('停止') }}</button>
            </div>
          </div>
        </div>
      </div>

      <div class="wb-box">
        <div class="viewer-head">
          <h4>{{ $t('3. 资源池管理（代理池 / 号码池 / 邮箱池）') }}</h4>
          <div class="wb-row">
            <button class="sm" :disabled="wbBusy || !selectedVmId || !pools.proxies.length" @click="assignPoolProxy('')">{{ $t('从代理池随机分配到当前云机') }}</button>
            <button class="primary sm" :disabled="wbBusy" @click="savePools">{{ $t('保存全部资源池') }}</button>
          </div>
        </div>
        <div class="wb-grid-3">
          <div class="pool-col">
            <label class="sub">{{ $t('代理池（每行一条 trojan:// / socks5:// / http://）') }} · {{ pools.proxies.length }} 条</label>
            <textarea v-model="poolText.proxies" class="recipe-editor mono" rows="4" :placeholder="$t('trojan://...\nsocks5://user:pass@ip:port')" />
          </div>
          <div class="pool-col">
            <button v-if="host" class="ghost pool-link" :disabled="wbBusy" @click="$router.push('/resources')">
              {{ $t('号码池') }} <span class="badge">{{ pools.numbers.length }}</span><ArrowUpRight :size="15" />
            </button>
          </div>
          <div class="pool-col">
            <label class="sub">{{ $t('邮箱池 / Cloudflare Catch-all') }} · {{ pools.emails.length }} 条</label>
            <div class="wb-row">
              <input v-model="pools.emailCatchAll.domain" :placeholder="$t('Catch-all 域名')" />
              <input v-model="pools.emailCatchAll.workerUrl" :placeholder="$t('OTP Worker URL')" />
            </div>
            <textarea v-model="poolText.emails" class="recipe-editor mono" rows="3" :placeholder="$t('或每行一条邮箱账号')" />
          </div>
        </div>
      </div>

      <div class="wb-box">
        <div class="viewer-head">
          <h4>{{ $t('4. 轻量账号备份与跨机恢复') }} ({{ backups.length }})</h4>
          <div class="wb-row">
            <input v-model="backupMeta.username" :placeholder="$t('账号名（用于命名备份）')" style="max-width: 180px" />
            <input v-model="backupMeta.twoFa" :placeholder="$t('2FA 密钥（可选）')" style="max-width: 180px" />
            <button class="primary sm" :disabled="wbBusy || !selectedVmId" @click="exportIosBackup">{{ $t('导出轻量备份') }}</button>
          </div>
        </div>
        <table v-if="backups.length" class="table wb-table">
          <thead>
            <tr>
              <th>{{ $t('备份文件') }}</th>
              <th>{{ $t('App / 账号') }}</th>
              <th>{{ $t('机型 / 序列号') }}</th>
              <th>{{ $t('体积') }}</th>
              <th>{{ $t('操作') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="b in backups" :key="b.fileName">
              <td class="mono">{{ b.fileName }}</td>
              <td>{{ b.appId || '-' }} · {{ b.username || '-' }}</td>
              <td class="mono">{{ b.model || '-' }} · {{ b.serial || '-' }}</td>
              <td>{{ formatBytes(b.sizeBytes) }}</td>
              <td class="wb-actions">
                <button class="sm" :disabled="wbBusy || !selectedVmId" @click="restoreIosBackup(b.fileName)">{{ $t('恢复到选中云机') }}</button>
                <button class="ghost sm danger" :disabled="wbBusy" @click="deleteIosBackup(b.fileName)">{{ $t('删除') }}</button>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-else class="sub">{{ $t('暂无轻量备份，选中 iOS 云机后点击「导出轻量备份」即可秒级打包（约 0.8–5 MB）。') }}</div>
      </div>
    </div>

    <div v-if="createOpen && caps?.supported && host" v-dialog="cancelCreate" class="modal-backdrop" @click.self="cancelCreate">
      <form class="modal ios-create" :aria-busy="creating" @submit.prevent="createVm">
        <div class="modal-head">
          <div class="resource-title">
            <span class="metal-icon"><Smartphone :size="19" /></span>
            <div class="device-info">
              <strong>{{ $t('新建 iOS 云机') }}</strong>
              <span class="sub" :title="hostLabel(host)">{{ hostLabel(host) }}</span>
            </div>
          </div>
        </div>
        <div class="modal-body">
          <div class="field">
            <label for="ios-name">{{ $t('名称') }}</label>
            <input id="ios-name" v-model="form.name" maxlength="128" required :disabled="creating" :placeholder="$t('例如 iOS-01')" @focus="selectName" />
          </div>
          <div class="field">
            <label for="ios-model">{{ $t('iPhone 机型') }}</label>
            <select id="ios-model" v-model="form.device" :disabled="creating">
              <option value="">{{ $t('自动随机机型') }}</option>
              <option v-for="d in caps.devices" :key="d" :value="d">{{ modelLabel(d) }}</option>
            </select>
          </div>
          <div class="row">
            <div class="field">
              <label for="ios-ram">{{ $t('内存 (MiB)') }}</label>
              <input id="ios-ram" v-model.number="form.memory" type="number" min="1536" max="65536" step="256" required :disabled="creating" />
            </div>
            <div class="field">
              <label for="ios-cpu">{{ $t('CPU 核数') }}</label>
              <input id="ios-cpu" v-model.number="form.cpus" type="number" min="1" max="16" step="0.5" required :disabled="creating" />
            </div>
            <div class="field">
              <label for="ios-refresh">{{ $t('刷新率 (Hz)') }}</label>
              <input id="ios-refresh" v-model.number="form.refresh" type="number" min="10" max="120" step="5" required :disabled="creating" />
            </div>
          </div>
          <p v-if="createError" class="inline-error" role="alert">{{ createError }}</p>
        </div>
        <div class="modal-foot">
          <button type="button" :disabled="creating" @click="cancelCreate">{{ $t('取消') }}</button>
          <button class="primary" :disabled="creating || !form.name.trim()">
            <LoaderCircle v-if="creating" :size="14" class="spinning" />
            {{ creating ? $t('创建中…') : $t('确认创建并启动') }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="confirmAction && host" v-dialog="cancelAction" class="modal-backdrop" @click.self="cancelAction">
      <section class="modal ios-confirm">
        <div class="modal-head">
          <span>{{ confirmAction.action === 'delete' ? $t('删除「{name}」？', { name: confirmAction.vm.name }) : $t('确定关闭云机「{name}」？', { name: confirmAction.vm.name }) }}</span>
        </div>
        <div class="modal-body">
          <div class="device-info">
            <strong>{{ hostLabel(host) }}</strong>
            <span class="sub mono">{{ confirmAction.vm.id }}</span>
          </div>
          <span v-if="confirmAction.action === 'delete'">{{ $t('此云机及其数据将被永久删除。') }}</span>
        </div>
        <div class="modal-foot">
          <button @click="cancelAction">{{ $t('取消') }}</button>
          <button :class="confirmAction.action === 'delete' ? 'danger' : 'primary'" @click="runAction(confirmAction.action, confirmAction.vm.id)">
            {{ confirmAction.action === 'delete' ? $t('删除') : $t('关机') }}
          </button>
        </div>
      </section>
    </div>

    <div v-if="logTarget" v-dialog="closeLogs" class="modal-backdrop" @click.self="closeLogs">
      <section class="modal ios-logs" :aria-label="$t('实例日志 ({name})', { name: logTarget.name })">
        <div class="modal-head">
          <div class="resource-title">
            <span class="metal-icon"><ScrollText :size="18" /></span>
            <div class="device-info">
              <strong :title="logTarget.name">{{ logTarget.name }}</strong>
              <span class="sub mono">{{ logTarget.id }}</span>
            </div>
          </div>
          <div class="ios-actions">
            <button class="ghost sm" :title="$t('刷新日志')" :disabled="logLoading" @click="showLogs(logTarget)"><RefreshCw :size="15" :class="{ spinning: logLoading }" /></button>
            <button class="ghost sm" :title="$t('关闭')" @click="closeLogs"><X :size="17" /></button>
          </div>
        </div>
        <p v-if="logError" role="alert" class="inline-error">{{ logError }}</p>
        <pre v-if="logLines.length" class="mono" tabindex="0" :aria-busy="logLoading">{{ logLines.join('\n') }}</pre>
        <div v-else-if="!logError" class="resource-empty" role="status">{{ logLoading ? $t('加载中…') : $t('暂无日志') }}</div>
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { ArrowUpRight, CircleAlert, CornerDownLeft, House, LoaderCircle, MonitorPlay, MonitorX, Play, Plus, Power, RefreshCw,
  ScrollText, Search, Send, Server, SlidersHorizontal, Smartphone, Square, Trash2, Volume1, Volume2, Workflow, X } from 'lucide-vue-next'
import { endpoint, hostLabel } from '@/hostIdentity'
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { apiRequest, baseUrl } from '@/api/client'
import { useAppStore } from '@/stores/appStore'

interface IosVm {
  id: string
  name: string
  device: string
  image: string
  state: string
  memory: number
  cpus?: number
  refresh: number
  web_port: number
}

const store = useAppStore()
const hostId = ref(store.activeHost?.id || '')
const host = computed(() => store.hosts.find((h) => h.id === hostId.value))
const caps = ref<any>(null)
const vms = ref<IosVm[]>([])
const loading = ref(false)
const creating = ref(false)
const createOpen = ref(false)
const activeId = ref('')
const activeVm = computed(() => vms.value.find((v) => v.id === activeId.value) || null)
const screenRef = ref<HTMLImageElement | null>(null)
const panelReady = ref(false)
const states: Record<string, string> = { running: '运行中', stopped: '已关机', exited: '已关机', created: '待启动', paused: '已暂停' }
const panelMeta = ref('连接中…')
const panelStatusText = ref('正在连接 iOS 实例，首次启动需下载并准备固件…')
const logTarget = ref<IosVm>()
const logError = ref('')
const logLoading = ref(false)
const logLines = ref<string[]>([])
const hidText = ref('')
const hidBusy = ref(false)
const selectedVmId = ref('')
const selectedAppId = ref<'instagram' | 'facebook' | 'whatsapp' | 'tiktok'>('instagram')
const wbBusy = ref(false)
const proxyUrl = ref('')
const proxyInfo = ref<any>(null)
const envForm = reactive({ timezone: 'America/Los_Angeles', locale: 'en_US' })
const wfForm = reactive({ warmupDurationSec: 1800, warmupLikesPerAccount: 4 })
const backupMeta = reactive({ username: '', twoFa: '' })
const backups = ref<any[]>([])
const wfJobs = ref<any[]>([])
const wfTemplates = ref<any[]>([])
const savedRecipes = ref<any[]>([])
const selectedTemplateId = ref('')
const recipeForm = reactive({ name: 'Instagram 三阶段养号', stepsJson: '[]' })
const recipeVars = reactive({ username: '', email: '' })
const pools = reactive<any>({
  proxies: [],
  numbers: [],
  emails: [],
  emailCatchAll: { domain: '', workerUrl: '', apiKey: '' }
})
const poolText = reactive({ proxies: '', emails: '' })
const streamSeq = ref(0)
let pointerDown = false
let pollTimer: number | undefined

const form = reactive({
  name: 'kiloray-ios-1',
  device: '',
  memory: 2560,
  cpus: 2,
  refresh: 15
})

const streamSrc = computed(() => {
  if (!host.value || !activeVm.value) return ''
  return `${baseUrl(host.value.ip, host.value.port)}/ios_api/v1/panel/${activeVm.value.id}/stream.mjpg?s=${streamSeq.value}`
})

const models: Record<string, string> = {
  'iPhone14,7': 'iPhone 14', 'iPhone14,8': 'iPhone 14 Plus', 'iPhone15,2': 'iPhone 14 Pro',
  'iPhone15,3': 'iPhone 14 Pro Max', 'iPhone15,4': 'iPhone 15', 'iPhone16,1': 'iPhone 15 Pro',
  'iPhone16,2': 'iPhone 15 Pro Max'
}
const modelLabel = (device: string) => models[device] || device
const query = ref('')
const stateFilter = ref('all')
const stateLabel = (vm: IosVm) => states[vm.state] || vm.state || '状态未知'
const stateOptions = computed(() => Array.from(new Set(vms.value.map(stateLabel))))
const runningCount = computed(() => vms.value.filter(vm => vm.state === 'running').length)
const filteredVms = computed(() => {
  const search = query.value.trim().toLowerCase()
  return vms.value.filter(vm => (stateFilter.value === 'all' || stateLabel(vm) === stateFilter.value) &&
    (!search || [vm.name, vm.device, modelLabel(vm.device), vm.id].some(v => v?.toLowerCase().includes(search))))
})
const workbench = ref(false)
const loadError = ref('')
const createError = ref('')
const confirmAction = ref<{ vm: IosVm; action: 'delete' | 'stop' }>()
const pending = reactive(new Set<string>())
let hostVersion = 0
let readVersion = 0
let logVersion = 0
let viewerVersion = 0
let retryTimer: number | undefined

function resetFilters() {
  query.value = ''
  stateFilter.value = 'all'
}

function openWorkbench() {
  if (workbench.value || !caps.value?.supported) return
  closeScreen()
  workbench.value = true
  void refreshWorkbench()
}

function reconnectStream() {
  if (!activeVm.value || retryTimer) return
  retryTimer = window.setTimeout(() => { retryTimer = undefined; streamSeq.value++ }, 1200)
}

async function refresh() {
  const current = host.value
  if (!current) return
  const request = ++readVersion
  loading.value = true
  try {
    const [capRes, listRes] = await Promise.all([
      apiRequest(current.ip, '/ios_api/v1/capabilities', undefined, { port: current.port }),
      apiRequest(current.ip, '/ios_api/v1/list', undefined, { port: current.port })
    ])
    if (request !== readVersion) return
    if (capRes.code !== 200 || !capRes.data || listRes.code !== 200 || !Array.isArray(listRes.data?.list)) {
      throw new Error('iOS inventory unavailable')
    }
    caps.value = capRes.data
    vms.value = listRes.data.list
    loadError.value = ''
    if (!caps.value.supported) workbench.value = false
    if (stateFilter.value !== 'all' && !stateOptions.value.includes(stateFilter.value)) stateFilter.value = 'all'
    if (activeId.value && activeVm.value?.state !== 'running') closeScreen()
    if (confirmAction.value && !vms.value.some(vm => vm.id === confirmAction.value?.vm.id)) cancelAction()
    if (!selectedVmId.value && vms.value.length) selectedVmId.value = vms.value[0].id
    if (workbench.value) void refreshWorkbench()
  } catch {
    if (request !== readVersion) return
    closeScreen()
    loadError.value = t('读取 iOS 主机状态失败')
  } finally {
    if (request === readVersion) loading.value = false
  }
}

function beginCreate() {
  const names = new Set(vms.value.map(vm => vm.name))
  let n = 1
  while (names.has('kiloray-ios-' + n)) n++
  form.name = 'kiloray-ios-' + n
  createError.value = ''
  createOpen.value = true
}
function selectName(event: FocusEvent) { (event.target as HTMLInputElement).select() }
function cancelCreate() { if (!creating.value) createOpen.value = false }

async function createVm() {
  if (!host.value || creating.value || !form.name.trim()) return
  const version = hostVersion
  creating.value = true
  createError.value = ''
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/create', {
      name: form.name.trim(),
      ...(form.device ? { device: form.device } : {}),
      memory: form.memory,
      cpus: form.cpus,
      refresh: form.refresh,
      bool_start: true
    }, { port: host.value.port })
    if (version !== hostVersion) return
    if (res.code !== 200) throw new Error(res.msg || t('创建 iOS 云机失败'))
    createOpen.value = false
    resetFilters()
    await refresh()
    if (version !== hostVersion || loadError.value || workbench.value) return
    const created = vms.value.find(vm => vm.id === res.data?.id)
    if (created?.state === 'running') openScreen(created)
  } catch (e: any) {
    if (version === hostVersion) createError.value = e?.message || t('创建 iOS 云机失败')
  } finally {
    if (version === hostVersion) creating.value = false
  }
}

function cancelAction() { confirmAction.value = undefined }
async function runAction(action: 'run' | 'stop' | 'delete', id: string) {
  if (!host.value || pending.has(id)) return
  cancelAction()
  const version = hostVersion
  pending.add(id)
  try {
    const res = await apiRequest(host.value.ip, `/ios_api/v1/${action}`, { ids: [id] }, { port: host.value.port })
    if (version !== hostVersion) return
    if (res.code !== 200) throw new Error(res.msg)
    if (action !== 'run' && activeId.value === id) closeScreen()
    await refresh()
  } catch (e: any) {
    if (version === hostVersion) store.notify(e?.message || t('操作失败'), 'err')
  } finally {
    if (version === hostVersion) pending.delete(id)
  }
}

function closeLogs() {
  logVersion++
  logTarget.value = undefined
  logLines.value = []
}

async function showLogs(vm: IosVm) {
  if (!host.value) return
  const version = ++logVersion
  logTarget.value = vm
  logError.value = ''
  logLoading.value = true
  try {
    const res = await apiRequest(host.value.ip, `/ios_api/v1/logs/${vm.id}?tail=50`, undefined, { port: host.value.port })
    if (version !== logVersion) return
    if (res.code !== 200 || !Array.isArray(res.data?.lines)) throw new Error()
    logLines.value = res.data.lines
  } catch {
    if (version === logVersion) logError.value = t('读取日志失败')
  } finally {
    if (version === logVersion) logLoading.value = false
  }
}

function openScreen(vm: IosVm) {
  closeScreen()
  activeId.value = vm.id
  panelReady.value = false
  panelMeta.value = '连接中…'
  panelStatusText.value = '正在连接 iOS 画面…'
  void pollPanel()
}

function closeScreen() {
  viewerVersion++
  pointerDown = false
  hidText.value = ''
  activeId.value = ''
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = undefined }
  if (retryTimer) { clearTimeout(retryTimer); retryTimer = undefined }
}

async function panelPost(subpath: string, body: Record<string, any>) {
  if (!host.value || !activeVm.value) return
  try {
    await fetch(`${baseUrl(host.value.ip, host.value.port)}/ios_api/v1/panel/${activeVm.value.id}/${subpath}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    })
  } catch { /* ignore transient touch error */ }
}

function coords(e: PointerEvent) {
  const el = screenRef.value
  if (!el) return [0.5, 0.5]
  const r = el.getBoundingClientRect()
  return [
    Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)),
    Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))
  ]
}

function onPointerDown(e: PointerEvent) {
  e.preventDefault()
  ;(e.currentTarget as HTMLElement)?.setPointerCapture?.(e.pointerId)
  pointerDown = true
  const [x, y] = coords(e)
  panelPost('api/touch', { phase: 0, x, y })
}

function onPointerMove(e: PointerEvent) {
  if (!pointerDown) return
  const [x, y] = coords(e)
  panelPost('api/touch', { phase: 1, x, y })
}

function onPointerUp(e: PointerEvent) {
  if (!pointerDown) return
  pointerDown = false
  const [x, y] = coords(e)
  panelPost('api/touch', { phase: 2, x, y })
}

function sendKey(name: string) { panelPost('api/key', { name }) }
function homeSwipe() { panelPost('api/swipe', { x0: 0.5, y0: 0.995, x1: 0.5, y1: 0.4, duration: 0.25 }) }
function controlCenter() { panelPost('api/swipe', { x0: 0.85, y0: 0.0, x1: 0.85, y1: 0.45, duration: 0.25 }) }

async function sendHidText(submit: boolean) {
  if (!host.value || !activeVm.value || !hidText.value || hidBusy.value) return
  hidBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/input/text', {
      id: activeVm.value.id,
      text: hidText.value,
      submit
    }, { port: host.value.port })
    if (res.code !== 200) throw new Error(res.msg)
    hidText.value = ''
  } catch (e: any) {
    store.notify(e?.message || t('HID 文本输入失败'), 'err')
  } finally {
    hidBusy.value = false
  }
}

function formatBytes(n: number) {
  if (!Number.isFinite(n) || n <= 0) return '0 B'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(2)} MB`
}

async function refreshBackups() {
  if (!host.value) return
  try {
    const res = await apiRequest(
      host.value.ip,
      `/ios_api/v1/accounts/backups?appId=${encodeURIComponent(selectedAppId.value)}`,
      undefined,
      { port: host.value.port }
    )
    if (res.code === 200) backups.value = res.data?.list || []
  } catch { /* ignore */ }
}

async function refreshWorkbench() {
  if (!host.value) return
  await refreshBackups()
  try {
    const [wfRes, tplRes, rcpRes, poolRes] = await Promise.all([
      apiRequest(host.value.ip, '/ios_api/v1/workflows/status', undefined, { port: host.value.port }),
      apiRequest(host.value.ip, '/ios_api/v1/workflows/templates', undefined, { port: host.value.port }),
      apiRequest(host.value.ip, '/ios_api/v1/workflows/recipes', undefined, { port: host.value.port }),
      apiRequest(host.value.ip, '/ios_api/v1/pools', undefined, { port: host.value.port })
    ])
    if (wfRes.code === 200) wfJobs.value = wfRes.data?.list || []
    if (tplRes.code === 200) {
      wfTemplates.value = tplRes.data?.list || []
      if (!selectedTemplateId.value && wfTemplates.value.length) {
        selectedTemplateId.value = 'tpl:' + wfTemplates.value[0].id
        loadSelectedTemplate()
      }
    }
    if (rcpRes.code === 200) savedRecipes.value = rcpRes.data?.list || []
    if (poolRes.code === 200 && poolRes.data) {
      pools.proxies = poolRes.data.proxies || []
      pools.numbers = poolRes.data.numbers || []
      pools.emails = poolRes.data.emails || []
      if (poolRes.data.emailCatchAll) Object.assign(pools.emailCatchAll, poolRes.data.emailCatchAll)
      poolText.proxies = pools.proxies.map((p: any) => p.url).join('\n')
      poolText.emails = pools.emails.join('\n')
    }
  } catch { /* ignore */ }
  if (selectedVmId.value) {
    try {
      const pRes = await apiRequest(host.value.ip, '/ios_api/v1/proxy/status', { id: selectedVmId.value }, { port: host.value.port })
      if (pRes.code === 200) proxyInfo.value = pRes.data
    } catch { proxyInfo.value = null }
  }
}

async function applyProxy() {
  if (!host.value || !selectedVmId.value || !proxyUrl.value.trim()) return
  wbBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/proxy/apply', {
      id: selectedVmId.value,
      proxyUrl: proxyUrl.value.trim(),
      verify: true
    }, { port: host.value.port, timeoutMs: 45000 })
    if (res.code !== 200) throw new Error(res.msg)
    proxyInfo.value = { running: true, ...res.data }
    store.notify(t('代理已挂载，出口 IP: {ip}', { ip: res.data?.egressIp || 'ok' }), 'ok')
  } catch (e: any) {
    store.notify(e?.message || t('挂载代理失败'), 'err')
  } finally {
    wbBusy.value = false
  }
}

async function clearProxy() {
  if (!host.value || !selectedVmId.value) return
  wbBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/proxy/clear', { id: selectedVmId.value }, { port: host.value.port })
    if (res.code !== 200) throw new Error(res.msg)
    proxyInfo.value = { running: false }
    store.notify(t('已清除该 iOS 云机代理'), 'ok')
  } catch (e: any) {
    store.notify(e?.message || t('清除代理失败'), 'err')
  } finally {
    wbBusy.value = false
  }
}

async function applyEnv(spoofDevice: boolean) {
  if (!host.value || !selectedVmId.value) return
  wbBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/env/set', {
      id: selectedVmId.value,
      timezone: envForm.timezone.trim(),
      locale: envForm.locale.trim(),
      language: envForm.locale.trim().replace('_', '-'),
      spoofDevice
    }, { port: host.value.port })
    if (res.code !== 200) throw new Error(res.msg)
    store.notify(spoofDevice ? t('已更新设备身份 ({s})', { s: res.data?.serial || '' }) : t('已更新时区与语言'), 'ok')
  } catch (e: any) {
    store.notify(e?.message || t('设置环境失败'), 'err')
  } finally {
    wbBusy.value = false
  }
}

async function exportIosBackup() {
  if (!host.value || !selectedVmId.value) return
  wbBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/accounts/export', {
      id: selectedVmId.value,
      appId: selectedAppId.value,
      username: backupMeta.username.trim(),
      '2fa': backupMeta.twoFa.trim(),
      timezone: envForm.timezone.trim(),
      locale: envForm.locale.trim()
    }, { port: host.value.port, timeoutMs: 180000 })
    if (res.code !== 200) throw new Error(res.msg)
    store.notify(t('轻量备份成功 ({size})', { size: formatBytes(res.data?.sizeBytes || 0) }), 'ok')
    await refreshBackups()
  } catch (e: any) {
    store.notify(e?.message || t('导出备份失败'), 'err')
  } finally {
    wbBusy.value = false
  }
}

async function restoreIosBackup(fileName: string) {
  if (!host.value || !selectedVmId.value) return
  wbBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/accounts/restore', {
      id: selectedVmId.value,
      fileName,
      restart: true
    }, { port: host.value.port, timeoutMs: 180000 })
    if (res.code !== 200) throw new Error(res.msg)
    store.notify(t('已恢复备份并重启目标 iOS 云机'), 'ok')
    await refresh()
  } catch (e: any) {
    store.notify(e?.message || t('恢复备份失败'), 'err')
  } finally {
    wbBusy.value = false
  }
}

async function deleteIosBackup(fileName: string) {
  if (!host.value) return
  wbBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/accounts/delete', { fileName }, { port: host.value.port })
    if (res.code !== 200) throw new Error(res.msg)
    await refreshBackups()
  } catch (e: any) {
    store.notify(e?.message || t('删除备份失败'), 'err')
  } finally {
    wbBusy.value = false
  }
}

async function startWarmup() {
  if (!host.value || !selectedVmId.value) return
  wbBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/workflows/run', {
      id: selectedVmId.value,
      appId: selectedAppId.value,
      mode: 'warmup',
      warmupDurationSec: wfForm.warmupDurationSec,
      warmupLikesPerAccount: wfForm.warmupLikesPerAccount
    }, { port: host.value.port })
    if (res.code !== 200) throw new Error(res.msg)
    store.notify(t('已启动养号任务 {id}', { id: res.data?.jobId || '' }), 'ok')
    await refreshWorkbench()
  } catch (e: any) {
    store.notify(e?.message || t('启动养号失败'), 'err')
  } finally {
    wbBusy.value = false
  }
}

async function stopWorkflow(jobId: string) {
  if (!host.value) return
  try {
    await apiRequest(host.value.ip, '/ios_api/v1/workflows/stop', { jobId }, { port: host.value.port })
    await refreshWorkbench()
  } catch (e: any) {
    store.notify(e?.message || t('停止任务失败'), 'err')
  }
}

function loadSelectedTemplate() {
  const val = selectedTemplateId.value
  if (!val) return
  const [kind, id] = val.split(':')
  const list = kind === 'rcp' ? savedRecipes.value : wfTemplates.value
  const found = list.find((x) => x.id === id)
  if (!found) return
  recipeForm.name = found.name
  recipeForm.stepsJson = JSON.stringify(found.steps || [], null, 2)
}

async function saveCustomRecipe() {
  if (!host.value) return
  let steps: any[]
  try {
    steps = JSON.parse(recipeForm.stepsJson)
    if (!Array.isArray(steps) || !steps.length) throw new Error('步骤必须是非空 JSON 数组')
  } catch (e: any) {
    store.notify(e?.message || t('步骤 JSON 格式错误'), 'err')
    return
  }
  wbBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/workflows/recipes/save', {
      name: recipeForm.name.trim() || '自定义 iOS 工作流',
      appId: selectedAppId.value,
      steps
    }, { port: host.value.port })
    if (res.code !== 200) throw new Error(res.msg)
    store.notify(t('已保存工作流编排'), 'ok')
    await refreshWorkbench()
  } catch (e: any) {
    store.notify(e?.message || t('保存编排失败'), 'err')
  } finally {
    wbBusy.value = false
  }
}

async function runCustomRecipe() {
  if (!host.value || !selectedVmId.value) return
  let steps: any[]
  try {
    steps = JSON.parse(recipeForm.stepsJson)
    if (!Array.isArray(steps) || !steps.length) throw new Error('步骤必须是非空 JSON 数组')
  } catch (e: any) {
    store.notify(e?.message || t('步骤 JSON 格式错误'), 'err')
    return
  }
  wbBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/workflows/run', {
      id: selectedVmId.value,
      appId: selectedAppId.value,
      mode: 'recipe',
      steps,
      vars: {
        proxyUrl: proxyUrl.value.trim(),
        username: recipeVars.username.trim() || backupMeta.username.trim(),
        email: recipeVars.email.trim()
      }
    }, { port: host.value.port })
    if (res.code !== 200) throw new Error(res.msg)
    store.notify(t('已启动编排工作流 {id}', { id: res.data?.jobId || '' }), 'ok')
    await refreshWorkbench()
  } catch (e: any) {
    store.notify(e?.message || t('启动编排工作流失败'), 'err')
  } finally {
    wbBusy.value = false
  }
}

async function savePools() {
  if (!host.value) return
  wbBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/pools/save', {
      proxies: poolText.proxies.split(/\r?\n/).map((s) => s.trim()).filter(Boolean),
      emails: poolText.emails.split(/\r?\n/).map((s) => s.trim()).filter(Boolean),
      emailCatchAll: { ...pools.emailCatchAll }
    }, { port: host.value.port })
    if (res.code !== 200) throw new Error(res.msg)
    store.notify(t('资源池已保存（代理 {p} / 号码 {n} / 邮箱 {e}）', {
      p: (res.data?.proxies || []).length,
      n: (res.data?.numbers || []).length,
      e: (res.data?.emails || []).length
    }), 'ok')
    await refreshWorkbench()
  } catch (e: any) {
    store.notify(e?.message || t('保存资源池失败'), 'err')
  } finally {
    wbBusy.value = false
  }
}

async function assignPoolProxy(proxyId: string) {
  if (!host.value || !selectedVmId.value) return
  wbBusy.value = true
  try {
    const res = await apiRequest(host.value.ip, '/ios_api/v1/pools/assign_proxy', {
      id: selectedVmId.value,
      ...(proxyId ? { proxyId } : {})
    }, { port: host.value.port, timeoutMs: 45000 })
    if (res.code !== 200) throw new Error(res.msg)
    proxyInfo.value = { running: true, ...res.data }
    store.notify(t('已分配代理，出口 IP: {ip}', { ip: res.data?.egressIp || 'ok' }), 'ok')
  } catch (e: any) {
    store.notify(e?.message || t('分配代理失败'), 'err')
  } finally {
    wbBusy.value = false
  }
}

async function pollPanel() {
  const version = viewerVersion
  if (!host.value || !activeVm.value) return
  try {
    const r = await fetch(`${baseUrl(host.value.ip, host.value.port)}/ios_api/v1/panel/${activeVm.value.id}/api/status`)
    const s = await r.json()
    if (version !== viewerVersion) return
    if (s.frames > 0) {
      panelReady.value = true
      panelMeta.value = `${s.width}x${s.height} · #${s.frames}`
    } else {
      panelReady.value = false
      panelStatusText.value = s.connected ? '等待首帧…' : 'iOS 启动中…'
      panelMeta.value = s.connected ? '等待首帧…' : '启动中…'
    }
  } catch {
    if (version !== viewerVersion) return
    panelReady.value = false
    panelStatusText.value = '正在连接 iOS 画面…'
  }
  if (activeVm.value) pollTimer = window.setTimeout(pollPanel, 1500)
}

watch(() => store.hosts.map(h => h.id), ids => {
  if (!ids.includes(hostId.value)) hostId.value = store.activeHost?.id || ''
}, { immediate: true })
watch(() => host.value && host.value.id + ':' + endpoint(host.value), () => {
  hostVersion++
  readVersion++
  closeScreen()
  closeLogs()
  cancelAction()
  resetFilters()
  caps.value = null
  vms.value = []
  selectedVmId.value = ''
  workbench.value = false
  creating.value = false
  createOpen.value = false
  form.device = ''
  pending.clear()
  loading.value = false
  loadError.value = ''
  void refresh()
}, { immediate: true })
watch(() => store.loadingDevices, (loadingHosts, previous) => {
  if (previous && !loadingHosts && !loading.value && !workbench.value && !creating.value && !pending.size && !confirmAction.value && !createOpen.value) void refresh()
})
onBeforeUnmount(() => {
  hostVersion++
  readVersion++
  closeScreen()
  closeLogs()
})
</script>

<style scoped>
.ios-page { gap: 16px; min-width: 0; }
.ios-toolbar { flex: none; gap: 8px; }
.ios-toolbar .segmented button { padding-inline: 12px; min-height: 29px; }
.ios-actions { display: flex; align-items: center; gap: 8px; }
.ios-host { position: relative; min-width: 0; flex: 1 1 150px; max-width: 290px; }
.ios-host > svg { position: absolute; left: 11px; top: 50%; transform: translateY(-50%); pointer-events: none; color: var(--muted); }
.ios-host select { width: 100%; padding-left: 32px; border-radius: 17px; text-overflow: ellipsis; }
.ios-layout { min-height: 0; grid-template-rows: minmax(0,1fr); display: grid; gap: 14px; align-items: start; grid-template-columns: minmax(0,1fr); }
.ios-layout.mirroring { grid-template-columns: minmax(295px,1fr) minmax(292px, 43%); }
.ios-list { container: iosList / inline-size; padding: 0; overflow: auto; max-height: 100%; min-height: 0; }
.list-head, .list-meta { display: flex; align-items: center; gap: 12px; }
.list-head { position: sticky; top: 0; z-index: 1; justify-content: space-between; background: var(--card); border-bottom: 1px solid var(--border); padding: 12px 16px; }
.list-head .resource-search { min-width: 0; flex: 1; max-width: 260px; }
.list-head .resource-search input { width: 100%; }
.list-meta select { max-width: 144px; border-color: var(--border); background: var(--cap); width: auto; }
.counts, .state, .sub, .spec { font-size: .923rem; color: var(--muted); font-variant-numeric: tabular-nums; white-space: nowrap; }
.devices { padding: 0; margin: 0; list-style: none; }
.ios-card { scroll-margin-block-start: 68px; display: grid; align-items: center; padding: 14px 18px; gap: 14px; grid-template-columns: 30px minmax(0,1fr) minmax(124px,22%) minmax(70px,13%) auto; border-bottom: 1px solid var(--border); }
.ios-card:last-child { border-bottom: 0; }
.ios-card:is(:hover,:focus-within) { background-color: var(--card-hover); }
.ios-card.active { background-color: var(--selection); }
.handset { position: relative; width: 24px; height: 42px; margin-inline: auto; background: var(--alloy); box-shadow: var(--alloy-edge); border-radius: 6px; }
.handset::before, .handset::after { content: ''; position: absolute; }
.handset::before { inset: 2px; box-shadow: inset 0 0 0 .5px #18181a35; background: var(--bg-elev); border-radius: 4px; }
.handset.powered::before { background: radial-gradient(ellipse at 95% 5%,#dbd9d6,transparent 60%),linear-gradient(144deg,#9d9fa5 20%,#494a50 53%,#1a1c22 54%,#6f6d70); }
.handset::after { inset: 4px 9px auto; height: 2px; border-radius: 3px; background: var(--border-strong); }
.handset.powered::after { background: #28282c; }
.device-info { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.device-info strong, .sub { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.device-info strong { font-size: 1.05rem; font-weight: 600; }
.spec span { margin-inline: 2px; }
.brief { display: none; }
.state { display: inline-flex; align-items: center; gap: 7px; }
.state.online { color: var(--fg); font-weight: 550; }
.dot { width: 7px; height: 7px; border-radius: 50%; border: 1px solid var(--border-strong); }
.online .dot { background: currentColor; border-color: currentColor; }
.device-actions { display: flex; align-items: center; gap: 4px; }
.device-actions button { border-radius: 18px; }
.device-actions button.ghost, .viewer-controls button { padding: 5px; color: var(--muted); }
.device-actions .mirror, .device-actions .launch { min-width: 68px; padding-inline: 12px; }
.device-actions .mirror { background: var(--cap); box-shadow: var(--lift); }
.device-actions button.mirror[aria-pressed=true] { background: var(--accent); color: var(--accent-fg); }
.device-actions .launch { margin-right: 34px; }
.device-actions button.remove:hover { color: var(--danger); background: var(--danger-bg); }
@container iosList (max-width: 740px) {
  .ios-card { grid-template-columns: 28px minmax(0,1fr) minmax(72px,auto) auto; gap: 9px; padding-inline: 14px; }
  .spec { display: none; }
  .brief { display: inline; }
}
@container iosList (max-width: 565px) {
  .counts, .brief, .device-actions button span { display: none; }
  .device-actions button.mirror, .device-actions button.launch { padding: 5px; min-width: 29px; }
}
@container iosList (max-width: 435px) {
  .list-head { padding-inline: 10px; gap: 6px; }
  .list-meta select { max-width: 110px; }
  .ios-card { grid-template-columns: minmax(0,1fr) auto; padding-inline: 12px; gap: 2px 8px; }
  .ios-card .handset { display: none; }
  .device-actions { grid-column: 2; grid-row: 1 / span 2; gap: 2px; }
  .device-actions .launch { margin-right: 32px; }
  .ios-card .device-info .sub { display: none; }
}
.viewer-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.ios-viewer { min-height: 0; display: flex; flex-direction: column; align-items: center; gap: 10px; padding: 14px; }
.ios-viewer .viewer-head { width: 100%; }
.stage { position: relative; display: flex; align-items: center; justify-content: center; width: 100%; height: max(175px,calc(100dvh - 342px)); overflow: hidden; }
.stage img { max-height: 100%; max-width: 100%; border-radius: 18px; touch-action: none; cursor: pointer; }
.overlay { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 20px; text-align: center; background: var(--bg-elev); color: var(--muted); border-radius: 14px; }
.viewer-controls { display: flex; gap: 5px; padding: 3px; background: var(--well); border-radius: 20px; }
.viewer-controls button { border-radius: 50%; }
.hid-bar { display: flex; gap: 6px; width: 100%; }
.hid-bar input { flex: 1; min-width: 0; }
.ios-create { width: min(488px,94vw); }
.ios-confirm { width: min(400px,94vw); }
.ios-logs { width: min(760px,94vw); }
.ios-logs pre { margin: 0 18px 18px; background: var(--well); border-radius: 12px; padding: 14px; overflow: auto; font-size: .923rem; white-space: pre-wrap; overflow-wrap: anywhere; user-select: text; }
.inline-error { margin: 0; color: var(--danger); overflow-wrap: anywhere; }
.ios-logs .inline-error { padding: 0 24px 18px; }
.ios-page > .resource-empty { text-align: center; }
@media (max-width: 935px) {
  .ios-layout.mirroring { grid-template-columns: minmax(0,1fr); grid-template-rows: auto auto; flex: none; }
  .mirroring .ios-viewer { grid-row: 1; }
  .mirroring .ios-list { max-height: none; }
}
@media (prefers-reduced-motion: no-preference) {
  .spinning { animation: ios-spin 1s linear infinite; }
}
@keyframes ios-spin { to { transform: rotate(360deg); } }
.ios-workbench { flex-shrink: 0; overflow-x: auto; display: flex; flex-direction: column; gap: 14px; }
.wb-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
.wb-grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 10px; }
.pool-link { align-self: flex-start; }
.pool-col { display: flex; flex-direction: column; gap: 6px; }
.wb-box { display: flex; flex-direction: column; gap: 8px; padding: 10px 12px; border: 1px solid var(--border); border-radius: 10px; }
.wb-box h4 { margin: 0; font-size: 13px; }
.wb-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.wb-row input { flex: 1; min-width: 140px; }
.inline-field { display: flex; align-items: center; gap: 6px; font-size: 12px; }
.wf-list { display: flex; flex-direction: column; gap: 6px; }
.wf-item { display: flex; justify-content: space-between; align-items: center; font-size: 12px; padding: 4px 8px; border-radius: 6px; background: var(--surface-2); }
.wb-table { width: 100%; font-size: 12px; }
.wb-actions { display: flex; gap: 6px; }
.recipe-editor { width: 100%; font-size: 11px; line-height: 1.4; padding: 8px; border-radius: 8px; border: 1px solid var(--border); background: var(--surface-2); color: inherit; resize: vertical; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.danger { color: var(--danger); }
</style>
