// Keep the host's document shape in the editor. A JSON round-trip must never
// drop custom selectors, exception handlers, throw_if_empty or grouped actions.
export interface WorkflowAction {
  path: string
  params: Record<string, any>
  throw_if_empty?: string[]
}
export interface WorkflowStep {
  actions: WorkflowAction[]
  loop?: { max_count?: number; interval?: number }
}
export interface Workflow {
  steps: Record<string, WorkflowStep>
  flow: string[]
  exception_handlers?: unknown[]
}
export const actions = [
  ['activity/start', '打开应用'], ['base/sleep', '等待'],
  ['input/click', '点击'], ['input/swipe', '滑动'],
  ['input/text', '输入文字'], ['input/keyevent', '按键'],
  ['screenshot/data_url', '截屏'], ['accessibility/node', '查找文字'],
  ['clipboard/set', '写入剪贴板'], ['package/list', '应用列表'], ['system/shell', 'Shell 命令']
] as const
export type ActionPath = typeof actions[number][0]
export const directions = { up: '向上', down: '向下', left: '向左', right: '向右' }
export function swipePoints(direction: keyof typeof directions, width = 480, height = 854) {
  const horizontal = direction === 'left' || direction === 'right'
  const from = direction === 'left' || direction === 'up' ? .75 : .25
  return {
    start_x: Math.floor(width * (horizontal ? from : .5)),
    start_y: Math.floor(height * (horizontal ? .5 : from)),
    end_x: Math.floor(width * (horizontal ? 1 - from : .5)),
    end_y: Math.floor(height * (horizontal ? .5 : 1 - from))
  }
}

export function makeAction(path: ActionPath, width = 480, height = 854): WorkflowAction {
  const x = Math.floor(width / 2)
  switch (path) {
    case 'activity/start': return { path, params: { package_name: 'com.android.settings' } }
    case 'base/sleep': return { path, params: { duration: 1000 } }
    case 'input/click': return { path, params: { x, y: Math.floor(height / 2) } }
    case 'input/swipe': return { path, params: { ...swipePoints('up', width, height), duration: 300 } }
    case 'input/keyevent': return { path, params: { key_code: 3 } }
    case 'accessibility/node': return { path, params: { selector: { text: '' }, action: 'click' }, throw_if_empty: ['nodes'] }
    case 'input/text':
    case 'clipboard/set': return { path, params: { text: '' } }
    case 'system/shell': return { path, params: { cmd: 'getprop ro.product.model' } }
    default: return { path, params: {} }
  }
}

export function example(key = '', width?: number, height?: number): Workflow {
  const steps: Record<string, WorkflowStep> = {}
  if (key === 'click_input') {
    steps.tap_box = { actions: [makeAction('input/click', width, height), { path: 'base/sleep', params: { duration: 300 } }] }
    steps.type_text = { actions: [{ path: 'input/text', params: { text: 'KILORAY' } }, { path: 'input/keyevent', params: { key_code: 66 } }] }
    steps.go_back = { actions: [{ path: 'input/keyevent', params: { key_code: 4 } }] }
  } else if (key === 'clipboard_check') {
    steps.set_clip = { actions: [{ path: 'clipboard/set', params: { text: 'workflow-ok' } }] }
    steps.check_model = { actions: [makeAction('system/shell')] }
  } else if (key !== 'blank') {
    steps.open_settings = { actions: [makeAction('activity/start')] }
    steps.wait = { actions: [makeAction('base/sleep')] }
    if (key === 'settings_shot') steps.capture = { actions: [makeAction('screenshot/data_url')] }
    steps.go_home = { actions: [makeAction('input/keyevent')] }
  }
  return { steps, flow: Object.keys(steps) }
}

export function appendStep(doc: Workflow, action: WorkflowAction) {
  if (doc.flow.length >= 64) throw Error('每个脚本最多 64 步')
  let i = 1
  while (Object.hasOwn(doc.steps, 'step_' + i)) i++
  const id = 'step_' + i
  doc.steps[id] = { actions: [action] }
  doc.flow.push(id)
}

function validId(id: string) {
  return /^[A-Za-z0-9_-]{1,64}$/.test(id) && !['__proto__', '__v_isRef', '__v_raw', '__v_skip'].includes(id)
}
export function renameStep(doc: Workflow, old: string, id: string) {
  if (id === old) return
  if (!validId(id)) throw Error('步骤 ID 限 1–64 位字母、数字、下划线或短横线')
  if (Object.hasOwn(doc.steps, id)) throw Error('步骤 ID 重复')
  doc.steps[id] = doc.steps[old]
  doc.flow[doc.flow.indexOf(old)] = id
  delete doc.steps[old]
}

function object(v: unknown) { return v && typeof v === 'object' && !Array.isArray(v) }
function integer(n: number, max: number, min = 0) {
  return Number.isInteger(n) && n >= min && n <= max
}

// Advanced documents stay editable as JSON when the visual controls cannot
// express their structure. Never flatten repeated step references.
export function visualWorkflow(source: string): Workflow {
  const doc = JSON.parse(source)
  if (!object(doc) || !object(doc.steps)) throw Error('脚本缺少步骤')
  const ids = Object.keys(doc.steps)
  doc.flow ??= ids
  const flow = doc.flow
  if (!Array.isArray(flow) || flow.length > 64 || flow.length !== ids.length
      || new Set(flow).size !== ids.length || flow.some(id => typeof id !== 'string' || !validId(id) || !Object.hasOwn(doc.steps, id))) {
    throw Error('可视化编辑要求每个步骤在流程中出现一次')
  }
  for (const id of ids) {
    const step = doc.steps[id]
    if (!Array.isArray(step?.actions) || !step.actions.length || step.actions.length > 64) throw Error('每步需要 1–64 个动作')
    for (const a of step.actions) {
      if (!actions.some(([path]) => path === a?.path)) throw Error('自定义动作需在 JSON 中编辑')
      a.params ??= {}
      const p = a.params
      if (!object(p)) throw Error('动作参数格式错误')
      if ((a.path === 'accessibility/node' && (!object(p.selector) || typeof p.selector.text !== 'string' || ![undefined, null, 'click', 'long_click', 'find'].includes(p.action)))
        || (a.path === 'input/keyevent' && (p.key_codes || p.keycode != null))
        || (a.path === 'input/swipe' && (p.x1 != null || p.x2 != null || p.y1 != null || p.y2 != null))
        || (a.path === 'system/shell' && p.command != null)
        || (a.path === 'activity/start' && p.package != null)) throw Error('自定义参数需在 JSON 中编辑')
      // Older desktop builds wrote "find", which the server rejects. Omitting
      // the action is the API's query-only form.
      if (a.path === 'accessibility/node' && a.params.action === 'find') delete a.params.action
    }
  }
  return doc
}

export function validateStep(step: WorkflowStep) {
  if (!integer(step.loop?.max_count ?? 1, 100, 1) || !integer(step.loop?.interval ?? 0, 60000)) throw Error('尝试次数或间隔无效')
  for (const { path, params: p } of step.actions) {
    if (path === 'base/sleep' && !integer(p.duration, 60000)) throw Error('等待时间应为 0–60 秒')
    if (path === 'input/swipe' && !integer(p.duration ?? 300, 30000)) throw Error('滑动时间应为 0–30 秒')
    const coords = path === 'input/swipe' ? [p.start_x, p.start_y, p.end_x, p.end_y] : path === 'input/click' ? [p.x, p.y] : []
    if (!coords.every(n => integer(n, 100000))) throw Error('坐标应为非负整数')
    if (path === 'input/keyevent' && !integer(p.key_code, 400)) throw Error('按键无效')
    if (path === 'activity/start' && !/^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+$/.test(p.package_name)) throw Error('应用包名无效')
    if ((path === 'input/text' || path === 'clipboard/set') && !p.text) throw Error('文字不能为空')
    if (path === 'accessibility/node' && !p.selector.text) throw Error('查找文字不能为空')
    if (path === 'system/shell' && !p.cmd?.trim()) throw Error('命令不能为空')
  }
}

export function fromSeconds(value: string): number | '' {
  return value === '' ? '' : Math.round(Number(value) * 1000)
}

export function pixelAt(ratio: number, size: number) {
  return Math.min(size - 1, Math.max(0, Math.floor(ratio * size)))
}
