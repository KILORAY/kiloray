import { compile, flatten, type Action } from './flowPlan'
import { importFlow } from './flowTransfer'
import type { PluginManifest, PluginPermission, PluginParams } from './api/plugins'

/** Only a visual document and public metadata cross the signing IPC. No JS or key paths. */
export interface FlowPluginRequest {
  flow: string
  id: string
  version: string
  name: string
  labels?: Record<string, string>
}

export type SigningMode = 'new' | 'existing'
export type PublishResult = { state: 'cancelled' } | { state: 'error'; error: string } |
  { state: 'saved'; publisher: string; digest: string; filename: string }

const bytes = (s: string) => new TextEncoder().encode(s).length
const validLabel = (s: string) => typeof s === 'string' && s.trim() && [...s].length <= 80 &&
  !/[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff]/u.test(s)

function permissions(steps: Action[]): PluginPermission[] {
  const out = new Set<PluginPermission>()
  for (const s of steps) {
    if (s.when !== 'always') out.add('screen.read')
    switch (s.kind) {
      case 'branch': out.add(s.rule === 'power' ? 'battery.read' : 'screen.read'); break
      case 'battery': out.add('battery.read'); break
      case 'open': out.add('app.open'); break
      case 'home': case 'back': case 'recent': out.add('input.key'); break
      case 'input': out.add('input.text'); break
      case 'point': case 'swipe': case 'down': case 'left': case 'right': out.add('input.touch'); break
      case 'gone': case 'wait': case 'assert': case 'composeCheck': case 'composeWait':
        out.add('screen.read'); break
      case 'tap': case 'composeEntry': case 'storeFocus':
        out.add('screen.read').add('input.touch'); break
      case 'composeText': case 'composeTitle': case 'storeFill':
        out.add('screen.read').add('input.touch').add('input.text'); break
      case 'sleep': case 'loop': case 'log': case 'end': break
      default: throw Error('当前 Android 自动化不支持此动作')
    }
  }
  return [...out].sort()
}

// Count the longest branch, including step begin/commit and guard reads. A wait
// for disappearance polls twice every 250 ms. The host enforces the hard caps.
function budget(steps: Action[]) {
  let calls = 0, wait = 0
  for (const s of steps) {
    if (s.kind === 'loop') {
      const inner = budget(s.yes!)
      calls += s.repeat * inner.calls
      wait += s.repeat * inner.wait
      continue
    }
    if (s.kind === 'branch') {
      const yes = budget(s.yes!), no = budget(s.no!)
      calls += 4 + Math.max(yes.calls, no.calls)
      wait += Math.max(yes.wait, no.wait)
      continue
    }
    let count = 1, ms = 0
    switch (s.kind) {
      case 'battery': count = 2; break
      case 'end': count = 0; break
      case 'sleep': case 'wait': ms = Math.round(s.seconds * 1000); break
      case 'gone': ms = Math.round(s.seconds * 1000); count = 1 + Math.ceil(ms / 250) * 2; break
      case 'composeWait': ms = Math.round(s.seconds * 1000); count = 2 + Math.ceil(ms / 700) * 2; break
      case 'composeEntry': count = 9; ms = 1350; break
      case 'composeTitle': case 'composeText': count = 8; ms = 700; break
      case 'composeCheck': count = 2; break
      case 'storeFocus': count = 8; ms = 1100; break
      case 'storeFill': count = 7; ms = 650; break
    }
    calls += 2 + (s.when === 'always' ? count * s.repeat : 1 + Math.max(1, count * s.repeat))
    wait += ms * s.repeat
  }
  return { calls, wait }
}

function field(s: Action) {
  if (s.kind === 'branch' && s.rule === 'power') return 'power'
  if (s.kind === 'input' || s.kind === 'composeTitle' || s.kind === 'composeText' || s.kind === 'storeFill') return s.kind
  return undefined
}

const names = { power:'最低电量', input:'输入文字', composeTitle:'图集标题', composeText:'文案', storeFill:'应用名称' } as const

// Validate the entire parameter set before any step can modify a device.
function guard(kind: keyof typeof names, key: string) {
  const ref = 'params.' + key
  const valid: Record<keyof typeof names, string> = {
    power: 'Number.isInteger(v) && v>=0 && v<=100',
    input: 'v.trim() && [...v].length<=2000',
    composeTitle: String.raw`v.trim() && v.length<=80 && !/[\x00-\x1f\u2028\u2029]/.test(v)`,
    composeText: String.raw`v.trim() && v.length<256 && !/[\x00-\x08\x0b\x0c\x0e-\x1f]/.test(v)`,
    storeFill: String.raw`/^[A-Za-z0-9\u3400-\u9fff][A-Za-z0-9\u3400-\u9fff +\-]{0,47}$/.test(v) && /[A-Za-z\u3400-\u9fff]/.test(v) && !/\d{6}/.test(v.replace(/[ +-]/g,'')) && !/^(?:search (?:for )?apps (?:&|and) games|搜索应用和游戏|搜索应用与游戏|搜尋應用程式和遊戲|搜尋應用程式與遊戲)$/i.test(v)`
  }
  return '{const v=' + ref + (kind === 'storeFill' ? '.replace(/^ +| +$/g, "")' : '') +
    ';check(' + valid[kind] + ', "请检查参数 ' + key + '")}\n'
}

export function flowPlugin(request: FlowPluginRequest, translate: (s:string) => string = s => s) {
  const { flow, id, version, name, labels = {} } = request
  if (!validLabel(name)) throw Error('插件名称应为 1–80 个字符')
  if (typeof id !== 'string' || id.length > 128 ||
    !/^[a-z][a-z0-9]*(?:-[a-z0-9]+)*(?:\.[a-z][a-z0-9]*(?:-[a-z0-9]+)*){2,}$/.test(id))
    throw Error('标识至少三段，例如 com.example.check')
  if (typeof version !== 'string' || version.length > 64 || !/^(0|[1-9]\d*)(\.(0|[1-9]\d*)){2}$/.test(version))
    throw Error('版本号示例 1.0.0')
  if (typeof flow !== 'string' || !labels || typeof labels !== 'object' || Array.isArray(labels)) throw Error('插件清单格式不正确')
  const plan = importFlow(flow)
  const nodes = flatten(plan.steps)
  const { calls, wait } = budget(plan.steps)
  if (calls > 256 || wait >= 120000) throw Error('超出插件预算，请减少等待或循环次数')
  const inputs: PluginManifest['inputs'] = {}
  const trial: PluginParams = {}
  const bindings = new Map<Action,string>()
  let checks = ''
  nodes.forEach((s, i) => {
    const kind = field(s)
    if (!kind) return
    const key = kind + (i + 1)
    const label = Object.hasOwn(labels, key) ? labels[key] : (i + 1) + ' · ' + translate(names[kind])
    if (!validLabel(label)) throw Error('参数名称应为 1–80 个字符')
    if (kind === 'power') {
      inputs[key] = { label, type:'integer', min:0, max:100, default:Number(s.value) }
      trial[key] = Number(s.value)
    } else {
      // Draft text stays in the local flow. Recipients fill these in at run time.
      inputs[key] = { label, type:'string', default:'' }
      trial[key] = s.value
    }
    bindings.set(s, key)
    checks += guard(kind, key)
  })
  if (bindings.size > 32) throw Error('插件最多支持 32 个参数')
  if (Object.keys(labels).some(key => !Object.hasOwn(inputs,key))) throw Error('插件清单格式不正确')
  const manifest: PluginManifest = {
    sdkVersion:1, id, version, name, kind:'workflow', platforms:['android'],
    permissions: permissions(nodes), inputs,
    limits:{ maxCalls:Math.min(256, calls + 4), timeoutMs:Math.min(120000, 15000 + wait + calls * 1000) }
  }
  const source = checks + compile(plan, bindings)
  if (bytes(source) > 32768) throw Error('流程太长，请拆成两个流程')
  const json = JSON.stringify({manifest, source})
  if (/-----BEGIN [A-Z ]*PRIVATE KEY-----/i.test(json + JSON.stringify(trial))) throw Error('检测到私钥，请移除后重试')
  if (4 * Math.ceil(bytes(json) / 3) + JSON.stringify({format:'kiloray.plugin/1',payload:'',signature:''}).length + 88 > 65536)
    throw Error('插件包超过 64 KiB，请缩短流程')
  return { manifest, source, trial }
}
