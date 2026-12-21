<template>
  <div class="modal-backdrop" v-dialog="close" @click.self="close">
    <form class="modal" :aria-label="$t('导入镜像')" @submit.prevent="submit">
      <div class="modal-head">
        <div class="resource-title"><span class="metal-icon"><Disc3 :size="18" /></span>{{ $t('导入镜像') }}</div>
        <small>{{ hostAddress(host) }}:{{ host.port }}</small>
      </div>
      <div class="modal-body" :inert="busy">
        <div class="segmented" role="group" :aria-label="$t('镜像来源')">
          <button type="button" :aria-pressed="online" @click="showOnline"><CloudDownload :size="15" />{{ $t('在线镜像') }}</button>
          <button type="button" :aria-pressed="!online" @click="online = false"><FolderOpen :size="15" />{{ $t('本地文件') }}</button>
        </div>
        <template v-if="online">
          <div class="field">
            <label for="image-source">{{ $t('系统镜像') }}</label>
            <select id="image-source" :aria-label="$t('系统镜像')" v-model="sourceIndex" :disabled="loading" :aria-busy="loading">
              <option v-for="(source, i) in sources" :key="i" :value="i">
                {{ sourceLabel(source) }}
              </option>
              <option :value="-1">{{ loading ? $t('读取中…') : $t('自定义 Docker 引用') }}</option>
            </select>
            <small v-if="preset" class="source-meta">
              <span class="mono">{{ preset.reference }}</span>
              <span v-if="preset.compressed_bytes && Number.isSafeInteger(preset.compressed_bytes) && preset.compressed_bytes > 0"
                class="source-size" :title="$t('压缩镜像大小')">{{ Math.round(preset.compressed_bytes / 1048576) }} MiB</span>
            </small>
          </div>
          <div v-if="sourceError" class="source-error" role="alert">
            {{ $t(sourceError) }}<button type="button" class="sm" @click="showOnline">{{ $t('重试') }}</button>
          </div>
          <div v-if="!preset && !loading" class="row">
            <div class="field">
              <label for="image-reference">{{ $t('镜像引用') }}</label>
              <input id="image-reference" class="mono" v-model.trim="customReference" required maxlength="255"
                :aria-label="$t('镜像引用')" spellcheck="false" placeholder="registry.example/android:15" />
            </div>
            <div class="field version">
              <label for="pull-android">{{ $t('Android 版本') }}</label>
              <input id="pull-android" :aria-label="$t('Android 版本')" type="number" min="1" max="99" required v-model.number="customVersion" />
            </div>
          </div>
          <div class="field">
            <label for="pull-name">{{ $t('镜像配置名') }}</label>
            <input id="pull-name" :aria-label="$t('镜像配置名')" v-model.trim="onlineName" maxlength="64" :placeholder="$t('自动命名')" spellcheck="false" />
          </div>
        </template>
        <template v-else>
          <button type="button" class="file-choice" :aria-label="$t('选择 Docker 镜像文件')" @click="picker?.click()">
            <FileArchive :size="24" />
            <span>
              <strong>{{ file?.name || $t('选择 Docker 镜像文件') }}</strong>
              <small>{{ file ? (file.size / (1024 * 1024)).toFixed(1) + ' MiB' : 'TAR · TAR.GZ · TGZ · ' + limitMiB + ' MiB' }}</small>
            </span>
            <FolderOpen :size="17" />
          </button>
          <div class="field">
            <label for="image-name">{{ $t('镜像配置名') }}</label>
            <input id="image-name" :aria-label="$t('镜像配置名')" v-model.trim="name" required maxlength="64" placeholder="android16-custom" spellcheck="false" />
          </div>
          <div class="row">
            <div class="field">
              <label for="image-android">{{ $t('Android 版本') }}</label>
              <input id="image-android" :aria-label="$t('Android 版本')" type="number" min="1" max="99" required v-model.number="android" />
            </div>
            <div class="field">
              <label for="image-translation">{{ $t('ARM 转译') }}</label>
              <select id="image-translation" :aria-label="$t('ARM 转译')" v-model="translation">
                <option value="">{{ $t('无') }}</option>
                <option v-for="bridge in translationBridges" :key="bridge.id" :value="bridge.id"
                  :disabled="!supportsBridge(bridge.id, android)">{{ bridge.name }} · x86_64</option>
              </select>
            </div>
          </div>
        </template>
        <label class="gms-option">
          {{ $t('核验预装 GMS') }}
          <input v-model="checkGms" :aria-label="$t('核验预装 GMS')" type="checkbox" role="switch" />
        </label>
        <input hidden ref="picker" type="file" accept=".tar,.tar.gz,.gz,.tgz" @change="chooseFile" />
        <span role="alert" v-if="validation || error">{{ $t(validation || error) }}</span>
      </div>
      <div class="modal-foot">
        <button type="button" @click="close" :disabled="busy">{{ $t('取消') }}</button>
        <button class="primary" :disabled="!ready || busy" :aria-busy="busy">
          <LoaderCircle v-if="busy" class="loading" :size="15" />
          {{ online ? (busy ? $t('下载中…') : $t('下载并导入')) : (busy ? $t('导入中…') : $t('导入')) }}
        </button>
      </div>
    </form>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { endpoint, hostAddress } from '@/hostIdentity'
import { computed, ref, shallowRef, watch } from 'vue'
import { CloudDownload, Disc3, FileArchive, FolderOpen, LoaderCircle } from 'lucide-vue-next'
import { apiUploadFile } from '@/api/client'
import { listImages, listImageSources, pullImage, sourceLabel, supportsBridge, translationBridges,
  validPullReference, type ImageImportReceipt, type ImageSource } from '@/api/imageProfiles'
import { useAppStore } from '@/stores/appStore'
import type { HostRecord } from '@/types'

const props = defineProps<{ host: HostRecord }>()
const store = useAppStore()
const limitMiB = computed(() => store.health[props.host.id]?.image_upload_limit_mib === 4096 ? 4096 : 512)
const emit = defineEmits<{ close: []; imported: [name: string, receipt: ImageImportReceipt] }>()
const picker = ref<HTMLInputElement>()
const file = shallowRef<File>()
const name = ref('')
const android = ref<number | ''>(16)
const translation = ref('')
const checkGms = ref(false)
const busy = ref(false)
const error = ref('')
const online = ref(false)
const onlineName = ref('')
const loading = ref(false)
const sourceError = ref('')
const sources = ref<ImageSource[]>([])
const sourceIndex = ref(-1)
const preset = computed(() => sources.value[sourceIndex.value])
const customReference = ref('')
const customVersion = ref<number | ''>(16)
async function showOnline() {
  online.value = true
  if (loading.value || sources.value.length) return
  loading.value = true
  sourceError.value = ''
  try {
    sources.value = await listImageSources(props.host)
    if (sources.value.length && !customReference.value) sourceIndex.value = 0
  } catch {
    sourceError.value = '无法读取在线镜像'
  } finally {
    loading.value = false
  }
}

const validation = computed(() => {
  const selectedName = online.value ? onlineName.value : name.value
  if (selectedName && !/^[A-Za-z0-9_.][A-Za-z0-9_.-]{0,63}$/.test(selectedName)) return '配置名仅支持英文字母、数字、点、下划线和短横线'
  if (selectedName.endsWith('-')) return '配置名不能以短横线结尾'
  if (online.value) {
    if (!preset.value && customReference.value && !validPullReference(customReference.value)) return '镜像引用需要版本标签或 SHA-256 摘要'
    if (!preset.value && !/^[1-9][0-9]?$/.test(String(customVersion.value))) return 'Android 版本应为 1–99 的整数'
    return ''
  }
  if (file.value) {
    if (!file.value.size || !/\.(tar|tgz|gz)$/i.test(file.value.name)) return '请选择非空的 Docker 镜像归档'
    // The gateway caps the full multipart request, including headers and boundary.
    if (file.value.size > limitMiB.value * 1024 ** 2 - 4096) return t('导入请求上限为 {n} MiB',{n:limitMiB.value})
  }
  if (!Number.isInteger(android.value) || Number(android.value) < 1 || Number(android.value) > 99) return 'Android 版本应为 1–99 的整数'
  if (translation.value && !supportsBridge(translation.value, android.value)) {
    return translation.value === 'digitalis' ? 'Digitalis 需要 Android 16' : '转译核验支持 Android 12–17'
  }
  return ''
})
const ready = computed(() => !validation.value && (online.value
  ? !loading.value && !!(preset.value || customReference.value) : !!file.value && !!name.value))
watch([file, name, android, translation, online, onlineName, sourceIndex, customReference, customVersion], () => { error.value = '' })

let suggestedName = ''
function chooseFile(event: Event) {
  const selected = (event.target as HTMLInputElement).files?.[0]
  if (!selected) return
  file.value = selected
  const suggested = selected.name.replace(/(\.tar\.gz|\.tar|\.tgz|\.gz)$/i, '')
    .replace(/[^A-Za-z0-9_.-]+/g, '-').slice(0, 64).replace(/^-+|-+$/g, '')
  if (!name.value || name.value === suggestedName) name.value = suggested
  suggestedName = suggested
}
function close() { if (!busy.value) emit('close') }
async function submit() {
  const archive = file.value
  if (busy.value || !ready.value) return
  busy.value = true
  error.value = ''
  try {
    const host = props.host
    if (online.value) {
      const source = preset.value || { android: String(customVersion.value), reference: customReference.value }
      const result = await pullImage(host, source, onlineName.value)
      emit('imported', result.name, { target: endpoint(host), checkGms: checkGms.value,
        reference: result.reference, imageId: result.image_id })
      return
    }
    if (!archive) return
    if ((await listImages(host)).some(image => image.name === name.value)) {
      error.value = '镜像配置名已存在'
      return
    }
    const presetWarning = store.health[host.id]?.image_recipe_version !== 1 && /^KILORAY-.*\.tar\.gz$/i.test(archive.name)
      ? '\n' + t('此主机尚未确认支持镜像预设。新机的壁纸、启动器和地区设置可能无法生效。') : ''
    if (!confirm(t('将「{file}」导入「{host}」？归档中的同名 Docker 标签可能覆盖现有标签。',{file:archive.name,host:host.name}) + presetWarning)) return
    const form = new FormData()
    form.append('name', name.value)
    form.append('android', String(android.value))
    if (translation.value) form.append('arm_translation', translation.value)
    form.append('file', archive, archive.name)
    const res = await apiUploadFile(host.ip, '/v1/import_image', form, host.port, 720000)
    if (res.code !== 200) throw new Error(res.msg || '导入失败')
    if (!res.data?.imported || res.data.name !== name.value) throw new Error('主机未确认导入结果，请核对镜像列表')
    // Import has committed. Any subsequent check belongs to the catalog, never to a resubmittable upload.
    emit('imported', res.data.name, { target: endpoint(host), checkGms: checkGms.value,
      reference: res.data.reference, imageId: res.data.image_id })
  } catch (e) {
    error.value = e instanceof TypeError || e instanceof DOMException ? '无法确认导入结果，请核对镜像列表'
      : e instanceof Error ? e.message : '导入失败'
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.modal { width:min(470px, 94vw); }
small { font-size:.9rem; color:var(--muted); font-weight:400; overflow-wrap:anywhere; }
.segmented button { flex:1; padding-inline:6px; }
.source-error { display:flex; align-items:center; justify-content:space-between; }
.source-meta { display:flex; align-items:baseline; justify-content:space-between; gap:8px; }
.source-meta .mono { overflow-wrap:anywhere; }
.source-size { font-variant-numeric:tabular-nums; white-space:nowrap; }
.field.version { flex:0 0 106px; }
.file-choice { display:grid; grid-template-columns:auto 1fr auto; gap:14px; padding:18px; text-align:left; border:none; border-radius:14px; background:var(--well); }
.file-choice span { min-width:0; display:grid; gap:2px; overflow-wrap:anywhere; }
.file-choice strong { font-weight:560; }
.gms-option { display:flex; align-items:center; justify-content:space-between; cursor:pointer; }
[role=alert] { color:var(--danger); overflow-wrap:anywhere; }
.loading { animation:turn 1s linear infinite; }
@keyframes turn { to { transform: rotate(360deg); } }
</style>
