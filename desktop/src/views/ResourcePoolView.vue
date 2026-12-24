<template>
  <div class="page collection pool-page">
    <div class="collection-head">
      <WorkspaceTabs v-model="tab" :items="tabs" :label="$t('资源池分类')" :disabled="saving" />
    </div>
    <div v-if="tab === 'avatars' && avatarLoadError" class="resource-empty" role="alert">
      <span class="metal-icon"><Image :size="25" /></span><strong>{{ $t('本机资源池读写失败，已保留原文件') }}</strong>
      <button @click="loadAvatars"><RefreshCw :size="14" />{{ $t('重试') }}</button>
    </div>
    <div v-else-if="tab !== 'avatars' && (loading || loadError)" class="resource-empty" role="status">
      <span class="metal-icon"><LoaderCircle v-if="loading" class="spinner" :size="24" /><Database :size="25" v-else /></span>
      <strong>{{ $t(loading ? '加载中…' : loadError) }}</strong>
      <button v-if="loadError" @click="loadPools"><RefreshCw :size="14" />{{ $t('重试') }}</button>
    </div>
    <template v-else>
      <div class="collection-tools">
        <div class="collection-filters">
          <label class="resource-search">
            <Search :size="15" />
            <input type="search" v-model.trim="query" :placeholder="searchPlaceholder" :aria-label="searchPlaceholder" />
          </label>
          <select v-model="groupFilter" :aria-label="$t('按分组筛选')">
            <option value="">{{ $t('全部分组') }}</option>
            <option value="__UNGROUPED__">{{ $t('未分组') }}</option>
            <option v-for="g in activeGroups" :key="g" :value="g">{{ g }}</option>
          </select>
        </div>
        <div class="collection-actions">
          <template v-if="tab === 'avatars'">
            <input hidden ref="avatarPicker" type="file" accept="image/*" multiple @change="onPickAvatars" />
            <input hidden ref="avatarDirPicker" type="file" accept="image/*" webkitdirectory multiple @change="onPickAvatars" />
            <button :disabled="saving" @click="avatarDirPicker?.click()"><FolderUp :size="15" />{{ $t('导入文件夹') }}</button>
            <button class="primary" :disabled="saving" @click="avatarPicker?.click()"><LoaderCircle v-if="saving" class="spinner" :size="16" /><Plus v-else :size="16" />{{ $t('添加图片') }}</button>
          </template>
          <button v-else class="primary" :disabled="saving" @click="importModal = true"><Plus :size="16" />{{ $t('批量导入') }}</button>
        </div>
      </div>

      <div v-if="(query || groupFilter) && !resultCount" class="resource-empty" role="status">
        <span class="metal-icon"><SearchX :size="27" /></span>
        <strong>{{ $t('无匹配项') }}</strong>
        <button @click="clearFilters">{{ $t('清除筛选') }}</button>
      </div>
      <template v-else-if="tab === 'numbers'">
        <div v-if="filteredNumbers.length" class="panel-card resource-list">
          <table class="table numbers">
            <thead><tr>
              <th>{{ $t('手机号') }}</th><th>{{ $t('API 地址') }}</th><th>{{ $t('分组') }}</th>
              <th>{{ $t('状态') }}</th><th class="action"><span class="sr-only">{{ $t('操作') }}</span></th>
            </tr></thead>
            <tbody>
              <tr v-for="n in filteredNumbers" :key="n.id">
                <td>
                  <div class="resource-title">
                    <span class="metal-icon"><Phone :size="15" /></span>
                    <div class="identity"><strong>{{ n.phone }}</strong><small v-if="n.country">{{ n.country }}</small></div>
                  </div>
                </td>
                <td>
                  <div v-if="n.apiHost" class="api-cell">
                    <span class="api-host">{{ n.apiHost }}</span><span class="mono hint" :title="$t('地址标识')">{{ n.apiHint }}</span>
                  </div>
                  <span v-else class="unlinked"><Unlink :size="13" />{{ $t('未关联') }}</span>
                </td>
                <td class="group-col">{{ n.group || $t('未分组') }}</td>
                <td><span class="status"><CircleCheck v-if="n.status === 'idle'" :size="14" />{{ n.status === 'idle' ? $t('已关联') : n.status }}</span></td>
                <td class="action">
                  <button class="ghost sm trash" :disabled="saving" :title="$t('删除')" :aria-label="$t('删除') + ' ' + n.phone" @click="removing = n"><Trash2 :size="15" /></button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="resource-empty" role="status">
          <span class="metal-icon"><Phone :size="26" /></span>
          <strong>{{ $t('暂无号码') }}</strong>
        </div>
      </template>
    <!-- Cloudflare Worker 邮箱节点池 -->
    <template v-else-if="tab === 'emails'">
      <div v-if="filteredEmails.length" class="panel-card resource-list emails">
        <table class="table">
          <thead>
            <tr>
              <th>{{ $t('CF 邮箱节点') }}</th>
              <th>{{ $t('接码域名') }}</th>
              <th>{{ $t('Worker 地址') }}</th>
              <th>{{ $t('状态') }}</th>
              <th>{{ $t('分组') }}</th>
              <th class="action"><span class="sr-only">{{ $t('操作') }}</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(e, idx) in filteredEmails" :key="emailKey(e, idx)">
              <td>
                <div class="resource-title">
                  <span class="metal-icon"><Mail :size="16" /></span>
                  <strong>{{ e.name || e.email || ('CF节点 ' + (idx + 1)) }}</strong>
                </div>
              </td>
              <td>
                <div class="tags" v-if="e.domains?.length">
                  <span v-for="d in e.domains" :key="d" class="badge mono">{{ d }}</span>
                </div>
                <span v-else class="mono">{{ e.email || '-' }}</span>
              </td>
              <td class="mono" style="font-size:12px">{{ e.endpoint || '-' }}</td>
              <td>
                <button class="sm" :class="e.enabled !== false ? 'ok' : ''" :disabled="saving" @click="toggleEmailNode(e)">
                  {{ e.enabled !== false ? $t('已启用') : $t('已停用') }}
                </button>
              </td>
              <td><span class="badge">{{ e.group || $t('未分组') }}</span></td>
              <td class="action">
                <button class="ghost sm trash" :disabled="saving" :aria-label="$t('删除') + ' ' + (e.name || e.email || '')" @click="removeEmail(e)"><Trash2 :size="15" /></button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else class="resource-empty" role="status">
        <span class="metal-icon"><Mail :size="28" /></span>
        <strong>{{ query ? $t('没有匹配的邮箱节点') : $t('暂无 CF Worker 邮箱节点') }}</strong>
      </div>
    </template>

    <!-- 头像素材库 -->
    <template v-else>
      <div v-if="filteredAvatars.length" class="avatar-grid">
        <div v-for="a in filteredAvatars" :key="a.id" class="panel-card avatar-card">
          <img :src="a.dataUrl" :alt="a.name" />
          <div class="avatar-foot">
            <span class="ellipsis">{{ a.name }}</span>
            <span v-if="a.group" class="badge">{{ a.group }}</span>
            <button class="ghost sm trash" :disabled="saving" :aria-label="$t('删除') + ' ' + a.name" @click="removeAvatar(a.id)"><Trash2 :size="14" /></button>
          </div>
        </div>
      </div>
      <div v-else class="resource-empty" role="status">
        <span class="metal-icon"><Image :size="28" /></span>
        <strong>{{ $t('暂无头像素材') }}</strong>
      </div>
    </template>

    </template>
    <div v-if="pendingAvatars.length" class="modal-backdrop" v-dialog="cancelAvatars" @click.self="cancelAvatars">
      <form class="modal avatar-import" :aria-label="$t('添加图片')" @submit.prevent="saveAvatars">
        <div class="modal-head"><div class="resource-title"><span class="metal-icon"><Image :size="17" /></span>{{ $t('添加图片') }} · {{ pendingAvatars.length }}</div></div>
        <div class="modal-body">
          <div class="thumbnails">
            <img v-for="a in pendingAvatars" :key="a.id" :src="a.dataUrl" :alt="a.name" :title="a.name" />
          </div>
          <label class="field">{{ $t('分组') }}<input v-model.trim="importGroup" list="avatar-groups" :placeholder="$t('未分组')" /></label>
          <datalist id="avatar-groups"><option v-for="g in activeGroups" :key="g" :value="g" /></datalist>
          <span v-if="avatarError" class="import-error" role="alert">{{ $t(avatarError) }}</span>
        </div>
        <div class="modal-foot"><button type="button" @click="cancelAvatars">{{ $t('取消') }}</button>
          <button class="primary">{{ $t('导入') }}</button></div>
      </form>
    </div>
    <NumberImportDialog v-if="importModal && tab === 'numbers'" :groups="activeGroups"
      :initial-group="groupFilter === '__UNGROUPED__' ? '' : groupFilter" @close="importModal = false" @saved="acceptImport" />
    <div v-if="removing" class="modal-backdrop" v-dialog="cancelRemoval" @click.self="cancelRemoval">
      <form class="modal removal" :aria-label="$t('删除号码')" @submit.prevent="removeNumber">
        <div class="modal-head">{{ $t('删除号码和关联的 API？') }}</div>
        <div class="modal-body">
          <div class="resource-title"><span class="metal-icon"><Phone :size="16" /></span>
            <div class="identity"><strong>{{ removing.phone }}</strong><small>{{ removing.apiHost }} {{ removing.apiHint }}</small></div>
          </div>
        </div>
        <div class="modal-foot"><button type="button" @click="cancelRemoval" :disabled="saving">{{ $t('取消') }}</button>
          <button class="danger" :disabled="saving">{{ $t('删除') }}</button>
        </div>
      </form>
    </div>

    <div v-if="importModal && tab === 'emails'" class="modal-backdrop" v-dialog="cancelEmail" @click.self="cancelEmail">
      <div class="modal" style="width:min(540px,94vw)">
        <div class="modal-head">
          <span>{{ $t('添加 Cloudflare Worker 邮箱节点') }}</span>
          <div style="display:flex;gap:6px">
            <button class="sm" :class="cfImportMode === 'single' ? 'primary' : ''" @click="cfImportMode = 'single'">{{ $t('单节点配置') }}</button>
            <button class="sm" :class="cfImportMode === 'batch' ? 'primary' : ''" @click="cfImportMode = 'batch'">{{ $t('批量导入') }}</button>
          </div>
        </div>
        <div class="modal-body">
          <div class="field">
            <label>{{ $t('分组') }}</label>
            <input v-model.trim="importGroup" :placeholder="$t('未分组')" />
          </div>
          <template v-if="cfImportMode === 'single'">
            <div class="field">
              <label>{{ $t('节点名称') }}</label>
              <input v-model.trim="cfNode.name" placeholder="CF节点 1" @input="emailError = ''" />
            </div>
            <div class="field">
              <label>{{ $t('接码域名（多个用逗号或换行分隔）') }}</label>
              <textarea v-model="cfNode.domains" rows="2" class="mono" spellcheck="false" placeholder="mail1.example.com, mail2.example.com" @input="emailError = ''" />
            </div>
            <div class="field">
              <label>{{ $t('Worker 地址 (Endpoint)') }}</label>
              <input v-model.trim="cfNode.endpoint" class="mono" spellcheck="false" placeholder="https://your-email-otp.workers.dev" @input="emailError = ''" />
            </div>
            <div class="field">
              <label>API Token</label>
              <input v-model.trim="cfNode.apiToken" class="mono" spellcheck="false" placeholder="Bearer Token" @input="emailError = ''" />
            </div>
          </template>
          <template v-else>
            <div class="field">
              <label>{{ $t('每行一个节点：名称|域名1,域名2|Worker地址|API Token') }}</label>
              <textarea v-model="batchText" rows="6" class="mono" spellcheck="false" placeholder="CF-US-1|a.example.com,b.example.com|https://otp.workers.dev|secret-token" @input="emailError = ''" />
            </div>
          </template>
          <span v-if="emailError" class="import-error" role="alert">{{ emailError }}</span>
        </div>
        <div class="modal-foot">
          <button :disabled="saving" @click="cancelEmail">{{ $t('取消') }}</button>
          <button class="primary" :disabled="saving" @click="confirmBatchImport">{{ saving ? $t('保存中…') : $t('保存节点') }}</button>
        </div>
      </div>
    </div>

  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import NumberImportDialog from '@/components/NumberImportDialog.vue'
import WorkspaceTabs from '@/components/WorkspaceTabs.vue'
import { Database, RefreshCw, LoaderCircle, CircleCheck, Unlink, SearchX, Search, Plus, Upload, FolderUp, Phone, Mail, Image, Trash2 } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { workspaceInventory, type Inventory, type NumberRecord, type EmailRecord } from '@/api/workspaceInventory'
import { compressAvatarImage, parseResourceFileToLines } from '@/utils/resourceImport'

const store = useAppStore()
const tab = ref<'numbers' | 'emails' | 'avatars'>('numbers')
const query = ref('')
const groupFilter = ref('')
const importGroup = ref('')
const saving = ref(false)
const importModal = ref(false)
const loading = ref(false)
const loadError = ref('')
const emailError = ref('')
const removing = ref<NumberRecord>()
const batchText = ref('')
const avatarPicker = ref<HTMLInputElement>()
const avatarDirPicker = ref<HTMLInputElement>()
const resFilePicker = ref<HTMLInputElement>()

async function onPickResourceFile(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  ;(event.target as HTMLInputElement).value = ''
  if (!file) return
  try {
    const lines = await parseResourceFileToLines(file, 'email')
    if (!lines.length) { store.notify('文件中未解析到有效数据', 'err'); return }
    emailError.value = ''
    batchText.value = [batchText.value.trim(), ...lines].filter(Boolean).join('\n')
    store.notify(t('已从文件解析 {n} 条记录', { n: lines.length }), 'ok')
  } catch (e: any) {
    store.notify(e?.message || '文件解析失败', 'err')
  }
}

const pools = reactive<Inventory>({ numbers: [], emails: [] })

const AVATAR_KEY = 'kiloray.avatar.pool.v1'
interface Avatar { id: string; name: string; group?: string; dataUrl: string }
const avatars = ref<Avatar[]>([])
const pendingAvatars = ref<Avatar[]>([])
const avatarError = ref('')
const avatarLoadError = ref(false)
function loadAvatars() {
  try {
    const items = JSON.parse(localStorage.getItem(AVATAR_KEY) ?? '[]')
    if (!Array.isArray(items) || !items.every(a => a && typeof a.id === 'string' && typeof a.name === 'string' &&
      (a.group == null || typeof a.group === 'string') && typeof a.dataUrl === 'string' && a.dataUrl.startsWith('data:image/'))) throw Error()
    avatars.value = items
    avatarLoadError.value = false
  } catch { avatarLoadError.value = true }
}

function matchGroup(g?: string) {
  const val = (g || '').trim()
  if (groupFilter.value === '__UNGROUPED__') return !val
  if (groupFilter.value) return val === groupFilter.value
  return true
}

const activeGroups = computed<string[]>(() => {
  const src: Array<string | undefined> = tab.value === 'numbers'
    ? pools.numbers.map(n => n.group)
    : tab.value === 'emails'
      ? pools.emails.map(e => e.group)
      : avatars.value.map((a) => a.group)
  return [...new Set(src.map((g) => String(g || '').trim()).filter(Boolean))].sort()
})
const searchPlaceholder = computed(() =>
  tab.value === 'numbers' ? t('搜索号码、API 或分组') : tab.value === 'emails' ? t('搜索邮箱或分组') : t('搜索头像文件名或分组')
)
const filteredNumbers = computed(() => {
  const q = query.value.toLowerCase()
  return pools.numbers.filter(n => matchGroup(n.group) && (!q || [n.phone, n.apiHost, n.apiHint, n.country, n.group, n.status].join(' ').toLowerCase().includes(q)))
})
const cfImportMode = ref<'single' | 'batch'>('single')
const cfNode = reactive({ name: '', domains: '', endpoint: '', apiToken: '' })

function emailKey(e: EmailRecord, idx: number) {
  return e.id || e.endpoint || e.email || String(idx)
}

const filteredEmails = computed(() => {
  const q = query.value.toLowerCase()
  return pools.emails.filter(e => matchGroup(e.group) && (!q || [e.name, (e.domains || []).join(' '), e.endpoint, e.email, e.group].join(' ').toLowerCase().includes(q)))
})
const filteredAvatars = computed(() => {
  const q = query.value.toLowerCase()
  return avatars.value.filter((a) => matchGroup(a.group) && (!q || [a.name, a.group].join(' ').toLowerCase().includes(q)))
})

const tabs = computed(() => [
  { value:'numbers', label:'号码池', count:!loading.value && !loadError.value ? pools.numbers.length : undefined },
  { value:'emails', label:'邮箱池', count:!loading.value && !loadError.value ? pools.emails.length : undefined },
  { value:'avatars', label:'头像素材库', count:avatarLoadError.value ? undefined : avatars.value.length }
] as const)
const resultCount = computed(() => tab.value === 'numbers' ? filteredNumbers.value.length : tab.value === 'emails' ? filteredEmails.value.length : filteredAvatars.value.length)
function clearFilters() { query.value = ''; groupFilter.value = '' }
function acceptImport(rows: NumberRecord[]) {
  pools.numbers = rows
  clearFilters()
  importModal.value = false
}
async function loadPools() {
  if (loading.value || saving.value) return
  loading.value = true
  loadError.value = ''
  const result = await workspaceInventory()
  if (result.code === 200 && result.data) {
    pools.numbers = result.data.numbers
    pools.emails = result.data.emails
  } else loadError.value = result.msg || '资源池加载失败'
  loading.value = false
}

function cancelEmail() {
  if (saving.value) return
  batchText.value = emailError.value = ''
  cfNode.name = cfNode.domains = cfNode.endpoint = cfNode.apiToken = ''
  importModal.value = false
}

async function saveEmails(emails: EmailRecord[]) {
  if (saving.value) return
  saving.value = true
  const plain = emails.map(e => JSON.parse(JSON.stringify(e)))
  const result = await workspaceInventory({ emails: plain })
  saving.value = false
  if (result.code === 200 && result.data) {
    pools.emails = result.data.emails
    if (importModal.value) {
      cancelEmail()
      clearFilters()
    }
  } else {
    const message = t(result.msg || '保存失败')
    if (importModal.value) emailError.value = message
    else store.notify(message, 'err')
  }
}

async function confirmBatchImport() {
  const nextList = [...pools.emails]
  const group = importGroup.value.trim()
  if (cfImportMode.value === 'single') {
    const domains = cfNode.domains.split(/[\s,;，；]+/).map(s => s.trim().toLowerCase().replace(/^@+/, '')).filter(Boolean)
    if (!domains.length || !cfNode.endpoint.trim() || !cfNode.apiToken.trim()) {
      emailError.value = t('请填完整接码域名、Worker 地址和 API Token')
      return
    }
    nextList.push({
      id: 'CFM' + crypto.randomUUID(),
      name: cfNode.name.trim() || `CF节点 ${nextList.length + 1}`,
      domains,
      endpoint: cfNode.endpoint.trim().replace(/\/+$/, ''),
      apiToken: cfNode.apiToken.trim(),
      enabled: true,
      group,
    })
  } else {
    for (const [i, raw] of batchText.value.split(/\r?\n/).entries()) {
      const line = raw.trim()
      if (!line) continue
      const parts = line.split('|').map(s => s.trim())
      if (parts.length < 4) {
        emailError.value = t('第 {n} 行格式需为：名称|域名|Worker地址|Token', { n: i + 1 })
        return
      }
      const domains = parts[1].split(/[\s,;，；]+/).map(s => s.trim().toLowerCase().replace(/^@+/, '')).filter(Boolean)
      nextList.push({
        id: 'CFM' + crypto.randomUUID(),
        name: parts[0] || `CF节点 ${nextList.length + 1}`,
        domains,
        endpoint: parts[2].replace(/\/+$/, ''),
        apiToken: parts[3],
        enabled: true,
        group,
      })
    }
  }
  await saveEmails(nextList)
}

function cancelRemoval() { if (!saving.value) removing.value = undefined }
async function removeNumber() {
  if (saving.value || !removing.value) return
  saving.value = true
  const result = await workspaceInventory({ numberRemoveId: removing.value.id })
  saving.value = false
  if (result.code === 200 && result.data) {
    pools.numbers = result.data.numbers
    removing.value = undefined
  } else store.notify(t('操作失败'), 'err')
}

function toggleEmailNode(target: EmailRecord) {
  const next = pools.emails.map(e => (e === target ? { ...e, enabled: e.enabled === false } : e))
  return saveEmails(next)
}

function removeEmail(target: EmailRecord) {
  return saveEmails(pools.emails.filter(e => e !== target))
}

async function onPickAvatars(event: Event) {
  const picker = event.target as HTMLInputElement
  const files = Array.from(picker.files || []).filter(file => file.type.startsWith('image/'))
  picker.value = ''
  if (!files.length || saving.value) return
  if (files.length > 120) { store.notify(t('每次最多导入 120 张图片'), 'err'); return }
  saving.value = true
  importGroup.value = groupFilter.value === '__UNGROUPED__' ? '' : groupFilter.value
  avatarError.value = ''
  try {
    const additions: Avatar[] = []
    for (const file of files) {
      const dataUrl = await compressAvatarImage(file, 256)
      if (!dataUrl) throw Error()
      additions.push({ id: 'av-' + crypto.randomUUID(), name: file.name, dataUrl })
    }
    pendingAvatars.value = additions
  } catch { store.notify(t('文件解析失败'), 'err') }
  finally { saving.value = false }
}

function writeAvatars(next: Avatar[]) {
  try {
    localStorage.setItem(AVATAR_KEY, JSON.stringify(next))
    avatars.value = next
    return true
  } catch (err) {
    const message = err instanceof DOMException && err.name === 'QuotaExceededError'
      ? '头像库本地存储已满，请先清理旧头像' : '保存失败'
    if (pendingAvatars.value.length) avatarError.value = message
    else store.notify(t(message), 'err')
    return false
  }
}
function cancelAvatars() {
  pendingAvatars.value = []
  avatarError.value = importGroup.value = ''
}
function saveAvatars() {
  const additions = pendingAvatars.value.map(a => ({ ...a, group: importGroup.value }))
  if (writeAvatars([...avatars.value, ...additions])) {
    cancelAvatars()
    clearFilters()
  }
}
function removeAvatar(id: string) {
  writeAvatars(avatars.value.filter(a => a.id !== id))
}

watch(tab, () => {
  clearFilters()
  importGroup.value = batchText.value = emailError.value = ''
  removing.value = undefined
  importModal.value = false
})
function refreshInventory() {
  if (saving.value || importModal.value || pendingAvatars.value.length || removing.value) return
  loadAvatars()
  void loadPools()
}
onMounted(() => {
  refreshInventory()
  window.addEventListener('kiloray:refresh-inventory', refreshInventory)
})
onBeforeUnmount(() => window.removeEventListener('kiloray:refresh-inventory', refreshInventory))
</script>

<style scoped>
.import-error { color:var(--danger); }
.table .action { width: 72px; text-align: center; }
.avatar-grid { min-height:0; overflow:auto; display: grid; grid-template-columns: repeat(auto-fill, minmax(128px, 1fr)); gap: 12px; }
.avatar-card { padding: 8px; display: flex; flex-direction: column; gap: 6px; }
.avatar-card img { width: 100%; aspect-ratio: 1; object-fit: cover; border-radius: 10px; background: var(--well); }
.avatar-foot { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-size: 12px; }
.numbers { table-layout:fixed; }
.numbers th:first-child { width:28%; }
.numbers th:nth-child(2) { width:33%; }
.numbers th:nth-child(4) { width:14%; }
.numbers td { overflow-wrap:anywhere; }
.numbers .resource-title { gap:10px; }
.identity { display:grid; gap:1px; min-width:0; overflow-wrap:anywhere; font-variant-numeric:tabular-nums; }
.identity small, .api-cell .hint, .group-col { color:var(--muted); }
.api-cell, .unlinked, .status { display:flex; align-items:center; gap:6px; }
.api-cell { flex-wrap:wrap; gap:3px 8px; }
.hint { font-size:.87rem; }
.unlinked { color:var(--warn); }
.trash { color:var(--muted); }
.trash:hover:not(:disabled), .trash:focus-visible { color:var(--danger); background:var(--danger-bg); }
.avatar-import { width:min(460px,94vw); }
.thumbnails { display:grid; grid-template-columns:repeat(auto-fill, minmax(60px,1fr)); gap:8px; max-height:230px; overflow:auto; }
.thumbnails img { width:100%; aspect-ratio:1; object-fit:cover; border-radius:10px; }
.emails td { overflow-wrap:anywhere; }
.avatar-foot .ellipsis { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.removal { width:min(398px,92vw); }
.spinner { animation:spin .9s linear infinite; }
@keyframes spin { to { transform:rotate(360deg); } }
@container (max-width:720px) {
  .numbers .metal-icon { display:none; }
  .numbers th:first-child { width:27%; }
  .numbers .action { width:55px; }
  .numbers :is(th,td) { padding-inline:6px; }
  .numbers th:nth-child(4) { width:15%; }
}
@container (max-width:490px) {
  .numbers { min-width:460px; }
}
</style>
