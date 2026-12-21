'use strict'
// All listeners, trust anchors, credentials and keychain entries are test-only.
const { test } = require('node:test')
const assert = require('node:assert/strict')
const http = require('node:http')
const https = require('node:https')
const { once } = require('node:events')
const { execFileSync } = require('node:child_process')
const { createHash, createHmac, randomBytes, randomInt } = require('node:crypto')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { createPublicGateway } = require('../server/public-gateway.cjs')
const { registry, parsePair } = require('../desktop/electron/remote-hosts.cjs')

const host = '127.0.0.1'
const nodeId = 'b'.repeat(32)
const accept = key => createHash('sha1').update(key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64')

function credentials(port) {
  // Do not read /etc/kiloray or put any generated secrets in command arguments.
  return JSON.parse(execFileSync('python3', ['-B', '-c', `
import json, sys
from deploy.linux.pair import generate, code
first = generate('127.0.0.1', int(sys.argv[1]))
second = generate('127.0.0.1', int(sys.argv[1]))
print(json.dumps(dict(config=first, valid=code(first),
                      wrongToken=code(dict(first, token=second['token'])),
                      wrongCert=code(dict(first, cert=second['cert'])))))
`, String(port)], { cwd: path.resolve(__dirname, '..'), encoding: 'utf8' }))
}

async function listen(t, server, choosePort = () => 0) {
  const sockets = new Set()
  server.on('connection', s => { sockets.add(s); s.once('close', () => sockets.delete(s)) })
  for (let attempt = 0; ; attempt++) {
    server.listen(choosePort(), host)
    try {
      await once(server, 'listening')
      break
    } catch (error) {
      if (error.code !== 'EADDRINUSE' || attempt === 4) throw error
    }
  }
  t.after(() => {
    server.close()
    for (const s of sockets) s.destroy()
  })
  return server.address().port
}

function request(url, options = {}, body) {
  return new Promise((resolve, reject) => {
    const transport = url.startsWith('https:') ? https : http
    const req = transport.request(url, { agent: false, signal: AbortSignal.timeout(5000), ...options })
    req.on('error', reject)
    req.on('response', async res => {
      try {
        const chunks = []
        for await (const chunk of res) chunks.push(chunk)
        resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) })
      } catch (err) { reject(err) }
    })
    req.on('upgrade', (res, socket, head) => resolve({ status: res.statusCode, headers: res.headers, socket, head }))
    req.end(body)
  })
}

const upgradeHeaders = () => ({
  connection: 'Upgrade', upgrade: 'websocket', 'sec-websocket-version': '13',
  'sec-websocket-key': randomBytes(16).toString('base64')
})

// A complete, short masked binary WebSocket message and unmasked reply.
// This keeps the test runnable with Node 18 without importing a client library.
const clientFrame = Buffer.from([0x82, 0x83, 1, 2, 3, 4, 0x41 ^ 1, 0 ^ 2, 0xff ^ 3])
const replyFrame = Buffer.from([0x82, 0x03, 0x41, 0, 0xff])
async function exchange(url) {
  const headers = { ...upgradeHeaders(), origin: 'null' }
  const result = await request(url, { headers })
  assert.equal(result.status, 101)
  const { socket } = result
  try {
    assert.equal(result.headers['sec-websocket-accept'], accept(headers['sec-websocket-key']))
    socket.setTimeout(3500, () => socket.destroy(new Error('Timed out waiting for a frame')))
    socket.write(clientFrame)
    let data = result.head
    for await (const chunk of socket) {
      data = Buffer.concat([data, chunk])
      if (data.length >= replyFrame.length) break
    }
    assert.deepEqual(data, replyFrame)
  } finally { socket.destroy() }
}

test('Linux HTTPS gateway and desktop bridge with an isolated local host', { timeout: 30000 }, async t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'kiloray-public-test-'))
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }))
  const vault = new Map()
  const clients = registry(directory, {
    isEncryptionAvailable: () => true,
    encryptString(code) {
      const id = randomBytes(16).toString('hex')
      vault.set(id, code)
      return Buffer.from(id)
    },
    decryptString: data => vault.get(data.toString())
  })
  t.after(() => clients.close())
  const calls = [], streams = []
  const media = http.createServer()
  media.on('upgrade', (req, socket, head) => {
    streams.push({ url: req.url, authorized: !!req.headers.authorization })
    socket.on('error', () => socket.destroy())
    socket.write('HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n' +
      'Sec-WebSocket-Accept: ' + accept(req.headers['sec-websocket-key']) + '\r\n\r\n')
    let data = head
    socket.on('data', chunk => {
      data = Buffer.concat([data, chunk])
      if (data.equals(clientFrame)) socket.write(replyFrame)
      else if (data.length >= clientFrame.length) socket.destroy()
    })
  })
  const video = await listen(t, media, () => 18200 + 3 * randomInt(1000, 4000))
  const panel = http.createServer()
  panel.on('upgrade', media.listeners('upgrade')[0])
  const ios = { id: 'IOS' + 'A'.repeat(20), state: 'running',
    ws_port: await listen(t, panel, () => randomInt(19400, 20000)) }
  const row = { state: 'running', stream_ready: true,
    tcp_port: video, tcp_audio_port: video + 1, tcp_control_port: video + 2 }
  const api = http.createServer(async (req, res) => {
    const chunks = []
    for await (const chunk of req) chunks.push(chunk)
    const body = Buffer.concat(chunks)
    calls.push({ url: req.url, headers: req.headers, body })
    if (req.url === '/v1/get_hardware_cfg') return res.end(JSON.stringify({ code: 200, data: { node_id: nodeId } }))
    if (req.url === '/container_api/v1/get_db') return res.end(JSON.stringify({ code: 200, data: { list: [row] } }))
    if (req.url === '/ios_api/v1/list?probe=0') return res.end(JSON.stringify({ code: 200, data: { list: [ios] } }))
    res.writeHead(200, { 'content-type': 'application/octet-stream', 'set-cookie': 'internal=true',
      'content-length': body.length, 'content-disposition': 'attachment; filename="test.tar"' })
    res.end(body)
  })
  const apiPort = await listen(t, api)
  // Reserve a valid HTTPS port while issuing the temporary certificate.
  const reservation = http.createServer()
  const port = await listen(t, reservation, () => randomInt(50001, 59999))
  const { config, valid, wrongToken, wrongCert } = credentials(port)
  const gateway = createPublicGateway(config, apiPort)
  reservation.close()
  await listen(t, gateway, () => port)
  const httpsBase = 'https://' + host + ':' + port
  const tls = { ca: config.cert }
  const authorized = { authorization: 'Bearer ' + config.token }
  let record, base

  await t.test('rejects missing or wrong credentials and untrusted certificates before API access', async () => {
    assert.throws(() => parsePair('not-paired'))
    assert.equal((await request(httpsBase + '/v1/get_hardware_cfg', tls)).status, 401)
    await assert.rejects(clients.pair(wrongToken), /配对码/)
    await assert.rejects(clients.pair(wrongCert), /证书|加密连接/)
    assert.equal(calls.length, 0)
    assert.deepEqual(fs.readdirSync(directory), [])
  })

  await t.test('pairs using the actual Linux format, restores with a fresh capability', async () => {
    const selected = { ip: host, port: config.port, fingerprint: '0'.repeat(64) }
    await assert.rejects(clients.pair(valid, undefined, selected), /扫描结果不符/)
    selected.fingerprint = new (require('node:crypto').X509Certificate)(config.cert).fingerprint256.replaceAll(':', '').toLowerCase()
    await assert.rejects(clients.pair(valid, undefined, { ...selected, port: 6 }), /扫描结果不符/)
    record = await clients.pair(valid, undefined, selected)
    assert.deepEqual(record, { ip: nodeId + '.kiloray.invalid', port, name: host, nodeId })
    const previous = clients.lookup(record.ip).base
    assert.ok(!previous.includes(config.token))
    assert.equal(calls[0].headers.authorization, undefined)
    assert.equal(fs.readFileSync(path.join(directory, record.ip + '.bin')).includes(config.token), false)
    clients.close()
    await clients.restore([record])
    base = clients.lookup(record.ip).base
    assert.notEqual(base, previous)
    assert.equal((await request(new URL(base).origin + '/v1/get_hardware_cfg')).status, 403)
    assert.equal((await request(base + '/v1/get_hardware_cfg', { headers: { origin: 'https://example.invalid' } })).status, 403)
    assert.equal((await request(base + '/api/runtime')).status, 404)
    assert.equal(calls.length, 1)
  })

  await t.test('forwards exact POST bytes, query and allowlisted headers in both directions', async () => {
    const body = randomBytes(256 * 1024 + 7)
    const route = '/v1/build_image?mode=test%20file'
    const response = await request(base + route, { method: 'POST', headers: {
      'content-type': 'application/octet-stream', 'content-length': body.length, 'idempotency-key': 'test-id',
      'x-kiloray-build': '1', authorization: 'untrusted', cookie: 'ignored=true', origin: 'null'
    } }, body)
    const actual = calls.at(-1)
    assert.equal(response.status, 200)
    assert.equal(actual.url, route)
    assert.deepEqual(actual.body, body)
    assert.equal(actual.headers.authorization, undefined)
    assert.equal(actual.headers.origin, undefined)
    assert.equal(actual.headers.cookie, undefined)
    assert.equal(actual.headers['x-kiloray-build'], '1')
    assert.equal(actual.headers['idempotency-key'], 'test-id')
    assert.deepEqual(response.body, body)
    assert.equal(response.headers['set-cookie'], undefined)
    assert.equal(response.headers['content-disposition'], 'attachment; filename="test.tar"')
  })

  await t.test('relay writes require pairing and the proof is scoped to that action', async () => {
    const route = '/tunnel/enable'
    const opt = { method: 'POST', headers: { 'x-kiloray-relay': 'forged', 'content-length': 2 } }
    const body = Buffer.from('{}')
    const count = calls.length
    assert.equal((await request(httpsBase + route, { ...tls, ...opt }, body)).status, 401)
    assert.equal(calls.length, count)
    await request(base + route, opt, body)
    const { headers } = calls.at(-1)
    assert.equal(headers.authorization, undefined)
    const [stamp, sig] = headers['x-kiloray-relay'].split('.')
    assert.ok(Math.abs(Number(stamp) - Date.now() / 1000) < 30)
    assert.equal(sig, createHmac('sha256', config.token).update(stamp + ':' + route).digest('hex'))
    await request(base + '/tunnel/status', { headers: { 'x-kiloray-relay': 'forged' } })
    assert.equal(calls.at(-1).headers['x-kiloray-relay'], undefined)
  })

  const stream = '/_kiloray/ws/' + video
  await t.test('requires authenticated, current inventory before forwarding a socket', async () => {
    const status = async (pathname, authorizedHeaders = authorized) => (await request(
      httpsBase + pathname, { ...tls, headers: { ...upgradeHeaders(), ...authorizedHeaders } })).status
    assert.equal(await status(stream, {}), 401)
    assert.equal(await status('/_kiloray/ws/' + apiPort), 403)
    assert.equal(await status('/_kiloray/ws/' + row.tcp_audio_port + '/preview'), 403)
    row.stream_ready = false
    assert.equal(await status(stream), 403)
    row.stream_ready = true
    row.state = 'stopped'
    assert.equal(await status(stream), 403)
    row.state = 'running'
    assert.equal(streams.length, 0)
  })

  await t.test('WebSocket video and preview exchange binary frames over both hops', async () => {
    row.stream_ready = false
    row.relay_ready = true
    await exchange(base + stream)
    await exchange(base + stream + '/preview')
    row.stream_ready = true
    delete row.relay_ready
    await exchange(base + stream)
    assert.deepEqual(streams, [{ url: '/', authorized: false }, { url: '/preview', authorized: false }, { url: '/', authorized: false }])
  })

  await t.test('only the main Android video port accepts one bounded screen-size hint', async () => {
    for (const size of [128, 640, 4096]) {
      await exchange(base + stream + '?max_size=' + size)
      assert.deepEqual(streams.at(-1), { url: '/?max_size=' + size, authorized: false })
    }
    const before = streams.length
    const options = { ...tls, headers: { ...upgradeHeaders(), ...authorized } }
    for (const port of [row.tcp_audio_port, row.tcp_control_port, ios.ws_port]) {
      assert.equal((await request(httpsBase + '/_kiloray/ws/' + port + '?max_size=640', options)).status, 403)
    }
    for (const tail of ['?max_size=127', '?max_size=4097', '?max_size=0640', '?max_size=640.0',
                        '?max_size=640&max_size=800', '/preview?max_size=640', '?id=' + ios.id + '&max_size=640']) {
      assert.equal((await request(httpsBase + stream + tail, options)).status, 404)
      assert.equal((await request(base + stream + tail, { headers: upgradeHeaders() })).status, 403)
    }
    assert.equal(streams.length, before)
  })

  await t.test('an iOS stream follows its device and rejects a recycled port', async () => {
    const route = '/_kiloray/ws/' + ios.ws_port
    const suffix = '?id=' + ios.id
    const options = { ...tls, headers: { ...upgradeHeaders(), ...authorized } }
    await exchange(base + route + suffix)
    assert.deepEqual(streams.at(-1), { url: '/' + suffix, authorized: false })
    ios.id = 'IOS' + 'B'.repeat(20)
    for (const path of [route, route + suffix, stream + suffix]) {
      assert.equal((await request(httpsBase + path, options)).status, 403)
    }
  })

  await t.test('a failed catalog save keeps the original encrypted pairing and live bridge', async () => {
    const file = path.join(directory, record.ip + '.bin')
    const saved = fs.readFileSync(file)
    await assert.rejects(clients.pair(valid, () => { throw Error('catalog write failed') }), /无法保存配对信息/)
    assert.deepEqual(fs.readFileSync(file), saved)
    assert.equal(clients.lookup(record.ip).base, base)
    assert.deepEqual(fs.readdirSync(directory), [record.ip + '.bin'])
  })

  await t.test('removing the host forgets its saved capability and closes the bridge', async () => {
    clients.reconcile([record], [])
    assert.equal(clients.lookup(record.ip), undefined)
    assert.deepEqual(fs.readdirSync(directory), [])
    await assert.rejects(request(base + '/v1/get_hardware_cfg'))
  })
})

test('private discovery ignores legacy probes, other subnets and relays, and returns no credentials', () => {
  const { discoveryReply } = require('../server/public-gateway.cjs')
  const { config } = credentials(17443)
  const data = { ...config, host: '192.168.50.207', lan_network: '192.168.50.0/24' }
  assert.equal(discoveryReply(config), null)
  assert.equal(discoveryReply({ ...data, relay_only: true }), null)
  const reply = discoveryReply(data), peer = { address: '192.168.50.101', port: 43100 }
  const nonce = 'e'.repeat(32), q = Buffer.from('KILORAY/1? ' + nonce)
  assert.equal(reply(Buffer.from('lgcloud'), peer), undefined)
  assert.equal(reply(q, { ...peer, address: '192.168.3.101' }), undefined)
  const text = reply(q, peer, 1000).toString()
  assert.match(text, /^KILORAY\/1! e{32} 17443 [a-f0-9]{64}$/)
  assert.equal(text.includes(data.token), false)
  assert.equal(reply(q, peer, 1050), undefined)
  assert.equal(reply(q, peer, 1550).toString(), text)
})
