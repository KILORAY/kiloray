<template>
  <div ref="bar" class="segmented workspace-tabs" role="group" :aria-label="label" @keydown="move">
    <button v-for="item in items" :key="item.value" :data-mode="item.value" type="button" :disabled="disabled"
      :aria-pressed="modelValue === item.value" :tabindex="modelValue === item.value ? 0 : -1"
      @click="emit('update:modelValue', item.value)">
      {{ $t(item.label) }}
      <span v-if="item.count != null" class="tab-count">{{ item.count }}</span>
    </button>
  </div>
</template>

<script setup lang="ts" generic="T extends string">
import { ref } from 'vue'
const props = defineProps<{
  label: string
  items: ReadonlyArray<{ value: T; label: string; count?: number }>
  modelValue: T
  disabled?: boolean
}>()
const emit = defineEmits<{ 'update:modelValue': [value: T] }>()
const bar = ref<HTMLElement>()
function move(e: KeyboardEvent) {
  if (e.isComposing || e.altKey || e.ctrlKey || e.metaKey || props.disabled) return
  const buttons = Array.from(bar.value?.querySelectorAll('button') || [])
  const from = buttons.indexOf(e.target as HTMLButtonElement)
  if (from < 0) return
  const dest: Record<string, number> = { ArrowRight: from + 1, ArrowLeft: from - 1, Home: 0, End: buttons.length - 1 }
  if (!Object.hasOwn(dest, e.key)) return
  e.preventDefault()
  const target = buttons[(dest[e.key] + buttons.length) % buttons.length]
  target.focus()
  target.click()
}
</script>

<style scoped>
.workspace-tabs {
  width:fit-content; min-width:0; max-width:100%; flex-wrap:wrap;
  border-radius:13px; padding:3px; gap:2px; background:var(--well);
  box-shadow:inset 0 1px 2px #1614140b, 0 1px var(--rim);
}
.workspace-tabs button {
  font-size:1rem; border-radius:10px; flex:1 0 auto; gap:7px;
  min-height:30px; max-width:100%; padding:4px clamp(9px,1.12vw,17px);
}
.workspace-tabs button:not([aria-pressed=true]):hover:not(:disabled) { background:var(--well); color:var(--fg); }
.workspace-tabs button[aria-pressed=true] { font-weight:600; background:var(--cap); color:var(--fg); box-shadow:var(--lift); }
.tab-count { font-size:.86rem; font-weight:500; font-variant-numeric:tabular-nums; color:var(--muted); }
@media (prefers-contrast:more) {
  .workspace-tabs button[aria-pressed=true] { background:var(--accent); color:var(--accent-fg); }
  .tab-count { color:inherit; }
}
</style>
