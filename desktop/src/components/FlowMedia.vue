<template>
  <section class="media" :aria-label="$t('准备素材')">
    <div class="tools">
      <strong>{{ $t('准备素材') }}</strong>
      <input v-if="target" :key="target.key" ref="picker" type="file" hidden multiple data-media-files
        :accept="mediaAccept" :disabled="busy" @change="choose" />
      <button type="button" class="ghost sm" :disabled="busy || !target || items.length >= mediaLimit"
        @click="picker?.click()"><ImagePlus :size="15"/>{{ $t('选择图片或视频') }}</button>
    </div>
    <small v-if="!target">{{ $t('请先选择已配对主机上的在线 Android 云机。') }}</small>
    <template v-else>
      <small class="target">{{ $t('上传到 {device}',{device:device?.name || device?.db_id}) }} · DCIM/KILORAY</small>
      <ul v-if="items.length">
        <li v-for="(item,i) in items" :key="item.name" :data-media-state="item.state">
          <img v-if="item.preview" :src="item.preview" @error="release(item)" alt="" loading="lazy"/>
          <component v-else :is="item.mime.startsWith('video/') ? Film : Image" :size="20"/>
          <div class="meta">
            <span :title="item.file.name">{{ item.file.name }}</span>
            <small :class="{issue:item.error}">{{ item.error ? $t(item.error) : item.state === 'ready' ? size(item.file.size) : $t(status[item.state]) }}</small>
          </div>
          <LoaderCircle v-if="busy && ['uploading','scanning'].includes(item.state)" class="spin" :size="15"/>
          <Check v-else-if="item.state === 'done'" :size="15" :aria-label="$t('已请求扫描')"/>
          <button class="sm ghost" type="button" :disabled="busy" :aria-label="$t('移出清单 {name}', {name: item.file.name})"
            :title="$t('移出清单，不删除图库文件')" @click="remove(i)"><X :size="14"/></button>
        </li>
      </ul>
      <div class="tools" v-if="items.length">
        <small aria-live="polite">{{ $t('已处理') }} {{ items.length - pending }} / {{ items.length }}</small>
        <button v-if="pending" type="button" class="sm" data-media-upload :disabled="busy" @click="upload">
          <Upload :size="14"/>{{ busy ? $t('处理中') : retry ? $t('重试未完成项') : $t('上传至图库') }}
        </button>
        <button v-else type="button" class="sm ghost" @click="reset">{{ $t('清空清单') }}</button>
      </div>
    </template>
    <small v-if="notice" role="alert" class="issue">{{ $t(notice) }}</small>
  </section>
</template>
<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Check, Film, Image, ImagePlus, LoaderCircle, Upload, X } from 'lucide-vue-next'
import { mediaAccept, mediaLimit, mediaTarget, prepareMedia, uploadMedia, type MediaItem } from '@/flowMedia'
import type { DeviceItem } from '@/types'

type Row = MediaItem & { preview?: string }
const props = defineProps<{device?: DeviceItem; app: string}>()
const picker = ref<HTMLInputElement>()
const items = ref<Row[]>([])
const target = computed(() => mediaTarget(props.device, props.app))
const pending = computed(() => items.value.filter(item => item.state !== 'done').length)
const retry = computed(() => items.value.some(item => item.state === 'failed'))
const busy = ref(false), notice = ref('')
const status = {uploading:'正在上传', scanning:'等待图库扫描', done:'已上传并请求图库扫描', failed:'上传失败'}
const size = (bytes: number) => bytes < 1048576 ? Math.ceil(bytes/1024) + ' KiB' : (bytes/1048576).toFixed(1) + ' MiB'
let epoch = 0

function release(item: Row) {
  if (item.preview) URL.revokeObjectURL(item.preview)
  item.preview = undefined
}
function remove(index: number) {
  if (!busy.value) release(items.value.splice(index,1)[0])
}
function reset() {
  epoch++
  items.value.forEach(release)
  items.value = []
  busy.value = false
  notice.value = ''
}
// The bridge cannot abort a body already sent. Never start another request or
// attach a late receipt to a new device, even if the user switches back.
watch(() => target.value?.key, () => {
  const inFlight = items.value.some(item => item.state === 'uploading' || item.state === 'scanning')
  reset()
  if (inFlight) notice.value = '已停止后续上传，已发出的请求仍可能在原云机完成。'
}, {flush:'sync'})
onBeforeUnmount(reset)

async function choose(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  if (input !== picker.value || busy.value || !target.value) return
  const files = Array.from(input.files ?? [])
  input.value = ''
  if (!files.length) return
  if (files.length + items.value.length > mediaLimit) {
    notice.value = t('清单最多 {max} 项，请减少选择。',{max:mediaLimit})
    return
  }
  const ticket = epoch
  busy.value = true
  notice.value = ''
  try {
    for (const file of files) {
      if (ticket !== epoch) return
      try {
        const item = await prepareMedia(file)
        if (ticket !== epoch) return
        const preview = item.mime.startsWith('image/') ? URL.createObjectURL(file) : undefined
        items.value.push({...item, preview})
      } catch (error) {
        if (ticket !== epoch) return
        notice.value = file.name + ' · ' + t(error instanceof DOMException ? '读取失败，请重新选择' : (error as Error).message)
      }
    }
  } finally {
    if (ticket === epoch) busy.value = false
  }
}
async function upload() {
  if (!target.value || !pending.value || busy.value) return
  const ticket = epoch
  busy.value = true
  notice.value = ''
  try {
    await uploadMedia(target.value, items.value, () => epoch === ticket)
  } finally {
    if (ticket === epoch) busy.value = false
  }
}
</script>

<style scoped>
.media{display:grid;gap:6px;padding:10px 12px;background:var(--well);border-radius:12px;min-width:0;overflow-wrap:anywhere}
.tools,li{display:flex;align-items:center;gap:6px}
.tools{justify-content:space-between;flex-wrap:wrap}
small{font-size:12px;color:var(--muted);line-height:1.4}
.issue{color:var(--danger)}
ul{padding:0;margin:2px 0;list-style:none;max-height:min(174px,25vh);overflow:auto}
li{padding:6px 0;gap:9px}
li+li{border-top:1px solid var(--border)}
li img{width:32px;height:32px;border-radius:7px;object-fit:cover}
.meta{flex:1;min-width:0}
.meta span{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
</style>
