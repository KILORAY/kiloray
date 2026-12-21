<template>
  <section class="camera-service panel-card" :aria-label="$t('虚拟相机状态')" :aria-busy="busy">
    <div class="resource-title">
      <span class="metal-icon"><Video :size="18" /></span>
      <div>
        <strong>{{ $t('系统相机服务') }}</strong>
        <div role="status">{{ label }}</div>
      </div>
    </div>
    <div v-if="cameraCount !== null" class="cam-kv">
      <div class="cam-row"><span>{{ $t('摄像头数量') }}</span><b>{{ $t('{count} 路', { count: cameraCount }) }}</b></div>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else>{{ $t('读取 Android 相机服务报告的设备数量。镜头方向、预览和拍照需单独测试。') }}</p>
    <div class="resource-tools">
      <button class="sm primary" :aria-label="$t('检测相机状态')" :disabled="!connected || busy || testing" @click="detectCameras()">
        <RefreshCw :size="14" />{{ $t('检测相机状态') }}
      </button>
    </div>
  </section>
  <section class="test-camera panel-card" :aria-label="$t('Android 内置测试相机')" :aria-busy="testing">
    <div>
      <strong>{{ $t('Android 内置测试相机') }}</strong>
      <div role="status">{{ testLabel }}</div>
    </div>
    <p v-if="testError" role="alert">{{ testError }}</p>
    <p v-else>{{ testState?.reason || $t('使用系统内置测试图检查相机接口。仅支持此功能的云机可启用。') }}</p>
    <div class="resource-tools">
      <button class="sm" :aria-label="$t('检测测试相机')" :disabled="!connected || busy || testing" @click="testCamera()">{{ $t('检测测试相机') }}</button>
      <button v-if="testState?.supported" class="sm primary" :disabled="!connected || busy || testing"
        :aria-label="testState.enabled ? $t('停用测试相机') : $t('启用测试相机')"
        @click="testCamera(!testState.enabled)">{{ testState.enabled ? $t('停用') : $t('启用') }}</button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, ref, watch } from 'vue'
import { RefreshCw, Video } from 'lucide-vue-next'
import { apiRequest } from '@/api/client'

const props = defineProps<{ hostIp: string; port: number; dbId: string; connected: boolean }>()
const cameraCount = ref<number | null>(null)
const busy = ref(false)
const error = ref('')
interface CameraState { supported: boolean; enabled: boolean; reason: string }
const testState = ref<CameraState>()
const testing = ref(false)
const testError = ref('')
const testLabel = computed(() => {
  if (!props.connected) return t('投屏未连接')
  if (testing.value) return t('正在核对…')
  if (!testState.value) return testError.value ? t('状态未知') : t('未检测')
  if (!testState.value.supported) return t('当前不可用')
  return testState.value.enabled ? t('已启用') : t('已停用')
})

const label = computed(() => {
  if (!props.connected) return t('投屏未连接')
  if (busy.value) return t('正在检测…')
  if (cameraCount.value === null) return error.value ? t('检测失败') : t('点击下方检测')
  return cameraCount.value > 0 ? t('已识别 {count} 路相机', { count: cameraCount.value }) : t('未检测到相机设备')
})

let revision = 0
watch(() => [props.hostIp, props.port, props.dbId, props.connected], () => {
  revision++
  testing.value = false
  testState.value = undefined
  testError.value = ''
  cameraCount.value = null
  error.value = ''
  busy.value = false
})

async function testCamera(enabled?: boolean) {
  if (!props.connected || busy.value || testing.value || (enabled !== undefined && !testState.value?.supported)) return
  const current = ++revision
  testing.value = true
  testError.value = ''
  if (enabled !== undefined) cameraCount.value = null
  try {
    const res = await apiRequest<CameraState>(props.hostIp, '/android_api/v1/test_camera/' + encodeURIComponent(props.dbId),
      enabled === undefined ? undefined : { enabled }, { port: props.port, timeoutMs: 45000 })
    if (current !== revision) return
    if (res.code !== 200) throw Error(res.msg || t('测试相机请求失败'))
    const data = res.data
    if (typeof data?.enabled !== 'boolean' || typeof data.supported !== 'boolean' ||
        typeof data.reason !== 'string' || (data.supported && data.reason)) throw Error(t('无法确认测试相机状态'))
    testState.value = data
    if (enabled !== undefined && (!data.supported || data.enabled !== enabled)) testError.value = t('测试相机未按预期开关，请重新检测')
  } catch (e) {
    if (current !== revision) return
    testState.value = undefined
    testError.value = e instanceof Error ? e.message : t('无法确认测试相机状态')
  } finally {
    if (current === revision) testing.value = false
  }
}

async function detectCameras() {
  if (!props.connected || busy.value || testing.value) return
  const current = ++revision
  cameraCount.value = null
  busy.value = true
  error.value = ''
  try {
    const res = await apiRequest<{ stdout?: string; exit_code?: number }>(
      props.hostIp,
      `/android_api/v2/${encodeURIComponent(props.dbId)}/system/shell`,
      { command: 'dumpsys -t 5 media.camera | grep -m1 "Number of camera devices:"' },
      { port: props.port, timeoutMs: 15000 }
    )
    if (current !== revision) return
    const out = res.data?.stdout || ''
    const m = out.trim().match(/^Number of camera devices:[ \t]*(\d+)$/)
    if (res.code !== 200 || res.data?.exit_code !== 0 || !m || !Number.isSafeInteger(Number(m[1]))) {
      error.value = t('未能读取相机服务状态')
      return
    }
    cameraCount.value = Number(m[1])
  } catch {
    if (current !== revision) return
    error.value = t('检测请求失败，请检查连接后重试')
  } finally {
    if (current === revision) busy.value = false
  }
}
</script>

<style scoped>
.camera-service, .test-camera { display: grid; gap: 12px; padding: 14px; }
[role=status], p { color: var(--muted); font-size: .85rem; margin: 2px 0 0; overflow-wrap: anywhere; }
[role=alert] { color: var(--danger); }
.cam-kv { background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; display: grid; gap: 6px; font-size: 12px; }
.cam-row { display: flex; justify-content: space-between; align-items: center; }
.cam-row span { color: var(--muted); }
.resource-tools button { flex: 1 0 auto; max-width: 100%; overflow-wrap: anywhere; }
</style>
