<template>
  <div class="workspace-plugins">
    <header v-if="supported" class="page-head">
      <div class="segmented" role="group" :aria-label="$t('插件')">
        <button :aria-pressed="!local" @click="local = false">{{ $t('托管插件') }}</button>
        <button :aria-pressed="local" @click="local = true; visited = true">{{ $t('本地插件') }}</button>
      </div>
      <div class="resource-tools">
        <button v-if="!local" class="ghost sm" :disabled="!!pending" :title="$t('刷新市场')" :aria-label="$t('刷新市场')" @click="refresh">
          <RefreshCw :size="15" :class="{spin: pending === 'snapshot'}"/>
        </button>
        <template v-if="state.user">
          <span class="identity"><CircleUserRound :size="16"/>{{ state.user.name }}</span>
          <button class="ghost sm" data-market-logout :disabled="!!pending || running" :title="$t('退出登录')" :aria-label="$t('退出登录')" @click="signOut"><LogOut :size="16"/></button>
        </template>
        <button v-else class="primary" data-market-login :disabled="!!pending && pending !== 'snapshot'" @click="openLogin">
          <CircleUserRound :size="16"/>{{ $t('登录市场') }}
        </button>
      </div>
    </header>
    <PluginHub v-if="visited" v-show="local" :active="active && local" />
    <template v-if="!local">
      <p v-if="error && !loginDialog" role="alert">{{ $t(marketError(error)) }}</p>
      <MarketProgress v-if="batch" :batch="batch" @clear="control('clear')" @cancel="control('cancel')"/>
      <div v-else-if="!state.offers.length" class="panel-card empty-state">
        <LoaderCircle v-if="pending" :size="24" class="spin" :aria-label="$t('加载中')"/>
        <template v-else><Blocks :size="25"/>{{ $t(error ? '无法连接插件市场' : '暂时没有托管插件') }}
          <button @click="refresh">{{ $t('刷新市场') }}</button></template>
      </div>
      <div v-else class="market-columns">
        <section class="panel-card catalog" :aria-label="$t('选择插件')">
          <input v-if="state.offers.length > 5" v-model.trim="filter" type="search" :placeholder="$t('搜索插件')" :aria-label="$t('搜索插件')"/>
          <button v-for="item in visible" :key="item.id" class="entry ghost" :data-product="item.productId"
            :aria-pressed="offer?.id === item.id" :disabled="!!pending" @click="selected = item.id">
            <span class="tile"><component :is="item.permissions.includes('battery.read') ? BatteryCharging : Blocks" :size="20"/></span>
            <span class="entry-label"><strong>{{ item.name }}</strong><small>{{ item.author }} · v{{ item.version }}</small></span>
            <BadgeCheck v-if="licensed(item.id)" :aria-label="$t('已授权')" :size="16" />
          </button>
        </section>
        <form v-if="offer" class="panel-card configuration" @submit.prevent="start">
          <div class="page-head">
            <h2>{{ offer.name }}</h2>
            <span v-if="grant" class="identity"><BadgeCheck :size="16"/> {{ $t('已授权') }}</span>
          </div>
          <p v-if="offer.description">{{ offer.description }}</p>
          <details class="details">
            <summary>{{ $t('插件详情') }} · {{ offer.platforms.map(p => platformNames[p]).join(' / ') }} · v{{ offer.version }}</summary>
            <div>{{ offer.productId }} · {{ offer.author }}</div>
            <div>{{ $t('发布者公钥指纹') }} <code>{{ offer.publisher }}</code></div>
          </details>
          <p v-if="invalid" role="alert">{{ $t('插件清单格式不正确') }}</p>
          <template v-else>
            <fieldset :disabled="!!pending">
              <template v-if="needsDevice">
                <div class="page-head">
                  <strong>{{ $t('选择云机') }} <small>{{ $t('已选 {n} 台', {n: targets.length}) }}</small></strong>
                  <label v-if="available.length" class="check">
                    <input type="checkbox" data-all :checked="all" :indeterminate="!!targets.length && !all" @change="toggleAll"/>
                    {{ $t('全选可用') }}
                  </label>
                </div>
                <div v-if="rows.length" class="device-grid">
                  <label v-for="row in rows" :key="row.key" :title="row.title" class="phone" :class="{off:row.reason}">
                    <input v-model="chosen" type="checkbox" :data-cloud="row.d.db_id" :value="row.key" :disabled="!!row.reason || (!chosen.includes(row.key) && targets.length >= 256)"/>
                    <span>{{ row.d.name || row.d.db_id }}<small>{{ row.reason ? $t(row.reason) : row.host }}</small></span>
                  </label>
                </div>
                <div v-if="!available.length" class="page-head">
                  <small>{{ $t('没有可用的云机') }}</small>
                  <button type="button" class="sm" @click="$router.push('/cloud')">{{ $t('前往云机管理') }} <ArrowRight :size="14"/></button>
                </div>
              </template>
              <div v-else-if="offer.platforms.length > 1" class="page-head">
                <strong>{{ $t('操作系统') }}</strong>
                <div class="segmented" role="group" :aria-label="$t('操作系统')">
                  <button v-for="os in offer.platforms" :key="os" type="button" :data-platform="os"
                    :aria-pressed="webPlatform === os" @click="webPlatform = os">{{ platformNames[os] }}</button>
                </div>
              </div>
              <template v-if="Object.keys(offer.inputs).length">
                <strong>{{ $t('参数设置') }}</strong>
                <div class="parameter-grid">
                  <label v-for="(spec,key) in offer.inputs" :key="key" class="field">
                    <span>{{ spec.label }}</span>
                    <input v-if="spec.type==='integer'" v-model="values[key]" type="number" :data-param="key" required step="1" :min="spec.min" :max="spec.max"/>
                    <input v-else-if="spec.type==='boolean'" v-model="values[key]" :data-param="key" type="checkbox"/>
                    <textarea v-else :value="String(values[key])" @input="values[key] = ($event.target as HTMLTextAreaElement).value" :data-param="key" maxlength="2048" rows="2" spellcheck="false"/>
                  </label>
                </div>
              </template>
              <div class="consent">
                <label v-if="needsDevice" class="check">
                  <input v-if="grant" v-model="consent" type="checkbox" data-grant />
                  <ShieldCheck v-else :size="16"/>
                  {{ $t(grant ? '允许本次使用' : '本次权限') }} · {{ offer.permissions.map(p => $t(permissionLabels[p])).join(' / ') }}
                </label>
                <small>{{ $t('运行数据会发送至托管服务，请勿输入密码或密钥。') }}</small>
              </div>
            </fieldset>
            <footer class="page-head">
              <small v-if="grant?.mode === 'usage'">{{ $t('运行将消耗 {n} 次授权', {n: needsDevice ? targets.length : 1}) }}</small>
              <small v-else-if="grant && needsDevice">{{ $t('并发 {n} 台', {n: Math.min(grant.concurrency, 4)}) }}</small>
              <span v-else/>
              <button v-if="!state.user" type="button" @click="openLogin">{{ $t('登录市场') }} <ArrowRight :size="15"/></button>
              <button v-else-if="!grant && offer.mode === 'free' && offer.priceCents === 0" type="button" class="primary" data-acquire :disabled="!!pending" @click="acquire">
                <LoaderCircle v-if="pending" :size="16" class="spin"/>{{ $t('免费获取') }}
              </button>
              <button v-else-if="!grant" type="button" data-market-store :disabled="!!pending"
                :title="$t('需要在官网获取授权')" @click="openPortal('store')">
                {{ $t('查看授权') }} <ArrowUpRight :size="15"/>
              </button>
              <button v-else type="submit" class="primary" data-run :disabled="!!pending || (needsDevice && (!targets.length || !consent))">
                <LoaderCircle v-if="pending" :size="16" class="spin"/><Play v-else :size="16"/>
                {{ $t('一键运行') }}{{ needsDevice && targets.length ? ' · ' + targets.length : '' }}
              </button>
            </footer>
          </template>
        </form>
      </div>
    </template>
    <Teleport to="body">
      <div v-if="loginDialog && active" class="modal-backdrop" v-dialog="closeLogin" @click.self="closeLogin">
        <form class="modal login" :aria-label="$t('登录市场')" @submit.prevent="signIn">
          <div class="modal-head">{{ $t('登录市场') }}<button type="button" class="ghost sm" :disabled="pending === 'login'" :aria-label="$t('关闭')" @click="closeLogin"><X :size="16"/></button></div>
          <div class="modal-body">
            <label class="field">{{ $t('用户名') }}<input v-model.trim="username" data-username autocomplete="username" spellcheck="false" maxlength="40" required /></label>
            <label class="field">{{ $t('密码') }}<input v-model="password" data-password type="password" autocomplete="current-password" maxlength="256" required /></label>
            <label v-if="factor" class="field">{{ $t('动态验证码或恢复码') }}<input ref="factorInput" v-model.trim="code" autocomplete="one-time-code" maxlength="24" required/></label>
            <button type="button" class="ghost sm portal" @click="openPortal('creator')">{{ $t('前往官网注册账号') }} <ArrowRight :size="14"/></button>
            <span v-if="error" role="alert">{{ $t(marketError(error)) }}</span>
          </div>
          <div class="modal-foot">
            <button type="button" :disabled="pending === 'login'" @click="closeLogin">{{ $t('取消') }}</button>
            <button type="submit" data-sign-in class="primary" :disabled="!!pending || !username || !password">
              <LoaderCircle v-if="pending === 'login'" :size="15" class="spin"/>{{ $t('登录') }}
            </button>
          </div>
        </form>
      </div>
    </Teleport>
  </div>
</template>
<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ArrowRight, ArrowUpRight, BadgeCheck, BatteryCharging, Blocks, CircleUserRound, LoaderCircle, LogOut, Play, RefreshCw, ShieldCheck, X } from 'lucide-vue-next'
import { pairedId } from '@/api/client'
import { market, marketError, type MarketBatch, type MarketState } from '@/api/market'
import { parseControlValues, permissionLabels, type PluginParams } from '@/api/plugins'
import { hostLabel } from '@/hostIdentity'
import { useAppStore } from '@/stores/appStore'
import MarketProgress from './MarketProgress.vue'
import PluginHub from './PluginHub.vue'

const props = defineProps<{ active:boolean }>()
const supported = !!window.kilorayDesktop?.market
const local = ref(!supported), visited = ref(!supported)
const store = useAppStore()
const state = ref<MarketState>({user:null, offers:[], licenses:[]})
const batch = ref<MarketBatch | null>(null)
const selected = ref(''), filter = ref(''), chosen = ref<string[]>([])
const consent = ref(false), invalid = ref(false), values = ref<PluginParams>({})
const pending = ref(''), error = ref('')
const username = ref(''), password = ref(''), code = ref('')
const factor = ref(false), factorInput = ref<HTMLInputElement>(), loginDialog = ref(false)
const visible = computed(() => state.value.offers.filter(o =>
  [o.name, o.author, o.productId].join(' ').toLowerCase().includes(filter.value.toLowerCase())))
const offer = computed(() => visible.value.find(o => o.id === selected.value) || visible.value[0])
const licensed = (id:string) => state.value.licenses.find(l => l.id === id && l.active)
const grant = computed(() => offer.value && licensed(offer.value.id))
const needsDevice = computed(() => !!offer.value?.permissions.length)
const platformNames = { android: 'Android', ios: 'iOS' }
const webPlatform = ref<keyof typeof platformNames>('android')
const running = computed(() => batch.value?.jobs.some(j => !['failed','success','unknown','cancelled'].includes(j.status)))
const rows = computed(() => store.devices.map(d => {
  const host = store.hosts.find(h => h.ip === d.host_ip && h.port === (d.host_port || 18182))
  const health = host && store.health[host.id]
  const reason = !pairedId(d.host_ip) ? '仅限已配对主机' :
    !health?.online ? '主机暂不可用' : health.hosted_sdk_version !== 1 ? '主机需要升级' :
    !offer.value?.platforms.includes(d.db_id.startsWith('IOS') ? 'ios' : 'android') ? '平台不匹配' :
    d.state !== 'running' || d.ready === false ? '云机未启动' : ''
  return { d, key: [d.host_ip,d.db_id,d.created].join('/'), host:host?.name, reason,
    title: (host ? hostLabel(host) + ' · ' : '') + d.db_id }
}))
const available = computed(() => rows.value.filter(r => !r.reason))
const targets = computed(() => available.value.filter(r => chosen.value.includes(r.key)))
const all = computed(() => targets.value.length === Math.min(256,available.value.length))
function toggleAll() {
  chosen.value = all.value ? [] : available.value.slice(0,256).map(r => r.key)
}
watch(available, rows => {
  const keys = new Set(rows.map(r => r.key))
  const valid = chosen.value.filter(k => keys.has(k))
  if (valid.length !== chosen.value.length) chosen.value = valid
})
watch(chosen, () => {consent.value = false})
watch(() => JSON.stringify(offer.value), () => {
  chosen.value = []
  webPlatform.value = offer.value?.platforms[0] ?? 'android'
  invalid.value = false
  try { values.value = offer.value ? parseControlValues(offer.value, {}) : {} }
  catch { invalid.value = true; values.value = {} }
})

async function openPortal(page: 'creator' | 'store') {
  try { await window.kilorayDesktop?.openExternal('https://o0o0o0o0o0o0.xyz/' + page) }
  catch { error.value = 'NETWORK' }
}
function openLogin() {
  error.value = ''
  loginDialog.value = true
}
function closeLogin() {
  if (pending.value === 'login') return
  loginDialog.value = factor.value = false
  username.value = password.value = code.value = error.value = ''
}
function fail(e:unknown) {
  error.value = e instanceof Error ? e.message : 'NETWORK'
  if (error.value === 'LOGIN_REQUIRED') {
    state.value = { ...state.value, user:null, licenses:[] }
    consent.value = false
  }
}
async function update(action:'login'|'logout'|'snapshot'|'acquire', payload?: object) {
  if (pending.value) return
  error.value = ''
  pending.value = action
  try {
    state.value = await market(action, payload)
    if (action === 'login' || action === 'logout') batch.value = null
    return true
  } catch (e) { fail(e) }
  finally { pending.value = '' }
}
async function signIn() {
  if (await update('login',{ username:username.value, password:password.value, code:code.value })) closeLogin()
  else if (['FACTOR_REQUIRED','BAD_FACTOR'].includes(error.value)) {
    factor.value = true
    code.value = ''
    await nextTick()
    factorInput.value?.focus()
  } else password.value = ''
}
async function signOut() {
  if (running.value || pending.value) return
  state.value = { user:null, offers:[], licenses:[] }
  batch.value = null
  await update('logout')
}
function acquire() {
  const o = offer.value
  if (o) void update('acquire', { id:o.id, revision:o.revision, requestId:crypto.randomUUID() })
}
function refresh() { void update('snapshot') }
async function start() {
  const o = offer.value
  if (!o || !grant.value || pending.value || batch.value || invalid.value ||
      (needsDevice.value && (!consent.value || !targets.value.length))) return
  error.value = ''
  pending.value = 'start'
  try {
    const params = parseControlValues(o, values.value)
    batch.value = await market('start', {
      id:o.id, revision:o.revision, productId:o.productId, publisher:o.publisher, version:o.version,
      ...(needsDevice.value ? {} : {platform:webPlatform.value}),
      grants:o.permissions, params, devices:needsDevice.value ? targets.value.map(({d}) =>
        ({ip:d.host_ip, device:d.db_id, created:d.created, name:d.name})) : []
    })
    consent.value = false
    schedule()
  } catch (e) { fail(e) }
  finally { pending.value = '' }
}

let generation = 0, timer:number|undefined
function stopPolling() {
  generation++
  window.clearTimeout(timer)
}
function schedule() {
  stopPolling()
  if (props.active && !local.value && running.value) timer = window.setTimeout(() => control('status'), 450)
}
async function control(action:'status'|'clear'|'cancel') {
  stopPolling()
  const current = generation
  try {
    const value = await market(action)
    if (current !== generation) return
    batch.value = value
    if (action === 'clear') refresh()
    schedule()
  } catch (e) {
    if (current === generation) { fail(e); schedule() }
  }
}
watch([() => props.active, local], ([active,isLocal]) => {
  stopPolling()
  if (!active) {
    password.value = code.value = ''
    loginDialog.value = false
  }
  if (!active || isLocal || !supported) return
  void control('status')
  refresh()
}, {immediate:true})
onBeforeUnmount(stopPolling)
</script>

<style scoped>
.workspace-plugins,.configuration,fieldset,.login label{display:flex;flex-direction:column;gap:14px;min-width:0}
.market-columns{display:grid;grid-template-columns:minmax(222px,26%) minmax(0,1fr);align-items:start;gap:16px}
.catalog{display:grid;gap:6px;grid-template-columns:minmax(0,1fr);max-height:65vh;overflow:auto;padding:8px}
.entry{display:flex;gap:10px;border-radius:12px;text-align:left;align-items:center;justify-content:flex-start;padding:12px;white-space:normal}
.entry[aria-pressed=true],.phone:has(:checked){background:var(--selection);box-shadow:inset 0 0 0 1px var(--border-strong)}
.tile{width:37px;height:37px;border-radius:11px;display:grid;place-items:center;background:linear-gradient(140deg,#5d5a55,#2e2d30);color:#fff6e4;flex-shrink:0;box-shadow:inset 0 1px 1px #ffffff40,0 2px 4px #0002}
.entry-label{min-width:0;flex:1;overflow-wrap:anywhere;line-height:1.4}
.entry small,.phone small{display:block;margin-top:3px}
small,.details,.configuration p{color:var(--muted);font-weight:400}
.configuration h2{font-size:1.27rem;margin:0;letter-spacing:-.025em}
.configuration p,.configuration details{margin:0;line-height:1.55;overflow-wrap:anywhere}
.details{font-size:.923rem}
summary{cursor:pointer;width:fit-content}
.details code{user-select:text}
.identity,.check,.phone{display:flex;align-items:center;gap:8px;min-width:0;overflow-wrap:anywhere}
fieldset{border:0;border-top:1px solid var(--border);padding:17px 0 0;margin:0}
strong small{margin-inline-start:6px}
.device-grid,.parameter-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(175px,100%),1fr));gap:8px;padding:3px;max-height:222px;overflow:auto}
.parameter-grid{gap:12px;align-items:start}
.parameter-grid label{min-width:0;overflow-wrap:anywhere;gap:7px;display:flex;flex-direction:column}
.parameter-grid input:not([type=checkbox]),.parameter-grid textarea{width:100%}
.check,.phone{cursor:pointer}
.phone{background:var(--well);border-radius:11px;padding:11px}
.phone span,.phone small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.phone.off{opacity:.6;cursor:default}
.consent{display:grid;gap:8px;padding-top:15px;border-top:1px solid var(--border)}
.login{width:min(394px,95vw)}
.login label{gap:7px}
.portal{align-self:flex-start;color:var(--muted)}
[role=alert]{color:var(--danger);margin:0;overflow-wrap:anywhere}
@container (max-width:780px){.market-columns{grid-template-columns:minmax(0,1fr)}.catalog{max-height:180px}}
</style>
