import { action, compile, conditions, creatorApps, groups, newPlan, type Action, type CreatorApp, type Kind, type Plan, type Selector } from './flowPlan'

export const flowFileLimit = 128 * 1024
const format = 'kiloray.flow/1'
const available = new Set<string>(groups.flatMap(group => group.kinds))
const fields = ['id', 'kind', 'value', 'label', 'seconds', 'repeat', 'when', 'condition', 'guard']
const selectors = new Set(['tap', 'assert', 'wait', 'gone'])
const plain = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value)

function selector(value: unknown): Selector {
  if (!plain(value) || !Object.keys(value).length) throw Error('控件条件不完整')
  const result: Selector = {}
  for (const [key, v] of Object.entries(value)) {
    if (['enabled', 'clickable'].includes(key) && typeof v === 'boolean') result[key] = v
    else if (['text', 'resource_id', 'class_name', 'package', 'content_desc'].includes(key) && typeof v === 'string') result[key] = v
    else throw Error('不支持的控件条件')
  }
  return result
}

// Rebuild from the editable palette, never merge a file into a local document.
// Bound traversal before handing the normalized tree to the existing compiler.
function readSteps(input: unknown): Action[] {
  let count = 0
  function lane(nodes: unknown, depth: number): Action[] {
    if (depth > 6) throw Error('最多嵌套 6 层')
    if (!Array.isArray(nodes)) throw Error('流程缺少节点列表或分支')
    return nodes.map((raw: unknown) => {
      if (++count > 64) throw Error('每个流程最多 64 个节点')
      if (!plain(raw) || typeof raw.kind !== 'string' || !available.has(raw.kind))
        throw Error('第 ' + count + ' 步不是支持的可视化节点')
      const malformed = () => Error('第 ' + count + ' 步的参数不完整或包含不支持的字段')
      if (typeof raw.value !== 'string' || typeof raw.condition !== 'string' ||
          typeof raw.seconds !== 'number' || !Number.isFinite(raw.seconds) ||
          typeof raw.repeat !== 'number' ||
          (raw.when !== 'always' && raw.when !== 'seen' && raw.when !== 'absent') ||
          (raw.label !== undefined && typeof raw.label !== 'string') ||
          (raw.id !== undefined && typeof raw.id !== 'string')) throw malformed()
      const node = action(raw.kind as Kind, raw.value)
      const allowed = new Set(fields)
      if (node.kind.startsWith('compose')) {
        if (typeof raw.app !== 'string' || !Object.hasOwn(creatorApps, raw.app)) throw malformed()
        allowed.add('app')
        node.app = raw.app as CreatorApp
      }
      node.seconds = raw.seconds
      node.repeat = raw.repeat
      node.when = raw.when
      node.condition = raw.condition
      if (raw.label !== undefined) node.label = raw.label
      if (raw.guard !== undefined) node.guard = selector(raw.guard)
      if (node.kind === 'branch') {
        if (typeof raw.rule !== 'string' || !Object.hasOwn(conditions, raw.rule) || node.repeat !== 1) throw malformed()
        node.rule = raw.rule as keyof typeof conditions
        allowed.add('rule').add('yes').add('no')
      } else if (node.kind === 'loop') {
        allowed.add('yes')
      } else if (node.kind === 'point') {
        if (typeof raw.x !== 'number' || typeof raw.y !== 'number') throw malformed()
        node.x = raw.x
        node.y = raw.y
        allowed.add('x').add('y')
      }
      if (selectors.has(node.kind) || node.rule === 'seen' || node.rule === 'absent') {
        allowed.add('selector')
        if (raw.selector !== undefined) node.selector = selector(raw.selector)
      }
      if (Object.keys(raw).some(key => !allowed.has(key))) throw malformed()
      if (node.kind === 'branch' || node.kind === 'loop') node.yes = lane(raw.yes, depth + 1)
      if (node.kind === 'branch') node.no = lane(raw.no, depth + 1)
      return node
    })
  }
  return lane(input, 0)
}

export function importFlow(text: string): Plan {
  if (new TextEncoder().encode(text).length > flowFileLimit) throw Error('模板文件不能超过 128 KiB')
  let data: unknown
  try { data = JSON.parse(text) } catch { throw Error('无法读取 JSON，请检查文件是否完整') }
  if (!plain(data) || data.format !== format) throw Error('请选择 KILORAY 流程模板（kiloray.flow/1）')
  // Ignore any local identities on input, including stale or forged target lists.
  if (Object.keys(data).some(k => !['format', 'title', 'steps', 'horizontal', 'id', 'targets'].includes(k)) ||
      typeof data.title !== 'string' || /[\u0000-\u001f\u007f]/u.test(data.title) ||
      (data.horizontal !== undefined && typeof data.horizontal !== 'boolean'))
    throw Error('模板字段有误，仅支持可视化流程')
  const plan = newPlan(data.title.trim())
  if (data.horizontal !== undefined) plan.horizontal = data.horizontal
  plan.steps = readSteps(data.steps)
  compile(plan) // Validation only. Never run or persist source from a template.
  return plan
}

export function exportFlow(plan: Pick<Plan, 'title' | 'steps' | 'horizontal'>): string {
  const { title, steps, horizontal } = plan
  const text = JSON.stringify({ format, title, steps, horizontal }, (key, value) => key === 'id' ? undefined : value, 2) + '\n'
  importFlow(text)
  return text
}

export function freeFlowTitle(title: string, plans: Plan[]): string {
  const taken = new Set(plans.map(plan => plan.title.trim()))
  let value = title
  for (let n = 2; taken.has(value); n++) {
    const suffix = ' (' + n + ')'
    value = [...title].slice(0, 80 - suffix.length).join('') + suffix
  }
  return value
}
