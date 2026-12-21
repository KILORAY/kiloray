'use strict'
// A run is owned by the main process. The renderer only gets redacted batch views.
const { isMarketError, publicResult } = require('./market-account.cjs')
const { randomBytes } = require('node:crypto')
const { setTimeout: pause } = require('node:timers/promises')
const done = new Set(['success', 'failed', 'cancelled', 'unknown'])
const id = () => randomBytes(16).toString('hex')
const fail = code => Object.assign(new Error(code), { code })
const check = (valid, code = 'INVALID_INPUT') => { if (!valid) throw fail(code) }

const operation = new Set(['battery', 'screenshot_hash', 'wait_change', 'page', 'wait', 'tap_point',
  'swipe', 'swipe_points', 'tap', 'press_key', 'home', 'back', 'input', 'open'])
const localErrors = new Set(['NO_HOST', 'CAPACITY', 'MISSING', 'HOST_REJECTED', 'DISCONNECTED'])
// The paired host and the plugin are separate trust boundaries. Only known
// messages from hosted_jobs.py may be displayed as an error or operation name.
const hostErrors = new Set([
  '设备回执过大', '请重新登录插件市场', '托管授权无效', '托管执行超时', '授权或并发状态已变化，请刷新后核对',
  '托管任务已过期或结束', '托管容量已满，请稍后重试', '托管服务请求失败', '托管响应无效',
  '托管任务参数无效', '插件版本、发布者、平台或权限不匹配', '无法核对云机身份', '托管步骤顺序错误',
  '托管动作无效', '插件动作未获授权', '托管结果无效', '托管任务编号无效', '托管任务编号已使用',
  '托管任务不存在或已过期', '云机正在执行任务', '之前的操作待核对，请先处理对应批次', '主机任务并发已满',
  '托管执行失败，请核对云机状态', '云机不可用或已更换', '无法连接托管服务'
])
const safeCode = code => localErrors.has(code) || isMarketError(code) ? code : 'HOST_REJECTED'

async function readReceipt(response) {
  const maxSize = 32768
  if (!/^application\/json(?:;|$)/i.test(response.headers.get('content-type') || '') ||
      Number(response.headers.get('content-length')) > maxSize) {
    await response.body?.cancel()
    throw fail('DISCONNECTED')
  }
  const chunks = []
  let length = 0
  for await (const part of response.body) {
    length += part.byteLength
    check(length <= maxSize, 'DISCONNECTED')
    chunks.push(part)
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'))
}

async function hostCall(base, body) {
  check(/^http:\/\/127\.0\.0\.1:\d+\/[0-9a-f]{64}$/.test(base), 'NO_HOST')
  let response
  try {
    response = await fetch(base + '/v1/automation', {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(10000),
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    })
    if (response.status === 401 || response.status === 403) {
      await response.body?.cancel()
      throw fail('NO_HOST')
    }
    const result = await readReceipt(response)
    if (result.code !== 200) throw fail(result.code === 429 ? 'CAPACITY' : result.code === 404 ? 'MISSING' : 'HOST_REJECTED')
    return result.data
  } catch (e) {
    throw fail(localErrors.has(e?.code) ? e.code : 'DISCONNECTED')
  }
}
function createBatches({ account, lookup, call = hostCall, delay = pause, pollMs = 650 }) {
  let batch = null
  const busy = () => !!batch?.jobs.some(j => !done.has(j.status))
  const view = () => batch ? { ...batch, jobs: batch.jobs.map(j => ({ ...j })) } : null
  function cancel() {
    for (const j of batch?.jobs || []) {
      if (j.status === 'queued') j.status = 'cancelled'
      else if (!done.has(j.status) && j.device) j.status = 'stopping'
    }
    return view()
  }
  async function execute(job, input, offer, target) {
    const platform = job.device ? (job.device.startsWith('IOS') ? 'ios' : 'android') : input.platform
    const spec = { id: offer.id, grants: offer.permissions, params: input.params, platform }
    const send = (op, extra) => {
      if (lookup(job.ip) !== target) throw fail('DISCONNECTED')
      return call(target.base, { op, id: job.id, ...extra })
    }
    job.status = 'issuing'
    job.started = Date.now()
    let submitted = false
    try {
      if (!job.device) {
        job.status = 'running'
        job.result = publicResult(await account.runWeb(spec))
        job.status = 'success'
        return
      }
      const ticket = await account.issue(spec)
      if (job.status === 'stopping') { job.status = 'cancelled'; return }
      const expected = { productId: offer.productId, version: offer.version, publisher: offer.publisher,
        grants: offer.permissions, platform, ...(job.created ? {created:job.created} : {}) }
      job.status = 'connecting'
      // Never resubmit a start on a lost response. Reconcile using only its opaque job id.
      submitted = true
      let response, failures = 0, cancelSent = false
      const end = Date.now() + 180000
      while (Date.now() < end) {
        const stop = job.status === 'stopping' && !cancelSent
        try {
          if (!response && failures === 0) response = await send('hosted.run', { ticket, expected, device: job.device })
          else response = await send(stop ? 'hosted.cancel' : 'hosted.status')
          check(response?.id === job.id && ['queued','running','failed','cancelled','success'].includes(response.status), 'DISCONNECTED')
          if (stop) cancelSent = true
          failures = 0
          job.calls = Number.isInteger(response.calls) && response.calls >= 0 && response.calls <= 256 ? response.calls : 0
          job.step = operation.has(response.step) ? response.step : ''
          if (done.has(response.status)) {
            job.status = response.status
            if (job.status === 'success') {
              try { job.result = publicResult(response.result, [ticket, target.base.split('/').pop()]) }
              catch { job.status = 'failed'; job.error = 'INVALID_RESPONSE' }
            } else if (job.status === 'failed') {
              job.error = hostErrors.has(response.error) ? response.error : 'HOST_REJECTED'
            }
            return
          }
          if (job.status !== 'stopping') job.status = response.status === 'queued' ? 'connecting' : 'running'
        } catch (e) {
          if (!response && !failures && e?.code !== 'DISCONNECTED') { submitted = false; throw e }
          if (++failures >= 5) throw fail('DISCONNECTED')
          if (job.status !== 'stopping') job.status = 'reconnecting'
        }
        await delay(pollMs * Math.max(1, failures))
      }
      throw fail('DISCONNECTED')
    } catch (e) {
      job.status = submitted ? 'unknown' : job.status === 'stopping' ? 'cancelled' : 'failed'
      job.error = submitted ? 'DISCONNECTED' : safeCode(e?.code)
    } finally {
      job.finished = Date.now()
    }
  }
  function start(input, snapshot) {
    check(!busy(), 'BUSY')
    check(snapshot?.user, 'LOGIN_REQUIRED')
    const offer = snapshot.offers.find(o => o.id === input?.id)
    const grant = snapshot.licenses.find(g => g.id === input?.id && g.active)
    check(offer?.delivery === 'hosted' && offer.revision === input.revision && offer.publisher === input.publisher &&
      offer.productId === input.productId && offer.version === input.version, 'CONFLICT')
    check(grant && grant.mode === offer.mode, 'FORBIDDEN')
    const limit = Math.min(4, grant.concurrency - grant.activeLeases)
    check(Number.isInteger(limit) && limit > 0, 'CAPACITY')
    check(Array.isArray(input.grants) && JSON.stringify(input.grants) === JSON.stringify(offer.permissions), 'FORBIDDEN')
    check(input.params && Object.getPrototypeOf(input.params) === Object.prototype && JSON.stringify(input.params).length <= 8192)
    check(Array.isArray(input.devices) && input.devices.length <= 256)
    const web = !offer.permissions.length
    check(web ? !input.devices.length : !!input.devices.length)
    if (web) {
      // A single-platform plugin has no choice in the UI. A dual-platform
      // plugin must carry the selected OS through to the ticket request.
      const platform = input.platform === undefined && offer.platforms.length === 1 ? offer.platforms[0] : input.platform
      check(offer.platforms.includes(platform))
      input = { ...input, platform }
    }
    const targets = new Map(), seen = new Set()
    const jobs = (web ? [{ name: offer.name, ip: '', device: '' }] : input.devices).map(d => {
      if (!web) {
        check(typeof d.ip === 'string' && /^[a-f0-9]{32}\.kiloray\.invalid$/.test(d.ip))
        check(typeof d.device === 'string' && /^(?:KILO|IOS)[A-F0-9]{20}$/.test(d.device))
        check(offer.platforms.includes(d.device.startsWith('IOS') ? 'ios' : 'android'))
        check(!seen.has(d.ip + '/' + d.device))
        seen.add(d.ip + '/' + d.device)
        check(!d.created || (typeof d.created === 'string' && d.created.length <= 100))
        const target = lookup(d.ip)
        check(target?.base, 'NO_HOST')
        targets.set(d.ip, target)
      }
      return { id: id(), ip: d.ip, device: d.device, name: String(d.name || d.device).slice(0,128),
        created:d.created, status: 'queued', step: '', calls: 0 }
    })
    check(grant.mode !== 'usage' || grant.remaining >= jobs.length, 'EXHAUSTED')
    batch = { id: id(), offerId: offer.id, name: offer.name, jobs, limit }
    let next = 0
    async function worker() {
      while (next < jobs.length) {
        const job = jobs[next++]
        if (job.status !== 'queued') continue
        await execute(job, input, offer, targets.get(job.ip))
        if (job.status === 'unknown' || job.error === 'LOGIN_REQUIRED') {
          for (const rest of jobs) if (rest.status === 'queued') rest.status = 'cancelled'
          return
        }
      }
    }
    for (let i=0;i<Math.min(limit,jobs.length);i++) void worker()
    return view()
  }
  return { start, busy, view, cancel, clear() { if (!busy()) batch = null } }
}
module.exports = { createBatches }
