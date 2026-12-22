<template>
  <router-view />
  <div class="sr-only" aria-live="polite">{{ $t(store.toasts.filter(t => t.type !== 'err').at(-1)?.text ?? '') }}</div>
  <div class="toast-stack" aria-live="polite" aria-atomic="false">
    <div v-for="t in store.toasts.filter(t => t.type === 'err')" :key="t.id" class="toast" :class="t.type"><CircleAlert :size="16" />{{ $t(t.text) }}</div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, onBeforeUnmount } from 'vue'
import { CircleAlert } from 'lucide-vue-next'
import { watchSystemAppearance } from '@/composables/appearance'
import { useAppStore } from '@/stores/appStore'

const store = useAppStore()
let stopAppearance: (() => void) | undefined
onMounted(() => { stopAppearance = watchSystemAppearance(); store.init() })
onBeforeUnmount(() => stopAppearance?.())
</script>

<style scoped>
.toast-stack {
  position: fixed;
  right: 18px;
  bottom: 18px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  z-index: 9999;
  pointer-events: none;
}
.toast {
  display: flex; align-items: center; gap: 9px; max-width: min(420px, calc(100vw - 36px));
  overflow-wrap: anywhere;
  padding: 9px 14px;
  border-radius: 8px;
  background: var(--card);
  border: 1px solid var(--border-strong);
  box-shadow: var(--shadow);
  font-size: 12px;
  font-weight: 500;
}
.toast.ok { color: var(--fg); }
.toast.err { border-color: var(--danger); color: var(--danger); }
</style>
