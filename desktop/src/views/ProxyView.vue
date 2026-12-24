<template>
  <div class="page">
    <div class="page-head">
      <label class="resource-search"><Search :size="15"/><input v-model.trim="query" type="search" :aria-label="$t('搜索代理节点')" :placeholder="$t('搜索名称、协议、分组或地址')" /></label>
      <div class="resource-tools">
        <select v-model="groupFilter" :aria-label="$t('按分组筛选')">
          <option value="">{{ $t('全部分组') }}</option>
          <option value="__UNGROUPED__">{{ $t('未分组') }}</option>
          <option v-for="g in proxyGroups" :key="g" :value="g">{{ g }}</option>
        </select>
        <button @click="probeAll" :disabled="probing || !store.proxies.length"><Activity :size="14" />{{ probing ? $t('测速中…') : $t('本机 TCP 测速') }}</button>
        <button @click="batchOpen = true"><Upload :size="14" />{{ $t('导入') }}</button>
        <button class="primary" @click="adding = true"><Plus :size="14" />{{ $t('添加') }}</button>
      </div>
    </div>

    <GuestNetworkPanel :devices="runningDevices" :binding="binding" />

    <div v-if="nodes.length" class="panel-card resource-list">
      <table class="table">
        <thead>
          <tr><th>{{ $t('名称') }}</th><th>{{ $t('分组') }}</th><th>{{ $t('协议') }}</th><th>{{ $t('地址') }}</th><th>{{ $t('认证 / 加密') }}</th><th>{{ $t('本机 TCP') }}</th><th><span class="sr-only">{{ $t('操作') }}</span></th></tr>
        </thead>
        <tbody>
          <tr v-for="p in nodes" :key="p.id">
            <td><div class="resource-title"><span class="metal-icon"><Globe :size="18" /></span><strong>{{ p.name }}</strong></div></td>
            <td><span class="badge">{{ p.group || $t('未分组') }}</span></td>
            <td><span class="badge blue">{{ p.protocol.toUpperCase() }}</span></td>
            <td class="mono">{{ p.host }}:{{ p.port }}</td>
            <td class="mono" style="font-size:11px;color:var(--muted)">
              {{ p.extra?.cipher ? p.extra.cipher : (p.username ? p.username + ':***' : (p.password ? '***' : $t('无'))) }}
            </td>
            <td>
              <span v-if="p.latencyMs != null" class="badge ok">{{ p.latencyMs }} ms</span>
              <span v-else-if="probeErrs[p.id]" class="badge err" :title="$t(probeErrs[p.id])">{{ $t(probeErrs[p.id]) }}</span>
              <span v-else class="badge">{{ $t('未测速') }}</span>
            </td>
            <td><div class="row-tools">
              <button class="sm" :aria-label="$t('本机 TCP 测速')" @click="probeOne(p)"><Activity :size="16" /></button>
              <button class="sm" :aria-label="$t('绑定云机')" @click="openBind(p)"><Link2 :size="16" /></button>
              <button class="sm danger" :aria-label="$t('删除')" @click="removeNode(p.id)"><Trash2 :size="16" /></button>
            </div></td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-else class="resource-empty" role="status"><span class="metal-icon"><Globe :size="29" /></span><strong>{{ query ? $t('没有匹配的节点') : $t('暂无代理节点') }}</strong></div>

    <!-- Single Add Modal -->
    <div v-if="adding" class="modal-backdrop" v-dialog="() => adding = false" @click.self="adding = false">
      <div class="modal">
        <div class="modal-head"><span>{{ $t('添加代理节点') }}</span></div>
        <div class="modal-body">
          <div class="row">
            <div class="field"><label>{{ $t('节点名称') }}</label><input v-model="f.name" placeholder="US-Residential-01" /></div>
            <div class="field"><label>{{ $t('自定义分组（可选）') }}</label><input v-model.trim="f.group" placeholder="US-住宅" /></div>
            <div class="field">
              <label>{{ $t('协议') }}</label>
              <select v-model="f.protocol">
                <option value="socks5">SOCKS5</option>
                <option value="http">HTTP</option>
                <option value="trojan">Trojan</option>
                <option value="ss">Shadowsocks (SS)</option>
                <option value="ssr">ShadowsocksR (SSR)</option>
                <option value="vmess">VMess</option>
                <option value="vless">VLESS</option>
              </select>
            </div>
          </div>
          <div class="row">
            <div class="field"><label>{{ $t('主机地址') }}</label><input v-model="f.host" class="mono" placeholder="192.0.2.10" /></div>
            <div class="field" style="flex:0 0 110px"><label>{{ $t('端口') }}</label><input v-model.number="f.port" type="number" /></div>
          </div>
          <div class="row" v-if="['socks5','http'].includes(f.protocol)">
            <div class="field"><label>{{ $t('用户名 (可选)') }}</label><input v-model="f.username" /></div>
            <div class="field"><label>{{ $t('密码 (可选)') }}</label><input v-model="f.password" type="password" /></div>
          </div>
          <div class="row" v-else-if="['ss','ssr'].includes(f.protocol)">
            <div class="field"><label>{{ $t('加密方式 (cipher)') }}</label><input v-model="f.cipher" class="mono" placeholder="aes-256-gcm" /></div>
            <div class="field"><label>{{ $t('密码') }}</label><input v-model="f.password" type="password" /></div>
          </div>
          <div class="row" v-else-if="f.protocol === 'trojan'">
            <div class="field"><label>{{ $t('密码') }}</label><input v-model="f.password" type="password" /></div>
            <div class="field"><label>{{ $t('SNI (可选)') }}</label><input v-model="f.sni" class="mono" /></div>
          </div>
          <div class="row" v-else>
            <div class="field"><label>UUID</label><input v-model="f.password" class="mono" placeholder="00000000-0000-0000-0000-000000000000" /></div>
            <div class="field"><label>{{ $t('SNI / ServerName (可选)') }}</label><input v-model="f.sni" class="mono" /></div>
          </div>
        </div>
        <div class="modal-foot">
          <button @click="adding = false">{{ $t('取消') }}</button>
          <button class="primary" @click="saveNode">{{ $t('保存') }}</button>
        </div>
      </div>
    </div>

    <!-- Batch URI / Text / File Import Modal -->
    <div v-if="batchOpen" class="modal-backdrop" v-dialog="() => batchOpen = false" @click.self="batchOpen = false">
      <div class="modal">
        <div class="modal-head">
          <span>{{ $t('批量导入代理节点') }}</span>
          <input hidden ref="proxyFilePicker" type="file" accept=".txt,.csv,.json" @change="onPickProxyFile" />
          <button class="sm" @click="proxyFilePicker?.click()"><Upload :size="13" />{{ $t('从文件解析 (.txt/.csv/.json)') }}</button>
        </div>
        <div class="modal-body">
          <div class="field">
            <label>{{ $t('导入到分组（可自定义，留空为未分组）') }}</label>
            <input v-model.trim="batchGroup" placeholder="例如：洛杉矶住宅 / 动态池" />
          </div>
          <div class="field">
            <label>{{ $t('代理地址（支持直接粘贴或选择文件自动解析）') }}</label>
            <textarea v-model="batchText" rows="7" class="mono" placeholder="trojan://pass@192.0.2.10:443?sni=example.com#LA-01&#10;socks5://user:pass@192.0.2.10:1080#US-01&#10;192.0.2.11:8080:user:pass"></textarea>
          </div>
        </div>
        <div class="modal-foot">
          <button @click="batchOpen = false">{{ $t('取消') }}</button>
          <button class="primary" @click="importBatch">{{ $t('解析并导入') }}</button>
        </div>
      </div>
    </div>

    <!-- Batch Bind to Devices Modal -->
    <div v-if="bindNode" class="modal-backdrop" v-dialog="() => bindNode = null" @click.self="bindNode = null">
      <div class="modal">
        <div class="modal-head"><span>{{ $t('绑定代理 ·') }} {{ bindNode.name }} ({{ bindNode.host }}:{{ bindNode.port }})</span></div>
        <div class="modal-body">
          <div v-if="!runningDevices.length" style="color:var(--muted)">{{ $t('当前没有运行中的云机。') }}</div>
          <label v-for="d in runningDevices" :key="devKey(d)" style="display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:6px;background:var(--bg);cursor:pointer">
            <input type="checkbox" :value="devKey(d)" v-model="bindSelected" style="width:auto" />
            <span style="font-weight:600">{{ d.name || d.db_id }}</span>
            <span class="mono" style="font-size:11px;color:var(--muted);margin-left:auto">{{ d.db_id }}</span>
          </label>
        </div>
        <div class="modal-foot">
          <button @click="bindNode = null">{{ $t('取消') }}</button>
          <button class="primary" :disabled="!bindSelected.length || binding" @click="confirmBind">
            {{ binding ? $t('绑定中…') : $t('绑定到 {n} 台云机',{n:bindSelected.length}) }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { devKey } from '@/deviceKey'
import { Link2, Trash2 } from 'lucide-vue-next'
import { computed, reactive, ref } from 'vue'
import { Plus, Upload, Activity, Search, Globe } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { apiRequest } from '@/api/client'
import { parseResourceFileToLines } from '@/utils/resourceImport'
import GuestNetworkPanel from '@/components/GuestNetworkPanel.vue'
import type { ProxyNode } from '@/types'

const store = useAppStore()
const query = ref('')
const groupFilter = ref('')
const proxyGroups = computed(() => [...new Set(store.proxies.map(p => (p.group || '').trim()).filter(Boolean))].sort())
const nodes = computed(() => store.proxies.filter(p => {
  const g = (p.group || '').trim()
  if (groupFilter.value === '__UNGROUPED__' && g) return false
  if (groupFilter.value && groupFilter.value !== '__UNGROUPED__' && g !== groupFilter.value) return false
  return [p.name, p.group || '', p.protocol, p.host, p.port].join(' ').toLowerCase().includes(query.value.toLowerCase())
}))
const adding = ref(false)
const batchOpen = ref(false)
const batchText = ref('')
const batchGroup = ref('')
const proxyFilePicker = ref<HTMLInputElement>()

async function onPickProxyFile(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  ;(event.target as HTMLInputElement).value = ''
  if (!file) return
  try {
    const lines = await parseResourceFileToLines(file, 'proxy')
    if (!lines.length) { store.notify('文件中未解析到有效代理', 'err'); return }
    batchText.value = [batchText.value.trim(), ...lines].filter(Boolean).join('\n')
    store.notify(t('已从文件解析 {n} 条代理，点击「解析并导入」保存', { n: lines.length }), 'ok')
  } catch (e: any) {
    store.notify(e?.message || '文件解析失败', 'err')
  }
}
const probing = ref(false)
const probeErrs = reactive<Record<string, string>>({})
const bindNode = ref<ProxyNode | null>(null)
const bindSelected = ref<string[]>([])
const binding = ref(false)

const f = reactive({
  name: '',
  group: '',
  protocol: 'socks5' as ProxyNode['protocol'],
  host: '',
  port: 1080,
  username: '',
  password: '',
  cipher: 'aes-256-gcm',
  sni: ''
})

const runningDevices = computed(() => store.devices.filter((d) => d.state === 'running'))

async function saveNode() {
  if (!f.host.trim()) { store.notify('请输入主机地址', 'err'); return }
  const extra: Record<string, any> = {}
  if (['ss', 'ssr'].includes(f.protocol)) extra.cipher = f.cipher.trim() || 'aes-256-gcm'
  if (['trojan', 'vmess', 'vless'].includes(f.protocol) && f.sni.trim()) extra.servername = f.sni.trim()
  store.proxies.push({
    id: 'px-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5),
    name: f.name.trim() || `${f.protocol}-${f.host}`,
    group: f.group.trim() || undefined,
    protocol: f.protocol,
    host: f.host.trim(),
    port: Number(f.port),
    username: f.username || undefined,
    password: f.password || undefined,
    extra: Object.keys(extra).length ? extra : undefined
  })
  await store.persist()
  adding.value = false
  store.notify('代理节点已保存', 'ok')
}

async function importBatch() {
  const lines = batchText.value.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
  let added = 0
  for (const line of lines) {
    try {
      if (/^(trojan|socks5|http|https):\/\//i.test(line)) {
        const u = new URL(line)
        const scheme = u.protocol.replace(':', '').toLowerCase()
        const proto = scheme === 'trojan' ? 'trojan' : scheme === 'socks5' ? 'socks5' : 'http'
        const sni = u.searchParams.get('sni') || u.searchParams.get('peer') || ''
        store.proxies.push({
          id: 'px-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
          name: (u.hash ? decodeURIComponent(u.hash.slice(1)) : '') || `${proto}-${u.hostname}`,
          group: batchGroup.value.trim() || undefined,
          protocol: proto,
          host: u.hostname,
          port: Number(u.port) || (proto === 'trojan' ? 443 : proto === 'socks5' ? 1080 : 8080),
          username: proto === 'trojan' ? undefined : (u.username ? decodeURIComponent(u.username) : undefined),
          password: proto === 'trojan' ? decodeURIComponent(u.username || '') : (u.password ? decodeURIComponent(u.password) : undefined),
          extra: sni ? { servername: sni } : undefined
        })
        added++
      } else {
        const parts = line.split(':')
        if (parts.length >= 2 && /^\d+$/.test(parts[1])) {
          store.proxies.push({
            id: 'px-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
            name: `socks5-${parts[0]}`,
            group: batchGroup.value.trim() || undefined,
            protocol: 'socks5',
            host: parts[0],
            port: Number(parts[1]),
            username: parts[2] || undefined,
            password: parts[3] || undefined
          })
          added++
        }
      }
    } catch { /* skip malformed line */ }
  }
  if (!added) { store.notify('未解析到有效代理条目', 'err'); return }
  await store.persist()
  batchText.value = ''
  batchOpen.value = false
  store.notify(t('已导入 {n} 个代理节点',{n:added}), 'ok')
}

async function probeOne(p: ProxyNode) {
  if (!window.kilorayDesktop) return
  delete probeErrs[p.id]
  const res = await window.kilorayDesktop.probeTcp(p.host, p.port, 4000)
  if (res.ok) {
    p.latencyMs = res.latencyMs
  } else {
    p.latencyMs = null
    probeErrs[p.id] = res.error || '不可达'
  }
  await store.persist()
}

async function probeAll() {
  probing.value = true
  try {
    await Promise.all(store.proxies.map((p) => probeOne(p)))
    store.notify('本机 TCP 测速完成', 'ok')
  } finally {
    probing.value = false
  }
}

function openBind(p: ProxyNode) {
  bindNode.value = p
  bindSelected.value = []
}

async function confirmBind() {
  if (!bindNode.value || !bindSelected.value.length) return
  binding.value = true
  const node = bindNode.value
  const protoMap: Record<string, string> = { ss: 'shadowsocks', ssr: 'shadowsocksr' }
  const payload: Record<string, any> = {
    engineType: 0,
    proxyType: 'proxy',
    proxyName: protoMap[node.protocol] || node.protocol,
    ip: node.host,
    port: node.port
  }
  if (['socks5', 'http'].includes(node.protocol)) {
    if (node.username) payload.account = node.username
    if (node.password) payload.password = node.password
  } else if (['ss', 'ssr'].includes(node.protocol)) {
    payload.cipher = node.extra?.cipher || 'aes-256-gcm'
    payload.password = node.password || ''
  } else {
    payload.uuid = node.password || ''
    if (node.extra?.servername) payload.servername = node.extra.servername
  }
  const errors: string[] = []
  let okCount = 0
  try {
    for (const id of bindSelected.value) {
      const dev = store.devices.find((d) => devKey(d) === id)
      if (!dev) { errors.push('设备已离线'); continue }
      const isIos = dev.os_type === 'ios' || /^IOS[A-F0-9]{20}$/.test(dev.db_id)
      if (isIos) {
        let proxyUrl = ''
        if (node.protocol === 'trojan') {
          const sni = node.extra?.servername || node.host
          proxyUrl = `trojan://${encodeURIComponent(node.password || '')}@${node.host}:${node.port}?security=tls&sni=${encodeURIComponent(sni)}`
        } else {
          const auth = node.username ? `${encodeURIComponent(node.username)}:${encodeURIComponent(node.password || '')}@` : ''
          proxyUrl = `${node.protocol}://${auth}${node.host}:${node.port}`
        }
        const res = await apiRequest(dev.host_ip, '/ios_api/v1/proxy/apply', { id: dev.db_id, proxyUrl, verify: true }, { port: dev.host_port || 18182, timeoutMs: 60000 })
        if (res.code === 200) okCount++
        else errors.push(`${dev.name || id}: ${res.msg}`)
      } else {
        const res = await apiRequest(dev.host_ip, `/android_api/v1/proxy_set/${dev.db_id}`, payload, { port: dev.host_port || 18182, timeoutMs: 60000 })
        if (res.code === 200) okCount++
        else errors.push(`${dev.name || id}: ${res.msg}`)
      }
    }
    if (errors.length) store.notify(t('已绑定 {n} 台',{n:okCount}) + ' · ' + errors[0], 'err')
    else store.notify(t('已绑定 {n} 台',{n:okCount}), 'ok')
    bindNode.value = null
  } finally {
    binding.value = false
  }
}

async function removeNode(id: string) {
  if (!confirm(t('删除「{name}」？', {name:store.proxies.find(p => p.id === id)?.name}))) return
  store.proxies = store.proxies.filter((p) => p.id !== id)
  await store.persist()
}
</script>

<style scoped>
.table td { overflow-wrap:anywhere; }
.table th:last-child { width:146px; }
</style>
