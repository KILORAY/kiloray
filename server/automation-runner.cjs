// Node only transports bounded JSON. User source is evaluated in QuickJS/WASM,
// with no module loader, JS host objects, filesystem or networking bindings.
'use strict'
const fs = require('node:fs')
const path = require('node:path')
const projectRoot = require('./project-root.cjs')
const { performance } = require('node:perf_hooks')
let buffer = Buffer.alloc(0)
function receive() {
  while (buffer.indexOf(10) < 0) {
    const part = Buffer.alloc(8192)
    const n = fs.readSync(0, part)
    if (!n || buffer.length > 2 ** 20) throw Error('transport')
    buffer = Buffer.concat([buffer, part.subarray(0, n)])
  }
  const i = buffer.indexOf(10),
    line = buffer.subarray(0, i).toString()
  buffer = buffer.subarray(i + 1)
  return line
}
function send(data) {
  const bytes = Buffer.from(data + '\n')
  if (bytes.length > 65536) throw Error('message')
  for (let offset = 0; offset < bytes.length; )
    offset += fs.writeSync(1, bytes, offset, bytes.length - offset)
}
// This function is serialized into the guest realm. No Node evaluation of source.
function sdk(transport) {
  const call = (op, ...args) => {
    const msg = JSON.parse(transport(JSON.stringify({ op, args })))
    if (msg.error) throw Error(msg.error)
    return msg.value
  }
  const log = (value) => call('log', String(value))
  const sleep = (ms) => call('sleep', ms)
  const openApp = (app) => call('open', app)
  const battery = () => call('battery')
  const home = () => call('home')
  const back = () => call('back')
  const swipeUp = () => call('swipe')
  const tapPoint = (x, y) => call('tap_point', x, y)
  const swipe = (x0, y0, x1, y1, durationMs = 250) => call('swipe_points', x0, y0, x1, y1, durationMs)
  const pressKey = (name) => call('press_key', name)
  const screenshotHash = () => call('screenshot_hash')
  const waitForChange = (prevHash, timeout = 8000) => call('wait_change', prevHash, timeout)
  const input = (text) => call('input', text)
  const tap = (selector) => call('tap', selector)
  const number = (key) => {
    if (key !== '电量') throw Error('请使用 battery() 读取其他电池属性')
    return battery().level
  }
  const readPage = () => {
    const nodes = call('page')
    const findAll = (selector) =>
      nodes.filter((n) =>
        typeof selector === 'string'
          ? n.text === selector || n.content_desc === selector
          : Object.keys(selector).every((key) => n[key] === selector[key]),
      )
    return {
      nodes,
      findAll,
      has: (s) => !!findAll(s).length,
      first: (...ss) => ss.find((s) => findAll(s).length),
    }
  }
  const waitFor = (selector, timeout = 8000) => call('wait', selector, timeout)
  const step = async (name, fn) => {
    const saved = call('begin', name)
    if (saved.done) return saved.value
    const value = await fn()
    call('commit', name, value ?? null)
    return value ?? null
  }
  const check = (ok, reason = '结果未通过') => {
    if (!ok) throw Error(reason)
  }
  return {
    log,
    sleep,
    openApp,
    battery,
    home,
    back,
    swipeUp,
    tapPoint,
    swipe,
    pressKey,
    screenshotHash,
    waitForChange,
    input,
    tap,
    number,
    readPage,
    waitFor,
    step,
    check,
  }
}
async function run() {
  const job = JSON.parse(receive())
  const mod = await require(path.join(projectRoot, 'resources/automation/quickjs.cjs'))()
  const vm = mod.newContext()
  vm.runtime.setMemoryLimit(16 * 1024 * 1024)
  vm.runtime.setMaxStackSize(384 * 1024)
  let budget = performance.now() + 2000
  vm.runtime.setInterruptHandler(() => performance.now() > budget)
  const bridge = vm.newFunction('__bridge', (req) => {
    // Re-encode one RPC per line even if the guest changes JSON.stringify.
    // Only this Node process can send terminal messages to the parent.
    const arg = JSON.parse(vm.getString(req))
    if (!arg || typeof arg.op !== 'string' || !Array.isArray(arg.args) ||
        arg.op === 'result' || arg.op === 'failure') throw Error('无效动作')
    send(JSON.stringify({ op: arg.op, args: arg.args }))
    const before = performance.now()
    const reply = receive()
    budget += performance.now() - before
    return vm.newString(reply)
  })
  vm.setProp(vm.global, '__bridge', bridge)
  bridge.dispose()
  // Capture the transport in a separate lexical scope before loading user code.
  const init = vm.evalCode(
    'globalThis.__sdk = Object.freeze((' + sdk.toString() + ')(globalThis.__bridge));' +
    'delete globalThis.__bridge; typeof globalThis.__bridge === "undefined"'
  )
  if (init.error || !vm.dump(init.value)) throw Error('SDK 初始化失败')
  init.value.dispose()
  const code =
    '(async()=>{ "use strict"; const {device,params}=JSON.parse(' +
    JSON.stringify(JSON.stringify({ device: job.device, params: job.params })) +
    '); const {log,sleep,openApp,battery,home,back,swipeUp,tapPoint,swipe,pressKey,screenshotHash,waitForChange,input,tap,number,readPage,waitFor,step,check}=globalThis.__sdk;\n' +
    job.source +
    '\n})()'
  const result = vm.evalCode(code, 'workflow.js')
  if (result.error) throw Error(vm.dump(result.error)?.message || '语法错误')
  // Yield back to the independent watchdog even for endless short promises.
  while (vm.runtime.hasPendingJob()) {
    if (performance.now() > budget) throw Error('interrupted')
    const jobs = vm.runtime.executePendingJobs(128)
    if (jobs.error) throw Error('脚本中断')
  }
  const state = vm.getPromiseState(result.value)
  if (state.type === 'rejected') throw Error(vm.dump(state.error)?.message || '脚本异常')
  if (state.type !== 'fulfilled') throw Error('存在未完成的异步任务')
  const value = vm.dump(state.value)
  if (value == null) throw Error('请用 return 返回结果')
  send(JSON.stringify({ op: 'result', args: [value] }))
}
run().catch((e) => send(JSON.stringify({ op: 'failure', args: [String(e.message).slice(0, 220)] })))
