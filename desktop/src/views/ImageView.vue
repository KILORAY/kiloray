<template>
  <div class="page">
    <div class="page-head">
      <div class="resource-tools">
        <select v-model="hostId" :aria-label="$t('目标主机')" :disabled="pruning || !!verifying">
          <option v-for="h in store.hosts" :key="h.id" :value="h.id">{{ hostLabel(h) }}</option>
        </select>
        <select v-model="filter" class="gms-filter" :aria-label="$t('筛选 GMS')">
          <option value="all">{{ $t('全部镜像') }}</option>
          <option value="complete">{{ $t('预装 GMS') }}</option>
          <option value="partial">{{ $t('部分预装') }}</option>
          <option value="absent">{{ $t('未预装 GMS') }}</option>
          <option value="unchecked">{{ $t('GMS 未核验') }}</option>
        </select>
      </div>
      <div class="resource-tools">
        <button class="ghost" :aria-label="$t('刷新镜像列表')" :title="$t('刷新镜像列表')" :disabled="pruning || loading || busy" @click="load"><RefreshCw :size="16" /></button>
        <button class="ghost" :aria-label="$t('清理悬空镜像')" :disabled="pruning || loading || busy" @click="prune"><Trash2 :size="16" /></button>
        <button :aria-label="$t('定制镜像')" :disabled="pruning || busy" @click="customizing = true"><SlidersHorizontal :size="15" />{{ $t('定制镜像') }}</button>
        <button :aria-label="$t('导入镜像')" :disabled="pruning || busy" @click="importing = true"><Upload :size="15" />{{ $t('导入镜像') }}</button>
      </div>
    </div>
    <div v-if="importNotice" class="import-notice" role="status"><CircleCheck :size="15" />{{ importNotice }}</div>
    <section ref="catalog" class="panel-card resource-list" :aria-label="$t('镜像列表')" :aria-busy="loading">
      <div v-if="error" class="image-state" role="alert">
        {{ $t(error) }}<button class="sm" @click="load"><RefreshCw :size="14" />{{ $t('重试') }}</button>
      </div>
      <div v-else-if="!images.length" class="image-state" role="status">
        <Disc3 :size="29" />{{ loading ? $t('读取中…') : $t('暂无镜像') }}
      </div>
      <div v-else-if="!orderedImages.length" class="image-state" role="status">
        {{ $t('没有匹配的镜像') }}<button class="sm" @click="filter = 'all'">{{ $t('清除筛选') }}</button>
      </div>
      <article v-for="img in orderedImages" :key="img.name" class="image-row" :class="{ 'just-imported': img.name === importedName }">
        <div class="resource-title">
          <span class="metal-icon"><CircleCheck v-if="img.name === importedName" :aria-label="$t('已导入')" :size="19" /><Disc3 v-else :size="19" /></span>
          <div class="image-title">
            <h2>{{ img.name }}</h2>
            <span v-if="img.reference || img.repository" class="mono">{{ img.reference || img.repository }}</span>
          </div>
        </div>
        <div class="image-meta">
          <span>Android {{ img.android }}<template v-if="img.architecture"> · {{ imageArchitecture(img) }}</template></span>
          <small>{{ imageDescription(img) }}</small>
          <small v-if="renderingLabel(img)">{{ renderingLabel(img) }}</small>
        </div>
        <div class="image-action">
          <button v-if="img.arm_translation && !usableImage(img) && !img.disabled && img.reference && img.image_id &&
              supportsBridge(img.arm_translation, img.android)" class="sm" :aria-label="$t('核验 ARM64 转译')"
            :disabled="busy || pruning || loading" :aria-busy="verifying === img.name" @click="verifyArm(img)">
            <RefreshCw :size="14" />{{ verifying === img.name ? $t('核验中…') : $t('核验转译') }}
          </button>
          <span v-else-if="creationBlocker(img)" class="badge">{{ creationBlocker(img) }}</span>
          <span v-else-if="img.validated === false" class="badge warn">{{ $t('启动未验证') }}</span>
          <span v-else-if="img.validated" class="verified"><CircleCheck :size="14" />{{ $t('启动已验证') }}</span>
          <div class="resource-tools">
            <button :aria-label="$t('用此镜像新建云机')" :class="{ primary: img.name === importedName }"
              :disabled="!!creationBlocker(img) || loading || pruning || busy"
              @click="repository = img.repository">
              <Plus :size="14" />{{ $t('新建云机') }}
            </button>
          </div>
        </div>
        <ImageGmsStatus :key="target + img.name + img.reference" :image="img" :host="currentHost"
          :checking="checking === img.name" :check-error="checkErrors.get(img.name) || ''"
          :locked="loading || pruning || busy || !!img.disabled || !!img.native_runtime && !img.validated" @check="verify(img)" />
        <div v-if="translationError?.name === img.name" class="translation-error" role="alert">{{ translationError.message }}</div>
      </article>
    </section>
    <ImageImportDialog v-if="importing" :key="target" :host="currentHost" @close="importing = false" @imported="afterImport" />
    <ImageRecipeDialog v-if="customizing" :key="target" :images="images" :host="currentHost" :refresh="load" @close="customizing = false" @imported="afterImport" />
    <CreateCloudModal v-if="repository" :initial-host-id="hostId" :initial-repository="repository"
      @close="repository = undefined" @created="store.refreshAllHosts()" />
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { endpoint, hostLabel } from '@/hostIdentity'
import { computed, nextTick, ref, watch } from 'vue'
import { Upload, Trash2, CircleCheck, Disc3, Plus, RefreshCw, SlidersHorizontal } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { checkGmsImage, gmsCheckError, gmsKind, gmsLabel, imageArchitecture, imageDescription, importedProfile,
  creationBlocker, listImages, pruneImages, renderingLabel, supportsBridge, usableImage, verifyTranslation,
  type ImageImportReceipt, type ImageProfile } from '@/api/imageProfiles'
import ImageImportDialog from '@/components/ImageImportDialog.vue'
import ImageRecipeDialog from '@/components/ImageRecipeDialog.vue'
import ImageGmsStatus from '@/components/ImageGmsStatus.vue'
import CreateCloudModal from '@/components/CreateCloudModal.vue'

const store = useAppStore()
const selectedHostId = ref(store.activeHost.id)
const currentHost = computed(() => store.hosts.find(h => h.id === selectedHostId.value) || store.activeHost)
const hostId = computed({ get: () => currentHost.value.id, set: (value: string) => { selectedHostId.value = value } })
const target = computed(() => endpoint(currentHost.value))
const images = ref<ImageProfile[]>([])
const catalog = ref<HTMLElement>()
const importedName = ref('')
const importNotice = ref('')
const checking = ref('')
const verifying = ref('')
const busy = computed(() => !!checking.value || !!verifying.value)
const translationError = ref<{ name: string; message: string }>()
const checkErrors = ref(new Map<string, string>())
const filter = ref<'all' | ReturnType<typeof gmsKind>>('all')
const orderedImages = computed(() => {
  const visible = filter.value === 'all' ? images.value : images.value.filter(img => gmsKind(img) === filter.value)
  const newest = visible.find(img => img.name === importedName.value)
  return newest ? [newest, ...visible.filter(img => img !== newest)] : visible
})
const repository = ref<string>()
const loading = ref(false)
const pruning = ref(false)
const importing = ref(false)
const customizing = ref(false)
const error = ref('')
let generation = 0

async function load() {
  const token = ++generation
  const host = currentHost.value
  error.value = ''
  loading.value = true
  try {
    const result = await listImages(host)
    if (generation !== token) return
    images.value = result
    return result
  } catch (e) {
    if (generation === token) {
      images.value = []
      error.value = e instanceof Error ? e.message : '镜像列表不可用'
    }
  } finally {
    if (generation === token) loading.value = false
  }
}

async function verifyArm(image: ImageProfile) {
  if (busy.value || pruning.value || loading.value) return
  const token = generation
  verifying.value = image.name
  translationError.value = undefined
  try {
    const result = await verifyTranslation(currentHost.value, image)
    if (token === generation) Object.assign(image, result)
  } catch (e) {
    if (token === generation) translationError.value = { name: image.name, message: gmsCheckError(e) }
  } finally {
    if (token === generation) verifying.value = ''
  }
}

async function verify(image: ImageProfile, expectedId?: string) {
  if (busy.value || pruning.value || loading.value) return
  const token = generation
  const name = image.name
  checking.value = name
  checkErrors.value.delete(name)
  const imported = name === importedName.value
  if (imported) importNotice.value = t('已导入')+' · '+name+' · '+t('正在核验预装 GMS…')
  try {
    const result = await checkGmsImage(currentHost.value, { ...image, image_id: expectedId || image.image_id })
    if (token !== generation) return
    image.image_id = result.image_id
    image.gms_check = result
    if (imported) importNotice.value = t('已导入')+' · '+name+' · ' + gmsLabel(image)
    if (filter.value !== 'all' && filter.value !== gmsKind(image)) filter.value = 'all'
  } catch (e) {
    if (token !== generation) return
    checkErrors.value.set(name, gmsCheckError(e))
    if (imported) importNotice.value = t('已导入')+' · '+name+' · '+t('GMS 核验未完成')
  } finally {
    if (token === generation) checking.value = ''
  }
}

async function afterImport(name: string, receipt?: ImageImportReceipt) {
  importing.value = false
  customizing.value = false
  if (receipt && receipt.target !== target.value) {
    store.notify(t('已在原主机导入')+' · '+name, 'info')
    return
  }
  filter.value = 'all'
  importedName.value = name
  importNotice.value = receipt?.checkGms ? t('已导入')+' · '+name+' · '+t('正在读取镜像…') : ''
  await load()
  await nextTick()
  if (importedName.value !== name) return
  catalog.value?.scrollTo(0, 0)
  if (!receipt?.checkGms) return
  const image = importedProfile(images.value, name, receipt)
  if (!image) {
    importNotice.value = t('已导入')+' · '+name+' · '+t('未确认镜像标识，GMS 核验未完成')
    return
  }
  await verify(image, receipt.imageId)
}

async function prune() {
  if (pruning.value) return
  pruning.value = true
  try {
    if (await pruneImages(currentHost.value)) await load()
  } catch (e) {
    store.notify(e instanceof Error ? e.message : '清理失败', 'err')
  } finally { pruning.value = false }
}

watch([hostId, target, () => store.loaded], () => {
  generation++
  checking.value = verifying.value = importNotice.value = ''
  translationError.value = undefined
  checkErrors.value.clear()
  filter.value = 'all'
  images.value = []
  importedName.value = ''
  if (store.loaded) load()
}, { immediate: true })
watch(() => store.health[hostId.value]?.checkedAt, () => { if (!busy.value && !loading.value && !pruning.value && !importing.value && !customizing.value && !repository.value) load() })
</script>

<style scoped>
.page-head select { width:auto; max-width:min(470px, 100%); }
.page-head .gms-filter { width:auto; }
.import-notice { display:flex; align-items:center; gap:7px; overflow-wrap:anywhere; }
.resource-list { container-type:inline-size; }
.image-state { display:flex; justify-content:center; align-items:center; gap:12px; min-height:165px; color:var(--muted); }
.image-state[role=alert] { color:var(--danger); overflow-wrap:anywhere; }
.translation-error { grid-column:1/-1; overflow-wrap:anywhere; color:var(--danger); }
.image-row { padding:19px 22px; display:grid; grid-template-columns:minmax(0,1fr) minmax(178px,.45fr) minmax(210px,auto); gap:22px; align-items:center; }
.image-row + .image-row { border-top:1px solid var(--border); }
.just-imported { background:var(--card-hover); }
.image-title,.image-meta { min-width:0; display:grid; gap:3px; overflow-wrap:anywhere; }
h2 { margin:0; font-size:1.06rem; font-weight:600; }
.image-title .mono, .image-meta small { color:var(--muted); font-size:.9rem; }
.image-action,.verified { display:flex; align-items:center; justify-content:flex-end; gap:14px; }
.verified { color:var(--muted); gap:5px; font-size:.92rem; }
.image-action button { white-space:nowrap; }
@container (max-width: 775px) {
  .image-row { grid-template-columns:minmax(0,1fr) auto; gap:6px 15px; }
  .image-meta { grid-row:2; margin-left:48px; }
  .image-action { grid-column:2; grid-row:1 / span 2; flex-direction:column-reverse; gap:7px; }
}
@container (max-width: 440px) {
  .image-row { grid-template-columns:minmax(0,1fr); padding:14px; }
  .image-action { grid-column:1; grid-row:3; flex-direction:row; flex-wrap:wrap; margin-top:8px; }
}
</style>
