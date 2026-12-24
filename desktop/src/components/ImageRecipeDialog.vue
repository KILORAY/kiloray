<template>
  <div v-dialog="close" class="modal-backdrop" @click.self="close">
    <div ref="dialog" class="modal recipe-dialog" :aria-label="$t('镜像构建包')" :aria-busy="busy">
      <div class="modal-head">
        <div class="resource-title">
          <span class="metal-icon"><Layers :size="19" /></span>
          <div class="recipe-host">{{ $t('定制镜像') }}<small :aria-label="$t('打包主机')">{{ hostLabel(host) }}</small></div>
        </div>
        <div class="resource-tools">
          <button class="ghost sm" :aria-label="$t('打开配方')" :disabled="busy" @click="openKit('json')"><File :size="15" />{{ $t('打开配方') }}</button>
          <button class="ghost sm" :aria-label="$t('打开构建包')" :disabled="busy" @click="openKit()"><FolderOpen :size="15" />{{ $t('打开构建包') }}</button>
          <button class="ghost" :aria-label="$t('关闭')" :disabled="busy" @click="close"><X :size="16" /></button>
        </div>
      </div>

      <div role="tablist" :aria-label="$t('定制内容')" class="recipe-tabs" :inert="busy" @keydown="navigate">
        <button v-for="({ label, icon }, i) in tabs" :id="'recipe-tab-' + i" :key="label" role="tab"
          :aria-controls="'recipe-panel-' + i" :aria-selected="active === i" :tabindex="active === i ? 0 : -1"
          :aria-label="$t(label)" class="ghost" @click="activate(i)">
          <component :is="icon" :size="15" />{{ $t(label) }}
          <span v-if="i === 1 && apps.length">{{ apps.length }}</span>
          <span v-if="i === 3 && overlays.length">{{ overlays.length }}</span>
        </button>
      </div>

      <div ref="body" class="modal-body" :inert="busy">
        <section id="recipe-panel-0" v-show="active === 0" role="tabpanel" aria-labelledby="recipe-tab-0">
          <div class="field">
            <label for="recipe-base">{{ $t('基础镜像') }}</label>
            <select id="recipe-base" v-model="selected" :aria-label="$t('基础镜像')">
              <option v-for="p in profiles" :key="p.key" :value="p.key">{{ p.label }} · {{ p.reference }}</option>
              <option value="custom">{{ $t('自定义 Docker 引用') }}</option>
            </select>
          </div>
          <div v-if="!profile" class="field">
            <label for="recipe-ref">{{ $t('基础镜像引用') }}</label>
            <input id="recipe-ref" v-model.trim="customBase" class="mono" :aria-label="$t('基础镜像引用')" maxlength="255" spellcheck="false" placeholder="redroid/redroid:16.0.0_64only-latest" />
          </div>
          <label v-if="canIncludeGms" class="mode gms-mode">
            <span>{{ $t('加入 Google 服务') }}<small>{{ $t('主机下载 MindTheGapps · 约 500 MiB · 仅限授权测试') }}</small>
              <small v-if="profile?.architecture === 'amd64'">{{ $t('使用原生 x86_64 组件。打包后请重新核验 ARM 转译。') }}</small></span>
            <input v-model="includeGms" :aria-label="$t('加入 Google 服务')" type="checkbox" role="switch" />
          </label>
          <label v-if="!includeGms && (profile?.imported || requireGms)" class="mode gms-mode">
            <span>{{ $t('核验预装 GMS') }}<small v-if="requireGms">{{ $t('Play 服务、服务框架与商店 · 系统 APK') }}</small></span>
            <input v-model="requireGms" :aria-label="$t('核验预装 GMS')" type="checkbox" role="switch" />
          </label>
          <label class="mode gms-mode">
            <span>{{ $t('内置 Play Integrity 认证层') }}<small>{{ $t('Android 8.1–16 全版本通用 · 自动集成 Keybox / PIF / TrickyStore') }}</small></span>
            <input v-model="includeAttestation" :aria-label="$t('内置 Play Integrity 认证层')" type="checkbox" role="switch" />
          </label>
          <div class="row">
            <div class="field">
              <label for="recipe-android">{{ $t('Android 版本') }}</label>
              <input id="recipe-android" v-model.number="android" type="number" :aria-label="$t('Android 版本')" min="1" max="99" :disabled="!!profile" />
            </div>
            <div class="field">
              <label for="recipe-arch">{{ $t('系统架构') }}</label>
              <select id="recipe-arch" v-model="architecture" :aria-label="$t('系统架构')" :disabled="!!profile">
                <option value="arm64">ARM64</option>
                <option value="amd64">x86_64 · AMD64</option>
              </select>
            </div>
          </div>
          <div class="field">
            <label for="recipe-tag">{{ $t('新镜像标签') }}</label>
            <input id="recipe-tag" v-model.trim="tag" class="mono" :aria-label="$t('新镜像标签')" maxlength="255" placeholder="kiloray/studio:v1" spellcheck="false" />
          </div>
          <div class="row">
            <div class="field">
              <label for="recipe-locale">{{ $t('语言') }}</label>
              <input id="recipe-locale" v-model.trim="locale" :aria-label="$t('语言')" list="recipe-languages" spellcheck="false" :placeholder="$t('默认')" />
              <datalist id="recipe-languages"><option value="zh">{{ $t('中文') }}</option><option value="en">{{ $t('英语') }}</option><option value="ja">{{ $t('日语') }}</option><option value="ko">{{ $t('韩语') }}</option><option value="de">{{ $t('德语') }}</option><option value="fr">{{ $t('法语') }}</option></datalist>
            </div>
            <div class="field">
              <label for="recipe-country">{{ $t('地区') }}</label>
              <input id="recipe-country" v-model.trim="country" :aria-label="$t('地区')" list="recipe-countries" spellcheck="false" :placeholder="$t('默认')" />
              <datalist id="recipe-countries"><option value="CN">{{ $t('中国') }}</option><option value="US">{{ $t('美国') }}</option><option value="JP">{{ $t('日本') }}</option><option value="KR">{{ $t('韩国') }}</option><option value="DE">{{ $t('德国') }}</option><option value="FR">{{ $t('法国') }}</option></datalist>
            </div>
            <div class="field zone">
              <label for="recipe-zone">{{ $t('时区') }}</label>
              <input id="recipe-zone" v-model.trim="timezone" :aria-label="$t('时区')" list="recipe-zones" spellcheck="false" :placeholder="$t('默认')" />
              <datalist id="recipe-zones"><option v-for="zone in zones" :key="zone" :value="zone" /></datalist>
            </div>
          </div>
        </section>

        <section id="recipe-panel-1" v-show="active === 1" role="tabpanel" aria-labelledby="recipe-tab-1">
          <button class="pick" :aria-label="$t('添加 APK')" :disabled="apps.length >= 32" @click="pick('apk')">
            <span class="metal-icon"><PackagePlus :size="18" /></span>
            <span><strong>{{ $t('添加 APK') }}</strong><small>{{ $t('普通应用 · 每个最多 1 GiB ·') }} {{ apps.length }} / 32</small></span>
            <Plus :size="17" />
          </button>
          <ul v-if="apps.length" class="files">
            <li v-for="(app, i) in apps" :key="app.id" class="file-line">
              <Package :size="16" /><span class="filename">{{ app.name }}</span><small>{{ formatSize(app.size) }}</small>
              <button class="ghost" :aria-label="$t('移除') + ' ' + app.name" @click="apps.splice(i, 1)"><MinusCircle :size="16" /></button>
            </li>
          </ul>
        </section>

        <section id="recipe-panel-2" v-show="active === 2" role="tabpanel" aria-labelledby="recipe-tab-2">
          <div class="wallpaper">
            <button class="pick" :aria-label="$t('选择壁纸')" @click="pick('wallpaper')">
              <span class="metal-icon"><ImageIcon :size="18" /></span>
              <span><strong>{{ wallpaper?.name || $t('选择壁纸') }}</strong><small>{{ wallpaper ? formatSize(wallpaper.size) : $t('PNG 或 JPEG · 最多 8 MiB') }}</small></span>
              <FolderOpen :size="17" />
            </button>
            <button v-if="wallpaper" class="ghost" :aria-label="$t('移除壁纸')" @click="wallpaper = undefined"><MinusCircle :size="16" /></button>
          </div>
          <div class="field">
            <label for="recipe-launcher">{{ $t('桌面启动器 · 应用包名或组件') }}</label>
            <input id="recipe-launcher" v-model.trim="launcher" :aria-label="$t('桌面启动器')" class="mono" spellcheck="false" placeholder="com.example.launcher" />
          </div>
        </section>

        <section id="recipe-panel-3" v-show="active === 3" role="tabpanel" aria-labelledby="recipe-tab-3">
          <button class="pick" :aria-label="$t('添加系统文件')" :disabled="overlays.length >= 32" @click="pick('overlay')">
            <span class="metal-icon"><FilePlus2 :size="18" /></span>
            <span><strong>{{ $t('添加系统文件') }}</strong><small>{{ $t('Android 用户空间 · 每个最多 256 MiB ·') }} {{ overlays.length }} / 32</small></span>
            <Plus :size="17" />
          </button>
          <ul v-if="overlays.length" class="files">
            <li v-for="(entry, i) in overlays" :key="entry.file.id">
              <div class="file-line">
                <File :size="16" /><span class="filename">{{ entry.file.name }}</span><small>{{ formatSize(entry.file.size) }}</small>
                <button class="ghost" :aria-label="$t('移除') + ' ' + entry.file.name" @click="overlays.splice(i, 1)"><MinusCircle :size="16" /></button>
              </div>
              <div class="overlay">
                <div class="field">
                  <label :for="'recipe-target-' + i">{{ $t('目标路径 · /system 或 /vendor') }}</label>
                  <input :id="'recipe-target-' + i" v-model.trim="entry.target" :list="'recipe-paths-' + i"
                    :aria-label="$t('目标路径')" class="mono" spellcheck="false" placeholder="/vendor/etc/init/example.rc" />
                  <datalist :id="'recipe-paths-' + i"><option v-for="path in targetPaths(entry.file.name)" :key="path" :value="path" /></datalist>
                </div>
                <label class="mode">{{ $t('可执行') }}<input v-model="entry.executable" :aria-label="$t('可执行')" type="checkbox" role="switch" /></label>
              </div>
            </li>
          </ul>
        </section>
      </div>

      <div class="modal-foot">
        <span v-if="error" class="issue" role="alert">{{ $t(error) }}</span>
        <button v-else-if="invalid" class="ghost issue" :disabled="busy" @click="activate(invalid.tab)">{{ $t(invalid.text) }}</button>
        <span v-else-if="!busy && buildBlocked" class="issue unavailable" role="status">{{ $t(buildBlocked) }}</span>
        <div v-if="stage" class="progress" role="status" :data-stage="stage">
          <LoaderCircle class="spin" :size="16" />{{ $t(stages[stage]) }}
        </div>
        <button v-else-if="!verifyGms" class="export" :aria-label="$t('导出构建包')" :disabled="busy || !!invalid || !changed" @click="save">
          <FolderOutput :size="15" />{{ $t('导出构建包') }}
        </button>
        <button :disabled="busy" @click="close">{{ $t('取消') }}</button>
        <button v-if="canImportBase" class="primary" :disabled="busy"
          :aria-busy="downloading" :aria-label="$t('下载并导入')" @click="importBase">
          <LoaderCircle v-if="downloading" class="spin" :size="15" />
          <PackagePlus v-else :size="15" />{{ downloading ? $t('下载中…') : $t('下载并导入') }}
        </button>
        <button v-else class="primary" :aria-label="$t('打包并导入')" :disabled="busy || !!invalid || !!buildBlocked" @click="build">
          <PackagePlus :size="15" />{{ $t('打包并导入') }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { hostLabel } from '@/hostIdentity'
import { computed, nextTick, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import {
  Disc3, File, FilePlus2, Files, FolderOpen, FolderOutput, Image as ImageIcon, Layers,
  LoaderCircle, MinusCircle, Package, PackagePlus, Plus, X
} from 'lucide-vue-next'
import { imageArchitecture, imageOption, importRecipeBase, pinnedRecipeBase, usableImage, type ImageProfile } from '@/api/imageProfiles'
import { useAppStore } from '@/stores/appStore'
import type { HostRecord, ImageBuildStage, ImageRecipe, RecipeFile } from '@/types'

const props = defineProps<{ images: ImageProfile[]; host: HostRecord; refresh: () => Promise<ImageProfile[] | undefined> }>()
const emit = defineEmits<{ close: []; imported: [name: string] }>()
const store = useAppStore()
const tabs = [
  { label: '基础系统', icon: Disc3 }, { label: '预装应用', icon: Package },
  { label: '桌面', icon: ImageIcon }, { label: '系统文件', icon: Files }
]
const active = ref(0)
const dialog = ref<HTMLElement>()
const body = ref<HTMLElement>()
const busy = ref(false)
const error = ref('')
const stages: Record<ImageBuildStage, string> = {
  preparing: '校验文件…', uploading: '上传到主机…', building: '打包并导入…', verifying: '核对镜像…'
}
const stage = ref<ImageBuildStage>()
onBeforeRouteLeave(() => !busy.value)
function guardBuild(event: BeforeUnloadEvent) {
  event.preventDefault()
  event.returnValue = false
}

function activate(i: number) {
  active.value = i
  nextTick(() => {
    body.value?.scrollTo(0, 0)
    document.getElementById('recipe-tab-' + i)?.focus()
  })
}
function navigate(event: KeyboardEvent) {
  const i = active.value
  const dest: Record<string, number> = { ArrowLeft: (i + 3) % 4, ArrowRight: (i + 1) % 4, Home: 0, End: 3 }
  if (Object.hasOwn(dest, event.key)) {
    event.preventDefault()
    activate(dest[event.key])
  }
}
function close() { if (!busy.value) emit('close') }

const profiles = computed(() => props.images.flatMap(image => {
  const arch = imageArchitecture(image)
  const architecture = arch === 'arm64' ? 'arm64' as const : arch === 'x86_64' ? 'amd64' as const : null
  // repository is a gateway alias. Docker FROM requires the actual reference.
  const reference = image.reference?.trim()
  const version = Number(image.android)
  if (!reference || !usableImage(image) || !architecture || !Number.isInteger(version) || version < 1 || version > 99) return []
  return [{ name: image.name, label: imageOption(image), key: 'profile:' + image.name, reference, version, architecture, imported: image.imported,
    native: image.native_runtime, bridge: image.arm_translation }]
}))
const selected = ref(profiles.value[0]?.key || 'custom')
const profile = computed(() => profiles.value.find(image => image.key === selected.value))
const customBase = ref('')
const base = computed(() => profile.value?.reference || customBase.value)
const android = ref(16)
const architecture = ref<ImageRecipe['architecture']>('arm64')
const requireGms = ref(false)
const includeGms = ref(false)
const includeAttestation = ref(false)
const verifyGms = computed(() => includeGms.value || requireGms.value)
const canIncludeGms = computed(() => {
  const p = profile.value
  const health = store.health[props.host.id]
  if (!p || p.native || p.version !== 16 || health?.gms_bundle_version !== 1) return false
  if (p.architecture === 'amd64') return p.bridge === 'digitalis' && p.reference === health.gms_x86_base
  return !p.imported && p.reference === 'redroid/redroid:16.0.0_64only-latest'
})
watch([selected, () => props.host.ip, () => props.host.port], () => {
  includeGms.value = requireGms.value = false
}, { flush: 'sync' })
watch(canIncludeGms, allowed => { if (!allowed) includeGms.value = false })
watch(profile, value => {
  if (value) {
    android.value = value.version
    architecture.value = value.architecture
  }
}, { immediate: true })
function nextTag(prefix = 'kiloray/studio:v') {
  const taken = new Set(props.images.map(image => image.reference))
  let version = 1
  while (taken.has(prefix + version)) version++
  return prefix + version
}
const initialTag = nextTag()
const gmsTag = nextTag('kiloray/studio-gms:v')
const tag = ref(initialTag)
watch(verifyGms, enabled => {
  if (tag.value === (enabled ? initialTag : gmsTag)) tag.value = enabled ? gmsTag : initialTag
})
const locale = ref('')
const country = ref('')
const timezone = ref('')
const zones = ['UTC', ...Intl.supportedValuesOf('timeZone')]
const apps = ref<RecipeFile[]>([])
const wallpaper = ref<RecipeFile>()
const launcher = ref('')
const overlays = ref<Array<{ file: RecipeFile; target: string; executable: boolean }>>([])
const reopened = ref(false)
const changed = computed(() => verifyGms.value || reopened.value || apps.value.length || wallpaper.value || launcher.value || locale.value || country.value || timezone.value || overlays.value.length)
const missingBase = computed(() => reopened.value && !profile.value && pinnedRecipeBase(customBase.value))
const downloading = ref(false)
const hostBlocker = computed(() => {
  const health = store.health[props.host.id]
  if (!health) return '正在检查主机…'
  if (!health.online) return '请连接目标主机后再打包'
  if (health.docker_status === false) return '请先启动主机的容器服务'
  if (health.image_build_version !== 1) return '请更新主机服务以启用打包，或导出构建包'
  if (!window.kilorayDesktop?.buildImageRecipe || !window.kilorayDesktop?.onImageBuildProgress) return '请使用新版桌面客户端打包'
  if (missingBase.value && health.architecture && imageArchitecture(health) !== imageArchitecture({ architecture: architecture.value })) {
    return '配方与主机架构不符，请更换主机或配方'
  }
  return ''
})
const canImportBase = computed(() => missingBase.value && !hostBlocker.value)
const buildBlocked = computed(() => {
  if (hostBlocker.value) return hostBlocker.value
  if (missingBase.value) return '请先导入配方指定的基础镜像'
  if (!profile.value) return '请从主机镜像列表选择基础镜像，或导出构建包'
  if (props.images.some(image => image.reference === tag.value)) return '标签已存在，请使用新的版本号'
  return ''
})

function formatSize(size: number) {
  return size >= 1048576 ? (size / 1048576).toFixed(1) + ' MiB' : Math.ceil(size / 1024) + ' KiB'
}
function targetPaths(name: string) {
  const directories = name.endsWith('.rc') ? ['/vendor/etc/init/', '/system/etc/init/'] :
    name.endsWith('.so') ? ['/vendor/lib64/hw/', '/vendor/lib/hw/'] :
    ['/vendor/bin/hw/', '/vendor/bin/', '/system/bin/', '/vendor/etc/', '/system/etc/']
  return directories.map(dir => dir + name)
}
function validTarget(path: string) {
  if (path.length > 512 || !path.startsWith('/') || path.startsWith('/system/etc/kiloray/')) return false
  if (!path.slice(1).split('/').every(part => /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}$/.test(part))) return false
  return /^\/(system|vendor)\/(bin\/.+|etc\/init\/.+\.rc|etc\/.+\.(xml|conf|cfg|json|ini|prop|txt|pb|toml|yaml|yml))$/.test(path)
    || /^\/vendor\/lib(?:64)?\/hw\/[^/]+\.so$/.test(path)
}
const repository = /^(?:[a-z0-9.-]+:[0-9]+\/)?[a-z0-9]+(?:(?:[._]|__|-+|\/)[a-z0-9]+)*$/
function validReference(ref: string, output: boolean) {
  const suffix = output ? /:[a-z0-9_][a-z0-9_.-]{0,127}$/ : /(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[a-f0-9]{64})?$/
  return suffix.test(ref) && repository.test(ref.replace(suffix, ''))
}
const invalid = computed(() => {
  if (includeGms.value && !canIncludeGms.value) return { tab: 0, text: '当前主机或基础镜像不支持加入 Google 服务' }
  if (!includeGms.value && requireGms.value && !profile.value?.imported) return { tab: 0, text: '请选择自行导入的含 GMS 的完整基础镜像' }
  if (!validReference(base.value, false)) return { tab: 0, text: '基础镜像引用无效' }
  if (!Number.isInteger(android.value) || android.value < 1 || android.value > 99) return { tab: 0, text: 'Android 版本应为 1–99 的整数' }
  if (!validReference(tag.value, true)) return { tab: 0, text: '新镜像需要小写名称和版本标签' }
  const original = base.value.split('@')[0]
  if (tag.value === original || tag.value === original + ':latest') return { tab: 0, text: '新标签与基础镜像重复' }
  if (locale.value && !/^[a-zA-Z]{2,3}(?:[-_][a-zA-Z0-9]{2,8})*$/.test(locale.value)) return { tab: 0, text: '语言代码无效' }
  if (country.value && !/^[a-zA-Z]{2}$/.test(country.value)) return { tab: 0, text: '地区代码需为两个字母' }
  const region = locale.value.match(/[-_]([a-zA-Z]{2})$/)?.[1]
  if (region && country.value && region.toUpperCase() !== country.value.toUpperCase()) return { tab: 0, text: '语言和地区的区域代码不一致' }
  if (timezone.value) {
    try { new Intl.DateTimeFormat('en', { timeZone: timezone.value }) }
    catch { return { tab: 0, text: '时区无效' } }
  }
  if (launcher.value && !/^[A-Za-z]\w*(?:\.[A-Za-z]\w*)+(?:\/\.?[A-Za-z_][A-Za-z0-9_.$]*)?$/.test(launcher.value)) {
    return { tab: 2, text: '启动器包名或组件格式无效' }
  }
  const targets = new Set<string>()
  for (const [i, item] of overlays.value.entries()) {
    if (!validTarget(item.target)) return { tab: 3, text: t('文件 {n} 需要有效的系统目标路径',{n:i+1}) }
    if ([...targets].some(path => path === item.target || path.startsWith(item.target + '/') || item.target.startsWith(path + '/'))) {
      return { tab: 3, text: '系统文件目标路径冲突' }
    }
    targets.add(item.target)
  }
  return null
})

watch([selected, base, android, architecture, tag, includeGms, requireGms, apps, wallpaper, launcher, locale, country, timezone, overlays], () => {
  error.value = ''
}, { deep: true })
function problem(e: unknown) {
  return e instanceof Error ? e.message.replace(/^Error invoking remote method '[^']+': (?:Error: )?/, '') : '操作未完成'
}
async function openKit(mode?: 'json') {
  if (busy.value) return
  if ((changed.value || selected.value !== (profiles.value[0]?.key || 'custom') || customBase.value ||
    tag.value !== initialTag || (!profile.value && (android.value !== 16 || architecture.value !== 'arm64'))) &&
    !confirm(t('打开其他构建包会替换当前编辑内容，继续吗？'))) return
  busy.value = true
  error.value = ''
  try {
    if (!window.kilorayDesktop?.openImageRecipe) throw Error('当前客户端无法打开构建包')
    const kit = await window.kilorayDesktop.openImageRecipe(mode)
    if (!kit) return
    const { recipe, files } = kit
    const byId = new Map(files.map(file => [file.id, file]))
    const asset = (id: string) => {
      const file = byId.get(id)
      if (!file) throw Error('构建包缺少文件')
      return file
    }
    const nextApps = recipe.apps.map(asset)
    const nextWallpaper = recipe.wallpaper ? asset(recipe.wallpaper) : undefined
    const nextOverlays = recipe.overlays.map(({ id, target, executable }) => ({ file: asset(id), target, executable }))
    const match = profiles.value.find(p => p.reference === recipe.base &&
      p.version === recipe.android && p.architecture === recipe.architecture)
    selected.value = match?.key || 'custom'
    includeGms.value = false
    requireGms.value = recipe.require_gms === true
    includeAttestation.value = recipe.include_attestation === true
    customBase.value = recipe.base
    android.value = recipe.android
    architecture.value = recipe.architecture
    // A standalone recipe is a new image. Only reopen kits as a subsequent version.
    tag.value = mode === 'json' ? recipe.tag : /:v\d+$/.test(recipe.tag)
      ? recipe.tag.replace(/\d+$/, n => String(BigInt(n) + BigInt(1))) : recipe.tag + '-next'
    locale.value = recipe.locale || ''
    country.value = recipe.country || ''
    timezone.value = recipe.timezone || ''
    launcher.value = recipe.launcher || ''
    apps.value = nextApps
    wallpaper.value = nextWallpaper
    overlays.value = nextOverlays
    reopened.value = true
    activate(0)
  } catch (e) { error.value = problem(e) }
  finally { busy.value = false }
}
async function importBase() {
  if (busy.value || !canImportBase.value) return
  busy.value = downloading.value = true
  error.value = ''
  window.addEventListener('beforeunload', guardBuild)
  try {
    const requested = recipe()
    const name = await importRecipeBase(props.host, requested, props.refresh)
    selected.value = 'profile:' + name
    requireGms.value = requested.require_gms === true
  } catch (e) { error.value = problem(e) }
  finally {
    window.removeEventListener('beforeunload', guardBuild)
    busy.value = downloading.value = false
  }
}
async function pick(kind: 'apk' | 'wallpaper' | 'overlay') {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (!window.kilorayDesktop?.pickRecipeFiles) throw Error('当前客户端无法选择文件')
    const files = await window.kilorayDesktop.pickRecipeFiles(kind)
    if (!files.length) return
    if (kind === 'wallpaper') {
      const file = files[0]
      if (!/\.(jpe?g|png)$/i.test(file.name) || !file.size || file.size > 8 * 1024 ** 2) throw Error('壁纸需为 8 MiB 以内的 PNG 或 JPEG 文件')
      wallpaper.value = file
      return
    }
    const existing = kind === 'apk' ? apps.value : overlays.value.map(entry => entry.file)
    const extra = files.filter(file => !existing.some(item => item.id === file.id))
    if (existing.length + extra.length > 32) throw Error('同类文件最多 32 个')
    if (kind === 'apk') {
      if (extra.some(file => !/\.apk$/i.test(file.name) || !file.size || file.size > 1024 ** 3)) throw Error('请选择 1 GiB 以内的 APK 文件')
      apps.value.push(...extra)
    } else {
      if (extra.some(file => !file.size || file.size > 256 * 1024 ** 2)) throw Error('系统文件需在 256 MiB 以内')
      overlays.value.push(...extra.map(file => ({ file, target: '', executable: false })))
    }
  } catch (e) { error.value = problem(e) }
  finally { busy.value = false }
}
function recipe(): ImageRecipe {
  return {
    base: base.value, tag: tag.value, architecture: architecture.value, android: android.value,
    ...(verifyGms.value && { require_gms: true }),
    ...(includeGms.value && { include_gms: true }),
    ...(includeAttestation.value && { include_attestation: true }),
    apps: apps.value.map(file => file.id),
    overlays: overlays.value.map(({ file, target, executable }) => ({ id: file.id, target, executable })),
    ...(wallpaper.value && { wallpaper: wallpaper.value.id }),
    ...(launcher.value && { launcher: launcher.value }),
    ...(locale.value && { locale: locale.value.replace('_', '-') }),
    ...(country.value && { country: country.value.toUpperCase() }),
    ...(timezone.value && { timezone: timezone.value })
  }
}
async function build() {
  if (busy.value || invalid.value || buildBlocked.value || !window.kilorayDesktop) return
  const { ip, port } = props.host
  const payload = recipe()
  busy.value = true
  error.value = ''
  stage.value = 'preparing'
  dialog.value?.focus()
  let unsubscribe: (() => void) | undefined
  window.addEventListener('beforeunload', guardBuild)
  try {
    unsubscribe = window.kilorayDesktop.onImageBuildProgress(next => { stage.value = next })
    const result = await window.kilorayDesktop.buildImageRecipe(payload, { ip, port })
    if (!result?.imported || !result.image_id || !result.name || result.reference !== payload.tag) {
      throw Error('主机未确认导入结果，请核对镜像列表')
    }
    emit('imported', result.name)
  } catch (e) { error.value = problem(e) }
  finally {
    window.removeEventListener('beforeunload', guardBuild)
    stage.value = undefined
    busy.value = false
    unsubscribe?.()
  }
}
async function save() {
  if (busy.value || invalid.value || !changed.value || verifyGms.value) return
  busy.value = true
  error.value = ''
  try {
    if (!window.kilorayDesktop?.exportImageRecipe) throw Error('当前客户端无法导出构建包')
    const result = await window.kilorayDesktop.exportImageRecipe(recipe())
    if (result.saved) emit('close')
  } catch (e) { error.value = problem(e) }
  finally { busy.value = false }
}
</script>

<style scoped>
.recipe-dialog { width:min(650px,94vw); }
.recipe-host { min-width:0; }
.recipe-host small { display:block; margin-top:3px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.modal-head .resource-tools { flex:none; }
.recipe-tabs { margin:0 24px 20px; display:flex; flex:none; background:var(--well); border-radius:13px; padding:3px; gap:2px; }
.recipe-tabs button { flex:1; min-width:0; padding:6px 3px; font-size:.96rem; border-radius:10px; color:var(--muted); }
.recipe-tabs button[aria-selected=true] { background:var(--raised); color:var(--fg); box-shadow:var(--lift); font-weight:600; }
.recipe-tabs span { font-variant-numeric:tabular-nums; color:var(--muted); font-size:.85rem; }
.modal-body { min-height:min(285px, 44dvh); }
section { display:grid; gap:16px; }
.row .zone { flex:1.55; }
.field select { text-overflow:ellipsis; }
.pick { display:grid; grid-template-columns:auto minmax(0,1fr) auto; align-items:center; gap:14px; padding:16px; border:none; border-radius:15px; background:var(--well); text-align:left; }
.pick strong { display:block; font-weight:560; overflow-wrap:anywhere; }
small { color:var(--muted); font-size:.9rem; font-weight:400; }
.wallpaper, .file-line, .overlay, .mode { display:flex; align-items:center; gap:12px; }
.wallpaper .pick, .overlay .field, .filename { flex:1; min-width:0; }
.files { padding:0; margin:0; list-style:none; }
.files li { padding:6px 0; }
.files li + li { border-top:1px solid var(--border); }
.filename { overflow-wrap:anywhere; }
.overlay { align-items:end; flex-wrap:wrap; margin:4px 0 12px; }
.mode { padding:6px 0; font-size:.93rem; }
.gms-mode { justify-content:space-between; padding:9px 12px; border-radius:12px; background:var(--well); cursor:pointer; }
.gms-mode small { display:block; margin-top:2px; }
.modal-foot { align-items:center; flex-wrap:wrap; }
.progress, .export { margin-right:auto; }
.progress { display:flex; align-items:center; gap:9px; font-weight:520; }
.issue { flex:0 0 100%; font-size:.92rem; color:var(--danger); overflow-wrap:anywhere; max-height:6em; overflow-y:auto; }
.unavailable { color:var(--muted); }
.spin { animation:spin 1s linear infinite; }
@keyframes spin { to { transform:rotate(1turn) } }
@media(max-width:600px) {
  .recipe-tabs { margin:0 14px 14px; }
  .recipe-tabs svg { display:none; }
  .issue { max-width:100%; width:100%; }
}
</style>
