'use strict'
// Shared by the desktop loopback bridge and the Linux HTTPS listener.
// Neither endpoint takes its upstream host, headers or credentials from the caller.
const http = require('node:http')
const https = require('node:https')
const { pipeline } = require('node:stream')
const { createHash } = require('node:crypto')

// One canonical decimal integer between 128 and 4096. Both hops and the
// direct Android listener must reject extra parameters and encoded aliases.
const sizeQuery = /\?max_size=(12[89]|1[3-9]\d|[2-9]\d{2}|[1-3]\d{3}|40[0-8]\d|409[0-6])/
const streamPath = new RegExp(String.raw`^/_kiloray/ws/(\d{4,5})(?:(/preview)|\?id=(IOS[A-F0-9]{20})|${sizeQuery.source})?$`)
const directSizePath = new RegExp('^/' + sizeQuery.source + '$')
function androidStream(role, url) {
  if (url === '/') return 0
  if (role !== 'video') return null
  if (url === '/preview') return 'preview'
  const match = directSizePath.exec(url)
  return match ? Number(match[1]) : null
}
const allowedImagePaths = new Set([
  '/api/images/capabilities',
  '/api/images/template/prewarm',
  '/api/images/template/status',
  '/api/images/template/delete'
])
function allowedPath(url) {
  return (allowedImagePaths.has(url) ||
    /^\/(?:v1|android_api|container_api|ios_api|backup|certificate_manage|interface_logs|tunnel|replica)\//.test(url)) &&
    !/[\\#\s]/.test(url) && !/(?:^|\/)\.{1,2}(?:\/|\?|$)/.test(url)
}
function fail(res, status) {
  if (res.headersSent) return res.destroy()
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store', connection: 'close' })
  res.end(JSON.stringify({ code: status, msg: http.STATUS_CODES[status], data: {} }))
}
function reject(socket, status) {
  if (!socket.destroyed) socket.end('HTTP/1.1 ' + status + ' ' + http.STATUS_CODES[status] +
    '\r\nConnection: close\r\nContent-Length: 0\r\n\r\n')
}
function only(headers, names) {
  const out = {}
  for (const k of names) if (typeof headers[k] === 'string') out[k] = headers[k]
  return out
}
function upstream(target, path, method, headers) {
  const { options, auth } = target
  const network = auth ? https : http
  if (auth) headers.authorization = 'Bearer ' + auth
  return network.request({ ...options, agent: false, method, path, headers })
}

function forward(req, res, target, path) {
  if (!allowedPath(path) || !['GET', 'POST'].includes(req.method)) return fail(res, 404)
  const length = Number(req.headers['content-length'] || 0)
  if (req.headers['transfer-encoding'] || !Number.isSafeInteger(length) || length < 0 ||
      (req.method === 'GET' && length)) return fail(res, 400)
  if (length > 16 * 1024 ** 3) return fail(res, 413)
  const headers = only(req.headers, ['content-type', 'content-length', 'idempotency-key', 'x-idempotency-key', 'x-kiloray-build'])
  if (target.relayProof) headers['x-kiloray-relay'] = target.relayProof
  let remote
  try { remote = upstream(target, path, req.method, headers) } catch { return fail(res, 400) }
  const timeout = req.method === 'POST' && ['/v1/pull_image', '/container_api/v1/create'].includes(path) ? 1800000 : 900000
  remote.setTimeout(timeout, () => remote.destroy())
  remote.on('response', reply => {
    const headers = only(reply.headers, ['content-type', 'content-disposition', 'content-length'])
    res.writeHead(reply.statusCode, { ...headers, 'cache-control': 'no-store', 'x-content-type-options': 'nosniff' })
    pipeline(reply, res, () => {})
  })
  remote.on('error', () => fail(res, 502))
  res.once('close', () => { if (!res.writableFinished) remote.destroy() })
  req.once('aborted', () => remote.destroy())
  req.pipe(remote)
}

// Tunnel only a validated WebSocket upgrade. The raw bidirectional stream begins
// after the peer accepts it. An ordinary HTTP response cannot become a tunnel.
function upgrade(req, socket, head, target, path) {
  if (req.method !== 'GET' || req.headers.upgrade?.toLowerCase() !== 'websocket' ||
      req.headers['sec-websocket-version'] !== '13' ||
      !/^[A-Za-z0-9+/]{22}==$/.test(req.headers['sec-websocket-key'] || '') ||
      req.headers['content-length'] || req.headers['transfer-encoding']) return reject(socket, 400)
  const headers = only(req.headers, ['sec-websocket-key', 'sec-websocket-version'])
  let remote
  try { remote = upstream(target, path, 'GET', { ...headers, connection: 'Upgrade', upgrade: 'websocket' }) }
  catch { return reject(socket, 400) }
  const timer = setTimeout(() => remote.destroy(), 12000)
  remote.on('error', () => { clearTimeout(timer); reject(socket, 502) })
  remote.on('response', response => {
    clearTimeout(timer)
    response.destroy()
    reject(socket, response.statusCode === 401 ? 401 : 502)
  })
  socket.once('close', () => remote.destroy())
  remote.on('upgrade', (response, peer, pending) => {
    clearTimeout(timer)
    const accept = response.headers['sec-websocket-accept']
    const expected = createHash('sha1').update(headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64')
    if (socket.destroyed || response.statusCode !== 101 || accept !== expected) {
      peer.destroy()
      return reject(socket, 502)
    }
    for (const [a, b] of [[peer, socket], [socket, peer]]) {
      a.on('error', () => a.destroy())
      a.once('close', () => b.destroy())
      a.setNoDelay(true)
      a.setTimeout(0)
    }
    socket.write('HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Accept: ' + accept + '\r\n\r\n')
    if (pending.length) socket.write(pending)
    if (head.length) peer.write(head)
    socket.pipe(peer).pipe(socket)
  })
  remote.end()
}

module.exports = { streamPath, androidStream, forward, upgrade, fail, reject }
