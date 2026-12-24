<template>
  <div class="screen-tools" @keydown.esc="resume">
    <div class="modes">
      <div class="segmented" role="group" :aria-label="$t('画面模式')">
        <button :aria-pressed="!picking" @click="resume"><MonitorPlay :size="15"/>{{ $t('实时操作') }}</button>
        <button :aria-pressed="picking" :disabled="loading" @click="inspect"><Scan :size="15"/>{{ $t('拾取控件') }}</button>
      </div>
      <button class="sm ghost" :aria-label="picking ? $t('重新拾取') : $t('重连投屏')" :title="picking ? $t('重新拾取') : $t('重连投屏')"
        :disabled="loading" @click="picking ? inspect() : connect()"><RefreshCw :size="15"/></button>
    </div>
    <div class="stage">
      <img v-if="isIos && !picking && live" ref="iosImg" class="ios-live" :src="iosStreamSrc" :style="{ '--ratio': ratio }" :alt="$t('实时云机画面')" draggable="false"
        @load="iosLoaded" @error="iosStreamError"
        @pointerdown="iosPress" @pointermove="iosMove" @pointerup="iosRelease" @pointercancel="iosRelease" @contextmenu.prevent />
      <canvas v-else-if="!isIos" ref="canvas" v-show="!picking && live" :style="{ '--ratio': ratio }" :aria-label="$t('实时云机画面')"
        @pointerdown="press" @pointermove="move" @pointerup="release" @lostpointercapture="release"
        @pointercancel="release" @wheel="wheel" @contextmenu.prevent />
      <div v-if="!picking && !live" class="state" role="status">
        <MonitorPlay :size="27"/>{{ $t(failure) || $t('正在连接投屏…') }}
        <button v-if="failure" class="sm" @click="connect">{{ $t('重新连接') }}</button>
      </div>
      <div v-if="picking && snapshot" class="preview" :style="{ '--ratio': frozenRatio }">
        <img :src="snapshot" :alt="$t('选择要写入脚本的控件')" draggable="false" @load="loaded"
          @error="failedImage" @mousemove="hover = hit($event)" @mouseleave="hover = undefined" @click="pick" />
        <span v-if="highlight" class="outline" :style="highlight"/>
        <span v-if="iosPickedPt" class="ios-dot" :style="{ left: iosPickedPt.x * 100 + '%', top: iosPickedPt.y * 100 + '%' }" />
      </div>
      <div class="state" role="status" v-if="picking && (loading || error)">{{ $t(error) || $t('正在获取控件…') }}</div>
    </div>
    <div class="footer" v-if="!picking">
      <div class="nav">
        <button v-for="key in keys" :key="key.code" class="ghost" :aria-label="$t(key.label)" :title="$t(key.label)"
          :disabled="!live" @click="sendKey(key.code)"><component :is="key.icon" :size="16"/></button>
      </div>
      <small role="status">{{ $t(hint) || (live ? $t('可直接点击、拖动和滚动') : $t('连接后可操作云机')) }}</small>
    </div>
    <div v-else class="footer pick">
      <select :aria-label="$t('当前画面控件')" v-model="selected" :disabled="loading || !named.length" @change="hint = ''; iosPickedPt = null">
        <option :value="undefined">{{ loading ? $t('读取中…') : named.length ? $t('点画面选控件，或在此选择') : (isIos ? $t('未找到控件，可直接点画面拾取坐标') : $t('未找到可用控件')) }}</option>
        <option class="node" v-for="(node,i) in named" :key="i" :value="node">{{ label(node) }}</option>
      </select>
      <div v-if="selected && !selector" class="actions">
        <small role="status">{{ $t('匹配到多个控件，请重新选择') }}</small>
        <button v-if="isIos" class="sm" @click="insertSelectedBoundsTap">{{ $t('按坐标点击此控件') }}</button>
      </div>
      <small v-else-if="hint" role="status">{{ $t(hint) }}</small>
      <div v-else-if="selector" class="actions">
        <button class="primary sm" :disabled="selected?.enabled === false" @click="insert('tap')">{{ $t('插入点击') }}</button>
        <button class="sm" @click="insert('wait')">{{ $t('等待出现') }}</button>
        <button class="sm" @click="insert('if')">{{ $t('条件判断') }}</button>
      </div>
      <div v-else-if="isIos && iosPickedPt" class="actions">
        <small class="mono">({{ iosPickedPt.x }}, {{ iosPickedPt.y }})</small>
        <button class="primary sm" @click="insertIosTap">{{ $t('插入坐标点击') }}</button>
      </div>
      <small v-else>{{ $t('画面已定格，选取时不会操作云机') }}</small>
    </div>
  </div>
</template>
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowLeft, Circle, MonitorPlay, RefreshCw, Scan, Square } from 'lucide-vue-next'
import { apiRequest, baseUrl } from '@/api/client'
import { containedSize, watchStreamSize } from '@/stream/streamPolicy'
import type { DeviceItem } from '@/types'
import { ScrcpyPlayer, encodeKeyEvent, encodeScrollEvent, encodeTouchEvent } from '@/stream/scrcpyStream'
import { type UiNode, hitNode, uniqueSelector } from '@/automationPicker'

const props = defineProps<{ device: DeviceItem; guided?: boolean }>()
const emit = defineEmits<{ insert: [text: string]; node: [kind: string, selector: Record<string,string>, label: string] }>()
const keys = [{label:'返回', code:4, icon:ArrowLeft}, {label:'主页',code:3,icon:Circle}, {label:'多任务',code:187,icon:Square}]
const isIos = computed(() => props.device.os_type === 'ios' || /^IOS[A-F0-9]{20}$/.test(props.device.db_id))
const iosImg = ref<HTMLImageElement>()
const iosSeq = ref(0)
const iosPickedPt = ref<{ x: number; y: number } | null>(null)
const iosPanelBase = computed(() => `${baseUrl(props.device.host_ip, props.device.host_port || 18182)}/ios_api/v1/panel/${encodeURIComponent(props.device.db_id)}`)
const iosStreamSrc = computed(() => `${iosPanelBase.value}/stream.mjpg?s=${iosSeq.value}`)
const canvas = ref<HTMLCanvasElement>()
const ratio = ref(9/16), live = ref(false), failure = ref(''), hint = ref('')
const picking = ref(false), loading = ref(false), error = ref(''), snapshot = ref('')
const frozenRatio = ref(9/16), nodes = ref<UiNode[]>([]), selected = ref<UiNode>(), hover = ref<UiNode>()
let player: ScrcpyPlayer | undefined, timer: number | undefined, generation = 0, capture = 0
let pointer: number | undefined
let sizing: ReturnType<typeof watchStreamSize> | undefined
let last: [number,number,number,number] = [0,0,1,1]
function disconnect() {
  generation++
  sizing?.stop()
  sizing = undefined
  clearTimeout(timer)
  release()
  const old = player
  player = undefined
  live.value = false
  old?.disconnect()
}
async function connect() {
  disconnect()
  const id = generation
  const d = props.device
  failure.value = hint.value = ''
  if (isIos.value) {
    ratio.value = 780 / 1688
    iosSeq.value++
    live.value = true
    return
  }
  function retry() {
    if (generation !== id) return
    disconnect()
    failure.value = '投屏暂不可用，正在重连'
    timer = window.setTimeout(connect, 5000)
  }
  try {
    const res = await apiRequest(d.host_ip, '/container_api/v1/get_android_detail/' + encodeURIComponent(d.db_id),
      undefined, {port:d.host_port, timeoutMs:8000})
    if (id !== generation || !canvas.value) return
    if (res.code !== 200 || !res.data?.tcp_port) return retry()
    player = new ScrcpyPlayer(canvas.value, stats => {
      if (id !== generation) return
      if (stats.error) return retry()
      if (stats.connected) {
        clearTimeout(timer)
        ratio.value = stats.width / stats.height
        live.value = true
      }
    })
    const start = (size?: number) => {
      live.value = false
      timer = window.setTimeout(retry, 12000)
      try {
        player?.connect(d.host_ip, res.data.tcp_port, res.data.tcp_control_port, undefined, false, size)
      } catch { retry() }
    }
    if (res.data.adaptive_stream === true) {
      const w = Number(res.data.width || d.width), h = Number(res.data.height || d.height)
      const source = Math.max(w, h)
      const stage = canvas.value.parentElement!
      const hint = containedSize(stage.clientWidth - 20, stage.clientHeight - 20, w / h, window.devicePixelRatio, source)
      sizing = watchStreamSize(canvas.value, source,
        () => live.value && !picking.value && pointer === undefined, start, hint)
    }
    start(sizing?.initial)
  } catch { retry() }
}
function point(e: MouseEvent): typeof last {
  const c = canvas.value!, r = c.getBoundingClientRect()
  return [(e.clientX-r.left)*c.width/r.width, (e.clientY-r.top)*c.height/r.height, c.width, c.height]
}
function send(packet:Uint8Array) {
  if (!player?.sendControl(packet)) { hint.value = '控制通道不可用，请重连'; return false }
  hint.value = ''
  return true
}
function press(e:PointerEvent) {
  if (picking.value || !live.value || e.button !== 0 || pointer !== undefined) return
  last = point(e)
  canvas.value!.setPointerCapture(e.pointerId)
  if (send(encodeTouchEvent(0,...last))) pointer = e.pointerId
}
function move(e:PointerEvent) {
  if (pointer !== e.pointerId || picking.value) return
  last = point(e)
  send(encodeTouchEvent(2,...last))
}
function release(e?:PointerEvent) {
  if (pointer === undefined || (e && e.pointerId !== pointer)) return
  pointer = undefined
  sizing?.schedule()
  send(encodeTouchEvent(1,...last))
}
function wheel(e:WheelEvent) {
  if (!live.value || picking.value || e.ctrlKey) return
  e.preventDefault()
  send(encodeScrollEvent(...point(e), -e.deltaX/120, -e.deltaY/120))
}
function iosPost(subpath: string, body: Record<string, any>) {
  fetch(`${iosPanelBase.value}/${subpath}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  }).catch(() => {})
}
function iosCoords(e: PointerEvent | MouseEvent, el?: HTMLElement | null) {
  const target = el || iosImg.value
  if (!target) return [0.5, 0.5]
  const r = target.getBoundingClientRect()
  return [
    Math.min(1, Math.max(0, (e.clientX - r.left) / Math.max(1, r.width))),
    Math.min(1, Math.max(0, (e.clientY - r.top) / Math.max(1, r.height)))
  ]
}
function iosLoaded(e: Event) {
  const img = e.target as HTMLImageElement
  if (img.naturalWidth > 0 && img.naturalHeight > 0) ratio.value = img.naturalWidth / img.naturalHeight
}
function iosStreamError() {
  if (!isIos.value || picking.value) return
  live.value = false
  failure.value = 'iOS 投屏重连中…'
  timer = window.setTimeout(() => { if (isIos.value) connect() }, 2000)
}
let iosDown = false
function iosPress(e: PointerEvent) {
  if (picking.value || e.button !== 0) return
  e.preventDefault()
  ;(e.currentTarget as HTMLElement)?.setPointerCapture?.(e.pointerId)
  iosDown = true
  const [x, y] = iosCoords(e)
  iosPost('api/touch', { phase: 0, x, y })
}
function iosMove(e: PointerEvent) {
  if (!iosDown || picking.value) return
  const [x, y] = iosCoords(e)
  iosPost('api/touch', { phase: 1, x, y })
}
function iosRelease(e: PointerEvent) {
  if (!iosDown) return
  iosDown = false
  const [x, y] = iosCoords(e)
  iosPost('api/touch', { phase: 2, x, y })
}
function sendKey(code:number) {
  if (isIos.value) {
    if (!live.value || picking.value) return
    if (code === 4) iosPost('api/swipe', { x0: 0.02, y0: 0.5, x1: 0.68, y1: 0.5, duration: 0.22 })
    else if (code === 3) iosPost('api/swipe', { x0: 0.5, y0: 0.995, x1: 0.5, y1: 0.4, duration: 0.25 })
    else if (code === 187) iosPost('api/swipe', { x0: 0.85, y0: 0.0, x1: 0.85, y1: 0.45, duration: 0.25 })
    return
  }
  if (live.value && !picking.value && send(encodeKeyEvent(0,code))) send(encodeKeyEvent(1,code))
}
function resume() {
  capture++
  picking.value = loading.value = false
  error.value = hint.value = snapshot.value = ''
  selected.value = hover.value = undefined
  iosPickedPt.value = null
  nodes.value = []
}
const iosTreeDims = ref<{ w: number; h: number } | null>(null)
async function inspect() {
  release()
  resume()
  picking.value = loading.value = true
  iosTreeDims.value = null
  const id = capture, d = props.device
  if (isIos.value) {
    try {
      const res = await apiRequest(d.host_ip, '/ios_api/v1/ui_tree?id=' + encodeURIComponent(d.db_id), undefined, { port: d.host_port || 18182, timeoutMs: 8000 })
      if (id !== capture) return
      if (res.code === 200 && Array.isArray(res.data?.nodes)) {
        nodes.value = res.data.nodes
        if (res.data.width > 0 && res.data.height > 0) {
          iosTreeDims.value = { w: Number(res.data.width), h: Number(res.data.height) }
        }
      }
    } catch { /* fallback to coordinate pick if tree unavailable */ }
    if (id !== capture) return
    snapshot.value = `${iosPanelBase.value}/snapshot.jpg?t=${Date.now()}`
    return
  }
  try {
    const res = await apiRequest(d.host_ip, '/v1/automation', { op:'inspect', device:d.db_id }, {port:d.host_port,timeoutMs:20000})
    if (id !== capture) return
    if (res.code !== 200 || !Array.isArray(res.data?.nodes)) throw Error(res.msg || '无法读取控件，请重试')
    nodes.value = res.data.nodes
    snapshot.value = baseUrl(d.host_ip,d.host_port) + '/container_api/v1/screenshots/' + encodeURIComponent(d.db_id) + '?t=' + Date.now()
  } catch (e) {
    if (id === capture) { error.value = (e as Error).message; loading.value = false }
  }
}
const size = ref({w:1,h:1})
function loaded(e: Event) {
  const img = e.target as HTMLImageElement
  const nw = img.naturalWidth || 1, nh = img.naturalHeight || 1
  size.value = (isIos.value && iosTreeDims.value) ? iosTreeDims.value : { w: nw, h: nh }
  frozenRatio.value = nw / nh
  loading.value = false
}
function failedImage() {
  resume()
  picking.value = true
  error.value = '画面获取失败，请重新拾取'
}
const label = (n:UiNode) => n.text || n.content_desc || n.resource_id
const named = computed(() => nodes.value.filter(n => label(n) && n.bounds && (n.text || n.content_desc || n.clickable || !n.resource_id?.startsWith('android:id/content')) && n.bounds[2]>n.bounds[0] && n.bounds[3]>n.bounds[1]))
const selector = computed(() => selected.value && uniqueSelector(nodes.value, selected.value))
function hit(event: MouseEvent) {
  if (loading.value) return
  const r = (event.currentTarget as HTMLElement).getBoundingClientRect()
  return hitNode(named.value, (event.clientX-r.left)*size.value.w/r.width, (event.clientY-r.top)*size.value.h/r.height)
}
function pick(e: MouseEvent) {
  const matched = hit(e)
  if (matched) {
    selected.value = matched
    iosPickedPt.value = null
    hint.value = ''
    return
  }
  if (isIos.value) {
    selected.value = undefined
    const [x, y] = iosCoords(e, e.currentTarget as HTMLElement)
    iosPickedPt.value = { x: Number(x.toFixed(3)), y: Number(y.toFixed(3)) }
    return
  }
  selected.value = undefined
  hint.value = '这里没有控件，试试点文字或图标'
}
function insertIosTap() {
  if (!iosPickedPt.value) return
  const { x, y } = iosPickedPt.value
  resume()
  emit('insert', `await tapPoint(${x}, ${y})`)
}
function insertSelectedBoundsTap() {
  if (!selected.value?.bounds) return
  const [x1, y1, x2, y2] = selected.value.bounds
  const cx = Number((((x1 + x2) / 2) / Math.max(1, size.value.w)).toFixed(3))
  const cy = Number((((y1 + y2) / 2) / Math.max(1, size.value.h)).toFixed(3))
  resume()
  emit('insert', `await tapPoint(${cx}, ${cy})`)
}
const highlight = computed(() => {
  const node = hover.value || selected.value
  if (!node) return
  const [x,y,r,b] = node.bounds, {w,h} = size.value
  return {left:x/w*100+'%',top:y/h*100+'%',width:(r-x)/w*100+'%',height:(b-y)/h*100+'%'}
})
function insert(kind:string) {
  if (!selector.value) return
  if (props.guided && selected.value) {
    emit('node', kind, selector.value, label(selected.value) || '已拾取控件')
    resume()
    return
  }
  const s = JSON.stringify(selector.value)
  const text = kind === 'tap' ? 'await tap('+s+')' : kind === 'wait'
    ? 'check(await waitFor('+s+', 5000), "等待超时")'
    : 'if ((await readPage()).has('+s+')) {\n  log("找到控件")\n}'
  resume()
  emit('insert',text)
}
onMounted(connect)
watch(() => [props.device.db_id, props.device.tcp_port], () => { resume(); connect() })
onBeforeUnmount(() => { capture++; disconnect() })
</script>
<style scoped>
.screen-tools { display:grid; grid-template-rows:auto minmax(0,1fr) minmax(78px,auto); min-height:0; }
.modes,.nav,.actions,.footer,.state { display:flex; align-items:center; justify-content:center; gap:6px; }
.modes { padding:0 10px 10px; }
.segmented { flex:1; }
.segmented button { flex:1 1 auto; white-space:normal; line-height:1.2; padding:5px 3px; min-height:29px; }
.stage { position:relative; container-type:size; display:grid; place-items:center; background:var(--well); overflow:hidden; }
.stage canvas,.stage .ios-live,.preview { width:min(calc(100cqw - 20px),calc((100cqh - 20px)*var(--ratio))); aspect-ratio:var(--ratio); border-radius:9px; overflow:hidden; box-shadow:0 0 0 1px #13131355,0 4px 12px #15151515; }
canvas,.ios-live { touch-action:none; cursor:pointer; }
.ios-dot { position:absolute; width:14px; height:14px; margin:-7px 0 0 -7px; border-radius:50%; border:2px solid #fff; background:var(--accent); box-shadow:0 0 0 2px rgba(0,0,0,.45); pointer-events:none; }
canvas:active { cursor:grabbing; }
.preview { position:relative; }
.preview img { width:100%;height:100%;display:block;cursor:crosshair; }
.outline { position:absolute; border:2px solid #ffaf28; background:#ffb12330; box-shadow:0 0 0 1px #3a2400,0 0 0 1px #3a2400 inset; pointer-events:none; }
.state { position:absolute; inset:0; text-align:center; flex-direction:column; padding:14px; color:var(--muted); overflow-wrap:anywhere; }
.footer { flex-direction:column; padding:8px 12px; min-width:0; }
.footer select { width:100%; min-width:0; text-overflow:ellipsis; }
.footer small { color:var(--muted); font-size:12px; }
.nav { gap:16px; }
.nav button { min-width:48px; }
.actions { flex-wrap:wrap; }
</style>
