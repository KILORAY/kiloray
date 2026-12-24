import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { useAppStore } from './appStore'
import { apiRequest } from '@/api/client'

export type TaskKind = 'create' | 'install' | 'backup' | 'restore'
const statuses = ['running', 'completed', 'partial', 'failed', 'interrupted'] as const
export type TaskStatus = typeof statuses[number]

export interface BackgroundTask {
  id: string
  kind: TaskKind
  title: string
  hostId: string
  hostIp: string
  hostPort: number
  status: TaskStatus
  total: number
  completed: number
  failed: number
  message: string
  createdAt: number
  updatedAt: number
  idempotencyKey?: string
  retryPayload?: Record<string, unknown>
}

const STORAGE_KEY = 'kiloray.tasks.v1'
const MAX_TASKS = 50

function loadPersistedTasks(): BackgroundTask[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    const now = Date.now()
    return parsed
      .filter((item): item is BackgroundTask => Boolean(item && typeof item.id === 'string' && typeof item.title === 'string' && statuses.includes(item.status)))
      .slice(0, MAX_TASKS)
      .map(item => item.status === 'running'
        ? {
            ...item,
            status: 'interrupted' as TaskStatus,
            message: '客户端重启前未确认完成，可沿用原批次安全重试',
            updatedAt: now,
          }
        : item)
  } catch {
    return []
  }
}

function savePersistedTasks(tasks: BackgroundTask[]) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks.slice(0, MAX_TASKS)))
  } catch {
    /* ignore storage quota errors */
  }
}

export const useTaskCenterStore = defineStore('taskCenter', () => {
  const tasks = ref<BackgroundTask[]>(loadPersistedTasks())
  if (tasks.value.some(t => t.status === 'interrupted')) {
    savePersistedTasks(tasks.value)
  }

  const activeCount = computed(() => tasks.value.filter(t => t.status === 'running').length)
  const attentionCount = computed(() => tasks.value.filter(t => t.status !== 'completed').length)

  function persist() {
    savePersistedTasks(tasks.value)
  }

  function startTask(input: Omit<BackgroundTask, 'createdAt' | 'updatedAt'>): BackgroundTask {
    const now = Date.now()
    const existingIdx = tasks.value.findIndex(t => t.id === input.id)
    const entry: BackgroundTask = {
      ...input,
      createdAt: existingIdx >= 0 ? tasks.value[existingIdx].createdAt : now,
      updatedAt: now,
    }
    if (existingIdx >= 0) {
      tasks.value.splice(existingIdx, 1, entry)
    } else {
      tasks.value.unshift(entry)
      if (tasks.value.length > MAX_TASKS) tasks.value.length = MAX_TASKS
    }
    persist()
    return entry
  }

  function updateTask(id: string, patch: Partial<BackgroundTask>) {
    const target = tasks.value.find(t => t.id === id)
    if (!target) return
    Object.assign(target, patch, { updatedAt: Date.now() })
    if (target.status === 'completed') {
      delete target.retryPayload
    }
    persist()
  }

  // The drawer holds only the most recent undo. Never replace a newer job with a stale copy.
  function dismiss(matches: (task: BackgroundTask) => boolean) {
    const removed = tasks.value.filter(t => t.status !== 'running' && matches(t))
    if (!removed.length) return
    tasks.value = tasks.value.filter(t => !removed.includes(t))
    persist()
    return () => {
      const current = new Set(tasks.value.map(t => t.id))
      const recoverable = removed.filter(t => !current.has(t.id)).slice(0, MAX_TASKS - tasks.value.length)
      tasks.value = [...tasks.value, ...recoverable].sort((a, b) => b.createdAt - a.createdAt)
      persist()
    }
  }

  function removeTask(id: string) {
    return dismiss(t => t.id === id)
  }

  function clearFinished() {
    return dismiss(t => t.status === 'completed')
  }

  async function retryCreateTask(id: string): Promise<{ ok: boolean; message: string }> {
    const task = tasks.value.find(t => t.id === id)
    if (!task || task.kind !== 'create' || !task.idempotencyKey || !task.retryPayload) {
      return { ok: false, message: '该任务不支持重试' }
    }
    if (task.status === 'running') {
      return { ok: false, message: '任务正在执行中' }
    }
    const match = useAppStore().hosts.filter(h => h.id === task.hostId && h.ip === task.hostIp && (h.port || 18182) === task.hostPort)
    if (!task.hostId || match.length !== 1) return { ok: false, message: '主机已变化，请核对原主机的云机列表' }
    updateTask(id, { status: 'running', message: '正在沿用原批次重试…' })
    try {
      const res = await apiRequest(task.hostIp, '/container_api/v1/create', task.retryPayload, {
        port: task.hostPort || 18182,
        timeoutMs: 150000 + Math.max(0, task.total - 1) * 110000,
        idempotencyKey: task.idempotencyKey,
      })
      if (res.data?.creation_intent && res.data.creation_intent !== task.idempotencyKey) {
        updateTask(id, { status: 'failed', message: '主机返回的批次标识不匹配' })
        return { ok: false, message: '主机返回的批次标识不匹配' }
      }
      if (res.code !== 200) {
        const done = Array.isArray(res.data?.created_list) ? res.data.created_list.length : 0
        const msg = res.msg || '创建未完成'
        updateTask(id, { status: 'failed', completed: done, failed: Math.max(0, task.total - done), message: msg })
        return { ok: false, message: msg }
      }
      const list = Array.isArray(res.data?.list) ? res.data.list : []
      updateTask(id, {
        status: 'completed',
        completed: list.length || task.total,
        failed: 0,
        message: '批次创建已确认完成',
      })
      return { ok: true, message: '批次创建已确认完成' }
    } catch (err: any) {
      const msg = err instanceof Error ? err.message : '网络异常，可稍后再次重试'
      updateTask(id, { status: 'interrupted', message: msg })
      return { ok: false, message: msg }
    }
  }

  return {
    tasks,
    activeCount,
    attentionCount,
    startTask,
    updateTask,
    removeTask,
    clearFinished,
    retryCreateTask,
  }
})
