<template>
  <div class="modal-backdrop task-overlay no-drag" v-dialog="close" @click.self="close">
    <section class="modal task-drawer" id="task-center" :aria-label="$t('任务中心')">
      <header class="drawer-head">
        <h2>{{ $t('任务中心') }}</h2>
        <span v-if="taskCenter.tasks.length" class="count">{{ taskCenter.tasks.length }}</span>
        <button ref="closeButton" class="ghost icon-btn" :aria-label="$t('关闭')" @click="close"><X :size="17" /></button>
      </header>

      <div v-if="!taskCenter.tasks.length" class="resource-empty" role="status">
        <span class="metal-icon" aria-hidden="true"><ListChecks :size="28" /></span>
        <strong>{{ $t('暂无后台任务') }}</strong>
      </div>
      <ul v-else class="task-list">
        <li v-for="task in taskCenter.tasks" :key="task.id" class="task-row" :class="task.status">
          <component :is="states[task.status].icon" class="state-icon" :size="18" aria-hidden="true" />
          <div class="task-content">
            <div class="task-top">
              <strong>{{ task.title }}</strong>
              <span v-if="task.total > 0" class="fraction">{{ task.completed }} / {{ task.total }}</span>
            </div>
            <div class="task-meta">
              <span class="state" role="status">{{ $t(states[task.status].label) }}</span>
              <span v-if="task.hostIp" class="host">{{ task.hostIp }}</span>
            </div>
            <progress v-if="task.status === 'running'" :aria-label="task.title"
              :max="Math.max(1, task.total)" :value="task.completed > 0 && task.completed < task.total ? task.completed : undefined" />
            <p v-if="task.message && task.message !== $t(states[task.status].label)" class="message">{{ task.message }}</p>
            <button v-if="canRetry(task)" class="sm retry" :aria-label="$t('重试') + ' ' + task.title" @click="onRetry(task.id)">
              <RotateCcw :size="13" aria-hidden="true" />{{ $t('重试') }}
            </button>
          </div>
          <button v-if="task.status !== 'running'" class="ghost icon-btn remove" :title="$t('移除')"
            :aria-label="$t('移出清单 {name}', { name: task.title })" @click="remove(task.id)">
            <X :size="14" />
          </button>
        </li>
      </ul>

      <footer v-if="hasCompleted || undo" class="drawer-foot">
        <button v-if="hasCompleted" class="ghost sm" @click="remove()">{{ $t('清空已完成') }}</button>
        <button v-if="undo" ref="undoButton" class="sm undo" @click="restore">
          <Undo2 :size="14" aria-hidden="true" />{{ $t('撤销') }}
        </button>
      </footer>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, shallowRef } from 'vue'
import { CircleAlert, CircleCheck, CircleDashed, CirclePause, ListChecks, LoaderCircle, RotateCcw, Undo2, X } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { useTaskCenterStore, type BackgroundTask, type TaskStatus } from '@/stores/taskCenter'

const emit = defineEmits<{ close: [] }>()
const close = () => emit('close')
const taskCenter = useTaskCenterStore()
const appStore = useAppStore()
const closeButton = ref<HTMLButtonElement>()
const undoButton = ref<HTMLButtonElement>()
const undo = shallowRef<() => void>()
const hasCompleted = computed(() => taskCenter.tasks.some(t => t.status === 'completed'))
const states = {
  running: { label: '运行中', icon: LoaderCircle },
  completed: { label: '已完成', icon: CircleCheck },
  partial: { label: '部分完成', icon: CircleDashed },
  interrupted: { label: '中断', icon: CirclePause },
  failed: { label: '失败', icon: CircleAlert },
} satisfies Record<TaskStatus, { label: string; icon: typeof CircleCheck }>

async function remove(id?: string) {
  undo.value = id === undefined ? taskCenter.clearFinished() : taskCenter.removeTask(id)
  await nextTick()
  undoButton.value?.focus()
}

function restore() {
  undo.value?.()
  undo.value = undefined
  closeButton.value?.focus()
}

function canRetry(task: BackgroundTask) {
  return task.kind === 'create' && Boolean(task.idempotencyKey && task.retryPayload) && (task.status === 'failed' || task.status === 'interrupted')
}

async function onRetry(id: string) {
  // The retry button disappears as soon as the request starts.
  closeButton.value?.focus()
  const res = await taskCenter.retryCreateTask(id)
  if (res.ok) await appStore.refreshAllHosts()
}
</script>

<style scoped>
.task-overlay {
  justify-content: flex-end;
  padding: 10px;
  background: #10101426;
  backdrop-filter: none;
}
.task-drawer {
  width: min(420px, 100%);
  max-height: none;
  height: 100%;
  font-variant-numeric: tabular-nums;
  box-shadow: var(--shadow), inset 0 1px var(--rim);
}
.drawer-head, .drawer-foot {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 9px;
  padding: 14px 16px 14px 22px;
  border-bottom: 1px solid var(--border);
}
.drawer-head h2 { margin: 0; font-size: 1.3rem; font-weight: 640; letter-spacing: -.025em; }
.count { color: var(--muted); font-weight: 500; }
.icon-btn { padding: 0; border-radius: 50%; color: var(--muted); }
.icon-btn:hover { color: var(--fg); }
.drawer-head .icon-btn { margin-left: auto; background: var(--well); }
.task-list { margin: 0; padding: 0 16px 0 22px; overflow-y: auto; overscroll-behavior: contain; list-style: none; flex: 1; }
.task-row {
  --status: var(--success);
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) 28px;
  gap: 10px;
  padding-block: 18px;
  overflow-wrap: anywhere;
}
.task-row + .task-row { border-top: 1px solid var(--border); }
.task-row.failed { --status: var(--danger); }
.task-row.partial, .task-row.interrupted { --status: var(--warn); }
.task-row.running { --status: var(--fg); }
.state-icon { margin-top: 1px; color: var(--status); }
.task-top, .task-meta { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.task-top strong { font-weight: 610; }
.fraction { white-space: nowrap; color: var(--muted); font-size: .92rem; }
.task-meta { margin-top: 3px; justify-content: flex-start; flex-wrap: wrap; gap: 2px 10px; color: var(--muted); font-size: .92rem; }
.state { color: var(--status); font-weight: 520; }
.host, .message { user-select: text; }
.message { margin: 7px 0 0; color: var(--muted); font-size: .95rem; white-space: pre-line; }
.remove { margin-top: -4px; min-width: 28px; min-height: 28px; align-self: start; }
.retry, .undo { border: 0; border-radius: 16px; background: var(--cap); box-shadow: var(--lift); padding-inline: 12px; }
.retry { margin-top: 9px; }
.drawer-foot { padding: 12px 16px; border-top: 1px solid var(--border); border-bottom: none; }
.drawer-foot .ghost { color: var(--muted); }
.undo { margin-left: auto; }
progress { display: block; width: 100%; height: 5px; margin-top: 10px; accent-color: var(--accent); }
@media (prefers-reduced-motion: no-preference) {
  .task-drawer { animation: arrive .18s ease-out; }
  .running .state-icon { animation: rotate 1s linear infinite; }
  @keyframes arrive { from { transform: translateX(20px); opacity: .3; } }
  @keyframes rotate { to { transform: rotate(1turn); } }
}
@media (prefers-reduced-motion: reduce) {
  progress:indeterminate { display: none; }
}
</style>
