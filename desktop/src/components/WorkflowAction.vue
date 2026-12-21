<template>
  <div class="action-line">
    <select class="action-type" :aria-label="$t('动作')" :value="action.path" @change="replaceAction">
      <option v-for="[path, label] in actions" :key="path" :value="path">{{ $t(label) }}</option>
    </select>
    <div class="action-values">
      <template v-if="action.path === 'activity/start'">
        <select v-if="!custom" v-model="p.package_name" :aria-label="$t('应用')" @focus="emit('packages')" @change="choosePackage">
          <option value="com.android.settings">{{ $t('系统设置') }}</option>
          <option v-for="name in packages" :key="name" :value="name">{{ name }}</option>
          <option v-if="p.package_name && p.package_name !== 'com.android.settings' && !packages.includes(p.package_name)" :value="p.package_name">{{ p.package_name }}</option>
          <option value="">{{ $t('自定义包名…') }}</option>
        </select>
        <template v-else>
          <input ref="customInput" v-model.trim="p.package_name" :aria-label="$t('应用包名')" :placeholder="$t('应用包名')" spellcheck="false" />
          <button class="ghost sm" :aria-label="$t('选择应用')" @click="custom = false"><List :size="16" /></button>
        </template>
      </template>
      <label v-else-if="action.path === 'base/sleep'" class="quantity">
        <input :aria-label="$t('等待秒数')" type="number" min="0" max="60" step="0.1" :value="seconds(p.duration)" @input="setDuration" />{{ $t('秒') }}
      </label>
      <template v-else-if="action.path === 'input/click'">
        <label class="quantity">X<input v-model.number="p.x" :aria-label="$t('横坐标')" type="number" min="0" /></label>
        <label class="quantity">Y<input v-model.number="p.y" :aria-label="$t('纵坐标')" type="number" min="0" /></label>
        <button class="point-button" :aria-label="$t('从画面取点')" :disabled="!device" @click="openPicker"><Crosshair :size="16" />{{ $t('取点') }}</button>
      </template>
      <template v-else-if="action.path === 'input/swipe'">
        <select class="node-mode" :aria-label="$t('滑动方向')" :value="direction" @change="chooseDirection">
          <option v-for="(label, key) in directions" :key="key" :value="key">{{ $t(label) }}</option>
          <option value="">{{ $t('自定义') }}</option>
        </select>
        <label class="quantity"><input type="number" min="0" max="30" step="0.1" :aria-label="$t('滑动秒数')" :value="seconds(p.duration ?? 300)" @input="setDuration" />{{ $t('秒') }}</label>
        <template v-if="!direction">
          <label v-for="[key, label] in axes" :key="key" class="quantity">{{ $t(label) }}<input v-model.number="p[key]" type="number" :aria-label="$t(label)" min="0" /></label>
        </template>
      </template>
      <template v-else-if="action.path === 'input/text' || action.path === 'clipboard/set'">
        <input v-model="p.text" :aria-label="action.path === 'input/text' ? $t('输入内容') : $t('剪贴板内容')" :placeholder="$t('文字')" maxlength="4096" />
      </template>
      <select v-else-if="action.path === 'input/keyevent'" v-model.number="p.key_code" :aria-label="$t('按键名称')">
        <option v-for="[code, label] in keys" :key="code" :value="code">{{ $t(label) }}</option>
        <option v-if="!keys.some(([code]) => code === p.key_code)" :value="p.key_code">{{ $t('按键 {code}',{code:p.key_code}) }}</option>
      </select>
      <template v-else-if="action.path === 'accessibility/node'">
        <input v-model="p.selector.text" :placeholder="$t('屏幕文字')" :aria-label="$t('屏幕文字')" />
        <select class="node-mode" :value="p.action || ''" :aria-label="$t('匹配后')" @change="chooseMatch">
          <option value="click">{{ $t('点击') }}</option><option value="long_click">{{ $t('长按') }}</option><option value="">{{ $t('仅查找') }}</option>
        </select>
      </template>
      <input v-else-if="action.path === 'system/shell'" v-model="p.cmd" class="mono" :aria-label="$t('Shell 命令')" spellcheck="false" />
    </div>
    <button v-if="removable" class="ghost danger sm" :aria-label="$t('移除动作')" @click="emit('remove')"><X :size="14" /></button>

    <Teleport to="#app">
      <div v-if="picker && device" v-dialog="closePicker" class="modal-backdrop" @click.self="closePicker">
        <div class="modal point-sheet">
          <div class="modal-head">{{ $t('选取位置') }}<button class="ghost" :aria-label="$t('刷新画面')" @click="reload"><RefreshCw :size="16" /></button></div>
          <div class="modal-body">
            <div class="snapshot">
              <img v-if="!failed" :key="tick" :src="snapshot" :alt="$t('云机截屏')" draggable="false" @load="onLoaded" @error="failed = true" @click="pick" />
              <div v-if="failed" role="alert">{{ $t('画面不可用') }}</div>
              <div v-else-if="!size" role="status">{{ $t('载入中…') }}</div>
              <span v-else-if="validPoint" class="pointer" :style="{ left: (point.x + .5) / size.width * 100 + '%', top: (point.y + .5) / size.height * 100 + '%' }"></span>
            </div>
          </div>
          <div class="modal-foot">
            <label class="quantity">X<input v-model.number="point.x" :aria-label="$t('取点横坐标')" type="number" min="0" :max="size && size.width - 1" /></label>
            <label class="quantity">Y<input v-model.number="point.y" :aria-label="$t('取点纵坐标')" type="number" min="0" :max="size && size.height - 1" /></label>
            <button @click="closePicker">{{ $t('取消') }}</button>
            <button class="primary" :disabled="!validPoint" @click="applyPoint">{{ $t('完成') }}</button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Crosshair, List, RefreshCw, X } from 'lucide-vue-next'
import { baseUrl } from '@/api/client'
import { devKey } from '@/deviceKey'
import type { DeviceItem } from '@/types'
import { actions, directions, fromSeconds, pixelAt, swipePoints, type ActionPath, type WorkflowAction } from '@/workflow'

const props = defineProps<{ action: WorkflowAction; device?: DeviceItem; packages: string[]; removable: boolean }>()
const emit = defineEmits<{ remove: []; replace: [path: ActionPath]; packages: [] }>()
const p = computed(() => props.action.params)
const axes = [['start_x', '起点 X'], ['start_y', '起点 Y'], ['end_x', '终点 X'], ['end_y', '终点 Y']]
const keys = [[3, '主屏幕'], [4, '返回'], [66, '回车'], [67, '退格'], [187, '最近任务'], [24, '调高音量'], [25, '调低音量']] as const
const custom = ref(false)
const customInput = ref<HTMLInputElement>()
const customSwipe = ref(false)
type Direction = keyof typeof directions
const points = (key: Direction) => swipePoints(key, Number(props.device?.width) || 480, Number(props.device?.height) || 854)
const direction = computed(() => {
  if (customSwipe.value) return ''
  return (Object.keys(directions) as Direction[]).find(key =>
    Object.entries(points(key)).every(([name, value]) => p.value[name] === value)) || ''
})
function chooseDirection(event: Event) {
  const key = (event.target as HTMLSelectElement).value as Direction | ''
  customSwipe.value = !key
  if (key) Object.assign(p.value, points(key))
}
function choosePackage() {
  if (!p.value.package_name) {
    custom.value = true
    nextTick(() => customInput.value?.focus())
  }
}
function replaceAction(event: Event) {
  emit('replace', (event.target as HTMLSelectElement).value as ActionPath)
}
function chooseMatch(event: Event) {
  const action = (event.target as HTMLSelectElement).value
  if (action) p.value.action = action
  else delete p.value.action
}
const seconds = (ms: number | '') => ms === '' ? '' : ms / 1000
function setDuration(event: Event) {
  p.value.duration = fromSeconds((event.target as HTMLInputElement).value)
}

// Work on a local copy of a read-only screenshot. No gesture is forwarded.
const picker = ref(false)
const failed = ref(false)
const size = ref<{ width: number; height: number }>()
const point = ref({ x: 0, y: 0 })
const tick = ref(0)
const snapshot = computed(() => props.device && baseUrl(props.device.host_ip, props.device.host_port)
  + '/container_api/v1/screenshots/' + encodeURIComponent(props.device.db_id) + '?t=' + tick.value)
const validPoint = computed(() => {
  const { x, y } = point.value
  return size.value && Number.isInteger(x) && Number.isInteger(y) && x >= 0 && y >= 0 && x < size.value.width && y < size.value.height
})
function reload() {
  failed.value = false
  size.value = undefined
  tick.value = Date.now()
}
function openPicker() {
  point.value = { x: p.value.x, y: p.value.y }
  reload()
  picker.value = true
}
function closePicker() { picker.value = false }
watch(() => props.device && devKey(props.device), closePicker)
watch(() => props.action, () => { custom.value = customSwipe.value = false; closePicker() })
function onLoaded(event: Event) {
  const image = event.target as HTMLImageElement
  size.value = { width: image.naturalWidth, height: image.naturalHeight }
}
function pick(event: MouseEvent) {
  if (!size.value) return
  const box = (event.target as HTMLImageElement).getBoundingClientRect()
  point.value = {
    x: pixelAt((event.clientX - box.left) / box.width, size.value.width),
    y: pixelAt((event.clientY - box.top) / box.height, size.value.height)
  }
}
function applyPoint() {
  if (validPoint.value) Object.assign(p.value, point.value)
  closePicker()
}
</script>

<style scoped>
.action-line, .action-values, .quantity { display:flex; align-items:center; gap:8px; flex-wrap:wrap; min-width:0; }
.action-line { flex:1; }
.action-type { width:9.5rem; padding-left:4px; font-weight:580; border-color:transparent; background:transparent; }
.action-type:is(:hover, :focus-visible) { background-color:var(--well); }
.action-values { flex:1 1 150px; }
.action-values :is(input, select), .quantity input { border-color:transparent; background:var(--well); border-radius:10px; padding:6px 10px; }
.action-values > input { flex:1 1 110px; }
.action-values > select { text-overflow:ellipsis; }
.action-values > .node-mode { width:7.5rem; }
.quantity { gap:6px; font-size:.92rem; color:var(--muted); }
.quantity input { width:6rem; font-variant-numeric:tabular-nums; }
.point-button { background:var(--raised); border:0; border-radius:12px; box-shadow:var(--lift); }
.point-sheet { width:min(520px, 92vw); }
.point-sheet .modal-foot { flex-wrap:wrap; }
.point-sheet .modal-foot button:first-of-type { margin-left:auto; }
.snapshot { position:relative; align-self:center; }
.snapshot img { display:block; max-width:100%; max-height:calc(86dvh - 180px); border-radius:8px; cursor:crosshair; }
.pointer { position:absolute; width:20px; height:20px; border-radius:50%; border:2px solid white; background:#ffffff32; box-shadow:0 0 0 2px #000a, 0 2px 9px #0006; transform:translate(-50%, -50%); pointer-events:none; }
</style>
