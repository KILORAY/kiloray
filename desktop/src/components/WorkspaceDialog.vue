<template>
  <div class="modal-backdrop" v-dialog="close" @click.self="close">
    <form class="modal" style="width:min(390px,94vw)" @submit.prevent="save" :aria-busy="busy">
      <div class="modal-head">{{ discovered ? $t('配对局域网主机') : host ? $t('添加主机') : group ? $t('重命名分组') : $t('新建分组') }}</div>
      <div class="modal-body">
        <div v-if="discovered" class="scan-info">
          <strong class="mono">{{ discovered.ip }}:{{ discovered.port }}</strong>
          <p>{{ $t('在这台服务器上运行') }} <code>sudo kiloray pair</code>{{ $t('，粘贴输出的整行配对码。配对后会自动保存连接。') }}</p>
        </div>
        <div v-else-if="host && canPair" class="segmented" role="group" :aria-label="$t('连接方式')">
          <button type="button" :aria-pressed="!remote" :disabled="busy" @click="switchMode(false)">
            <Network :size="14" />{{ $t('局域网') }}
          </button>
          <button type="button" :aria-pressed="remote" :disabled="busy" @click="switchMode(true)">
            <ShieldCheck :size="14" />{{ $t('公网配对') }}
          </button>
        </div>
        <div v-if="remote" class="field">
          <div class="pairing-header">
            <label for="pairing-code">{{ $t('配对码') }}</label>
            <button v-if="canSaveInstaller" type="button" class="ghost sm installer" @click="saveInstaller"
              :disabled="busy" :aria-busy="installer === 'saving'" aria-live="polite">
              <LoaderCircle v-if="installer === 'saving'" class="spinner" :size="14" />
              <Check v-else-if="installer === 'saved'" :size="14" />
              <Download v-else :size="14" />
              {{ installer === 'saving' ? $t('保存中…') : installer === 'saved' ? $t('已保存 Linux 安装包') : $t('保存 Linux 安装包') }}
            </button>
          </div>
          <input id="pairing-code" type="password" v-model.trim="code" required maxlength="4096" ref="pairField"
            autocomplete="off" autocapitalize="none" spellcheck="false" :placeholder="$t('粘贴服务端配对码')"
            :disabled="busy" @input="error = ''" />
        </div>
        <template v-else>
          <div class="field">
            <label for="entry-name">{{ host ? $t('主机 IP 或域名') : $t('分组名称') }}</label>
            <input id="entry-name" v-model.trim="name" ref="nameField" required :maxlength="host ? 253 : 64"
              :pattern="host ? '[A-Za-z0-9.\\x2d]+' : undefined" :disabled="busy" @input="error = ''" @paste="paste" />
          </div>
          <div class="field" v-if="host">
            <label for="entry-port">{{ $t('端口') }}</label>
            <input id="entry-port" type="number" v-model.number="port" min="1" max="65535" required :disabled="busy" />
          </div>
        </template>
        <p v-if="error" role="alert">{{ $t(error) }}</p>
      </div>
      <div class="modal-foot">
        <button type="button" @click="close" :disabled="busy">{{ $t('取消') }}</button>
        <button class="primary" :disabled="busy || !(remote ? code : name)">
          {{ remote ? (submitting ? $t('配对中…') : $t('配对')) : (submitting ? $t('保存中…') : $t('保存')) }}
        </button>
      </div>
    </form>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { Check, Download, LoaderCircle, Network, ShieldCheck } from 'lucide-vue-next'
import { isRemoteHost, pairedId } from '@/api/client'
import { useAppStore } from '@/stores/appStore'
import type { LanHost } from '@/types'
const props = defineProps<{host?: boolean; discovered?: LanHost; group?: {id: string; name: string}}>()
const emit = defineEmits<{close: []}>()
const store = useAppStore()
const name = ref(props.host ? '127.0.0.1' : props.group?.name || '')
const port = ref(18182)
const submitting = ref(false)
const installer = ref<'idle' | 'saving' | 'saved'>('idle')
const busy = computed(() => submitting.value || installer.value === 'saving')
const error = ref('')
const canPair = !!window.kilorayDesktop?.pairRemote
const canSaveInstaller = typeof window.kilorayDesktop?.saveLinuxInstaller === 'function'
const remote = ref(!!props.discovered)
const code = ref('')
const nameField = ref<HTMLInputElement>()
const pairField = ref<HTMLInputElement>()

async function saveInstaller() {
  if (busy.value || !window.kilorayDesktop?.saveLinuxInstaller) return
  installer.value = 'saving'
  error.value = ''
  try {
    const result = await window.kilorayDesktop.saveLinuxInstaller()
    installer.value = result.saved ? 'saved' : 'idle'
  } catch {
    installer.value = 'idle'
    error.value = '未能保存 Linux 安装包'
  }
  await nextTick()
  pairField.value?.focus()
}

async function switchMode(usePair: boolean) {
  if (busy.value || usePair && !canPair) return
  if (usePair !== remote.value) code.value = ''
  remote.value = usePair
  error.value = ''
  await nextTick()
  const field = remote.value ? pairField : nameField
  field.value?.focus()
}

function pairingError(reason: unknown) {
  // Surface safe, actionable diagnostics without echoing server output or IPC details.
  const message = reason instanceof Error ? reason.message : ''
  const known = ['配对码与扫描结果不符，请重新扫描', '配对码已失效', '配对码格式不正确', '配对码无效，请重新复制', '公网服务未就绪',
    '无法建立加密连接，请检查主机地址、端口和证书', '系统钥匙串不可用，无法安全保存配对码',
    '无法保存配对信息', '主机身份无效', '主机身份不一致']
  return known.find(item => message.endsWith(item)) || '配对失败，请检查配对码与主机连接'
}

function paste(event: ClipboardEvent) {
  // A full code pasted into the address field must never go to a DNS resolver.
  if (!props.host) return
  const value = event.clipboardData?.getData('text').trim()
  if (!value?.startsWith('kiloray1.')) return
  event.preventDefault()
  if (!canPair) { error.value = '当前客户端不支持公网配对'; return }
  void switchMode(true)
  if (value.length <= 4096) code.value = value
  else error.value = '配对码格式不正确'
}

function close() {
  if (busy.value) return
  code.value = ''
  emit('close')
}
async function save() {
  if (busy.value || !(remote.value ? code.value : name.value)) return
  if (remote.value && (!code.value.startsWith('kiloray1.') || code.value.length > 4096)) {
    error.value = '配对码格式不正确'
    return
  }
  if (!remote.value && props.host && (isRemoteHost(name.value) || /^kiloray1\./i.test(name.value))) {
    error.value = '请使用公网配对'
    return
  }
  if (!props.host && store.groups.some(g => g.name === name.value && g.id !== props.group?.id)) {
    error.value = '分组名称已存在'
    return
  }
  submitting.value = true
  error.value = ''
  try {
    if (remote.value) {
      // The raw code never enters Pinia state, the store snapshot or a URL.
      const host = await window.kilorayDesktop!.pairRemote(code.value, props.discovered && { ...props.discovered })
      code.value = ''
      if (!host.nodeId || pairedId(host.ip) !== host.nodeId) throw Error('主机身份不一致')
      await store.refreshAllHosts([], host)
    } else if (props.host) await store.addHost(name.value, port.value)
    else if (props.group) await store.renameGroup(props.group.id, name.value)
    else await store.addGroup(name.value)
    emit('close')
  } catch (reason) {
    error.value = remote.value ? pairingError(reason) : '保存失败，请重试'
    if (remote.value) {
      code.value = ''
      void nextTick(() => pairField.value?.focus())
    }
  } finally { submitting.value = false }
}
</script>

<style scoped>
.scan-info p { color: var(--muted); line-height: 1.6; margin: 8px 0 0; }
.scan-info code { color: var(--text); user-select: text; white-space: nowrap; }
.segmented button { flex: 1; }
.pairing-header { display:flex; align-items:center; justify-content:space-between; margin-bottom:6px; }
.pairing-header label { margin:0; }
.installer { color:var(--muted); margin-right:-8px; }
.installer:hover { color:var(--fg); }
@media (prefers-reduced-motion: no-preference) {
  .spinner { animation:rotate 1s linear infinite; }
}
@keyframes rotate { to { transform:rotate(360deg); } }
[role="alert"] { margin: 0; color: var(--danger); font-size: .9rem; }
</style>
