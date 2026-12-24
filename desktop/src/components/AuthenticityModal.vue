<template>
  <div class="modal-backdrop" v-dialog="() => emit('close')" @click.self="emit('close')">
    <div class="modal auth-modal" :aria-label="$t('真机认证与体检')">
      <div class="modal-head">
        <div class="resource-title">
          <span class="metal-icon"><ShieldCheck :size="18" /></span>
          <div>
            <div>{{ $t('真机认证与体检') }}</div>
            <small v-if="device" class="muted">{{ device.name || device.db_id }} · {{ isIos ? 'iOS' : 'Android' }}</small>
          </div>
        </div>
        <button class="ghost sm" :aria-label="$t('关闭')" @click="emit('close')"><X :size="16" /></button>
      </div>

      <div class="modal-body auth-body">
        <section class="auth-card">
          <div class="card-head">
            <div>
              <strong>{{ $t('Play Integrity Keybox 托管') }}</strong>
              <small class="muted">{{ $t('适用于 Android 8.1–16 全版本，用于通过 DEVICE / STRONG 认证') }}</small>
            </div>
            <span class="pill" :class="keybox?.valid ? 'ok' : 'warn'">
              {{ keybox?.valid ? (keybox.strong_capable ? 'STRONG 就绪' : '已安装') : $t('未导入') }}
            </span>
          </div>
          <div v-if="keybox?.valid" class="kb-meta mono">
            <span>ECDSA: {{ keybox.ecdsa?.certificates || 0 }} 级证书</span>
            <span>RSA: {{ keybox.rsa?.certificates || 0 }} 级证书</span>
            <span v-if="keybox.sha256">SHA-256: {{ keybox.sha256.slice(0, 16) }}…</span>
          </div>
          <div class="kb-actions">
            <input ref="fileInput" type="file" hidden accept=".xml,text/xml" @change="onPickFile" />
            <button class="sm" :disabled="busy" @click="fileInput?.click()"><Upload :size="14" />{{ $t('导入 keybox.xml') }}</button>
            <button v-if="keybox?.installed" class="sm danger ghost" :disabled="busy" @click="removeKeybox">{{ $t('移除 Keybox') }}</button>
          </div>
        </section>

        <section v-if="device" class="auth-card">
          <div class="card-head">
            <div>
              <strong>{{ $t('云机真机拟真体检') }}</strong>
              <small v-if="audit?.expected_play_integrity" class="muted">Play Integrity: <code>{{ audit.expected_play_integrity }}</code></small>
            </div>
            <div class="score-badge" :class="scoreClass">{{ audit ? audit.score : '--' }}<small>/100</small></div>
          </div>

          <div v-if="audit?.gsf_id" class="gsf-row">
            <span class="muted">GSF Android ID:</span>
            <code class="mono">{{ audit.gsf_id }}</code>
          </div>

          <div class="kb-actions">
            <button class="sm primary" :disabled="busy" @click="applyHardening">
              <Sparkles :size="14" />{{ busy ? $t('处理中…') : $t('一键真机加固') }}
            </button>
            <button class="sm" :disabled="busy" @click="runAudit">
              <RefreshCw :size="14" />{{ $t('重新体检') }}
            </button>
          </div>

          <div v-if="statusMsg" class="status-line" role="status">{{ statusMsg }}</div>

          <ul v-if="audit?.checks?.length" class="check-list">
            <li v-for="c in audit.checks" :key="c.key" class="check-item">
              <span class="dot" :class="c.passed ? 'ok' : 'fail'">{{ c.passed ? '✓' : '!' }}</span>
              <div class="check-info">
                <div class="check-title">{{ c.title }}</div>
                <small class="mono muted">{{ c.actual }}</small>
                <small v-if="!c.passed && c.remediation" class="remedy">{{ c.remediation }}</small>
              </div>
            </li>
          </ul>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RefreshCw, ShieldCheck, Sparkles, Upload, X } from 'lucide-vue-next'
import { apiRequest } from '@/api/client'
import type { DeviceItem } from '@/types'

const props = defineProps<{ device?: DeviceItem; hostIp: string; hostPort?: number }>()
const emit = defineEmits<{ close: [] }>()

const isIos = computed(() => props.device ? (props.device.os_type === 'ios' || /^IOS[A-F0-9]{20}$/.test(props.device.db_id)) : false)
const busy = ref(false)
const statusMsg = ref('')
const fileInput = ref<HTMLInputElement>()
const keybox = ref<any>(null)
const audit = ref<any>(null)

const scoreClass = computed(() => {
  const s = audit.value?.score ?? -1
  if (s >= 85) return 'ok'
  if (s >= 50) return 'warn'
  return 'fail'
})

async function loadKeybox() {
  try {
    const res = await apiRequest(props.hostIp, '/v1/authenticity/keybox', undefined, { port: props.hostPort || 18182, timeoutMs: 8000 })
    if (res.code === 200) keybox.value = res.data
  } catch { /* ignore */ }
}

async function runAudit() {
  if (!props.device) return
  busy.value = true
  statusMsg.value = ''
  try {
    const res = await apiRequest(
      props.hostIp,
      '/v1/authenticity/audit?id=' + encodeURIComponent(props.device.db_id),
      undefined,
      { port: props.hostPort || 18182, timeoutMs: 15000 }
    )
    if (res.code === 200) audit.value = res.data
    else statusMsg.value = res.msg || '体检失败'
  } catch (e: any) {
    statusMsg.value = e?.message || '体检请求失败'
  } finally {
    busy.value = false
  }
}

async function applyHardening() {
  if (!props.device) return
  busy.value = true
  statusMsg.value = ''
  try {
    const res = await apiRequest(
      props.hostIp,
      '/v1/authenticity/apply',
      { id: props.device.db_id },
      { port: props.hostPort || 18182, timeoutMs: 20000 }
    )
    if (res.code === 200) {
      statusMsg.value = '真机加固已生效，正在刷新体检评分…'
      await runAudit()
      statusMsg.value = '真机加固完成'
    } else {
      statusMsg.value = res.msg || '加固失败'
    }
  } catch (e: any) {
    statusMsg.value = e?.message || '加固请求失败'
  } finally {
    busy.value = false
  }
}

async function onPickFile(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0]
  if (!f) return
  busy.value = true
  statusMsg.value = ''
  try {
    const xml = await f.text()
    const res = await apiRequest(props.hostIp, '/v1/authenticity/keybox', { xml }, { port: props.hostPort || 18182, timeoutMs: 10000 })
    if (res.code === 200) {
      keybox.value = res.data
      statusMsg.value = 'Keybox 导入并校验成功'
      if (props.device) await runAudit()
    } else {
      statusMsg.value = res.msg || 'Keybox 校验失败'
    }
  } catch (err: any) {
    statusMsg.value = err?.message || '导入失败'
  } finally {
    busy.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

async function removeKeybox() {
  busy.value = true
  try {
    const res = await apiRequest(props.hostIp, '/v1/authenticity/keybox', { action: 'delete' }, { port: props.hostPort || 18182, timeoutMs: 8000 })
    if (res.code === 200) keybox.value = res.data
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  await loadKeybox()
  if (props.device) await runAudit()
})
</script>

<style scoped>
.auth-modal { width: min(560px, 92vw); max-height: 86vh; display: flex; flex-direction: column; }
.auth-body { display: flex; flex-direction: column; gap: 14px; overflow: auto; }
.auth-card { background: var(--well); border: 1px solid var(--border); border-radius: 12px; padding: 14px; display: flex; flex-direction: column; gap: 10px; }
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.card-head strong { display: block; font-size: 14px; }
.muted { color: var(--muted); font-size: 12px; }
.pill { padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 600; }
.pill.ok { background: rgba(48, 209, 88, 0.16); color: #30d158; }
.pill.warn { background: rgba(255, 159, 10, 0.16); color: #ff9f0a; }
.kb-meta { display: flex; flex-wrap: wrap; gap: 10px; font-size: 11px; color: var(--muted); }
.kb-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.score-badge { font-size: 24px; font-weight: 700; line-height: 1; }
.score-badge small { font-size: 12px; font-weight: 500; opacity: 0.7; }
.score-badge.ok { color: #30d158; }
.score-badge.warn { color: #ff9f0a; }
.score-badge.fail { color: #ff453a; }
.gsf-row { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.status-line { font-size: 12px; color: var(--accent); }
.check-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; max-height: 300px; overflow: auto; }
.check-item { display: flex; align-items: flex-start; gap: 9px; padding: 8px 10px; border-radius: 8px; background: var(--surface); border: 1px solid var(--border); }
.dot { width: 18px; height: 18px; border-radius: 50%; display: grid; place-items: center; font-size: 11px; font-weight: 700; flex-shrink: 0; margin-top: 1px; }
.dot.ok { background: rgba(48, 209, 88, 0.18); color: #30d158; }
.dot.fail { background: rgba(255, 69, 58, 0.18); color: #ff453a; }
.check-info { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.check-title { font-size: 13px; font-weight: 500; }
.remedy { font-size: 11px; color: #ff9f0a; }
</style>
