<template>
  <button ref="button" class="feedback-button" :disabled="disabled || pending" :aria-busy="pending"
    :data-feedback="pending ? 'pending' : confirmed ? 'confirmed' : undefined"
    :aria-description="pending ? $t('处理中') : confirmed ? $t('已完成') : undefined" @click="invoke">
    <span class="feedback-face"><slot /></span>
    <LoaderCircle v-if="pending" class="feedback-mark activity-spin" aria-hidden="true" :size="16" />
    <Check v-else-if="confirmed" class="feedback-mark" aria-hidden="true" :size="17" />
  </button>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Check, LoaderCircle } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'

// A finished request alone is not confirmation. Only explicit true or a new
// receipt triggers a check mark. Cancelled pickers and failed requests stay idle.
const props = defineProps<{
  disabled?: boolean
  busy?: boolean
  receipt?: number
  run?: () => Promise<boolean | void>
}>()
const button = ref<HTMLButtonElement>()
defineExpose({ click: () => button.value?.click() })
const store = useAppStore()
const running = ref(false)
const confirmed = ref(false)
const pending = computed(() => props.busy || running.value)
let timer: number | undefined
let mounted = true
function reset() {
  clearTimeout(timer)
  confirmed.value = false
}
function confirmAction() {
  if (!mounted) return
  reset()
  confirmed.value = true
  timer = window.setTimeout(reset, 1400)
}
watch(() => props.receipt, value => { if (value) confirmAction(); else reset() })
watch(pending, value => { if (value) reset() })
onBeforeUnmount(() => { mounted = false; reset() })
async function invoke() {
  if (!props.run || pending.value || props.disabled) return
  running.value = true
  try {
    if (await props.run() === true) confirmAction()
  } catch (error) {
    store.notify(error instanceof Error ? error.message : '操作未完成，请重试', 'err')
  } finally { running.value = false }
}
</script>

<style scoped>
.feedback-button { position:relative; }
.feedback-face { display:inline-flex; align-items:center; justify-content:inherit; gap:inherit; min-width:0; }
.feedback-button[data-feedback] .feedback-face { opacity:0; }
.feedback-button .feedback-mark { position:absolute; inset:0; margin:auto; pointer-events:none; stroke-width:2; }
.feedback-button[data-feedback=confirmed]:disabled,
.feedback-button[aria-busy=true] { opacity:1; }
.feedback-button[aria-busy=true] { cursor:progress; }
</style>
