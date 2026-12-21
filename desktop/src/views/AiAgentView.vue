<template>
  <div class="page">
    <div class="page-head">
      <div class="row" style="flex:0 0 auto">
        <select v-model="selectedId" style="width:280px" @change="loadDeviceAi">
          <option v-for="d in store.devices" :key="devKey(d)" :value="devKey(d)">{{ d.name || d.db_id }} · {{ deviceAddress(d) }}</option>
        </select>
        <button class="ghost" aria-label="模型配置" @click="cfgOpen = true"><Settings :size="16" /></button>
      </div>
      <div class="row" style="flex:0 0 auto">
        <button class="ghost sm" aria-label="刷新任务" @click="loadTasks"><RefreshCw :size="16" /></button>
        <button class="ghost sm danger" aria-label="停止任务" @click="stopCurrent"><Square :size="15" /></button>
      </div>
    </div>

    <div class="ai-grid">
      <div class="panel-card" style="display:flex;flex-direction:column;gap:10px">
        <b>任务</b>
        <textarea v-model="taskPrompt" rows="3" placeholder="任务内容"></textarea>
        <div class="row" style="justify-content:flex-end">
          <button class="primary" :disabled="!selectedDev || !taskPrompt.trim()" @click="runTask"><Play :size="14" />运行</button>
        </div>

        <b style="margin-top:8px">任务列表 ({{ tasks.length }})</b>
        <div class="task-list">
          <div v-for="t in tasks" :key="t.task_id" class="task-item" :class="{ active: activeTask?.task_id === t.task_id }" @click="openDetail(t.task_id)">
            <span class="badge" :class="t.status === 'completed' ? 'ok' : t.status === 'failed' ? 'err' : 'blue'">{{ t.status }}</span>
            <span class="ellipsis" style="flex:1">{{ t.task }}</span>
            <span class="mono" style="font-size:11px;color:var(--muted)">{{ t.task_id }}</span>
          </div>
        </div>
      </div>

      <div class="panel-card" style="display:flex;flex-direction:column;gap:10px;min-height:0">
        <b>执行记录 ({{ skills.length }})</b>
        <pre v-if="activeTask" class="mono event-box">{{ JSON.stringify(activeTask, null, 2) }}</pre>

        <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:auto">
          <span v-for="s in skills" :key="s.name" class="badge blue">{{ s.display_name || s.name }}</span>
        </div>
      </div>
    </div>

    <div v-if="cfgOpen" class="modal-backdrop" v-dialog="() => cfgOpen = false" @click.self="cfgOpen = false">
      <div class="modal">
        <div class="modal-head"><span>AI Agent 模型配置</span></div>
        <div class="modal-body">
          <div class="row">
            <div class="field">
              <label>协议类型</label>
              <select v-model="cfg.api_type">
                <option value="chat_completions">OpenAI Chat Completions (/chat/completions)</option>
                <option value="responses">OpenAI Responses API (/responses)</option>
              </select>
            </div>
            <div class="field"><label>模型名</label><input v-model="cfg.model" placeholder="gpt-4o / deepseek-chat" /></div>
          </div>
          <div class="field"><label>Base URL</label><input v-model="cfg.base_url" class="mono" placeholder="https://api.openai.com/v1" /></div>
          <div class="field"><label>API Key</label><input v-model="cfg.api_key" type="password" placeholder="sk-..." /></div>
          <div class="field"><label>最大轮次</label><input v-model.number="cfg.max_turns" type="number" min="1" max="200" /></div>
        </div>
        <div class="modal-foot">
          <button @click="cfgOpen = false">取消</button>
          <button class="primary" @click="saveCfg">保存配置</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { deviceAddress } from '@/hostIdentity'
import { devKey } from '@/deviceKey'
import { RefreshCw, Square } from 'lucide-vue-next'
import { computed, onMounted, reactive, ref } from 'vue'
import { Settings, Play } from 'lucide-vue-next'
import { useAppStore } from '@/stores/appStore'
import { apiRequest } from '@/api/client'

const store = useAppStore()
const selectedId = ref('')
const cfgOpen = ref(false)
const taskPrompt = ref('')
const tasks = ref<any[]>([])
const skills = ref<any[]>([])
const activeTask = ref<any>(null)
const cfg = reactive({ provider: 'openai', model: '', base_url: '', api_key: '', max_turns: 30, api_type: 'chat_completions' })

const selectedDev = computed(() => store.devices.find((d) => devKey(d) === selectedId.value))

async function loadDeviceAi() {
  const d = selectedDev.value
  if (!d) return
  const [c, sk] = await Promise.all([
    apiRequest(d.host_ip, `/android_api/v2/${d.db_id}/ai_agent/config_get`, undefined, { port: d.host_port || 18182 }),
    apiRequest(d.host_ip, `/android_api/v2/${d.db_id}/ai/skill_list`, undefined, { port: d.host_port || 18182 })
  ])
  if (c.code === 200 && c.data) Object.assign(cfg, c.data)
  if (sk.code === 200) skills.value = sk.data?.skills || []
  await loadTasks()
}
async function loadTasks() {
  const d = selectedDev.value
  if (!d) return
  const res = await apiRequest(d.host_ip, `/android_api/v2/${d.db_id}/ai_agent/task_list`, { limit: 20 }, { port: d.host_port || 18182 })
  tasks.value = res.data?.tasks || []
}
async function saveCfg() {
  const d = selectedDev.value
  if (!d) return
  const res = await apiRequest(d.host_ip, `/android_api/v2/${d.db_id}/ai_agent/config_set`, cfg, { port: d.host_port || 18182 })
  store.notify(res.code === 200 ? '模型配置已保存' : res.msg, res.code === 200 ? 'ok' : 'err')
  if (res.code === 200) cfgOpen.value = false
}
async function runTask() {
  const d = selectedDev.value
  if (!d) return
  const res = await apiRequest(d.host_ip, `/android_api/v2/${d.db_id}/ai_agent/task_run`, { content: taskPrompt.value.trim() }, { port: d.host_port || 18182 })
  store.notify(res.code === 200 ? `任务已启动 (${res.data?.task_id})` : res.msg, res.code === 200 ? 'ok' : 'err')
  await loadTasks()
}
async function stopCurrent() {
  const d = selectedDev.value
  if (!d) return
  await apiRequest(d.host_ip, `/android_api/v2/${d.db_id}/ai_agent/stop`, {}, { port: d.host_port || 18182 })
  store.notify('已发送停止指令', 'info')
  await loadTasks()
}
async function openDetail(taskId: string) {
  const d = selectedDev.value
  if (!d) return
  const res = await apiRequest(d.host_ip, `/android_api/v2/${d.db_id}/ai_agent/task_detail`, { task_id: taskId }, { port: d.host_port || 18182 })
  if (res.code === 200) activeTask.value = res.data
}

onMounted(() => {
  if (store.devices.length) {
    selectedId.value = devKey(store.devices[0])
    loadDeviceAi()
  }
})
</script>

<style scoped>
.ai-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 18px; flex: 1; min-height: 0; }
.task-list { overflow-y: auto; display: flex; flex-direction: column; gap: 6px; }
.task-item { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-radius: 8px; background: var(--bg); cursor: pointer; border: 1px solid transparent; }
.task-item:hover, .task-item.active { border-color: var(--blue); }
.ellipsis { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.event-box { background: var(--bg); padding: 10px; border-radius: 8px; flex: 1; overflow: auto; font-size: 11px; margin: 0; white-space: pre-wrap; }



@media (max-width: 1050px) { .ai-grid { grid-template-columns: minmax(0, 1fr); flex: initial; } }
</style>
